"""Security guards: role resolution from JWT claims and unsafe-config refusal."""
import pytest
from pydantic import ValidationError

from app.api.deps import role_from_claims
from app.config import Settings
from app.domain.models import Role


@pytest.mark.parametrize("claims,expected", [
    ({"cognito:groups": "[coordinator viewer]"}, Role.COORDINATOR),   # HTTP API flattened list
    ({"cognito:groups": "[viewer, field_volunteer]"}, Role.FIELD),
    ({"cognito:groups": ["viewer", "coordinator"]}, Role.COORDINATOR),
    ({"custom:role": "admin"}, Role.ADMIN),
    ({"cognito:groups": "[superuser]"}, Role.VIEWER),                  # unknown → least privilege
    ({}, Role.VIEWER),
])
def test_role_from_claims(claims, expected):
    assert role_from_claims(claims) is expected


def test_demo_auth_refused_in_aws():
    with pytest.raises(ValidationError):
        Settings(env="aws", auth_mode="demo")
    assert Settings(env="aws", auth_mode="demo", allow_demo_auth_in_aws=True).auth_mode == "demo"
    assert Settings(env="aws", auth_mode="jwt").auth_mode == "jwt"


def test_wildcard_cors_refused_in_aws():
    with pytest.raises(ValidationError):
        Settings(env="aws", auth_mode="jwt", cors_origins="*")


def test_jwt_mode_without_claims_is_401(client, monkeypatch):
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "auth_mode", "jwt")
    r = client.put("/v1/scenario", json={"scenario_id": "B"}, headers={"X-Demo-Role": "admin"})
    assert r.status_code == 401 and r.json()["error"]["code"] == "UNAUTHORIZED"


def test_security_headers_and_body_limit(client):
    r = client.get("/health")
    assert r.headers["x-content-type-options"] == "nosniff"
    r = client.post("/v1/observations", content=b"x" * (70 * 1024),
                    headers={"Content-Type": "application/json", "X-Demo-Role": "coordinator"})
    assert r.status_code == 413
