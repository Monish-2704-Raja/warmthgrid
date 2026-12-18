"""Account endpoints: sign-in, two-step verification, sessions, profile and
(admin) user management.

Session and challenge tokens never appear in response bodies. They travel in
response headers (``X-Session-Token``, ``X-Mfa-Challenge``) that the web tier
converts into httpOnly cookies and strips before anything reaches the browser.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Header, Request, Response

from app.api.deps import client_ip, envelope, get_principal
from app.domain.auth_models import (
    LoginRequest, MfaCode, MfaDisable, MfaEnable, PasswordChange, ProfileUpdate, UserCreate, UserUpdate,
)
from app.domain.models import Role
from app.security import passwords
from app.services.auth import AuthError, AuthService, LoginResult
from app.services.platform import Principal

router = APIRouter(prefix="/v1")


def auth_service(request: Request) -> AuthService:
    return request.app.state.auth


def _ua(request: Request) -> str | None:
    return (request.headers.get("user-agent") or "")[:200] or None


def _me(svc: AuthService, p: Principal) -> dict:
    u = p.account
    return {"user": svc.public(u).model_dump(mode="json"), "restriction": p.restriction,
            "mfa_required": svc.mfa_required_for(u.role),
            "session": {"idle_minutes": svc.s.session_idle_minutes, "absolute_hours": svc.s.session_absolute_hours}}


def _signed_in(request: Request, response: Response, svc: AuthService, r: LoginResult) -> dict:
    response.headers["X-Session-Token"] = r.token
    response.headers["X-Session-Expires"] = r.expires_at.isoformat()
    return envelope(request, {"status": "signed_in", "user": svc.public(r.user).model_dump(mode="json"),
                              "restriction": svc.restriction(r.user)})


def _account(p: Principal):
    if p.account is None:
        from app.api.deps import Unauthenticated
        raise Unauthenticated("Sign in with an account to use this.")
    return p.account


# ---------------------------------------------------------------- public
@router.get("/auth/policy")
def policy(request: Request, svc: AuthService = Depends(auth_service)):
    return envelope(request, {"password_min_length": passwords.MIN_LENGTH, "password_max_length": passwords.MAX_LENGTH,
                              "password_rules": ["At least 12 characters",
                                                 "At least three of: lowercase, uppercase, numbers, symbols",
                                                 "Not your name or email address"],
                              "lockout_threshold": svc.s.lockout_threshold, "lockout_minutes": svc.s.lockout_minutes})


@router.post("/auth/login")
def login(body: LoginRequest, request: Request, response: Response, svc: AuthService = Depends(auth_service)):
    r = svc.login(body.email, body.password, client_ip(request), _ua(request))
    if r.kind == "mfa":
        response.headers["X-Mfa-Challenge"] = r.token
        response.headers["X-Mfa-Expires"] = r.expires_at.isoformat()
        return envelope(request, {"status": "mfa_required", "expires_at": r.expires_at.isoformat()})
    return _signed_in(request, response, svc, r)


@router.post("/auth/mfa/verify")
def mfa_verify(body: MfaCode, request: Request, response: Response,
               x_mfa_challenge: str | None = Header(default=None), svc: AuthService = Depends(auth_service)):
    if not x_mfa_challenge or len(x_mfa_challenge) > 128:
        raise AuthError("This sign-in has expired. Enter your password again.", "CHALLENGE_EXPIRED")
    r = svc.verify_mfa(x_mfa_challenge, body.code, client_ip(request), _ua(request))
    response.headers["X-Clear-Mfa"] = "1"
    return _signed_in(request, response, svc, r)


# ---------------------------------------------------------------- signed in
@router.post("/auth/logout")
def logout(request: Request, response: Response, p: Principal = Depends(get_principal),
           svc: AuthService = Depends(auth_service)):
    token = request.headers.get("x-session-token")
    if token:
        svc.logout(token)
    response.headers["X-Clear-Session"] = "1"
    return envelope(request, {"status": "signed_out"})


@router.get("/auth/me")
def me(request: Request, p: Principal = Depends(get_principal), svc: AuthService = Depends(auth_service)):
    _account(p)
    return envelope(request, _me(svc, p))


@router.put("/auth/me/profile")
def update_profile(body: ProfileUpdate, request: Request, p: Principal = Depends(get_principal),
                   svc: AuthService = Depends(auth_service)):
    p.account = svc.update_profile(_account(p), body.name)
    return envelope(request, _me(svc, p))


@router.post("/auth/password")
def change_password(body: PasswordChange, request: Request, p: Principal = Depends(get_principal),
                    svc: AuthService = Depends(auth_service)):
    p.account = svc.change_password(_account(p), body.current_password, body.new_password, p.session_hash or "")
    p.restriction = svc.restriction(p.account)
    return envelope(request, _me(svc, p))


@router.post("/auth/mfa/setup")
def mfa_setup(request: Request, p: Principal = Depends(get_principal), svc: AuthService = Depends(auth_service)):
    return envelope(request, svc.mfa_setup(_account(p)))


@router.post("/auth/mfa/enable")
def mfa_enable(body: MfaEnable, request: Request, p: Principal = Depends(get_principal),
               svc: AuthService = Depends(auth_service)):
    p.account, codes = svc.mfa_enable(_account(p), body.code)
    p.restriction = svc.restriction(p.account)
    return envelope(request, {**_me(svc, p), "recovery_codes": codes})


@router.post("/auth/mfa/disable")
def mfa_disable(body: MfaDisable, request: Request, p: Principal = Depends(get_principal),
                svc: AuthService = Depends(auth_service)):
    p.account = svc.mfa_disable(_account(p), body.password, body.code)
    return envelope(request, _me(svc, p))


@router.post("/auth/mfa/recovery-codes")
def recovery_codes(body: MfaEnable, request: Request, p: Principal = Depends(get_principal),
                   svc: AuthService = Depends(auth_service)):
    return envelope(request, {"recovery_codes": svc.regenerate_recovery_codes(_account(p), body.code)})


@router.get("/auth/sessions")
def sessions(request: Request, p: Principal = Depends(get_principal), svc: AuthService = Depends(auth_service)):
    return envelope(request, [x.model_dump(mode="json") for x in svc.sessions(_account(p), p.session_hash or "")])


@router.post("/auth/sessions/{session_id}/revoke")
def revoke_session(session_id: str, request: Request, p: Principal = Depends(get_principal),
                   svc: AuthService = Depends(auth_service)):
    svc.revoke_session(_account(p), session_id, p.session_hash or "")
    return envelope(request, {"revoked": True})


@router.post("/auth/sessions/revoke-others")
def revoke_others(request: Request, p: Principal = Depends(get_principal), svc: AuthService = Depends(auth_service)):
    return envelope(request, {"revoked": svc.revoke_other_sessions(_account(p), p.session_hash or "")})


# ---------------------------------------------------------------- administration
def _admin(p: Principal):
    p.require(Role.ADMIN, action="manage_users")
    return _account(p)


@router.get("/users")
def list_users(request: Request, p: Principal = Depends(get_principal), svc: AuthService = Depends(auth_service)):
    _admin(p)
    return envelope(request, [svc.public(u).model_dump(mode="json") for u in svc.store.list_users()])


@router.post("/users", status_code=201)
def create_user(body: UserCreate, request: Request, p: Principal = Depends(get_principal),
                svc: AuthService = Depends(auth_service)):
    u, pw = svc.create_user(_admin(p), body.email, body.name, body.role)
    return envelope(request, {"user": svc.public(u).model_dump(mode="json"), "temporary_password": pw})


@router.put("/users/{user_id}")
def update_user(user_id: str, body: UserUpdate, request: Request, p: Principal = Depends(get_principal),
                svc: AuthService = Depends(auth_service)):
    u = svc.update_user(_admin(p), user_id, body.name, body.role, body.status)
    return envelope(request, svc.public(u).model_dump(mode="json"))


@router.post("/users/{user_id}/reset-password")
def reset_password(user_id: str, request: Request, p: Principal = Depends(get_principal),
                   svc: AuthService = Depends(auth_service)):
    u, pw = svc.reset_password(_admin(p), user_id)
    return envelope(request, {"user": svc.public(u).model_dump(mode="json"), "temporary_password": pw})


@router.post("/users/{user_id}/reset-mfa")
def reset_mfa(user_id: str, request: Request, p: Principal = Depends(get_principal),
              svc: AuthService = Depends(auth_service)):
    return envelope(request, svc.public(svc.reset_mfa(_admin(p), user_id)).model_dump(mode="json"))


@router.post("/users/{user_id}/unlock")
def unlock(user_id: str, request: Request, p: Principal = Depends(get_principal),
           svc: AuthService = Depends(auth_service)):
    return envelope(request, svc.public(svc.unlock(_admin(p), user_id)).model_dump(mode="json"))

