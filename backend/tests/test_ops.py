"""Monitoring: per-route request metrics, the ops endpoint, and source failing/recovered alerts."""
from __future__ import annotations

import httpx

from app.config import Settings
from app.connectors.sachet import SachetConnector
from app.connectors.service import SourceService
from app.services.metrics import Metrics
from app.services.repository import MemoryRepository

from .conftest import COORD, VIEWER
from .test_cloud import FakeSNS, outputs


def test_metrics_group_by_route_template_and_compute_percentiles():
    m = Metrics()
    for ms in range(1, 101):
        m.record_request("GET", "/v1/plans/{plan_id}", 200, float(ms))
    m.record_request("GET", "/v1/plans/{plan_id}", 500, 5.0)
    snap = m.snapshot()
    r = snap["routes"][0]
    assert r["route"] == "/v1/plans/{plan_id}" and r["requests"] == 101 and r["errors_5xx"] == 1
    assert r["p50_ms"] == 50.0 and r["p95_ms"] == 95.0
    assert snap["error_rate"] == round(1 / 101, 4)


def test_ops_endpoint_counts_real_requests_and_is_not_for_viewers(client):
    for _ in range(3):
        client.get("/v1/overview", headers=COORD)
    client.get("/v1/dispatches/DSP-NOPE", headers=COORD)
    assert client.get("/v1/ops/metrics", headers=VIEWER).status_code == 403
    d = client.get("/v1/ops/metrics", headers=COORD).json()["data"]
    routes = {(r["method"], r["route"]): r for r in d["routes"]}
    assert routes[("GET", "/v1/overview")]["requests"] >= 3
    assert ("GET", "/v1/dispatches/DSP-NOPE") not in routes and ("GET", "/v1/dispatches/{plan_id}") in routes
    assert d["sign_in_limiter"] == {"kind": "ClientLimiter", "shared": False, "degraded": False}
    assert {s["id"] for s in d["sources"]} >= {"open-meteo", "sachet"}


def _sachet_service(status: list[int]) -> SourceService:
    def http(req):
        return httpx.Response(status.pop(0) if req.url.path.endswith("rss_india.xml") else 200, text="<html></html>")
    c = SachetConnector(Settings(env="test", weather_offline=True), httpx.Client(transport=httpx.MockTransport(http)))
    c.spec = c.spec.__class__(**{**c.spec.__dict__, "retries": 0})
    return SourceService(MemoryRepository(None), [c])


def test_source_alerts_once_when_failing_and_once_on_recovery():
    sns = FakeSNS()
    svc = _sachet_service([503, 503, 503, 503])
    svc.listeners.append(outputs(sns=sns).on_source)
    for _ in range(4):
        svc.refresh("sachet")
    subjects = [p["Subject"] for p in sns.published]
    assert subjects == ["WarmthGrid source failing: sachet"], subjects   # after the 2nd failure, not on each poll


def test_source_recovery_alert():
    sns = FakeSNS()
    c = outputs(sns=sns)
    c.on_source("sachet", 0, 1, None)          # first failure: no alert
    assert sns.published == []
    c.on_source("sachet", 3, 0, None)          # recovered after 3 failures
    assert sns.published[0]["Subject"] == "WarmthGrid source recovered: sachet"


def test_a_broken_listener_never_fails_the_refresh():
    svc = _sachet_service([503])
    svc.listeners.append(lambda *a: 1 / 0)
    rec = svc.refresh("sachet")
    assert rec.outcome == "error"
