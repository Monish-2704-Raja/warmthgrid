"""Multi-resource acceptance tests (directive Q1, items 1–27)."""
from __future__ import annotations

import math
from datetime import timedelta

import numpy as np
import pytest

from app.data.seed import build_seed
from app.domain.models import DeliveryConfirm, DispatchStatus, OperationalSettings, Role
from app.domain.resources import (
    DeliveryReceipt, IssueCreate, MultiOptimisationRequest, ReconcileAction, ResourceStockCount, StockMovement, StockRecord,
    stock_id,
)
from app.engines import multi_allocation, resources as engine
from app.engines.weather import WeatherService
from app.services.platform import ConflictError, ForbiddenError, Platform, Principal, ValidationFailed, _now
from app.services.repository import MemoryRepository
from tests.conftest import COORD, FIELD, VIEWER

C = Principal("coord-1", Role.COORDINATOR)
F = Principal("vol-1", Role.FIELD)
V = Principal("viewer-1", Role.VIEWER)
ALL8 = ["blankets", "mats", "jackets", "thermals", "socks", "caps", "gloves", "shawls"]


@pytest.fixture
def pf(repo, settings):
    return Platform(repo, WeatherService(settings))


def rec(pf, loc, res, size="ALL"):
    return next(r for r in pf.repo.list_stock() if r.id == stock_id(loc, res, size))


def req(reqs, loc, res):
    return next(q for q in reqs if q.location_id == loc and q.resource_id == res)


def plan_for(pf, resources=None):
    run = pf.resources.optimise(C, MultiOptimisationRequest(resources=resources))
    return run, pf.resources.create_plan(C, run.id)


# ------------------------------------------------------------------ 1–4 catalogue, migration, independence
def test_01_existing_blanket_stock_is_preserved_by_migration(pf):
    for loc in pf.repo.list_locations():
        if loc.kind.value == "street":
            continue
        r = rec(pf, loc.id, "blankets")
        assert r.on_hand == loc.stock and r.verified == loc.stock_verified and r.counted_at == loc.stock_counted_at
    migrated = [m for m in pf.repo.list_movements(1000) if m.kind == "MIGRATED"]
    assert migrated and all(m.resource_id == "blankets" for m in migrated)


def test_01b_migration_is_idempotent_and_never_overwrites(pf):
    before = {r.id: r.on_hand for r in pf.repo.list_stock()}
    n_moves = len(pf.repo.list_movements(5000))
    res = pf.resources.ensure_ledger()
    assert res == {"blanket_records_migrated": 0, "simulated_records_seeded": 0}
    assert {r.id: r.on_hand for r in pf.repo.list_stock()} == before
    assert len(pf.repo.list_movements(5000)) == n_moves


def test_02_all_eight_categories_exist_with_classes():
    assert [r.id for r in engine.CATALOGUE] == ALL8
    cls = {r.id: r.resource_class.value for r in engine.CATALOGUE}
    assert {k for k, v in cls.items() if v == "REUSABLE"} == {"blankets", "mats"}
    assert all(r.config_note == engine.PLANNING_ASSUMPTION for r in engine.CATALOGUE)
    assert not ({"food", "medicines", "heaters", "fuel"} & set(cls))


def test_02b_requirements_cover_every_site_and_resource(pf):
    _, a, reqs = pf.resources.requirements()
    assert len(reqs) == len(a) * 8


def test_03_categories_have_independent_stock(pf):
    before = rec(pf, "S1", "mats").on_hand
    pf.resources.record_count(C, "S1", ResourceStockCount(resource_id="jackets", on_hand=99,
                                                          version=rec(pf, "S1", "jackets").version))
    assert rec(pf, "S1", "jackets").on_hand == 99 and rec(pf, "S1", "mats").on_hand == before
    assert pf.repo.get_location("S1").stock == rec(pf, "S1", "blankets").on_hand  # blankets untouched


def test_04_reusable_and_issued_policies_differ(pf):
    _, _, reqs = pf.resources.requirements(bands=False)
    b, j = req(reqs, "S1", "blankets"), req(reqs, "S1", "jackets")
    assert b.resource_class.value == "REUSABLE" and j.resource_class.value == "ISSUED"
    assert b.eligible_people == b.expected_people and j.eligible_people < j.expected_people
    assert b.issued_in_window == 0 and j.issued_in_window == 10  # issues reduce only ISSUED needs


def test_04b_reusable_demand_is_not_consumed_by_a_new_day(pf):
    _, _, r1 = pf.resources.requirements(bands=False)
    # another day passing does not create blanket consumption: same inputs → same target
    _, _, r2 = pf.resources.requirements(bands=False)
    assert req(r1, "S2", "blankets").target == req(r2, "S2", "blankets").target


# ------------------------------------------------------------------ 5–10 demand and gaps
def test_05_previous_issues_are_not_double_counted_and_window_applies(pf):
    _, _, reqs = pf.resources.requirements(bands=False)
    t3 = req(reqs, "T3", "jackets")
    assert t3.issued_in_window == 0  # the seeded T3 issue is 200 h old, outside the 7-day window
    t1 = req(reqs, "T1", "jackets")
    assert t1.remaining_requirement == max(0, t1.target - 12)
    pf.resources.record_issue(F, IssueCreate(location_id="T1", resource_id="jackets", quantity=5))
    _, _, after = pf.resources.requirements(bands=False)
    assert req(after, "T1", "jackets").remaining_requirement == max(0, t1.target - 17)


def test_06_damaged_stock_is_excluded(pf):
    d2 = rec(pf, "D2", "jackets")
    assert d2.quarantined == 10
    _, _, reqs = pf.resources.requirements(bands=False)
    assert req(reqs, "D2", "jackets").usable == d2.on_hand - 10 - d2.reserved


def test_07_unknown_and_stale_stock_is_never_available(pf):
    _, _, reqs = pf.resources.requirements(bands=False)
    d3 = req(reqs, "D3", "jackets")  # count 20 h old
    assert d3.state == "STALE" and not d3.surplus_eligible
    s4 = req(reqs, "S4", "blankets")
    assert s4.state == "STALE"
    run = pf.resources.optimise(C, MultiOptimisationRequest())
    assert not any(ln.source_id == "D3" for ln in run.optimised.lines)
    assert any(x["id"] == "D3" for x in run.excluded_sources)


def test_07b_never_counted_resource_is_unknown(pf, repo):
    loc = repo.get_location("S7")
    pf.repo.replace_stock([r for r in pf.repo.list_stock() if r.simulated and r.id != stock_id("S7", "gloves")],
                          pf.repo.list_issues(), simulated=True)
    _, _, reqs = pf.resources.requirements(bands=False)
    q = req(reqs, loc.id, "gloves")
    assert q.state == "UNKNOWN" and q.on_hand is None and q.net_shortage is None


def test_08_daily_demand_is_per_location_and_resource(pf):
    _, a, reqs = pf.resources.requirements(bands=False)
    s2 = next(x for x in a if x.location_id == "S2")
    b = req(reqs, "S2", "blankets")
    s = pf.repo.get_settings()
    base = math.ceil(s2.expected_people * 1.0 * engine.SEVERITY_FACTOR["blankets"][pf.weather_now().severity.value])
    assert b.target == base + math.ceil(base * s.shelter_reserve_pct)
    assert b.net_shortage == max(0, b.target - b.projected_supply)
    assert all(q.planning_date for q in reqs)


def test_09_weather_changes_are_explained(pf):
    pf.set_scenario(C, "B")  # severe cold wave
    _, _, reqs = pf.resources.requirements(bands=False)
    b = req(reqs, "S1", "blankets")
    assert any("SEVERE" in x for x in b.weather_adjustments) and "Weather:" in b.explanation
    pf.set_scenario(C, "F")  # windy night
    _, _, reqs = pf.resources.requirements(bands=False)
    assert any("Wind" in x for x in req(reqs, "T1", "caps").weather_adjustments)
    assert not any("Wind" in x for x in req(reqs, "T1", "jackets").weather_adjustments)


def test_10_shortage_and_surplus_are_independent_per_resource(pf):
    _, _, reqs = pf.resources.requirements(bands=False)
    s1b, s1m = req(reqs, "S1", "blankets"), req(reqs, "S1", "mats")
    assert s1b.state == "SURPLUS" and s1m.state in ("MODERATE_SHORTAGE", "CRITICAL_SHORTAGE")
    site = next(x for x in engine.site_summaries(reqs) if x.location_id == "S1")
    assert site.state != "SURPLUS"  # plenty of blankets never hides a shortage of mats


def test_10b_low_base_high_bands(pf):
    _, _, reqs = pf.resources.requirements()
    q = req(reqs, "S2", "blankets")
    assert q.low <= q.net_shortage <= q.high


# ------------------------------------------------------------------ 11–19 optimisation
def test_11_12_reservations_and_in_transit_block_reallocation(pf):
    run, plan = plan_for(pf, ["blankets", "jackets"])
    d1 = rec(pf, "D1", "jackets")
    pf.approve(C, plan.id, plan.version, "ok")
    assert rec(pf, "D1", "jackets").reserved == d1.reserved + sum(
        ln.quantity for ln in plan.lines if ln.source_id == "D1" and ln.resource_id == "jackets")
    run2 = pf.resources.optimise(C, MultiOptimisationRequest(resources=["blankets", "jackets"]))
    used: dict = {}
    for ln in run.optimised.lines + run2.optimised.lines:
        used[(ln.source_id, ln.resource_id)] = used.get((ln.source_id, ln.resource_id), 0) + ln.quantity
    for (sid, r), q in used.items():
        assert q <= rec(pf, sid, r).on_hand - rec(pf, sid, r).quarantined
    plan = pf.repo.get_plan(plan.id)
    pf.issue(C, plan.id, plan.version)
    _, _, reqs = pf.resources.requirements(bands=False)
    for ln in plan.lines:
        assert req(reqs, ln.destination_id, ln.resource_id).in_transit_inbound >= ln.quantity


def test_13_no_resource_substitution():
    s = OperationalSettings()
    mk = lambda loc, r, st, net, sur, kind="shelter": engine.ResourceRequirement(  # noqa: E731
        location_id=loc, location_name=loc, kind=kind, resource_id=r, resource_class=engine.CATALOGUE_BY_ID[r].resource_class,
        planning_date="d", expected_people=10, eligible_people=10, target=10, reserve=0, issued_in_window=0,
        remaining_requirement=10, on_hand=0, usable=0, reserved=0, quarantined=0, incoming_confirmed=0,
        in_transit_inbound=0, projected_supply=0, net_shortage=net, surplus=sur, surplus_eligible=sur > 0,
        surplus_block_reason=None, stock_provenance="VERIFIED", stock_age_hours=1, state=st, explanation="",
        weather_adjustments=[], data_complete=True)
    reqs = [mk("A", "blankets", "SURPLUS", 0, 50, "depot"), mk("B", "jackets", "CRITICAL_SHORTAGE", 10, 0)]
    coords = {"A": (28.60, 77.20), "B": (28.61, 77.21)}
    r = multi_allocation.run_all(reqs, coords, {"B": 3.0}, s, ["blankets", "jackets"])
    assert r["optimised"].lines == []  # 50 spare blankets never satisfy a jacket shortage
    jm = next(m for m in r["optimised"].by_resource if m.resource_id == "jackets")
    assert jm.unmet == 10


def test_14_transport_capacity_is_in_load_units(pf):
    s = pf.repo.get_settings().model_copy(update={"vehicle_capacity_units": 50.0})
    pf.repo.put_settings(s)
    run = pf.resources.optimise(C, MultiOptimisationRequest())
    route: dict = {}
    for ln in run.optimised.lines:
        assert ln.load_units == pytest.approx(ln.quantity * engine.CATALOGUE_BY_ID[ln.resource_id].load_units, abs=0.01)
        route[(ln.source_id, ln.destination_id)] = route.get((ln.source_id, ln.destination_id), 0) + ln.load_units
    assert max(route.values()) <= 50.0 + 1e-6
    assert any("vehicle capacity" in x for x in run.limiting_constraints)


def test_15_optimisation_respects_stock_and_demand(pf):
    _, _, reqs = pf.resources.requirements(bands=False)
    run = pf.resources.optimise(C, MultiOptimisationRequest())
    out: dict = {}
    inn: dict = {}
    for ln in run.optimised.lines:
        out[(ln.source_id, ln.resource_id)] = out.get((ln.source_id, ln.resource_id), 0) + ln.quantity
        inn[(ln.destination_id, ln.resource_id)] = inn.get((ln.destination_id, ln.resource_id), 0) + ln.quantity
        assert ln.quantity > 0 and isinstance(ln.quantity, int)
        assert ln.reason and ln.priority and ln.fairness
    for (sid, r), q in out.items():
        assert q <= req(reqs, sid, r).surplus and req(reqs, sid, r).surplus_eligible
    for (did, r), q in inn.items():
        assert q <= req(reqs, did, r).net_shortage
    assert run.solver_status == "optimal" and all(st["optimal"] for st in run.stages)


def _tiny(phi=1.0):
    s = OperationalSettings(fairness_floor=phi, vehicle_capacity_units=10.0)
    mk = lambda loc, r, st, net, sur, kind: engine.ResourceRequirement(  # noqa: E731
        location_id=loc, location_name=loc, kind=kind, resource_id=r, resource_class=engine.CATALOGUE_BY_ID[r].resource_class,
        planning_date="d", expected_people=40, eligible_people=40, target=40, reserve=0, issued_in_window=0,
        remaining_requirement=40, on_hand=0, usable=0, reserved=0, quarantined=0, incoming_confirmed=0,
        in_transit_inbound=0, projected_supply=0, net_shortage=net, surplus=sur, surplus_eligible=sur > 0,
        surplus_block_reason=None, stock_provenance="VERIFIED", stock_age_hours=1, state=st, explanation="",
        weather_adjustments=[], data_complete=True)
    reqs = [mk("A", "blankets", "SURPLUS", 0, 40, "depot"), mk("B", "blankets", "CRITICAL_SHORTAGE", 20, 0, "shelter"),
            mk("C", "blankets", "CRITICAL_SHORTAGE", 20, 0, "shelter")]
    coords = {"A": (28.60, 77.20), "B": (28.61, 77.21), "C": (28.59, 77.19)}
    return reqs, coords, s


def test_16_17_infeasibility_reported_and_fairness_relaxation_explicit():
    reqs, coords, s = _tiny(1.0)  # floors 20+20 but each route carries only 10 load units
    r = multi_allocation.run_all(reqs, coords, {"B": 2.0, "C": 2.0}, s, ["blankets"])
    assert r["fairness_relaxed"] and all(x["relaxed_to"] < x["floor"] for x in r["fairness_relaxed"])
    assert "fairness floors relaxed" in r["solver_status"]
    assert any("vehicle capacity" in x for x in r["limiting_constraints"])
    assert sum(ln.quantity for ln in r["optimised"].lines) == 20


def test_18_fallback_is_never_labelled_optimal(monkeypatch):
    reqs, coords, s = _tiny(0.5)

    def broken(*a, **k):
        raise RuntimeError("solver unavailable")
    monkeypatch.setattr(multi_allocation, "solve", lambda p, s: {
        "x": None, "status": "failed", "stages": [], "relaxed": [], "floors": {}, "fallback": True,
        "fallback_reason": "test", "optimal": False})
    r = multi_allocation.run_all(reqs, coords, {"B": 2.0, "C": 2.0}, s, ["blankets"])
    assert r["fallback_used"] and "optimal" not in r["solver_status"].replace("not optimal", "")
    assert "fallback" in r["solver"] and r["optimised"].lines


def test_19_baselines_use_identical_inputs(pf):
    run = pf.resources.optimise(C, MultiOptimisationRequest())
    for b in run.baselines.values():
        for m, o in zip(b.by_resource, run.optimised.by_resource):
            assert (m.resource_id, m.demand, m.supply) == (o.resource_id, o.demand, o.supply)
    assert {b for b in run.baselines} == {"nearest", "proportional"}


# ------------------------------------------------------------------ 20 scenarios
@pytest.mark.parametrize("sid", ["LIVE", "A", "B", "C", "D", "E", "F"])
def test_20_scenarios_report_resource_wise_outcomes(pf, sid):
    pf.set_scenario(C, sid)
    run = pf.resources.optimise(C, MultiOptimisationRequest())
    assert [m.resource_id for m in run.optimised.by_resource] == ALL8
    assert run.scenario_id == sid and run.simulated


def test_20b_new_scenarios_change_the_right_inputs(pf):
    _, _, base = pf.resources.requirements(bands=False)
    pf.set_scenario(C, "E")
    _, _, delayed = pf.resources.requirements(bands=False)
    assert req(base, "S2", "jackets").incoming_confirmed == 20 and req(delayed, "S2", "jackets").incoming_confirmed == 0
    pf.set_scenario(C, "F")
    _, _, loss = pf.resources.requirements(bands=False)
    assert req(loss, "D1", "jackets").usable == math.floor((rec(pf, "D1", "jackets").on_hand) * 0.4)
    pf.set_scenario(C, "D")
    _, _, crowd = pf.resources.requirements(bands=False)
    assert req(crowd, "S1", "blankets").expected_people > req(base, "S1", "blankets").expected_people


# ------------------------------------------------------------------ 21–27 dispatch and accounting
def test_21_multi_resource_dispatch_has_multiple_resources(pf):
    _, plan = plan_for(pf)
    assert plan.ledger and len({ln.resource_id for ln in plan.lines}) >= 2
    assert all(ln.load_units for ln in plan.lines)


def test_22_24_partial_and_short_delivery_reconcile_correctly(pf):
    _, plan = plan_for(pf, ["blankets", "jackets"])
    before_src = {ln.id: rec(pf, ln.source_id, ln.resource_id).on_hand for ln in plan.lines}
    plan = pf.approve(C, plan.id, plan.version, "ok")
    # proposal and approval never reduce on_hand
    assert all(rec(pf, ln.source_id, ln.resource_id).on_hand == before_src[ln.id] for ln in plan.lines)
    ln = next(x for x in plan.lines if x.destination_id.startswith("S") and x.quantity >= 3)
    dst_before = rec(pf, ln.destination_id, ln.resource_id)
    src_before = rec(pf, ln.source_id, ln.resource_id).on_hand
    plan = pf.issue(C, plan.id, plan.version)
    # dispatched: left the source, not yet at the destination
    out_q = sum(x.quantity for x in plan.lines if (x.source_id, x.resource_id) == (ln.source_id, ln.resource_id))
    assert rec(pf, ln.source_id, ln.resource_id).on_hand == src_before - out_q
    assert rec(pf, ln.destination_id, ln.resource_id).on_hand == dst_before.on_hand
    good, damaged = ln.quantity - 3, 1
    plan = pf.resources.confirm(F, plan, ln.id, DeliveryReceipt(received_good=good, received_damaged=damaged))
    d = rec(pf, ln.destination_id, ln.resource_id)
    assert d.on_hand == dst_before.on_hand + good + damaged and d.quarantined == dst_before.quarantined + damaged
    line = next(x for x in plan.lines if x.id == ln.id)
    assert line.status == "SHORT" and "2 missing" in line.discrepancy
    assert plan.status == DispatchStatus.PARTIALLY_DELIVERED
    if ln.resource_id == "blankets":
        assert pf.repo.get_location(ln.destination_id).stock == d.on_hand - d.quarantined
    # the 2 missing items stay open until a human reconciles them
    with pytest.raises(ForbiddenError):
        pf.resources.reconcile(F, plan.id, ln.id, ReconcileAction(outcome="RETURNED", quantity=1, note="back"))
    src_now = rec(pf, ln.source_id, ln.resource_id).on_hand
    pf.resources.reconcile(C, plan.id, ln.id, ReconcileAction(outcome="RETURNED", quantity=1, note="driver returned"))
    assert rec(pf, ln.source_id, ln.resource_id).on_hand == src_now + 1
    plan = pf.resources.reconcile(C, plan.id, ln.id, ReconcileAction(outcome="LOST", quantity=1, note="not found"))
    with pytest.raises(ValidationFailed):
        pf.resources.reconcile(C, plan.id, ln.id, ReconcileAction(outcome="LOST", quantity=1, note="again"))
    kinds = [m.kind for m in pf.resources.movements(500, plan_id=plan.id)]
    for k in ("RESERVE", "DISPATCH_OUT", "RECEIVE", "RECEIVE_DAMAGED", "RETURN", "LOST"):
        assert k in kinds


def test_23_failed_and_cancelled_dispatches_are_accounted(pf):
    _, plan = plan_for(pf, ["blankets", "jackets"])
    plan = pf.approve(C, plan.id, plan.version, "ok")
    reserved = {ln.id: rec(pf, ln.source_id, ln.resource_id).reserved for ln in plan.lines}
    plan = pf.cancel(C, plan.id, plan.version, "vehicle broke down")
    for ln in plan.lines:
        assert rec(pf, ln.source_id, ln.resource_id).reserved <= reserved[ln.id] - 0 and ln.status == "CANCELLED"
    assert all(r.reserved == 0 for r in pf.repo.list_stock())
    # after dispatch a plan cannot be cancelled silently; a failed delivery stays open until reconciled
    _, plan = plan_for(pf, ["jackets"])
    plan = pf.approve(C, plan.id, plan.version, "ok")
    plan = pf.issue(C, plan.id, plan.version)
    with pytest.raises(ConflictError):
        pf.cancel(C, plan.id, plan.version, "too late")
    ln = plan.lines[0]
    plan = pf.resources.confirm(C, plan, ln.id, DeliveryReceipt(received_good=0, note="road closed"))
    line = next(x for x in plan.lines if x.id == ln.id)
    assert line.status == "FAILED" and plan.status == DispatchStatus.PARTIALLY_DELIVERED
    src = rec(pf, ln.source_id, ln.resource_id).on_hand
    plan = pf.resources.reconcile(C, plan.id, ln.id, ReconcileAction(outcome="RETURNED", quantity=ln.quantity,
                                                                     note="brought back"))
    assert rec(pf, ln.source_id, ln.resource_id).on_hand == src + ln.quantity


def test_24_destination_updates_only_on_receipt_and_25_duplicates_blocked(pf, client):
    _, plan = plan_for(pf, ["jackets"])
    with pytest.raises(ConflictError):
        pf.resources.create_plan(C, plan.run_id)  # duplicate proposal
    plan = pf.approve(C, plan.id, plan.version, "ok")
    with pytest.raises(ConflictError):
        pf.approve(C, plan.id, plan.version, "again")  # duplicate approval
    plan = pf.issue(C, plan.id, plan.version)
    ln = next(x for x in plan.lines if not x.destination_id.startswith("T"))
    before = rec(pf, ln.destination_id, ln.resource_id).on_hand
    plan = pf.confirm_delivery(F, plan.id, ln.id, DeliveryConfirm(delivered_quantity=ln.quantity))
    assert rec(pf, ln.destination_id, ln.resource_id).on_hand == before + ln.quantity
    with pytest.raises(ConflictError):
        pf.confirm_delivery(F, plan.id, ln.id, DeliveryConfirm(delivered_quantity=ln.quantity))


def test_26_audit_history_is_complete(pf):
    _, plan = plan_for(pf, ["blankets", "jackets"])
    plan = pf.approve(C, plan.id, plan.version, "ok")
    plan = pf.issue(C, plan.id, plan.version)
    for ln in plan.lines:
        plan = pf.resources.confirm(F, plan, ln.id, DeliveryReceipt(received_good=ln.quantity))
    assert plan.status == DispatchStatus.COMPLETED
    evs, _ = pf.repo.list_audit(500, 0, plan.id)
    actions = [e.action for e in evs]
    for a in ("dispatch.proposed", "dispatch.approved", "dispatch.dispatched", "delivery.confirmed"):
        assert a in actions
    assert actions.count("delivery.confirmed") == len(plan.lines)


def test_27_agents_cannot_alter_stock_or_approve(pf):
    from app.agents import tools

    names = " ".join(dir(tools)).lower()
    for verb in ("approve", "dispatch_plan", "confirm", "record_count", "reconcile", "commit"):
        assert verb not in names
    _, plan = plan_for(pf, ["jackets"])
    with pytest.raises(ForbiddenError):
        pf.approve(V, plan.id, plan.version, "agent says yes")
    with pytest.raises(ForbiddenError):
        pf.approve(F, plan.id, plan.version, "volunteer says yes")


def test_quarantined_stock_and_negative_quantities_rejected():
    with pytest.raises(ValueError):
        StockRecord(id="x", location_id="S1", resource_id="mats", on_hand=5, reserved=3, quarantined=3)
    with pytest.raises(ValueError):
        StockRecord(id="x", location_id="S1", resource_id="mats", on_hand=-1)


def test_legacy_and_ledger_pipelines_never_promise_the_same_blankets(pf):
    pf.set_scenario(C, "B")
    run = pf.optimise(C, [])  # legacy blanket run
    legacy = pf.create_plan(C, run.id)
    legacy = pf.approve(C, legacy.id, legacy.version, "ok")
    held = pf._reserved()
    _, _, reqs = pf.resources.requirements(["blankets"], bands=False)
    for sid, q in held.items():
        r = rec(pf, sid, "blankets")
        assert req(reqs, sid, "blankets").usable == max(0, r.on_hand - r.quarantined - r.reserved - q)


def test_legacy_delivery_keeps_ledger_mirror(pf):
    pf.set_scenario(C, "B")
    run = pf.optimise(C, [])
    plan = pf.create_plan(C, run.id)
    plan = pf.approve(C, plan.id, plan.version, "ok")
    plan = pf.issue(C, plan.id, plan.version)
    ln = next(x for x in plan.lines if not x.destination_id.startswith("T"))
    pf.confirm_delivery(F, plan.id, ln.id, DeliveryConfirm(delivered_quantity=ln.quantity))
    for lid in (ln.source_id, ln.destination_id):
        r = rec(pf, lid, "blankets")
        assert pf.repo.get_location(lid).stock == r.on_hand - r.quarantined


def test_dispatch_race_only_one_approval_wins(pf):
    import threading

    _, plan = plan_for(pf, ["jackets"])
    wins, errors = [], []

    def go():
        try:
            wins.append(pf.approve(C, plan.id, plan.version, "race"))
        except ConflictError as e:
            errors.append(e)
    ts = [threading.Thread(target=go) for _ in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(wins) == 1 and len(errors) == 5
    total = sum(ln.quantity for ln in plan.lines)
    assert sum(r.reserved for r in pf.repo.list_stock()) == total


# ------------------------------------------------------------------ API
def test_api_end_to_end(client):
    cat = client.get("/v1/resources", headers=COORD).json()["data"]
    assert len(cat["resources"]) == 8 and cat["label"].startswith("PLANNING ASSUMPTION")
    rq = client.get("/v1/resource-requirements?resource=blankets&resource=jackets", headers=VIEWER).json()["data"]
    assert {r["resource_id"] for r in rq["requirements"]} == {"blankets", "jackets"}
    assert client.get("/v1/resource-overview", headers=VIEWER).status_code == 200
    inv = client.get("/v1/inventory?resource_id=jackets", headers=VIEWER).json()["data"]
    assert inv and all(x["resource_id"] == "jackets" for x in inv)
    assert client.post("/v1/optimizations/multi", json={}, headers=VIEWER).status_code == 403
    run = client.post("/v1/optimizations/multi", json={"resources": ["blankets", "jackets"]}, headers=COORD)
    assert run.status_code == 201, run.text
    run = run.json()["data"]
    plan = client.post("/v1/dispatches/multi", json={"run_id": run["id"]}, headers=COORD).json()["data"]
    assert plan["ledger"]
    v = plan["version"]
    plan = client.post(f"/v1/dispatches/{plan['id']}/approve", json={}, headers={**COORD, "If-Match": str(v)}).json()["data"]
    plan = client.post(f"/v1/dispatches/{plan['id']}/issue", json={},
                       headers={**COORD, "If-Match": str(plan["version"])}).json()["data"]
    ln = plan["lines"][0]
    r = client.post(f"/v1/dispatches/{plan['id']}/lines/{ln['id']}/deliveries",
                    json={"delivered_quantity": ln["quantity"] - 1, "received_damaged": 0}, headers=FIELD)
    assert r.status_code == 200, r.text
    r = client.post(f"/v1/dispatches/{plan['id']}/lines/{ln['id']}/reconcile",
                    json={"outcome": "LOST", "quantity": 1, "note": "fell off"}, headers=FIELD)
    assert r.status_code == 403
    r = client.post(f"/v1/dispatches/{plan['id']}/lines/{ln['id']}/reconcile",
                    json={"outcome": "LOST", "quantity": 1, "note": "fell off"}, headers=COORD)
    assert r.status_code == 200
    mv = client.get(f"/v1/inventory/movements?plan_id={plan['id']}", headers=VIEWER).json()["data"]
    assert {m["kind"] for m in mv} >= {"RESERVE", "DISPATCH_OUT", "RECEIVE", "LOST"}
    r = client.post("/v1/issues", json={"location_id": "S1", "resource_id": "blankets", "quantity": 1}, headers=FIELD)
    assert r.status_code == 422  # reusable items are not issued


def test_persistence_round_trip(tmp_path, settings):
    f = str(tmp_path / "state.json")
    r = MemoryRepository(f)
    locs, obs = build_seed()
    r.reset(locs, obs)
    pf = Platform(r, WeatherService(settings))
    _, plan = plan_for(pf, ["jackets"])
    pf.approve(C, plan.id, plan.version, "ok")
    r2 = MemoryRepository(f)
    assert {x.id: (x.on_hand, x.reserved) for x in r2.list_stock()} == {x.id: (x.on_hand, x.reserved)
                                                                        for x in r.list_stock()}
    assert len(r2.list_movements(5000)) == len(r.list_movements(5000))
    assert r2.list_multi_runs()


def test_approval_rejects_stale_source(pf):
    _, plan = plan_for(pf, ["jackets"])
    ln = plan.lines[0]
    r = rec(pf, ln.source_id, ln.resource_id)
    pf.repo.commit_ledger([(r.model_copy(update={"counted_at": _now() - timedelta(hours=30)}), r.version)], [])
    with pytest.raises(ConflictError, match="STALE"):
        pf.approve(C, plan.id, plan.version, "ok")


def test_x_integer_check():
    reqs, coords, s = _tiny(0.5)
    p = multi_allocation.build(reqs, coords, {"B": 2.0, "C": 2.0}, s, ["blankets"])
    assert multi_allocation.verify(p, s, np.array([0.5] * len(p.vars)))


def test_every_scenario_is_selectable_over_http(client):
    """The API's scenario selector must accept every scenario the catalogue lists (D, E and F were once refused)."""
    from app.engines.scenarios import SCENARIOS
    listed = {s["id"] for s in client.get("/v1/scenarios", headers=VIEWER).json()["data"]["items"]}
    assert listed == set(SCENARIOS)
    for sid in sorted(listed):
        r = client.put("/v1/scenario", json={"scenario_id": sid}, headers=COORD)
        assert r.status_code == 200, (sid, r.text)
        assert client.get("/v1/scenarios", headers=VIEWER).json()["data"]["active"] == sid
    assert client.put("/v1/scenario", json={"scenario_id": "Z"}, headers=COORD).status_code == 400
    client.put("/v1/scenario", json={"scenario_id": "B"}, headers=COORD)


def test_dispatch_movement_per_source_record_lists_its_lines(pf):
    """Dispatch writes one DISPATCH_OUT per source stock record; together they cover every line exactly once."""
    pf.set_scenario(C, "B")
    run, plan = plan_for(pf, ALL8)
    plan = pf.approve(C, plan.id, plan.version, "ok")
    plan = pf.issue(C, plan.id, plan.version)
    out = [m for m in pf.repo.list_movements(5000) if m.kind == "DISPATCH_OUT" and m.plan_id == plan.id]
    assert len(out) == len({(ln.source_id, ln.resource_id) for ln in plan.lines}) < len(plan.lines)
    assert sorted(i for m in out for i in m.line_ids) == sorted(ln.id for ln in plan.lines)
    for m in out:
        lns = [ln for ln in plan.lines if ln.id in m.line_ids]
        assert {(ln.source_id, ln.resource_id) for ln in lns} == {(m.location_id, m.resource_id)}
        assert m.quantity == sum(ln.quantity for ln in lns)


def test_plan_too_large_for_one_transaction_is_refused_at_proposal(pf, monkeypatch):
    """A plan whose dispatch could not commit atomically is refused when proposed, with the reason, not at dispatch."""
    from app.services import resources as svc
    pf.set_scenario(C, "B")
    run = pf.resources.optimise(C, MultiOptimisationRequest(resources=ALL8))
    monkeypatch.setattr(svc, "LEDGER_TX_LIMIT", 10)
    with pytest.raises(ValidationFailed, match="one transaction"):
        pf.resources.create_plan(C, run.id)
    assert not [p for p in pf.repo.list_plans() if p.run_id == run.id]


def test_memory_store_enforces_the_dynamodb_transaction_limit(pf):
    """The in-memory store refuses a ledger change DynamoDB would refuse, so tests catch it too."""
    from app.services.repository import LEDGER_TX_LIMIT
    repo = pf.repo
    r = repo.list_stock()[0]
    mv = [StockMovement(id=f"MOV-T{k}", at=_now(), kind="COUNT", location_id=r.location_id,
                        resource_id=r.resource_id, quantity=0, actor="t") for k in range(LEDGER_TX_LIMIT)]
    with pytest.raises(ConflictError, match="too large"):
        repo.commit_ledger([(r, r.version)], mv)
    assert repo.list_stock()[0].version == r.version


@pytest.mark.parametrize("sid", ["LIVE", "A", "B", "C", "D", "E", "F"])
def test_every_scenario_eight_resource_plan_runs_to_completion(pf, sid):
    """Each demo scenario's full eight-resource plan proposes, approves, dispatches and is fully received, with every
    ledger step inside the 100-item transaction limit the memory store now enforces."""
    pf.set_scenario(C, sid)
    run, plan = plan_for(pf, ALL8)
    plan = pf.approve(C, plan.id, plan.version, "ok")
    plan = pf.issue(C, plan.id, plan.version)
    for ln in plan.lines:
        plan = pf.resources.confirm(C, plan, ln.id, DeliveryReceipt(received_good=ln.quantity))
    assert plan.status == DispatchStatus.COMPLETED
    assert all(r.reserved == 0 for r in pf.repo.list_stock())


# ------------------------------------------------------------------ destination storage capacity (optional)
def _load_into(run, j):
    return sum(ln.load_units for ln in run.optimised.lines if ln.destination_id == j)  # load_units = line total


def test_destination_storage_capacity_is_respected_by_optimiser_and_baselines(pf):
    """Only a site with an entered storage capacity is constrained; every strategy respects its free space."""
    pf.set_scenario(C, "B")
    before = pf.resources.optimise(C, MultiOptimisationRequest(resources=ALL8))
    shelters = {x.id for x in pf.repo.list_locations() if x.kind.value == "shelter"}
    loads = {ln.destination_id for ln in before.optimised.lines} & shelters
    j = max(loads, key=lambda d: _load_into(before, d))
    free_now = pf.resources._free_storage()
    assert free_now == {}  # nothing entered: unconstrained, as before
    used = sum(engine.CATALOGUE_BY_ID[r.resource_id].load_units * (r.on_hand + r.incoming_confirmed)
               for r in pf.repo.list_stock() if r.location_id == j)
    cap = used + _load_into(before, j) / 2
    loc = pf.location(j)
    pf.set_storage_capacity(C, j, cap, loc.version)
    free = pf.resources._free_storage()[j]
    assert free == pytest.approx(cap - used)
    after = pf.resources.optimise(C, MultiOptimisationRequest(resources=ALL8))
    assert after.inputs_digest != before.inputs_digest
    assert _load_into(after, j) <= free + 1e-6
    for strat in after.baselines.values():
        assert sum(ln.load_units for ln in strat.lines if ln.destination_id == j) <= free + 1e-6
    assert any(f"destination {j}: free storage" in c for c in after.limiting_constraints)
    assert "fallback" not in after.solver_status
    pf.set_storage_capacity(C, j, None, pf.location(j).version)
    again = pf.resources.optimise(C, MultiOptimisationRequest(resources=ALL8))
    assert again.inputs_digest == before.inputs_digest


def test_storage_capacity_api_is_coordinator_only_and_audited(client):
    loc = next(x for x in client.get("/v1/locations", headers=VIEWER).json()["data"] if x["kind"] == "shelter")
    body = {"storage_capacity_units": 500}
    for h in (VIEWER, FIELD):
        assert client.put(f"/v1/locations/{loc['id']}/storage-capacity", json=body,
                          headers={**h, "If-Match": str(loc["version"])}).status_code == 403
    r = client.put(f"/v1/locations/{loc['id']}/storage-capacity", json=body,
                   headers={**COORD, "If-Match": str(loc["version"])})
    assert r.status_code == 200 and r.json()["data"]["storage_capacity_units"] == 500
    assert client.put(f"/v1/locations/{loc['id']}/storage-capacity", json={"storage_capacity_units": -1},
                      headers={**COORD, "If-Match": str(r.json()["data"]["version"])}).status_code == 400
    r = client.put(f"/v1/locations/{loc['id']}/storage-capacity", json={"storage_capacity_units": None},
                   headers={**COORD, "If-Match": str(r.json()["data"]["version"])})
    assert r.status_code == 200 and r.json()["data"]["storage_capacity_units"] is None
    street = next(x for x in client.get("/v1/locations", headers=VIEWER).json()["data"] if x["kind"] == "street")
    assert client.put(f"/v1/locations/{street['id']}/storage-capacity", json=body,
                      headers={**COORD, "If-Match": str(street["version"])}).status_code == 422
    audit = client.get("/v1/audit-events", headers=COORD).json()["data"]
    assert any(e["action"] == "location.storage_capacity" for e in (audit if isinstance(audit, list) else audit["items"]))


def test_repeated_resource_is_not_double_counted(pf):
    """Asking for the same resource twice plans it once (a repeat is not more demand)."""
    run = pf.resources.optimise(C, MultiOptimisationRequest(resources=["blankets", "blankets", "jackets"]))
    assert run.resources == ["blankets", "jackets"]
    assert [m.resource_id for m in run.optimised.by_resource] == ["blankets", "jackets"]
    once = pf.resources.optimise(C, MultiOptimisationRequest(resources=["blankets", "jackets"]))
    assert run.inputs_digest == once.inputs_digest
    _, _, reqs = pf.resources.requirements(["mats", "mats"])
    assert len(reqs) == len({(q.location_id, q.resource_id) for q in reqs})


def test_only_the_offline_warning_blocks_surplus(pf):
    """A warning that merely mentions 'offline' (e.g. a headcount note) must not block a site's surplus."""
    from app.engines import resources as eng
    w, a, base = pf.resources.requirements(["mats"], bands=False)
    src = next(q for q in base if q.surplus_eligible)
    a2 = [x.model_copy(update={"warnings": x.warnings + ["Headcount note: phone line was offline"]})
          if x.location_id == src.location_id else x for x in a]
    reqs = eng.requirements(a2, pf.resources._planning_stock(), pf.resources._issues(), pf.resources._inbound(), w,
                            pf.repo.get_settings(), _now(), pf.scenario(), ["mats"])
    assert next(q for q in reqs if q.location_id == src.location_id).surplus_eligible


def test_count_cannot_drop_below_blankets_held_by_a_legacy_plan(pf):
    """A ledger count may not leave fewer usable blankets than an approved blanket-only plan has reserved."""
    pf.set_scenario(C, "B")
    run = pf.optimise(C, [])
    legacy = pf.create_plan(C, run.id)
    legacy = pf.approve(C, legacy.id, legacy.version, "ok")
    sid, held = next(iter(pf._reserved().items()))
    r = rec(pf, sid, "blankets")
    with pytest.raises(ConflictError, match="reserved"):
        pf.resources.record_count(C, sid, ResourceStockCount(resource_id="blankets", on_hand=held - 1, version=r.version))
    pf.resources.record_count(C, sid, ResourceStockCount(resource_id="blankets", on_hand=held, version=r.version))


def test_blanket_count_endpoint_also_respects_approved_reservations(pf):
    pf.set_scenario(C, "B")
    run = pf.optimise(C, [])
    legacy = pf.create_plan(C, run.id)
    legacy = pf.approve(C, legacy.id, legacy.version, "ok")
    sid, held = next(iter(pf._reserved().items()))
    loc = pf.location(sid)
    with pytest.raises(ConflictError, match="reserved"):
        pf.record_stock_count(C, sid, held - 1, loc.version)
    assert pf.record_stock_count(C, sid, held, loc.version).stock == held


def test_agent_multi_resource_figures_expire_with_the_verifier_window(pf):
    """The agent is only told a run's figures while the Verifier would still check that run (30 minutes)."""
    from datetime import timedelta
    from app.agents.tools import multi_resource_plan_summary
    from app.domain.resources import MultiOptimisationRequest
    pf.set_scenario(C, "B")
    run = pf.resources.optimise(C, MultiOptimisationRequest())
    assert multi_resource_plan_summary(pf)["available"] is True
    old = run.model_copy(update={"created_at": run.created_at - timedelta(minutes=31)})
    pf.repo.put_multi_run(old)
    s = multi_resource_plan_summary(pf)
    assert s["available"] is False and "min old" in s["note"]
