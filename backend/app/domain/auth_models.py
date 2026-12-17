"""Accounts, sessions and login-challenge records. Secrets (password hash, TOTP
secret, recovery-code hashes) live only on ``UserRecord`` and are never returned
by the API: responses use ``UserPublic``."""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field

from app.domain.models import Role

UserStatus = Literal["active", "disabled"]


class UserRecord(BaseModel):
    id: str
    email: str
    name: str
    role: Role
    status: UserStatus = "active"
    password_hash: str
    must_change_password: bool = False
    password_changed_at: datetime
    mfa_enabled: bool = False
    mfa_secret: str | None = None
    mfa_pending_secret: str | None = None
    mfa_last_step: int | None = None
    recovery_code_hashes: list[str] = Field(default_factory=list)
    failed_logins: int = 0
    locked_until: datetime | None = None
    created_at: datetime
    last_login_at: datetime | None = None
    version: int = 1


class UserPublic(BaseModel):
    id: str
    email: str
    name: str
    role: Role
    status: UserStatus
    must_change_password: bool
    mfa_enabled: bool
    recovery_codes_left: int
    created_at: datetime
    last_login_at: datetime | None
    locked: bool

    @classmethod
    def of(cls, u: UserRecord, now: datetime) -> "UserPublic":
        return cls(id=u.id, email=u.email, name=u.name, role=u.role, status=u.status,
                   must_change_password=u.must_change_password, mfa_enabled=u.mfa_enabled,
                   recovery_codes_left=len(u.recovery_code_hashes), created_at=u.created_at,
                   last_login_at=u.last_login_at, locked=bool(u.locked_until and u.locked_until > now))


class SessionRecord(BaseModel):
    token_hash: str
    user_id: str
    created_at: datetime
    last_seen_at: datetime
    expires_at: datetime          # absolute lifetime
    ip: str | None = None
    user_agent: str | None = None


class SessionPublic(BaseModel):
    id: str                       # short, non-secret handle (prefix of the hash)
    created_at: datetime
    last_seen_at: datetime
    expires_at: datetime
    ip: str | None
    user_agent: str | None
    current: bool


class ChallengeRecord(BaseModel):
    """A password-verified login waiting for its second factor (5 min, 5 tries)."""
    token_hash: str
    user_id: str
    expires_at: datetime
    attempts: int = 0
    ip: str | None = None
    user_agent: str | None = None


# ---------------------------------------------------------------- request bodies
class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)


class MfaCode(BaseModel):
    """An authenticator code (6 digits) or a recovery code (xxxxx-xxxxx)."""
    code: str = Field(min_length=6, max_length=32)


class PasswordChange(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=1, max_length=256)


class MfaEnable(BaseModel):
    code: str = Field(min_length=6, max_length=12)


class MfaDisable(BaseModel):
    password: str = Field(min_length=1, max_length=256)
    code: str = Field(min_length=6, max_length=32)


class ProfileUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=80)


class UserCreate(BaseModel):
    email: EmailStr
    name: str = Field(min_length=1, max_length=80)
    role: Role


class UserUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    role: Role | None = None
    status: UserStatus | None = None
