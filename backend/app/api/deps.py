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


_RANK = [Role.VIEWER, Role.FIELD, Role.COORDINATOR, Role.ADMIN]


def role_from_claims(claims: dict[str, Any]) -> Role:
    """Highest-privilege valid role from ``custom:role`` or ``cognito:groups``.

    API Gateway HTTP APIs flatten list claims to strings such as
    ``"[coordinator viewer]"``; unknown values are ignored, never trusted, and a
    caller with no recognised role is a viewer.
    """
    raw = " ".join(str(claims.get(k) or "") for k in ("custom:role", "cognito:groups"))
    found = set()
    for token in re.split(r"[\s,\[\]\"']+", raw):
        try:
            found.add(Role(token))
        except ValueError:
            continue
    return max(found, key=_RANK.index, default=Role.VIEWER)


def get_principal(request: Request, x_demo_role: str | None = Header(default=None),
                  x_demo_user: str | None = Header(default=None)) -> Principal:
    """Resolve the caller.

    jwt  mode: API Gateway's JWT authorizer (Cognito) has already validated the
               token; we read its claims from the Lambda event. Role comes from
               the ``custom:role`` claim or the first ``cognito:groups`` entry.
    demo mode: local development only — the role is taken from X-Demo-Role.
    """
    s = get_settings()
    if s.auth_mode == "jwt":
        event = request.scope.get("aws.event") or {}
        claims = (((event.get("requestContext") or {}).get("authorizer") or {}).get("jwt") or {}).get("claims") or {}
        if not claims:
            raise Unauthenticated("authentication required")
        role = role_from_claims(claims)
        return Principal(str(claims.get("email") or claims.get("sub")), role)
    try:
        role = Role(x_demo_role) if x_demo_role else Role.VIEWER
    except ValueError:
        role = Role.VIEWER
    user = x_demo_user if x_demo_user and USER_RE.match(x_demo_user) else f"demo-{role.value}"
    return Principal(user, role)
