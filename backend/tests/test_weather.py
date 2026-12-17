from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.config import Settings
from app.domain.models import Severity
from app.engines.scenarios import SCENARIOS
from app.engines.weather import WeatherService, classify, imd_reference, normalise


def payload(min_temp=6.0, now=None):
    now = now or datetime.now(timezone.utc)
    local = (now + timedelta(hours=5, minutes=30)).replace(minute=0, second=0, microsecond=0, tzinfo=None)
    times = [(local + timedelta(hours=h - 2)).strftime("%Y-%m-%dT%H:%M") for h in range(48)]
    temps = [min_temp + (h % 24) * 0.5 for h in range(48)]
    return {
        "latitude": 28.61, "longitude": 77.21, "utc_offset_seconds": 19800,
        "current": {"temperature_2m": 12.0, "apparent_temperature": 10.5, "relative_humidity_2m": 80,
                    "wind_speed_10m": 7.0, "weather_code": 45},
        "hourly": {"time": times, "temperature_2m": temps, "apparent_temperature": [t - 1 for t in temps],
                   "wind_speed_10m": [7.0] * 48},
        "daily": {"time": ["2026-12-17", "2026-12-18"], "temperature_2m_min": [min_temp, 7.0],
                  "temperature_2m_max": [20.0, 21.0], "weather_code": [45, 3]},
    }


@pytest.mark.parametrize("tmin,wind,expected", [
    (12, 5, Severity.NORMAL), (10, 5, Severity.COLD), (8, 5, Severity.COLD),
    (5.5, 16, Severity.SEVERE), (5.5, 10, Severity.COLD), (4, 0, Severity.SEVERE), (1, 0, Severity.SEVERE),
])
def test_internal_classification(tmin, wind, expected):
    assert classify(tmin, wind) == expected


@pytest.mark.parametrize("tmin,ref", [(5, "NONE"), (4, "COLD_WAVE"), (2.1, "COLD_WAVE"), (2, "SEVERE_COLD_WAVE")])
def test_imd_reference(tmin, ref):
    assert imd_reference(tmin) == ref


def test_normalise_extracts_fields():
    s = Settings()
    snap = normalise(payload(3.0), s, datetime.now(timezone.utc))
    assert snap.source == "open-meteo" and not snap.simulated
    assert snap.tonight_min_c == 3.0
    assert snap.severity == Severity.SEVERE and snap.imd_reference == "COLD_WAVE"
    assert snap.weather_label == "Fog" and snap.humidity_pct == 80
    assert len(snap.daily) == 2 and snap.hourly


def test_normalise_rejects_malformed():
    with pytest.raises(ValueError):
        normalise({"current": {}}, Settings(), datetime.now(timezone.utc))


def _service(handler, **kw):
    s = Settings(weather_retries=2, weather_cache_ttl_s=900, weather_offline=False, **kw)
    return WeatherService(s, httpx.Client(transport=httpx.MockTransport(handler)))


def test_retry_then_success(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda *_: None)
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        return httpx.Response(503) if calls["n"] < 3 else httpx.Response(200, json=payload())

    snap = _service(handler).live()
    assert calls["n"] == 3 and snap.source == "open-meteo"


def test_timeout_falls_back_to_reference(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda *_: None)

    def handler(req):
        raise httpx.ConnectTimeout("timeout")

    svc = _service(handler)
    snap = svc.live()
    assert snap.source == "reference-snapshot" and snap.stale and snap.simulated
    assert "NOT a live forecast" in snap.note and svc.last_error


def test_last_good_used_after_failure(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda *_: None)
    state = {"fail": False}

    def handler(req):
        return httpx.Response(500) if state["fail"] else httpx.Response(200, json=payload())

    svc = _service(handler)
    first = svc.live()
    state["fail"] = True
    second = svc.live(force=True)
    assert second.stale and second.source == "open-meteo" and second.tonight_min_c == first.tonight_min_c


def test_cache_avoids_refetch():
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        return httpx.Response(200, json=payload())

    svc = _service(handler)
    svc.live()
    svc.live()
    assert calls["n"] == 1


def test_scenario_override_is_labelled():
    svc = WeatherService(Settings(weather_offline=True))
    snap = svc.for_scenario(SCENARIOS["B"])
    assert snap.simulated and snap.source == "scenario" and snap.tonight_min_c == 2.5
    assert snap.severity == Severity.SEVERE and "SIMULATED" in snap.note
    assert min(r["temp_c"] for r in snap.hourly) == pytest.approx(2.5)



def test_cache_expires_on_wall_clock(monkeypatch):
    """A forecast older than the TTL by wall-clock time is refetched, even when a
    monotonic clock (which pauses while macOS sleeps) would call it fresh."""
    import app.engines.weather as wmod
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        return httpx.Response(200, json=payload())

    svc = _service(handler)
    t = [1_000_000.0]
    monkeypatch.setattr(wmod.time, "time", lambda: t[0])
    svc.live(); svc.live()
    assert calls["n"] == 1
    t[0] += 901
    svc.live()
    assert calls["n"] == 2
