"""Accounts and sessions: sign-in, lockout, two-step verification, restricted
sessions, session revocation, and administration guard rails."""
import time

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.domain.models import Role
from app.engines.weather import WeatherService
from app.main import create_app
from app.security import totp
from app.services.auth_store import MemoryAuthStore

PW = "Winter-Relief-2026"


@pytest.fixture
def app(repo):
    s = Settings(env="test", weather_offline=True, agent_mode="deterministic", lockout_threshold=3,
                 login_rate_limit=200, mfa_required_roles_csv="admin")
    a = create_app(s, repo, WeatherService(s), MemoryAuthStore())
    a.state.auth.ensure_user("admin@example.org", "Asha Admin", Role.ADMIN, PW)
    a.state.auth.ensure_user("coord@example.org", "Ravi Coord", Role.COORDINATOR, PW)
    return a


@pytest.fixture
def c(app):
    return TestClient(app)


def login(c, email="coord@example.org", pw=PW):
    return c.post("/v1/auth/login", json={"email": email, "password": pw})


def session(c, email="coord@example.org"):
    r = login(c, email)
    assert r.status_code == 200, r.text
    return {"X-Session-Token": r.headers["x-session-token"]}


def test_login_issues_session_in_header_never_body(c):
    r = login(c)
    assert r.status_code == 200 and r.json()["data"]["status"] == "signed_in"
    tok = r.headers["x-session-token"]
    assert len(tok) >= 40 and tok not in r.text
    me = c.get("/v1/auth/me", headers={"X-Session-Token": tok}).json()["data"]
    assert me["user"]["email"] == "coord@example.org" and "password_hash" not in str(me)


def test_wrong_password_and_unknown_account_look_identical(c):
    a, b = login(c, pw="nope-nope-nope"), login(c, email="ghost@example.org")
    assert a.status_code == b.status_code == 401
    assert a.json()["error"]["message"] == b.json()["error"]["message"]


def test_lockout_after_threshold(c):
    for _ in range(3):
        assert login(c, pw="bad-password-123").status_code == 401
    r = login(c)  # even the right password is refused while locked
    assert r.status_code == 429 and "Retry-After" in r.headers


def test_session_token_drives_rbac_and_logout_revokes(c):
    h = session(c)
    assert c.put("/v1/scenario", json={"scenario_id": "B"}, headers=h).status_code == 200
    assert c.post("/v1/auth/logout", headers=h).status_code == 200
    r = c.get("/v1/auth/me", headers=h)
    assert r.status_code == 401 and r.json()["error"]["code"] == "SESSION_EXPIRED"


def test_forged_role_header_is_ignored(c):
    h = {**session(c), "X-Demo-Role": "admin"}
    assert c.get("/v1/users", headers=h).status_code == 403


def test_mfa_required_role_is_restricted_until_enrolled(c, app):
    h = session(c, "admin@example.org")
    r = c.get("/v1/overview", headers=h)
    assert r.status_code == 403 and r.json()["error"]["code"] == "ACTION_REQUIRED"  # reads are gated too
    r = c.get("/v1/users", headers=h)
    assert r.status_code == 403 and r.json()["error"]["code"] == "ACTION_REQUIRED"
    setup = c.post("/v1/auth/mfa/setup", headers=h).json()["data"]
    assert setup["otpauth_uri"].startswith("otpauth://totp/")
    code = totp.code_at(setup["secret"], totp.current_step())
    r = c.post("/v1/auth/mfa/enable", json={"code": code}, headers=h)
    assert r.status_code == 200 and len(r.json()["data"]["recovery_codes"]) == 10
    assert c.get("/v1/users", headers=h).status_code == 200


def _enrol(c, h):
    s = c.post("/v1/auth/mfa/setup", headers=h).json()["data"]["secret"]
    codes = c.post("/v1/auth/mfa/enable", json={"code": totp.code_at(s, totp.current_step())},
                   headers=h).json()["data"]["recovery_codes"]
    return s, codes


def test_two_step_login_with_totp_and_replay_rejected(c, app):
    s, _ = _enrol(c, session(c))
    r = login(c)
    assert r.json()["data"]["status"] == "mfa_required" and "x-session-token" not in r.headers
    ch = {"X-Mfa-Challenge": r.headers["x-mfa-challenge"]}
    # the enrolment consumed the current step; the next window's code is valid
    nxt = totp.code_at(s, totp.current_step() + 1)
    ok = c.post("/v1/auth/mfa/verify", json={"code": nxt}, headers=ch)
    assert ok.status_code == 200 and ok.headers["x-session-token"]
    # same challenge cannot be reused; same code cannot be replayed on a new challenge
    assert c.post("/v1/auth/mfa/verify", json={"code": nxt}, headers=ch).status_code == 401
    ch2 = {"X-Mfa-Challenge": login(c).headers["x-mfa-challenge"]}
    assert c.post("/v1/auth/mfa/verify", json={"code": nxt}, headers=ch2).status_code == 401


def test_recovery_code_is_single_use(c):
    _, codes = _enrol(c, session(c))
    ch = {"X-Mfa-Challenge": login(c).headers["x-mfa-challenge"]}
    assert c.post("/v1/auth/mfa/verify", json={"code": codes[0]}, headers=ch).status_code == 200
    ch = {"X-Mfa-Challenge": login(c).headers["x-mfa-challenge"]}
    assert c.post("/v1/auth/mfa/verify", json={"code": codes[0]}, headers=ch).status_code == 401


def test_challenge_dies_after_five_wrong_codes(c):
    s, _ = _enrol(c, session(c))
    ch = {"X-Mfa-Challenge": login(c).headers["x-mfa-challenge"]}
    for _ in range(5):
        c.post("/v1/auth/mfa/verify", json={"code": "000000"}, headers=ch)
    good = totp.code_at(s, totp.current_step() + 1)
    r = c.post("/v1/auth/mfa/verify", json={"code": good}, headers=ch)
    assert r.status_code == 401 and r.json()["error"]["code"] == "CHALLENGE_EXPIRED"


def test_password_change_policy_and_other_sessions_revoked(c):
    h1, h2 = session(c), session(c)
    weak = c.post("/v1/auth/password", json={"current_password": PW, "new_password": "short"}, headers=h1)
    assert weak.status_code == 400 and weak.json()["error"]["details"]
    bad = c.post("/v1/auth/password", json={"current_password": "wrong", "new_password": "Brand-New-Pass-77"}, headers=h1)
    assert bad.status_code == 400
    ok = c.post("/v1/auth/password", json={"current_password": PW, "new_password": "Brand-New-Pass-77"}, headers=h1)
    assert ok.status_code == 200
    assert c.get("/v1/auth/me", headers=h1).status_code == 200
    assert c.get("/v1/auth/me", headers=h2).status_code == 401
    assert login(c, pw="Brand-New-Pass-77").status_code == 200


def test_idle_timeout_expires_session(c, app, monkeypatch):
    h = session(c)
    store = app.state.auth.store
    from datetime import timedelta
    for s in list(store.sessions.values()):
        store.sessions[s.token_hash] = s.model_copy(update={"last_seen_at": s.last_seen_at - timedelta(hours=2)})
    assert c.get("/v1/auth/me", headers=h).status_code == 401


def test_admin_invite_forces_password_change(c, app):
    _enrol(c, adm := session(c, "admin@example.org"))
    r = c.post("/v1/users", json={"email": "new@example.org", "name": "New Person", "role": "viewer"}, headers=adm)
    assert r.status_code == 201
    tmp = r.json()["data"]["temporary_password"]
    h = {"X-Session-Token": login(c, "new@example.org", tmp).headers["x-session-token"]}
    r = c.get("/v1/dispatches", headers=h)
    me = c.get("/v1/auth/me", headers=h).json()["data"]
    assert me["restriction"] == "password_change"
    c.post("/v1/auth/password", json={"current_password": tmp, "new_password": "Fresh-Start-2026!"}, headers=h)
    assert c.get("/v1/auth/me", headers=h).json()["data"]["restriction"] is None


def test_admin_guard_rails(c, app):
    _enrol(c, adm := session(c, "admin@example.org"))
    me = c.get("/v1/auth/me", headers=adm).json()["data"]["user"]
    r = c.put(f"/v1/users/{me['id']}", json={"role": "viewer"}, headers=adm)
    assert r.status_code == 400  # cannot demote yourself
    coord = next(u for u in c.get("/v1/users", headers=adm).json()["data"] if u["email"] == "coord@example.org")
    h = session(c)
    assert c.put(f"/v1/users/{coord['id']}", json={"status": "disabled"}, headers=adm).status_code == 200
    assert c.get("/v1/auth/me", headers=h).status_code == 401           # sessions revoked
    assert login(c).status_code == 401                                   # and cannot sign in


def test_auth_events_are_audited(c, app):
    login(c, pw="wrong-wrong-wrong")
    session(c)
    actions = {e.action for e in app.state.platform.repo.audit}
    assert {"auth.login_failed", "auth.login"} <= actions


def test_totp_rfc6238_vector():
    import base64
    secret = base64.b32encode(b"12345678901234567890").decode()
    assert totp.code_at(secret, 59 // 30) == "287082"
    assert totp.verify(secret, "287082", now=59) == 1
    assert totp.verify(secret, "287082", now=59, last_step=1) is None
    _ = time
