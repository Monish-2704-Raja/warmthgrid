"""LIVE (real data only) vs DEMO (simulated pilot) separation.

DUSIB data here is parsed from the real, redacted capture in tests/fixtures/sources.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from app.connectors import dusib

from .conftest import COORD, FIELD, VIEWER

PAGE = (Path(__file__).parent / "fixtures" / "sources" / "dusib_occupancy.html").read_text()
ADMIN = {"X-Demo-Role": "admin", "X-Demo-User": "admin-1"}


def data(r):
    assert r.status_code < 400, r.text
    return r.json()["data"]


@pytest.fixture()
def live(client):
    pf = client.app.state.platform
    pf.sync_dusib(dusib.parse(PAGE))
    data(client.put("/v1/scenario", json={"scenario_id": "REAL"}, headers=COORD))
    return pf


def _loc(client, lid):
    return next(x for x in data(client.get("/v1/locations", headers=VIEWER)) if x["id"] == lid)


def test_dusib_sync_creates_real_shelters_with_unknown_stock(client):
    pf = client.app.state.platform
    first = pf.sync_dusib(dusib.parse(PAGE))
    assert first["added"] == 3 and first["observations"] >= 1
    assert pf.sync_dusib(dusib.parse(PAGE)) == {"added": 0, "updated": 0, "observations": 0}  # idempotent
    real = [x for x in pf.repo.list_locations() if not x.simulated]
    assert {x.id for x in real} == {"DUSIB-001", "DUSIB-002", "DUSIB-003"}
    assert all(x.lat is None and x.stock_counted_at is None and x.kind.value == "shelter" for x in real)
    obs = [o for o in pf.repo.list_observations() if o.location_id.startswith("DUSIB-")]
    assert all(o.reporter == "DUSIB" and o.verified and not o.simulated for o in obs)


def test_demo_mode_never_shows_real_records(client):
    client.app.state.platform.sync_dusib(dusib.parse(PAGE))
    locs = data(client.get("/v1/locations", headers=VIEWER))
    assert locs and all(x["simulated"] for x in locs)
    assert data(client.get("/v1/scenarios", headers=VIEWER))["mode"] == "DEMO"


def test_live_mode_shows_only_real_records_and_keeps_unknowns_unknown(client, live):
    o = data(client.get("/v1/overview", headers=VIEWER))
    assert o["mode"] == "LIVE" and o["simulated_data"] is False and o["weather"]["source"] != "scenario"
    assert o["registered_locations"]["total"] == 3 and o["unplaced_locations"] == 3
    a = data(client.get("/v1/assessments", headers=VIEWER))["items"]
    assert {x["location_id"] for x in a} == {"DUSIB-001", "DUSIB-002", "DUSIB-003"}
    for x in a:
        assert x["stock"]["provenance"] == "UNKNOWN" and x["stock"]["value"] is None
        assert x["gap"] is None and x["gap_status"] == "UNKNOWN"  # never "stock 0, so everyone is short"
        assert x["simulated"] is False
    assert o["people_without_blankets"] == 0 and o["unknown_demand_sites"] == 3


def test_live_optimisation_says_what_is_missing_instead_of_inventing(client, live):
    run = data(client.post("/v1/optimizations", json={}, headers=COORD))
    assert run["optimised"]["lines"] == []
    reasons = {d["id"]: d["reason"] for d in run["excluded_destinations"]}
    assert set(reasons) == {"DUSIB-001", "DUSIB-002", "DUSIB-003"}
    assert any("stock unknown" in r or "Headcount unknown" in r for r in reasons.values())


def test_demo_records_are_unreachable_in_live_mode(client, live):
    r = client.post("/v1/observations", json={"location_id": "S1", "headcount": 10}, headers=FIELD)
    assert r.status_code == 404
    assert client.put("/v1/locations/S1/stock-count", json={"stock": 5}, headers={**COORD, "If-Match": "1"}).status_code == 404


def test_position_rules(client, live):
    v = _loc(client, "DUSIB-001")["version"]
    assert client.put("/v1/locations/DUSIB-001/position", json={"lat": 28.65, "lon": 77.23},
                      headers={**VIEWER, "If-Match": str(v)}).status_code == 403
    assert client.put("/v1/locations/DUSIB-001/position", json={"lat": 19.07, "lon": 72.87},
                      headers={**COORD, "If-Match": str(v)}).status_code in (400, 422)  # Mumbai: outside Delhi NCR
    loc = data(client.put("/v1/locations/DUSIB-001/position", json={"lat": 28.6406, "lon": 77.2410},
                          headers={**COORD, "If-Match": str(v)}))
    assert (loc["lat"], loc["lon"]) == (28.6406, 77.241)
    client.app.state.platform.sync_dusib(dusib.parse(PAGE))  # a later import keeps the coordinator's position
    assert _loc(client, "DUSIB-001")["lat"] == 28.6406


def _place_and_count(client, lid, lat, lon, stock):
    v = _loc(client, lid)["version"]
    v = data(client.put(f"/v1/locations/{lid}/position", json={"lat": lat, "lon": lon},
                        headers={**COORD, "If-Match": str(v)}))["version"]
    data(client.put(f"/v1/locations/{lid}/stock-count", json={"stock": stock}, headers={**COORD, "If-Match": str(v)}))


def test_live_plan_uses_only_real_counts_and_survives_a_demo_reset(client, live):
    data(client.post("/v1/observations", json={"location_id": "DUSIB-002", "headcount": 40}, headers=COORD))
    data(client.post("/v1/observations", json={"location_id": "DUSIB-001", "headcount": 30}, headers=COORD))
    _place_and_count(client, "DUSIB-001", 28.6406, 77.2410, 400)  # counted spare blankets
    _place_and_count(client, "DUSIB-002", 28.6500, 77.2300, 0)
    run = data(client.post("/v1/optimizations", json={}, headers=COORD))
    lines = run["optimised"]["lines"]
    assert lines and all(ln["source_id"] == "DUSIB-001" and ln["destination_id"] == "DUSIB-002" for ln in lines)
    assert run["simulated"] is False
    plan = data(client.post("/v1/dispatches", json={"run_id": run["id"]}, headers=COORD))
    assert plan["simulated"] is False
    # a demo run cannot be turned into a plan while in LIVE mode, and vice versa
    data(client.put("/v1/scenario", json={"scenario_id": "A"}, headers=COORD))
    demo_run = data(client.post("/v1/optimizations", json={}, headers=COORD))
    assert all(p["simulated"] for p in data(client.get("/v1/dispatches", headers=VIEWER)))
    data(client.put("/v1/scenario", json={"scenario_id": "REAL"}, headers=COORD))
    assert client.post("/v1/dispatches", json={"run_id": demo_run["id"]}, headers=COORD).status_code in (400, 422)
    # restoring demo data keeps real shelters, counts, positions and plans
    assert client.post("/v1/admin/reset", headers=ADMIN).status_code < 400
    pf = client.app.state.platform
    kept = pf.repo.get_location("DUSIB-001")
    assert kept.lat == 28.6406 and kept.stock == 400 and kept.stock_verified
    assert any(p.id == plan["id"] for p in pf.repo.list_plans())
