"""Optimisation experiments (CVaR, sensitivity, reproducibility) and demand-estimate evaluation."""
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from app.domain.models import DemandEstimate, Observation, ObservationCreate, Role
from app.engines import allocation, demand_eval, experiments
from app.engines.weather import WeatherService
from app.services.platform import ForbiddenError, Platform, Principal
from tests.conftest import COORD, VIEWER

C = Principal("coord-1", Role.COORDINATOR)
F = Principal("vol-1", Role.FIELD)


@pytest.fixture
def pf(repo, settings):
    return Platform(repo, WeatherService(settings))


def test_tail_measures():
    v = np.arange(1, 11, dtype=float)  # 1..10
    assert experiments.tail(v, 0.9) == (10.0, 10.0)
    assert experiments.tail(v, 0.8) == (9.0, 9.5)
    assert experiments.tail(v, 0.0) == (1.0, 5.5)


@pytest.mark.parametrize("scenario", ["LIVE", "B", "C"])
def test_experiment_compares_five_strategies_on_identical_inputs(pf, scenario):
    pf.set_scenario(C, scenario)
    e = pf.experiment(C)
    assert [s["id"] for s in e["strategies"]] == ["nearest", "proportional", "milp", "robust", "cvar"]
    assert e["cvar_solver"]["status"] == "optimal" and not e["cvar_solver"]["constraint_errors"]
    expected = {s["base"]["people_covered"] + s["base"]["people_uncovered"] for s in e["strategies"]}
    assert len(expected) == 1  # same demand for every strategy
    for st in e["strategies"]:
        h = st["held_out"]
        assert h["var_unmet"] <= h["cvar_unmet"] <= h["max_unmet"]
    lowest = min(s["held_out"]["cvar_weighted_unmet"] for s in e["strategies"])
    assert all(next(s for s in e["strategies"] if s["id"] == i)["held_out"]["cvar_weighted_unmet"] == lowest
               for i in e["lowest_tail_risk"])
    sens = e["sensitivity"]
    assert set(sens["sweeps"]) == {"fairness_floor", "distance_weight", "max_route_km", "supply_factor"}
    for rows in sens["sweeps"].values():
        assert all(not r["constraint_errors"] for r in rows)


def test_experiment_is_reproducible(pf):
    pf.set_scenario(C, "B")
    a, b = pf.experiment(C), pf.experiment(C)
    assert a["inputs_digest"] == b["inputs_digest"]
    strip = lambda e: [{k: v for k, v in s.items() if k != "solve_ms"} for s in e["strategies"]]  # noqa: E731
    assert strip(a) == strip(b)
    c = pf.experiment(C, seed=7)
    assert c["inputs_digest"] != a["inputs_digest"]


def test_cvar_milp_is_optimal_on_its_training_samples(pf):
    """No other plan may have a lower weighted training CVaR than the plan that minimises it."""
    pf.set_scenario(C, "B")
    s = pf.repo.get_settings()
    _, base = pf.assessments()
    p = allocation.build_problem(base, s)
    sites = experiments.demand_sites(base)
    train = experiments.draw_samples(sites, s, 30, 11, 0.0)  # no supply shrink: objective is exact
    x, info = experiments.solve_cvar(p, sites, *train, s, 0.9)
    assert info["status"] == "optimal" and not allocation.verify(p, x)
    own = experiments.tail(experiments.unmet(allocation._lines(p, x), sites, *train, weighted=True), 0.9)[1]
    r = allocation.run_all(base, s)
    for lines in [r["optimised"].lines, r["baselines"]["nearest"].lines, r["baselines"]["proportional"].lines, []]:
        other = experiments.tail(experiments.unmet(lines, sites, *train, weighted=True), 0.9)[1]
        assert own <= other + 0.5  # the small distance tie-break may cost a fraction of a weighted person


def test_short_source_ships_proportionally_less(pf):
    _, a = pf.assessments()
    sites = experiments.demand_sites(a)
    src = next(x for x in sites if x.kind.value == "shelter" and (x.stock.value or 0) >= 20)
    dst = next(x for x in sites if x.location_id != src.location_id and x.kind.value == "street")
    from app.domain.models import AllocationLine
    line = [AllocationLine(source_id=src.location_id, destination_id=dst.location_id, quantity=10, distance_km=1)]
    demand = np.zeros((1, len(sites)))
    stock = np.array([[x.stock.value or 0 for x in sites]], dtype=float)
    stock[0, sites.index(src)] = 5  # half of what the plan sends
    demand[0, sites.index(dst)] = 10
    assert experiments.unmet(line, sites, demand, stock)[0] == 10 - 5 - (dst.stock.value or 0) or \
        experiments.unmet(line, sites, demand, stock)[0] == max(0, 10 - 5 - int(dst.stock.value or 0))


def test_experiment_needs_coordinator(pf, client):
    with pytest.raises(ForbiddenError):
        pf.experiment(Principal("v", Role.VIEWER))
    assert client.post("/v1/optimizations/experiment", headers=VIEWER).status_code == 403
    r = client.post("/v1/optimizations/experiment?samples=100", headers=COORD)
    assert r.status_code == 201 and r.json()["data"]["reproduce"]["test_samples"] == 100


# ------------------------------------------------------------------ demand evaluation
def _t(h):
    return datetime(2026, 12, 18, tzinfo=timezone.utc) + timedelta(hours=h)


def test_demand_evaluation_pairs_each_later_headcount_once():
    obs = [Observation(id=f"O{i}", location_id="T1", headcount=hc, observed_at=_t(h), reporter="r")
           for i, (h, hc) in enumerate([(0, 100), (10, 130), (30, 90), (200, 80)])]
    est = [DemandEstimate(id="E1", run_id=None, location_id="T1", estimated_at=_t(1), basis_observation_id="O0",
                          basis_observed_at=_t(0), low=93, base=110, high=132),
           DemandEstimate(id="E2", run_id=None, location_id="T1", estimated_at=_t(2), basis_observation_id="O0",
                          basis_observed_at=_t(0), low=93, base=110, high=132),
           DemandEstimate(id="E3", run_id=None, location_id="T1", estimated_at=_t(11), basis_observation_id="O1",
                          basis_observed_at=_t(10), low=121, base=143, high=172)]
    r = demand_eval.evaluate(est, obs, 48)
    assert r["pairs_found"] == 2 and r["status"] == "INSUFFICIENT_DATA"
    assert [p["estimate_id"] for p in r["recent_pairs"]] == ["E2", "E3"]  # latest estimate before each report
    assert r["metrics"]["mae"] == round((20 + 53) / 2, 2)
    assert r["metrics"]["band_coverage_pct"] == 50.0 and r["metrics"]["below_low_pct"] == 50.0
    assert r["baseline"]["mae_persistence"] == round((30 + 40) / 2, 2)  # O200 is beyond 48 h: unpaired


def test_demand_evaluation_end_to_end(pf):
    pf.set_scenario(C, "B")
    assert pf.demand_evaluation()["pairs_found"] == 0
    pf.robust_plan(C, [])
    est = pf.repo.list_demand_estimates()
    assert est and all(e.low <= e.base <= e.high for e in est)
    site = next(e for e in est if e.basis_observation_id)
    import time
    time.sleep(0.01)  # the report must come after the estimate
    pf.submit_observation(F, ObservationCreate(location_id=site.location_id, headcount=site.base + 5))
    r = pf.demand_evaluation()
    assert r["pairs_found"] == 1 and r["recent_pairs"][0]["actual"] == site.base + 5
    assert r["status"] == "INSUFFICIENT_DATA" and "not claimed" in r["note"]
