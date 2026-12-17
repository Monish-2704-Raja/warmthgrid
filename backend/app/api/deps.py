"""Cross-cutting API plumbing: response envelope, structured logging, auth."""
from __future__ import annotations

import json
import logging
import re
import sys
import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import Header, Request

from app.config import get_settings
from app.domain.models import Role
from app.services.platform import Principal


class JsonFormatter(logging.Formatter):
    RESERVED = set(logging.LogRecord("", 0, "", 0, "", (), None).__dict__) | {"message", "asctime"}

    def format(self, record: logging.LogRecord) -> str:
        doc = {"ts": datetime.now(timezone.utc).isoformat(), "level": record.levelname, "logger": record.name,
               "msg": record.getMessage()}
        doc.update({k: v for k, v in record.__dict__.items() if k not in self.RESERVED})
        if record.exc_info:
            doc["exc"] = self.formatException(record.exc_info)
        return json.dumps(doc, default=str)


def configure_logging(level: str) -> None:
    h = logging.StreamHandler(sys.stdout)
    h.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers = [h]
    root.setLevel(level)


def envelope(request: Request, data: Any = None, error: dict | None = None, **meta) -> dict:
    return {"data": data, "error": error,
            "meta": {"requestId": getattr(request.state, "request_id", str(uuid.uuid4())),
                     "timestamp": datetime.now(timezone.utc).isoformat(), **meta}}


class Unauthenticated(Exception):
    pass


USER_RE = re.compile(r"^[A-Za-z0-9._@-]{1,64}$")


class ActionRequired(Exception):
    """403: the session is valid but the account must finish a required step first."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def client_ip(request: Request) -> str | None:
    """The browser's address. Behind the web tier (internal key verified) the first
    X-Forwarded-For hop is the client; otherwise use the socket peer."""
    s = request.app.state.settings
    fwd = request.headers.get("x-forwarded-for")
    if fwd and s.internal_api_key is not None:
        return fwd.split(",")[0].strip()[:64]
    return request.client.host if request.client else None


def get_principal(request: Request, x_demo_role: str | None = Header(default=None),
                  x_demo_user: str | None = Header(default=None)) -> Principal:
    """Resolve the caller.

    session mode: the web tier forwards the session cookie as X-Session-Token; the
                  session is validated server-side (idle + absolute expiry, account
                  status). Restricted accounts may only use /v1/auth/*.
    demo mode:    tests only (refused elsewhere by Settings): role from X-Demo-Role.
    """
    cached = getattr(request.state, "principal", None)
    if cached is not None:
        return cached
    s = request.app.state.settings
    if s.auth_mode == "demo":
        try:
            role = Role(x_demo_role) if x_demo_role else Role.VIEWER
        except ValueError:
            role = Role.VIEWER
        user = x_demo_user if x_demo_user and USER_RE.match(x_demo_user) else f"demo-{role.value}"
        p = Principal(user, role)
    else:
        token = request.headers.get("x-session-token")
        if not token or len(token) > 128:
            raise Unauthenticated("Sign in to continue.")
        a = request.app.state.auth.authenticate(token)
        p = Principal(a.user.email, a.user.role, account=a.user, session_hash=a.session.token_hash,
                      restriction=a.restriction)
        if a.restriction and not request.url.path.startswith("/v1/auth/"):
            raise ActionRequired(a.restriction)
    request.state.principal = p
    return p
