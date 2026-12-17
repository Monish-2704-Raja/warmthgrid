import os

os.environ["WG_ENV_FILE"] = ""  # never read a developer's local .env during tests

os.environ.setdefault("WG_WEATHER_OFFLINE", "true")
os.environ.setdefault("WG_AGENT_MODE", "deterministic")
os.environ.setdefault("WG_ENV", "test")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.config import Settings  # noqa: E402
from app.data.seed import build_seed  # noqa: E402
from app.engines.weather import WeatherService  # noqa: E402
from app.main import create_app  # noqa: E402
from app.services.repository import MemoryRepository  # noqa: E402

COORD = {"X-Demo-Role": "coordinator", "X-Demo-User": "coord-1"}
FIELD = {"X-Demo-Role": "field_volunteer", "X-Demo-User": "vol-1"}
VIEWER = {"X-Demo-Role": "viewer"}


@pytest.fixture
def settings():
    return Settings(weather_offline=True, agent_mode="deterministic", env="test", auth_mode="demo")


@pytest.fixture
def repo():
    r = MemoryRepository()
    locs, obs = build_seed()
    r.reset(locs, obs)
    return r


@pytest.fixture
def client(settings, repo):
    app = create_app(settings, repo, WeatherService(settings))
    return TestClient(app)
