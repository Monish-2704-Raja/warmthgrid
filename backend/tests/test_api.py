from tests.conftest import COORD, FIELD, VIEWER


def data(r):
    body = r.json()
    assert set(body) == {"data", "error", "meta"} and body["meta"]["requestId"]
    return body["data"]


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200 and data(r)["status"] == "ok"


def test_overview_counts(client):
    o = data(client.get("/v1/overview"))
    assert o["registered_locations"] == {"total": 17, "shelters": 7, "street": 7, "depots": 3}
    assert o["simulated_data"] is True and o["people_expected"] > 0


def test_validation_error_envelope(client):
    r = client.post("/v1/observations", json={"location_id": "T1", "headcount": -3}, headers=FIELD)
    assert r.status_code == 400 and r.json()["error"]["code"] == "VALIDATION_ERROR"
    assert r.json()["data"] is None


def test_not_found(client):
    r = client.get("/v1/dispatches/DSP-NOPE")
    assert r.status_code == 404 and r.json()["error"]["code"] == "NOT_FOUND"


def test_rbac(client):
    assert client.post("/v1/optimizations", headers=VIEWER).status_code == 403
    assert client.post("/v1/optimizations", headers=FIELD).status_code == 403
    assert client.put("/v1/scenario", json={"scenario_id": "B"}, headers=FIELD).status_code == 403
    assert client.post("/v1/observations", json={"location_id": "T1", "headcount": 3}, headers=VIEWER).status_code == 403


def test_observation_rules(client):
    r = client.post("/v1/observations", json={"location_id": "D1", "headcount": 3}, headers=FIELD)
    assert r.status_code == 422
    r = client.post("/v1/observations", json={"location_id": "S1", "headcount": 3, "blankets_observed": 999}, headers=FIELD)
    assert r.status_code == 422  # managed inventory cannot be overwritten by a field report
    r = client.post("/v1/observations", json={"location_id": "T1", "headcount": 3,
                                              "observed_at": "2999-01-01T00:00:00Z"}, headers=FIELD)
    assert r.status_code == 422


def test_observation_idempotent(client):
    body = {"location_id": "T2", "headcount": 26, "blankets_observed": 4}
    h = {**FIELD, "Idempotency-Key": "obs-key-1"}
    a = data(client.post("/v1/observations", json=body, headers=h))
    b = data(client.post("/v1/observations", json=body, headers=h))
    assert a["id"] == b["id"]
    r = client.post("/v1/observations", json={**body, "headcount": 27}, headers=h)
    assert r.status_code == 409


def test_scenario_switch_changes_results(client):
    client.put("/v1/scenario", json={"scenario_id": "A"}, headers=COORD)
    a = data(client.get("/v1/overview"))
    client.put("/v1/scenario", json={"scenario_id": "B"}, headers=COORD)
    b = data(client.get("/v1/overview"))
    assert a["weather"]["severity"] == "COLD" and b["weather"]["severity"] == "SEVERE"
    assert b["people_expected"] > a["people_expected"]
    assert b["weather"]["simulated"] is True


def test_settings_validation(client):
    s = data(client.get("/v1/settings"))
    r = client.put("/v1/settings", json={**s, "approved_unverified_sources": ["NOPE"]}, headers=COORD)
    assert r.status_code == 422
    r = client.put("/v1/settings", json={**s, "fairness_floor": 2}, headers=COORD)
    assert r.status_code == 400


def stock(client):
    return {l["id"]: l["stock"] for l in data(client.get("/v1/locations"))}


def test_complete_workflow(client):
    # 1 load sample data
    client.post("/v1/admin/reset", headers={"X-Demo-Role": "admin"})
    client.put("/v1/scenario", json={"scenario_id": "B"}, headers=COORD)
    # 2 weather
    w = data(client.get("/v1/weather"))
    assert w["active"]["severity"] == "SEVERE"
    # 3 field report, then coordinator verifies it
    obs = data(client.post("/v1/observations", json={"location_id": "T6", "headcount": 19, "blankets_observed": 1},
                           headers=FIELD))
    assert obs["verified"] is False
    assert data(client.post(f"/v1/observations/{obs['id']}/verify", headers=COORD))["verified"] is True
    # 4 shortages
    items = {a["location_id"]: a for a in data(client.get("/v1/assessments"))["items"]}
    assert items["T6"]["headcount"]["provenance"] == "VERIFIED" and items["T6"]["gap"] > 0
    # 5 optimise, 6 compare
    run = data(client.post("/v1/optimizations", json={}, headers=COORD))
    assert run["solver_status"] == "optimal" and set(run["baselines"]) == {"nearest", "proportional"}
    # 7 explanations (deterministic fallback in tests)
    ex = data(client.post("/v1/explanations", json={"topic": "allocation", "run_id": run["id"]}))
    assert ex["mode"] == "deterministic" and ex["fallback_reason"] and "approve" in ex["text"]
    before = stock(client)
    # 8 propose + approve (inventory unchanged)
    plan = data(client.post("/v1/dispatches", json={"run_id": run["id"]}, headers=COORD))
    assert plan["status"] == "PROPOSED"
    assert client.post("/v1/dispatches", json={"run_id": run["id"]}, headers=COORD).status_code == 409
    assert client.post(f"/v1/dispatches/{plan['id']}/approve", headers=FIELD | {"If-Match": "1"}).status_code == 403
    assert client.post(f"/v1/dispatches/{plan['id']}/approve", headers=COORD).status_code == 422  # missing If-Match
    plan = data(client.post(f"/v1/dispatches/{plan['id']}/approve", json={"note": "ok"},
                            headers=COORD | {"If-Match": "1", "Idempotency-Key": "ap-1"}))
    assert plan["status"] == "APPROVED" and plan["reviewed_by"] == "coord-1"
    # idempotent replay returns the same result instead of a conflict
    again = data(client.post(f"/v1/dispatches/{plan['id']}/approve", json={"note": "ok"},
                             headers=COORD | {"If-Match": "1", "Idempotency-Key": "ap-1"}))
    assert again["version"] == plan["version"]
    # stale version rejected
    assert client.post(f"/v1/dispatches/{plan['id']}/issue", headers=COORD | {"If-Match": "1"}).status_code == 409
    assert stock(client) == before
    # delivery before dispatch is refused
    line = plan["lines"][0]
    r = client.post(f"/v1/dispatches/{plan['id']}/lines/{line['id']}/deliveries", json={"delivered_quantity": 1},
                    headers=FIELD)
    assert r.status_code == 409
    plan = data(client.post(f"/v1/dispatches/{plan['id']}/issue", headers=COORD | {"If-Match": str(plan["version"])}))
    assert plan["status"] == "DISPATCHED" and all(l["status"] == "IN_TRANSIT" and l["instruction"] for l in plan["lines"])
    assert stock(client) == before
    # 9 confirm delivery (over-delivery refused)
    url = f"/v1/dispatches/{plan['id']}/lines/{line['id']}/deliveries"
    assert client.post(url, json={"delivered_quantity": line["quantity"] + 1}, headers=FIELD).status_code == 422
    q = line["quantity"] - 1 if line["quantity"] > 1 else line["quantity"]
    plan = data(client.post(url, json={"delivered_quantity": q}, headers=FIELD | {"Idempotency-Key": "d-1"}))
    replay = data(client.post(url, json={"delivered_quantity": q}, headers=FIELD | {"Idempotency-Key": "d-1"}))
    assert replay["version"] == plan["version"]
    assert client.post(url, json={"delivered_quantity": q}, headers=FIELD).status_code == 409  # duplicate delivery
    # 10 inventory updated exactly once, by the delivered quantity
    after = stock(client)
    assert after[line["source_id"]] == before[line["source_id"]] - q
    assert after[line["destination_id"]] == before[line["destination_id"]] + q
    assert plan["status"] in ("PARTIALLY_DELIVERED", "COMPLETED")
    # remaining lines
    for ln in plan["lines"][1:]:
        plan = data(client.post(f"/v1/dispatches/{plan['id']}/lines/{ln['id']}/deliveries",
                                json={"delivered_quantity": ln["quantity"]}, headers=FIELD))
    assert plan["status"] == "COMPLETED"
    o = data(client.get("/v1/overview"))
    assert o["confirmed_deliveries"] == len(plan["lines"])
    # audit trail
    ev = data(client.get(f"/v1/audit-events?entity_id={plan['id']}&limit=200"))
    actions = {e["action"] for e in ev}
    assert {"dispatch.proposed", "dispatch.approved", "dispatch.dispatched", "delivery.confirmed"} <= actions


def test_approval_blocked_when_stock_changed(client):
    run = data(client.post("/v1/optimizations", json={}, headers=COORD))
    plan = data(client.post("/v1/dispatches", json={"run_id": run["id"]}, headers=COORD))
    src = plan["lines"][0]["source_id"]
    loc = next(l for l in data(client.get("/v1/locations")) if l["id"] == src)
    client.put(f"/v1/locations/{src}/stock-count", json={"stock": 0}, headers=COORD | {"If-Match": str(loc["version"])})
    r = client.post(f"/v1/dispatches/{plan['id']}/approve", headers=COORD | {"If-Match": "1"})
    assert r.status_code == 409 and "re-run" in r.json()["error"]["message"]


def test_reject_and_cancel(client):
    run = data(client.post("/v1/optimizations", json={}, headers=COORD))
    plan = data(client.post("/v1/dispatches", json={"run_id": run["id"]}, headers=COORD))
    rej = data(client.post(f"/v1/dispatches/{plan['id']}/reject", json={"note": "recount first"},
                           headers=COORD | {"If-Match": "1"}))
    assert rej["status"] == "REJECTED"
    # a rejected plan frees the run for a new proposal
    plan2 = data(client.post("/v1/dispatches", json={"run_id": run["id"]}, headers=COORD))
    c = data(client.post(f"/v1/dispatches/{plan2['id']}/cancel", headers=COORD | {"If-Match": "1"}))
    assert c["status"] == "CANCELLED"


def test_unverified_source_needs_explicit_approval(client):
    client.put("/v1/scenario", json={"scenario_id": "A"}, headers=COORD)
    run = data(client.post("/v1/optimizations", json={}, headers=COORD))
    assert "D3" not in {l["source_id"] for l in run["optimised"]["lines"]}
    assert any(e["id"] == "D3" for e in run["excluded_sources"])
    run2 = data(client.post("/v1/optimizations", json={"approved_unverified_sources": ["D3"]}, headers=COORD))
    assert not any(e["id"] == "D3" for e in run2["excluded_sources"])


def test_explanation_topics(client):
    client.post("/v1/optimizations", json={}, headers=COORD)
    for topic in ["allocation", "priorities", "weather", "data_quality", "dispatch_summary", "comparison"]:
        ex = data(client.post("/v1/explanations", json={"topic": topic}))
        assert ex["text"] and ex["mode"] == "deterministic"


def test_data_quality(client):
    dq = data(client.get("/v1/data-quality"))
    assert dq["provenance_counts"]["headcount"]["STALE"] >= 1
    assert dq["locations"][0]["confidence"] <= dq["locations"][-1]["confidence"]


def test_pagination(client):
    r = client.get("/v1/observations?limit=5&offset=0").json()
    assert len(r["data"]) == 5 and r["meta"]["pagination"]["hasNext"] is True
    assert client.get("/v1/observations?limit=500").status_code == 400
