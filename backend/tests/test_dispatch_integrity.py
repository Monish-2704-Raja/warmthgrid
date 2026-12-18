"""Dispatch integrity: expired approvals, concurrent writers, invalid quantities.

The single-writer cases (duplicate proposal, stale If-Match, idempotent replay, over-delivery,
duplicate delivery) are covered step by step in test_api.test_complete_workflow.
"""
import threading
from datetime import timedelta

import pytest

from app.domain.models import DeliveryConfirm, DispatchStatus, Role
from app.engines.weather import WeatherService
from app.services.platform import ConflictError, Platform, Principal, _now
from tests.conftest import COORD, FIELD

C = Principal("coord-1", Role.COORDINATOR)
F = Principal("vol-1", Role.FIELD)


@pytest.fixture
def pf(repo, settings):
    p = Platform(repo, WeatherService(settings))
    p.set_scenario(C, "B")
    return p


def _approved(pf):
    run = pf.optimise(C, [])
    plan = pf.create_plan(C, run.id)
    return pf.approve(C, plan.id, plan.version, "ok")


def _age_approval(pf, plan, hours):
    old = plan.model_copy(update={"reviewed_at": _now() - timedelta(hours=hours)})
    return pf.repo.put_plan(old, plan.version)


def test_lapsed_approval_cannot_be_dispatched(pf):
    plan = _approved(pf)
    plan = _age_approval(pf, plan, pf.repo.get_settings().approval_valid_hours + 0.1)
    with pytest.raises(ConflictError, match="lapsed"):
        pf.issue(C, plan.id, plan.version)
    assert pf.repo.get_plan(plan.id).status == DispatchStatus.APPROVED  # unchanged; must be cancelled and re-planned
    assert any(e.action == "dispatch.approval_expired" for e in pf.repo.list_audit(50, 0, plan.id)[0])
    pf.cancel(C, plan.id, plan.version, "expired")


def test_fresh_approval_dispatches_and_lapsed_one_frees_its_stock(pf):
    plan = _approved(pf)
    held = pf._reserved()
    assert sum(held.values()) == sum(ln.quantity for ln in plan.lines)
    _age_approval(pf, plan, 100)
    assert pf._reserved() == {}
    fresh = _approved(pf)
    assert pf.issue(C, fresh.id, fresh.version).status == DispatchStatus.DISPATCHED


def test_concurrent_approvals_of_one_version_let_exactly_one_through(pf):
    run = pf.optimise(C, [])
    plan = pf.create_plan(C, run.id)
    results, barrier = [], threading.Barrier(8)

    def go():
        barrier.wait()
        try:
            pf.approve(C, plan.id, plan.version, "race")
            results.append("ok")
        except ConflictError:
            results.append("conflict")
    ts = [threading.Thread(target=go) for _ in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert results.count("ok") == 1 and results.count("conflict") == 7
    assert pf.repo.get_plan(plan.id).version == plan.version + 1


def test_concurrent_deliveries_of_one_line_move_stock_once(pf):
    plan = _approved(pf)
    plan = pf.issue(C, plan.id, plan.version)
    ln = plan.lines[0]
    before = {x.id: x.stock for x in pf.repo.list_locations()}
    results, barrier = [], threading.Barrier(8)

    def go():
        barrier.wait()
        try:
            pf.confirm_delivery(F, plan.id, ln.id, DeliveryConfirm(delivered_quantity=ln.quantity))
            results.append("ok")
        except ConflictError:
            results.append("conflict")
    ts = [threading.Thread(target=go) for _ in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    after = {x.id: x.stock for x in pf.repo.list_locations()}
    assert results.count("ok") == 1
    assert after[ln.source_id] == before[ln.source_id] - ln.quantity
    assert after[ln.destination_id] == before[ln.destination_id] + ln.quantity


@pytest.mark.parametrize("qty", [-1, 20001, "ten", 2.5])
def test_invalid_delivery_quantities_are_refused(client, qty):
    client.put("/v1/scenario", json={"scenario_id": "B"}, headers=COORD)
    r = client.post("/v1/dispatches/PLAN-X/lines/L-1/deliveries", json={"delivered_quantity": qty}, headers=FIELD)
    assert r.status_code == 400 and r.json()["error"]["code"] == "VALIDATION_ERROR"


def test_approval_validity_is_a_bounded_setting(client):
    s = client.get("/v1/settings", headers=COORD).json()["data"]
    assert s["approval_valid_hours"] == 6.0
    for bad in (0, -1, 49):
        assert client.put("/v1/settings", json={**s, "approval_valid_hours": bad}, headers=COORD).status_code == 400
