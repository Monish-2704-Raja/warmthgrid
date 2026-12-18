"""Robust low/base/high planning with the existing MILP."""
import pytest
from pydantic import ValidationError

from app.agents import verifier as V
from app.domain.models import AllocationLine, OperationalSettings, Role
from app.engines.robust import LEVELS, outcome
from app.engines.weather import WeatherService
from app.services.platform import Platform, Principal
from tests.conftest import COORD, VIEWER

C = Principal("coord-1", Role.COORDINATOR)


@pytest.fixture
def pf(repo, settings):
    return Platform(repo, WeatherService(settings))


def test_sending_from_a_shelter_costs_its_own_residents(pf):
    _, a = pf.assessments()
    shelter = next(x for x in a if x.kind.value == "shelter" and x.expected_people and x.stock.value
                   and x.stock.value >= x.expected_people)
    street = next(x for x in a if x.kind.value == "street" and x.gap)
    before = outcome([], a)
    stripped = outcome([AllocationLine(source_id=shelter.location_id, destination_id=street.location_id,
                                       quantity=int(shelter.stock.value), distance_km=1.0)], a)
    assert stripped.sources_left_short == 1
    assert stripped.people_covered < before.people_covered + int(shelter.stock.value)


@pytest.mark.parametrize("scenario", ["LIVE", "B", "C"])
def test_every_plan_is_tested_at_every_level(pf, scenario):
    pf.set_scenario(C, scenario)
    r = pf.robust_plan(C, [])
    assert [x.level for x in r.assumptions] == list(LEVELS)
    exp = [x.people_expected for x in r.assumptions]
    assert exp[0] < exp[1] < exp[2]
    assert {c.id for c in r.candidates} == {"optimised_low", "optimised_base", "optimised_high", "nearest", "proportional"}
    for c in r.candidates:
        assert set(c.outcomes) == set(LEVELS)
        assert c.worst_swc_pct == min(c.outcomes[lv].severity_weighted_coverage_pct for lv in LEVELS)
    dispatchable = [c for c in r.candidates if c.dispatchable]
    rec = next(c for c in r.candidates if c.id == r.recommended)
    assert rec.dispatchable and rec.worst_swc_pct == max(c.worst_swc_pct for c in dispatchable)
    best = max(c.worst_swc_pct for c in r.candidates)
    assert next(c for c in r.candidates if c.id == r.best_overall).worst_swc_pct == best


def test_level_runs_are_persisted_and_the_recommendation_passes_plan_checks(pf, repo):
    r = pf.robust_plan(C, [])
    runs = {x.demand_level: x for x in repo.list_runs()}
    assert set(runs) == set(LEVELS) and runs["high"].demand_multiplier == 1.2
    run = repo.get_run(r.recommended_run_id)
    _, a = pf.assessments()
    checks = V.plan_checks(run, a, [], pf.scenario().id)
    assert all(c.passed for c in checks if c.severity == "error"), [c for c in checks if not c.passed]


def test_losses_are_reported_not_hidden(pf):
    r = pf.robust_plan(C, [])
    rec = next(c for c in r.candidates if c.id == r.recommended)
    for c in r.candidates:
        for lv in LEVELS:
            if c.outcomes[lv].severity_weighted_coverage_pct > rec.outcomes[lv].severity_weighted_coverage_pct:
                assert any(c.label in cv and lv in cv for cv in r.caveats)


def test_demand_band_is_validated():
    with pytest.raises(ValidationError):
        OperationalSettings(demand_low=1.1)
    with pytest.raises(ValidationError):
        OperationalSettings(demand_high=0.9)


def test_robust_api(client):
    assert client.post("/v1/optimizations/robust", json={}, headers=VIEWER).status_code == 403
    r = client.post("/v1/optimizations/robust", json={}, headers=COORD)
    assert r.status_code == 201 and r.json()["data"]["recommended"].startswith("optimised_")


@pytest.mark.parametrize("scenario", ["LIVE", "A", "B", "C"])
def test_recommended_plan_never_takes_more_than_sources_can_spare_now(pf, scenario):
    """A plan solved for low demand can assume shelters need less than they do now. It must not be
    recommended then, or the Verifier's supply_current check rejects every agent run (found by the
    evaluation set in scenario C)."""
    if scenario != "LIVE":
        pf.set_scenario(C, scenario)
    r = pf.robust_plan(C, [])
    assert r.recommended_run_id
    run = pf.repo.get_run(r.recommended_run_id)
    _, now = pf.assessments()
    surplus = {a.location_id: a.surplus for a in now}
    out: dict[str, int] = {}
    for ln in run.optimised.lines:
        out[ln.source_id] = out.get(ln.source_id, 0) + ln.quantity
    assert all(v <= surplus[k] for k, v in out.items()), out
