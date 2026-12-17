"""Security guards: unsafe configuration is refused, the internal gate hides the API,
and responses carry hardening headers."""
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.config import Settings
from app.engines.weather import WeatherService
from app.main import create_app
from app.services.auth_store import MemoryAuthStore

KEY = "k" * 40


def test_demo_auth_only_in_tests():
    with pytest.raises(ValidationError):
        Settings(env="local", auth_mode="demo")
    with pytest.raises(ValidationError):
        Settings(env="aws", auth_mode="demo", internal_api_key=KEY)
    assert Settings(env="test", auth_mode="demo").auth_mode == "demo"


def test_aws_requires_strong_internal_key():
    with pytest.raises(ValidationError):
        Settings(env="aws")
    with pytest.raises(ValidationError):
        Settings(env="aws", internal_api_key="short")
    assert Settings(env="aws", internal_api_key=KEY).auth_mode == "session"


def test_aws_refuses_wildcard_cors_and_demo_accounts():
    with pytest.raises(ValidationError):
        Settings(env="aws", internal_api_key=KEY, cors_origins="*")
    with pytest.raises(ValidationError):
        Settings(env="aws", internal_api_key=KEY, seed_demo_users=True, demo_user_password="x" * 16)


def test_session_mode_without_session_is_401(repo):
    s = Settings(env="test", weather_offline=True, agent_mode="deterministic")
    c = TestClient(create_app(s, repo, WeatherService(s), MemoryAuthStore()))
    r = c.put("/v1/scenario", json={"scenario_id": "B"}, headers={"X-Demo-Role": "admin"})
    assert r.status_code == 401 and r.json()["error"]["code"] == "UNAUTHORIZED"


def test_internal_key_gate_hides_api(repo):
    s = Settings(env="test", weather_offline=True, agent_mode="deterministic", internal_api_key=KEY)
    c = TestClient(create_app(s, repo, WeatherService(s), MemoryAuthStore()))
    assert c.get("/v1/overview").status_code == 404                       # looks like nothing is there
    assert c.get("/v1/overview", headers={"X-Internal-Key": "wrong"}).status_code == 404
    assert c.get("/v1/overview", headers={"X-Internal-Key": KEY}).status_code == 401  # past the gate, needs a session
    assert c.get("/health").status_code == 200                            # load-balancer probe stays open
    assert "env" not in c.get("/health").json()["data"]                   # no config disclosure


def test_docs_hidden_outside_local(client):
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404


def test_security_headers_and_body_limit(client):
    r = client.get("/health")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert "max-age" in r.headers["strict-transport-security"]
    r = client.post("/v1/observations", content=b"x" * (70 * 1024),
                    headers={"Content-Type": "application/json", "X-Demo-Role": "coordinator"})
    assert r.status_code == 413


def test_self_hosted_server_gets_production_rules():
    with pytest.raises(ValidationError, match="required in production"):
        Settings(env="server")
    with pytest.raises(ValidationError, match="local development only"):
        Settings(env="server", internal_api_key="k" * 40, seed_demo_users=True, demo_user_password="x" * 14)
    assert Settings(env="server", internal_api_key="k" * 40).production


def test_secrets_are_read_from_secrets_manager(monkeypatch):
    import app.config as cfg

    seen = []
    monkeypatch.setattr(cfg, "_read_secret", lambda arn, region: seen.append(arn) or ("s" * 48 if "key" in arn else "Temp-Pass-123!"))
    s = Settings(env="aws", internal_api_key_secret_arn="arn:key", bootstrap_admin_email="ops@example.org",
                 bootstrap_admin_secret_arn="arn:admin")
    assert s.internal_api_key.get_secret_value() == "s" * 48
    assert s.bootstrap_admin_password.get_secret_value() == "Temp-Pass-123!"
    assert seen == ["arn:key", "arn:admin"]


def test_dataset_reset_can_be_disabled(repo):
    s = Settings(env="test", auth_mode="demo", allow_reset=False, weather_offline=True)
    c = TestClient(create_app(s, repo=repo, weather=WeatherService(s), auth_store=MemoryAuthStore()))
    r = c.post("/v1/admin/reset", headers={"X-Demo-Role": "admin"})
    assert r.status_code == 422 and "disabled" in r.json()["error"]["message"]


def test_every_data_route_requires_a_session():
    """Reads are protected too: with the internal key but no session, data routes answer 401."""
    from app.main import create_app

    s = Settings(env="test", weather_offline=True, agent_mode="deterministic", auth_mode="session", internal_api_key=KEY)
    c = TestClient(create_app(s))
    h = {"X-Internal-Key": KEY}
    for path in ["/v1/overview", "/v1/weather", "/v1/locations", "/v1/assessments", "/v1/optimizations",
                 "/v1/dispatches", "/v1/audit-events", "/v1/observations", "/v1/agent/status", "/v1/agent/workflows", "/v1/settings",
                 "/v1/data-quality", "/v1/scenarios"]:
        assert c.get(path, headers=h).status_code == 401, path
    assert c.get("/health").status_code == 200
