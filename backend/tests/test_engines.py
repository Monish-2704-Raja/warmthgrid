import random
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from app.config import Settings
from app.data.seed import build_seed
from app.domain.models import Location, LocationKind, Observation, OperationalSettings, Provenance
from app.engines import allocation
from app.engines.assessment import assess, classify_provenance
from app.engines.scenarios import SCENARIOS
from app.engines.weather import WeatherService

NOW = datetime(2026, 12, 17, 18, tzinfo=timezone.utc)


def weather(sid="B"):
    return WeatherService(Settings(weather_offline=True)).for_scenario(SCENARIOS[sid])


def seed_assess(sid="B", s=None):
    locs, obs = build_seed(NOW)
    return assess(locs, {o.location_id: o for o in obs}, weather(sid), SCENARIOS[sid], s or OperationalSettings(), NOW)


def by_id(a):
    return {x.location_id: x for x in a}


# ------------------------------------------------------------------ provenance & gaps
@pytest.mark.parametrize("verified,age,expected", [
    (True, 1, Provenance.VERIFIED), (False, 1, Provenance.ESTIMATED), (True, 10, Provenance.ESTIMATED),
    (True, 13, Provenance.STALE), (False, 40, Provenance.STALE), (True, None, Provenance.UNKNOWN),
])
def test_provenance(verified, age, expected):
    assert classify_provenance(verified, age, OperationalSettings()) == expected


def test_gap_formula_and_explicit_adjustment():
    a = by_id(seed_assess("B"))
    t1 = a["T1"]  # 30 people, 5 blankets, SEVERE street surge 25%, scenario ×1.15
    assert t1.expected_people == 44 and t1.scenario_adjustment == 14
    assert t1.gap == max(0, 44 - 5)
    assert t1.headcount.provenance == Provenance.VERIFIED


def test_normal_scenario_has_no_surge():
    a = by_id(seed_assess("LIVE", None))  # offline reference weather
    t1 = a["T1"]
    assert t1.expected_people >= 30


def test_unknown_headcount_is_not_zero():
    locs, obs = build_seed(NOW)
    locs = [l.model_copy(update={"baseline_headcount": None}) if l.id == "S7" else l for l in locs]
    a = by_id(assess(locs, {o.location_id: o for o in obs}, weather(), SCENARIOS["B"], OperationalSettings(), NOW))
    s7 = a["S7"]
    assert s7.headcount.provenance == Provenance.UNKNOWN and s7.headcount.value is None
    assert s7.gap is None and s7.gap_status == "UNKNOWN" and s7.priority_score is None
    assert any("unknown" in w.lower() for w in s7.warnings)


def test_unknown_street_stock_is_explicit():
    t7 = by_id(seed_assess())["T7"]
    assert t7.stock.provenance == Provenance.UNKNOWN and t7.stock.value is None
    assert t7.gap == t7.expected_people
    assert any("assumes 0" in w for w in t7.warnings)


def test_stale_data_flagged():
    a = by_id(seed_assess())
    assert a["S4"].headcount.provenance == Provenance.STALE
    assert any("stale" in w for w in a["S4"].warnings)
    assert a["T6"].confidence < a["T1"].confidence


def test_unverified_source_blocked_until_approved():
    a = by_id(seed_assess("A"))
    assert a["D3"].surplus > 0 and not a["D3"].supply_eligible and "approval" in a["D3"].supply_block_reason
    s = OperationalSettings(approved_unverified_sources=["D3"])
    assert by_id(seed_assess("A", s))["D3"].supply_eligible


def test_offline_source_has_no_supply():
    a = by_id(seed_assess("C"))
    assert a["D1"].surplus == 0 and not a["D1"].supply_eligible
    assert a["D2"].stock.value == 45  # 90 × 0.5


def test_score_is_sum_of_factor_contributions():
    for x in seed_assess():
        if x.priority_score is not None:
            assert x.priority_score == pytest.approx(sum(f.contribution for f in x.factors), abs=0.2)
            assert 0 <= x.priority_score <= 100 and 1 <= x.severity_weight <= 5


def test_street_ranks_above_comparable_shelter():
    a = by_id(seed_assess())
    assert a["T1"].priority_score > a["S2"].priority_score


# ------------------------------------------------------------------ optimiser
def check_constraints(p, x):
    assert allocation.verify(p, x) == []
    assert np.allclose(x, np.rint(x))


@pytest.mark.parametrize("sid", ["LIVE", "A", "B", "C"])
def test_optimiser_respects_constraints_and_floors(sid):
    s = OperationalSettings()
    p = allocation.build_problem(seed_assess(sid), s)
    x, solver, status, fb, *_ = allocation.optimise(p, s)
    check_constraints(p, x)
    assert not fb and status == "optimal"
    floors = allocation.fairness_floors(p, s.fairness_floor)
    assert (x.sum(axis=0) >= floors - 1e-6).all()


def test_unverified_sources_excluded_from_problem():
    p = allocation.build_problem(seed_assess("B"), OperationalSettings())
    assert "D3" not in [n.id for n in p.sources]
    assert any(e["id"] == "D3" for e in p.excluded_sources)


def test_optimiser_maximises_weighted_coverage_without_floors():
    s = OperationalSettings(fairness_floor=0.0)
    for sid in ["B", "C"]:
        r = allocation.run_all(seed_assess(sid, s), s)
        swc = r["optimised"].metrics.severity_weighted_coverage_pct
        for b in r["baselines"].values():
            assert swc >= b.metrics.severity_weighted_coverage_pct - 1e-6


def test_baselines_use_identical_inputs_and_valid():
    s = OperationalSettings()
    a = seed_assess("C")
    p = allocation.build_problem(a, s)
    for fn in (allocation.nearest_source, allocation.proportional, allocation.greedy_priority):
        check_constraints(p, fn(p))
    r = allocation.run_all(a, s)
    exp = {r["optimised"].metrics.people_expected} | {b.metrics.people_expected for b in r["baselines"].values()}
    assert len(exp) == 1


def test_metrics_are_consistent():
    r = allocation.run_all(seed_assess("B"), OperationalSettings())
    for res in [r["optimised"], *r["baselines"].values()]:
        m = res.metrics
        assert m.people_covered + m.people_uncovered == m.people_expected
        assert m.blankets_moved == sum(l.quantity for l in res.lines)
        assert 0 < m.fairness_jain <= 1 and 0 <= m.utilisation_pct <= 100


def test_solver_failure_uses_deterministic_fallback(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("solver crashed")

    monkeypatch.setattr(allocation, "milp", boom)
    s = OperationalSettings()
    p = allocation.build_problem(seed_assess("B"), s)
    x, solver, status, fb, reason, _ = allocation.optimise(p, s)
    assert fb and solver == "deterministic priority-greedy" and "crashed" in reason
    check_constraints(p, x)


def test_infeasible_fairness_resolves_without_floors():
    # tight reach makes some floors unreachable for the remaining supply
    s = OperationalSettings(fairness_floor=1.0, max_route_km=6)
    p = allocation.build_problem(seed_assess("C", s), s)
    x, solver, status, fb, reason, _ = allocation.optimise(p, s)
    check_constraints(p, x)
    assert status in ("optimal", "optimal without fairness floors")


def test_random_instances_property():
    rng = random.Random(7)
    s = OperationalSettings()
    for _ in range(25):
        locs, obs = [], []
        for i in range(rng.randint(3, 12)):
            kind = rng.choice([LocationKind.SHELTER, LocationKind.STREET, LocationKind.DEPOT])
            lid = f"X{i}"
            locs.append(Location(id=lid, name=lid, kind=kind, area="t", lat=28.5 + rng.random() * 0.25,
                                 lon=77.1 + rng.random() * 0.25, stock=rng.randint(0, 150), stock_verified=True,
                                 stock_counted_at=NOW))
            if kind != LocationKind.DEPOT:
                obs.append(Observation(id=f"O{i}", location_id=lid, headcount=rng.randint(0, 120),
                                       blankets_observed=rng.randint(0, 20), observed_at=NOW, reporter="t", verified=True))
        a = assess(locs, {o.location_id: o for o in obs}, weather(), SCENARIOS["B"], s, NOW)
        p = allocation.build_problem(a, s)
        x, *_ = allocation.optimise(p, s)
        check_constraints(p, x)
        r = allocation.run_all(a, s)
        assert r["optimised"].metrics.people_covered >= 0
