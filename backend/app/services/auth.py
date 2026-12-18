"""Authentication and account management.

Login flow
    1. POST email + password. Unknown email, wrong password and disabled account
       all return the same error (no account enumeration); timing is equalised by
       hashing against a dummy hash. Five failures lock the account for 15 min;
       a per-client limiter slows password spraying.
    2. If two-factor is on, the password step yields a short-lived challenge
       (5 min, 5 attempts) that must be completed with an authenticator code
       (replay-protected) or a single-use recovery code.
    3. A session token (256-bit, stored only as SHA-256) is issued. Sessions
       expire after an idle period and an absolute lifetime.

Restricted sessions
    A user who must change their password, or whose role requires two-factor
    but has not enrolled, gets a session that may only use the account
    endpoints until the requirement is met.
"""
from __future__ import annotations

import hashlib
import secrets
import string
import threading
import time
import uuid
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from app.config import Settings
from app.domain.auth_models import (
    ChallengeRecord, SessionPublic, SessionRecord, UserPublic, UserRecord,
)
from app.domain.models import AuditEvent, Role
from app.security import passwords, totp
from app.services.repository import ConflictError, NotFoundError, Repository

INVALID_CREDENTIALS = "Email or password is incorrect."


class AuthError(Exception):
    """401: credentials, session or challenge rejected."""

    def __init__(self, message: str, code: str = "UNAUTHORIZED"):
        super().__init__(message)
        self.code = code


class RateLimited(Exception):
    def __init__(self, message: str, retry_after: int):
        super().__init__(message)
        self.retry_after = retry_after


class PolicyError(Exception):
    """400: a request that is well-formed but breaks an account rule."""

    def __init__(self, message: str, details: list[str] | None = None):
        super().__init__(message)
        self.details = details or []


def _now() -> datetime:
    return datetime.now(timezone.utc)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def temporary_password() -> str:
    """A 16-character password that satisfies the policy, for invites and resets."""
    alphabet = string.ascii_letters + string.digits
    while True:
        core = "".join(secrets.choice(alphabet) for _ in range(14))
        pw = core[:7] + secrets.choice("!#%+=?@") + secrets.choice(string.digits) + core[7:]
        if not passwords.policy_problems(pw):
            return pw


class ClientLimiter:
    """Sliding-window limiter per client key (in-process; account lockout is the
    durable control across instances)."""

    def __init__(self, limit: int, window_s: int):
        self.limit, self.window = limit, window_s
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def hit(self, key: str) -> int | None:
        now = time.monotonic()
        with self._lock:
            q = self._hits[key]
            while q and now - q[0] > self.window:
                q.popleft()
            if len(q) >= self.limit:
                return int(self.window - (now - q[0])) + 1
            q.append(now)
            return None


@dataclass
class LoginResult:
    kind: str                     # "session" | "mfa"
    token: str
    user: UserRecord
    expires_at: datetime


@dataclass
class Authenticated:
    user: UserRecord
    session: SessionRecord
    restriction: str | None       # None | "password_change" | "mfa_enrollment"


class AuthService:
    def __init__(self, settings: Settings, store, repo: Repository, limiter=None):
        self.s = settings
        self.store = store
        self.repo = repo
        # Shared across instances when given (DynamoLimiter); otherwise counted in this process.
        self.limiter = limiter or ClientLimiter(settings.login_rate_limit, settings.login_rate_window_s)

    # ------------------------------------------------------------------ helpers
    def _audit(self, actor: str, actor_role: str, action: str, entity_id: str, **detail) -> None:
        self.repo.add_audit(AuditEvent(id=f"EVT-{uuid.uuid4().hex[:10].upper()}", at=_now(), actor=actor, role=actor_role,
                                       action=action, entity="account", entity_id=entity_id, detail=detail))

    def mfa_required_for(self, role: Role) -> bool:
        return role.value in self.s.mfa_required_roles

    def restriction(self, u: UserRecord) -> str | None:
        if u.must_change_password:
            return "password_change"
        if self.mfa_required_for(u.role) and not u.mfa_enabled:
            return "mfa_enrollment"
        return None

    def public(self, u: UserRecord) -> UserPublic:
        return UserPublic.of(u, _now())

    def _user(self, user_id: str) -> UserRecord:
        u = self.store.get_user(user_id)
        if not u:
            raise NotFoundError("account not found")
        return u

    def _save(self, u: UserRecord, **changes) -> UserRecord:
        return self.store.update_user(u.model_copy(update=changes), u.version)

    # ------------------------------------------------------------------ login
    def login(self, email: str, password: str, ip: str | None, ua: str | None) -> LoginResult:
        retry = self.limiter.hit(f"ip:{ip or 'unknown'}")
        if retry:
            raise RateLimited("Too many sign-in attempts from this network. Try again shortly.", retry)
        now = _now()
        u = self.store.get_user_by_email(email.lower())
        if u is None:
            passwords.verify_password(password, passwords.DUMMY_HASH)  # equalise timing
            self._audit("anonymous", "none", "auth.login_failed", "unknown", reason="unknown_account", ip=ip)
            raise AuthError(INVALID_CREDENTIALS)
        if u.locked_until and u.locked_until > now:
            passwords.verify_password(password, passwords.DUMMY_HASH)
            self._audit(u.email, u.role.value, "auth.login_blocked", u.id, reason="locked", ip=ip)
            mins = max(1, int((u.locked_until - now).total_seconds() // 60) + 1)
            raise RateLimited(f"Too many failed attempts. Try again in {mins} minute{'s' if mins != 1 else ''}.",
                              int((u.locked_until - now).total_seconds()) + 1)
        ok = passwords.verify_password(password, u.password_hash)
        if not ok or u.status != "active":
            if ok:  # correct password on a disabled account: same message, no counter change
                self._audit(u.email, u.role.value, "auth.login_failed", u.id, reason="disabled", ip=ip)
                raise AuthError(INVALID_CREDENTIALS)
            fails = u.failed_logins + 1
            if fails >= self.s.lockout_threshold:
                self._save(u, failed_logins=0, locked_until=now + timedelta(minutes=self.s.lockout_minutes))
                self._audit(u.email, u.role.value, "auth.account_locked", u.id, ip=ip)
            else:
                self._save(u, failed_logins=fails)
                self._audit(u.email, u.role.value, "auth.login_failed", u.id, reason="bad_password", ip=ip)
            raise AuthError(INVALID_CREDENTIALS)

        changes: dict = {"failed_logins": 0, "locked_until": None}
        if passwords.needs_rehash(u.password_hash):
            changes["password_hash"] = passwords.hash_password(password)
        u = self._save(u, **changes)
        if u.mfa_enabled:
            token = secrets.token_urlsafe(32)
            exp = now + timedelta(minutes=5)
            self.store.put_challenge(ChallengeRecord(token_hash=token_hash(token), user_id=u.id, expires_at=exp,
                                                     ip=ip, user_agent=ua))
            self._audit(u.email, u.role.value, "auth.password_verified", u.id, ip=ip)
            return LoginResult("mfa", token, u, exp)
        return self._start_session(u, ip, ua, method="password")

    def verify_mfa(self, challenge: str, code: str, ip: str | None, ua: str | None) -> LoginResult:
        retry = self.limiter.hit(f"ip:{ip or 'unknown'}")
        if retry:
            raise RateLimited("Too many attempts from this network. Try again shortly.", retry)
        h = token_hash(challenge)
        c = self.store.get_challenge(h)
        if not c or c.expires_at < _now():
            if c:
                self.store.delete_challenge(h)
            raise AuthError("This sign-in has expired. Enter your password again.", "CHALLENGE_EXPIRED")
        u = self._user(c.user_id)
        if u.status != "active" or not u.mfa_enabled or not u.mfa_secret:
            self.store.delete_challenge(h)
            raise AuthError("This sign-in has expired. Enter your password again.", "CHALLENGE_EXPIRED")
        method = self._check_second_factor(u, code)
        if method is None:
            c.attempts += 1
            if c.attempts >= 5:
                self.store.delete_challenge(h)
                self._audit(u.email, u.role.value, "auth.mfa_failed", u.id, reason="too_many_attempts", ip=ip)
                raise AuthError("Too many incorrect codes. Enter your password again.", "CHALLENGE_EXPIRED")
            self.store.put_challenge(c)
            self._audit(u.email, u.role.value, "auth.mfa_failed", u.id, ip=ip)
            raise AuthError("That code didn't work. Check your authenticator app and try again.", "INVALID_CODE")
        self.store.delete_challenge(h)
        return self._start_session(self._user(u.id), ip, ua, method=method)

    def _check_second_factor(self, u: UserRecord, code: str) -> str | None:
        """Returns "totp" / "recovery_code" and records use, or None."""
        digits = "".join(ch for ch in code if ch.isdigit())
        if len(digits) == 6 and len(code.strip()) <= 7 and u.mfa_secret:
            step = totp.verify(u.mfa_secret, digits, last_step=u.mfa_last_step)
            if step is not None:
                self._save(u, mfa_last_step=step)
                return "totp"
            return None
        h = totp.hash_code(code)
        if h in u.recovery_code_hashes:
            left = [x for x in u.recovery_code_hashes if x != h]
            self._save(u, recovery_code_hashes=left)
            self._audit(u.email, u.role.value, "auth.recovery_code_used", u.id, remaining=len(left))
            return "recovery_code"
        return None

    def _start_session(self, u: UserRecord, ip: str | None, ua: str | None, method: str) -> LoginResult:
        now = _now()
        token = secrets.token_urlsafe(32)
        exp = now + timedelta(hours=self.s.session_absolute_hours)
        self.store.put_session(SessionRecord(token_hash=token_hash(token), user_id=u.id, created_at=now,
                                             last_seen_at=now, expires_at=exp, ip=ip, user_agent=(ua or "")[:200] or None))
        u = self._save(self._user(u.id), last_login_at=now)
        self._audit(u.email, u.role.value, "auth.login", u.id, method=method, ip=ip)
        return LoginResult("session", token, u, exp)

    # ------------------------------------------------------------------ sessions
    def authenticate(self, token: str) -> Authenticated:
        h = token_hash(token)
        s = self.store.get_session(h)
        now = _now()
        if not s:
            raise AuthError("Your session has ended. Sign in again.", "SESSION_EXPIRED")
        idle = timedelta(minutes=self.s.session_idle_minutes)
        if s.expires_at < now or s.last_seen_at + idle < now:
            self.store.delete_session(h)
            raise AuthError("Your session has ended. Sign in again.", "SESSION_EXPIRED")
        u = self.store.get_user(s.user_id)
        if not u or u.status != "active":
            self.store.delete_session(h)
            raise AuthError("Your session has ended. Sign in again.", "SESSION_EXPIRED")
        if (now - s.last_seen_at).total_seconds() > 60:  # sliding idle window without a write per request
            s = s.model_copy(update={"last_seen_at": now})
            self.store.put_session(s)
        return Authenticated(u, s, self.restriction(u))

    def logout(self, token: str) -> None:
        h = token_hash(token)
        s = self.store.get_session(h)
        self.store.delete_session(h)
        if s and (u := self.store.get_user(s.user_id)):
            self._audit(u.email, u.role.value, "auth.logout", u.id)

    def sessions(self, u: UserRecord, current_hash: str) -> list[SessionPublic]:
        now, idle = _now(), timedelta(minutes=self.s.session_idle_minutes)
        out = [SessionPublic(id=s.token_hash[:16], created_at=s.created_at, last_seen_at=s.last_seen_at,
                             expires_at=min(s.expires_at, s.last_seen_at + idle), ip=s.ip, user_agent=s.user_agent,
                             current=s.token_hash == current_hash)
               for s in self.store.list_sessions(u.id) if s.expires_at > now and s.last_seen_at + idle > now]
        return sorted(out, key=lambda x: (not x.current, -x.last_seen_at.timestamp()))

    def revoke_session(self, u: UserRecord, session_id: str, current_hash: str) -> None:
        match = [s for s in self.store.list_sessions(u.id) if s.token_hash.startswith(session_id)]
        if len(session_id) != 16 or len(match) != 1:
            raise NotFoundError("session not found")
        if match[0].token_hash == current_hash:
            raise PolicyError("Use Sign out to end the session you are using.")
        self.store.delete_session(match[0].token_hash)
        self._audit(u.email, u.role.value, "auth.session_revoked", u.id)

    def revoke_other_sessions(self, u: UserRecord, current_hash: str) -> int:
        n = self.store.delete_user_sessions(u.id, keep=current_hash)
        self._audit(u.email, u.role.value, "auth.sessions_revoked", u.id, count=n)
        return n

    # ------------------------------------------------------------------ self-service
    def change_password(self, u: UserRecord, current: str, new: str, current_hash: str) -> UserRecord:
        if not passwords.verify_password(current, u.password_hash):
            self._audit(u.email, u.role.value, "auth.password_change_failed", u.id)
            raise PolicyError("Your current password is incorrect.")
        problems = passwords.policy_problems(new, u.email, u.name)
        if passwords.verify_password(new, u.password_hash):
            problems.append("Choose a password you haven't used here before.")
        if problems:
            raise PolicyError("Choose a stronger password.", problems)
        u = self._save(u, password_hash=passwords.hash_password(new), must_change_password=False,
                       password_changed_at=_now())
        self.store.delete_user_sessions(u.id, keep=current_hash)
        self._audit(u.email, u.role.value, "auth.password_changed", u.id)
        return u

    def update_profile(self, u: UserRecord, name: str) -> UserRecord:
        u = self._save(u, name=name.strip())
        self._audit(u.email, u.role.value, "auth.profile_updated", u.id)
        return u

    def mfa_setup(self, u: UserRecord) -> dict:
        if u.mfa_enabled:
            raise PolicyError("Two-step verification is already on.")
        secret = totp.new_secret()
        self._save(u, mfa_pending_secret=secret)
        return {"secret": secret, "otpauth_uri": totp.provisioning_uri(secret, u.email)}

    def mfa_enable(self, u: UserRecord, code: str) -> tuple[UserRecord, list[str]]:
        if u.mfa_enabled:
            raise PolicyError("Two-step verification is already on.")
        if not u.mfa_pending_secret:
            raise PolicyError("Start setup again to get a new key.")
        step = totp.verify(u.mfa_pending_secret, code)
        if step is None:
            raise PolicyError("That code didn't match. Check the time on your phone and try the newest code.")
        codes = totp.new_recovery_codes()
        u = self._save(u, mfa_enabled=True, mfa_secret=u.mfa_pending_secret, mfa_pending_secret=None,
                       mfa_last_step=step, recovery_code_hashes=[totp.hash_code(c) for c in codes])
        self._audit(u.email, u.role.value, "auth.mfa_enabled", u.id)
        return u, codes

    def mfa_disable(self, u: UserRecord, password: str, code: str) -> UserRecord:
        if not u.mfa_enabled:
            raise PolicyError("Two-step verification is already off.")
        if self.mfa_required_for(u.role):
            raise PolicyError("Your role requires two-step verification. Ask an administrator if you've lost your device.")
        if not passwords.verify_password(password, u.password_hash) or self._check_second_factor(u, code) is None:
            raise PolicyError("Your password or code is incorrect.")
        u = self._save(self._user(u.id), mfa_enabled=False, mfa_secret=None, mfa_last_step=None, recovery_code_hashes=[])
        self._audit(u.email, u.role.value, "auth.mfa_disabled", u.id)
        return u

    def regenerate_recovery_codes(self, u: UserRecord, code: str) -> list[str]:
        if not u.mfa_enabled or not u.mfa_secret:
            raise PolicyError("Turn on two-step verification first.")
        step = totp.verify(u.mfa_secret, code, last_step=u.mfa_last_step)
        if step is None:
            raise PolicyError("That code didn't work. Use the newest code from your authenticator app.")
        codes = totp.new_recovery_codes()
        self._save(u, mfa_last_step=step, recovery_code_hashes=[totp.hash_code(c) for c in codes])
        self._audit(u.email, u.role.value, "auth.recovery_codes_regenerated", u.id)
        return codes

    # ------------------------------------------------------------------ administration
    def create_user(self, actor: UserRecord, email: str, name: str, role: Role) -> tuple[UserRecord, str]:
        pw = temporary_password()
        now = _now()
        u = UserRecord(id=f"USR-{uuid.uuid4().hex[:10].upper()}", email=email.lower(), name=name.strip(), role=role,
                       password_hash=passwords.hash_password(pw), must_change_password=True,
                       password_changed_at=now, created_at=now)
        self.store.create_user(u)
        self._audit(actor.email, actor.role.value, "account.created", u.id, email=u.email, role=role.value)
        return u, pw

    def _active_admins(self) -> list[UserRecord]:
        return [x for x in self.store.list_users() if x.role == Role.ADMIN and x.status == "active"]

    def update_user(self, actor: UserRecord, user_id: str, name: str | None, role: Role | None, status: str | None) -> UserRecord:
        u = self._user(user_id)
        if u.id == actor.id and ((role and role != u.role) or (status and status != u.status)):
            raise PolicyError("You can't change your own role or status. Ask another administrator.")
        losing_admin = u.role == Role.ADMIN and u.status == "active" and ((role and role != Role.ADMIN) or status == "disabled")
        if losing_admin and len(self._active_admins()) <= 1:
            raise PolicyError("Keep at least one active administrator.")
        changes = {k: v for k, v in {"name": name, "role": role, "status": status}.items() if v is not None}
        u = self._save(u, **changes)
        if status == "disabled" or role is not None:
            self.store.delete_user_sessions(u.id)
        self._audit(actor.email, actor.role.value, "account.updated", u.id,
                    **{k: (v.value if isinstance(v, Role) else v) for k, v in changes.items()})
        return u

    def reset_password(self, actor: UserRecord, user_id: str) -> tuple[UserRecord, str]:
        u = self._user(user_id)
        pw = temporary_password()
        u = self._save(u, password_hash=passwords.hash_password(pw), must_change_password=True,
                       password_changed_at=_now(), failed_logins=0, locked_until=None)
        self.store.delete_user_sessions(u.id)
        self._audit(actor.email, actor.role.value, "account.password_reset", u.id)
        return u, pw

    def reset_mfa(self, actor: UserRecord, user_id: str) -> UserRecord:
        u = self._user(user_id)
        u = self._save(u, mfa_enabled=False, mfa_secret=None, mfa_pending_secret=None, mfa_last_step=None,
                       recovery_code_hashes=[])
        self.store.delete_user_sessions(u.id)
        self._audit(actor.email, actor.role.value, "account.mfa_reset", u.id)
        return u

    def unlock(self, actor: UserRecord, user_id: str) -> UserRecord:
        u = self._save(self._user(user_id), failed_logins=0, locked_until=None)
        self._audit(actor.email, actor.role.value, "account.unlocked", u.id)
        return u

    # ------------------------------------------------------------------ bootstrap
    def ensure_user(self, email: str, name: str, role: Role, password: str, must_change: bool = False) -> UserRecord:
        existing = self.store.get_user_by_email(email)
        if existing:
            return existing
        now = _now()
        u = UserRecord(id=f"USR-{uuid.uuid4().hex[:10].upper()}", email=email.lower(), name=name, role=role,
                       password_hash=passwords.hash_password(password), must_change_password=must_change,
                       password_changed_at=now, created_at=now)
        try:
            self.store.create_user(u)
        except ConflictError:
            return self.store.get_user_by_email(email)  # type: ignore[return-value]
        return u
