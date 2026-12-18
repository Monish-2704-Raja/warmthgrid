"""Engines 4 & 5 — Mathematical allocation optimiser and counterfactual baselines.

Decision variable  x[i,j] ∈ ℤ≥0 : blankets moved from source i to destination j.

    maximise   Σ_ij w_j·x_ij  −  λ Σ_ij c_ij·x_ij
    subject to Σ_j x_ij ≤ s_i                      (never exceed source inventory)
               Σ_i x_ij ≤ d_j                      (never exceed destination gap)
               Σ_i x_ij ≥ f_j                      (fairness floor)
               x_ij = 0  if c_ij > max_route_km    (reachability)
               x_ij ≥ 0, integer

w_j ∈ [1,5] is the severity weight derived from the priority score, c_ij the
estimated road distance (km), λ the distance weight. Because λ·max(c) < 1 ≤ w_j,
moving one more blanket always beats saving distance — coverage is
lexicographically prioritised, distance breaks ties.
f_j = ⌊φ · d_j · min(1, S/D)⌋ guarantees each reachable site at least a share φ
of its proportional allocation. Unverified sources are excluded unless a
coordinator approved them. Solved with HiGHS (scipy.optimize.milp). If the
model is infeasible it is re-solved without fairness floors; if the solver
fails entirely a deterministic priority-greedy heuristic is used.
The optimiser never calls the LLM.
"""
from __future__ import annotations

import hashlib
import json
import math
import time
from dataclasses import dataclass

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp

from app.domain.models import AllocationLine, Assessment, OperationalSettings, StrategyMetrics, StrategyResult
from app.engines.geo import road_km


@dataclass
class Node:
    id: str
    lat: float
    lon: float
    qty: int  # supply for sources, gap for destinations
    weight: float = 1.0


@dataclass
class Problem:
    sources: list[Node]
    dests: list[Node]
    dist: np.ndarray  # [n_s, n_d] km
    reachable: np.ndarray  # bool
    demand_sites: list[Assessment]  # every site with a known expected headcount (for metrics)
    total_supply: int
    excluded_sources: list[dict]
    excluded_destinations: list[dict]


def build_problem(assessments: list[Assessment], s: OperationalSettings) -> Problem:
    sources, dests, ex_s, ex_d = [], [], [], []
    for a in assessments:
        if a.surplus > 0:
            if a.supply_eligible:
                sources.append(Node(a.location_id, a.lat, a.lon, a.surplus))
            else:
                ex_s.append({"id": a.location_id, "name": a.name, "surplus": a.surplus, "reason": a.supply_block_reason})
        if a.gap_status == "UNKNOWN":
            reason = ("Headcount unknown — cannot estimate demand" if a.headcount.value is None
                      else "Blanket stock unknown — cannot estimate the gap")
            ex_d.append({"id": a.location_id, "name": a.name, "reason": reason})
        elif a.gap and a.gap > 0 and (a.lat is None or a.lon is None):
            ex_d.append({"id": a.location_id, "name": a.name, "reason": "No map position — distance unknown"})
        elif a.gap and a.gap > 0:
            dests.append(Node(a.location_id, a.lat, a.lon, a.gap, a.severity_weight))
    sources.sort(key=lambda n: n.id)
    dests.sort(key=lambda n: n.id)
    dist = np.array([[road_km(si.lat, si.lon, dj.lat, dj.lon, s.road_factor) for dj in dests] for si in sources]) \
        if sources and dests else np.zeros((len(sources), len(dests)))
    reachable = dist <= s.max_route_km
    demand_sites = [a for a in assessments if a.expected_people is not None and a.kind.value != "depot"]
    return Problem(sources, dests, dist, reachable, demand_sites, sum(n.qty for n in sources), ex_s, ex_d)


def _lines(p: Problem, x: np.ndarray) -> list[AllocationLine]:
    out = []
    for i, si in enumerate(p.sources):
        for j, dj in enumerate(p.dests):
            q = int(round(x[i, j]))
            if q > 0:
                out.append(AllocationLine(source_id=si.id, destination_id=dj.id, quantity=q, distance_km=float(p.dist[i, j])))
    return out


# ------------------------------------------------------------------ metrics
def evaluate(p: Problem, lines: list[AllocationLine], strategy: str, label: str) -> StrategyMetrics:
    received: dict[str, int] = {}
    for ln in lines:
        received[ln.destination_id] = received.get(ln.destination_id, 0) + ln.quantity
    expected_total = covered_total = shortage = 0
    ratios, w_cov, w_exp = [], 0.0, 0.0
    for a in p.demand_sites:
        exp = a.expected_people or 0
        base = exp - (a.gap or 0)
        cov = min(exp, base + received.get(a.location_id, 0))
        expected_total += exp
        covered_total += cov
        if cov < exp:
            shortage += 1
        if exp > 0:
            ratios.append(cov / exp)
            w_cov += a.severity_weight * cov
            w_exp += a.severity_weight * exp
    moved = sum(ln.quantity for ln in lines)
    r = np.array(ratios) if ratios else np.array([1.0])
    jain = float(r.sum() ** 2 / (len(r) * (r ** 2).sum())) if (r ** 2).sum() > 0 else 1.0
    return StrategyMetrics(
        strategy=strategy, label=label, people_expected=expected_total, people_covered=covered_total,
        people_uncovered=expected_total - covered_total, blankets_moved=moved,
        blanket_km=round(sum(ln.quantity * ln.distance_km for ln in lines), 1),
        route_km=round(sum(ln.distance_km for ln in lines), 1), routes=len(lines), shortage_locations=shortage,
        utilisation_pct=round(100 * moved / p.total_supply, 1) if p.total_supply else 0.0,
        fairness_jain=round(jain, 4), min_coverage_pct=round(100 * float(r.min()), 1),
        severity_weighted_coverage_pct=round(100 * w_cov / w_exp, 2) if w_exp else 100.0,
    )


# ------------------------------------------------------------------ baselines
def _fill_from_nearest(p: Problem, j: int, need: int, remaining: np.ndarray, x: np.ndarray) -> None:
    for i in np.argsort(p.dist[:, j], kind="stable"):
        if need <= 0:
            break
        if not p.reachable[i, j] or remaining[i] <= 0:
            continue
        q = int(min(need, remaining[i]))
        x[i, j] += q
        remaining[i] -= q
        need -= q


def nearest_source(p: Problem) -> np.ndarray:
    """Conventional practice: requests are served in the order they arrive (site id order),
    each from its nearest source with stock remaining."""
    x = np.zeros((len(p.sources), len(p.dests)))
    remaining = np.array([n.qty for n in p.sources], dtype=float)
    for j, dj in enumerate(p.dests):
        _fill_from_nearest(p, j, dj.qty, remaining, x)
    return x


def proportional(p: Problem) -> np.ndarray:
    """Every site receives the same share of its gap (largest-remainder rounding), filled from nearest stock."""
    x = np.zeros((len(p.sources), len(p.dests)))
    D = sum(d.qty for d in p.dests)
    if D == 0 or p.total_supply == 0:
        return x
    ratio = min(1.0, p.total_supply / D)
    raw = [d.qty * ratio for d in p.dests]
    tgt = [math.floor(v) for v in raw]
    left = min(p.total_supply, D) - sum(tgt)
    for j in sorted(range(len(raw)), key=lambda j: (-(raw[j] - tgt[j]), p.dests[j].id))[: max(0, left)]:
        tgt[j] += 1
    remaining = np.array([n.qty for n in p.sources], dtype=float)
    for j in range(len(p.dests)):
        _fill_from_nearest(p, j, tgt[j], remaining, x)
    return x


def greedy_priority(p: Problem) -> np.ndarray:
    """Deterministic fallback: highest severity weight first, nearest source first."""
    x = np.zeros((len(p.sources), len(p.dests)))
    remaining = np.array([n.qty for n in p.sources], dtype=float)
    for j in sorted(range(len(p.dests)), key=lambda j: (-p.dests[j].weight, p.dests[j].id)):
        _fill_from_nearest(p, j, p.dests[j].qty, remaining, x)
    return x


# ------------------------------------------------------------------ optimiser
def fairness_floors(p: Problem, phi: float) -> np.ndarray:
    D = sum(d.qty for d in p.dests)
    if D == 0:
        return np.zeros(0)
    ratio = min(1.0, p.total_supply / D)
    floors = np.array([math.floor(phi * d.qty * ratio) for d in p.dests], dtype=float)
    floors[~p.reachable.any(axis=0)] = 0  # unreachable sites cannot be guaranteed anything
    return floors


def solve_milp(p: Problem, s: OperationalSettings, with_fairness: bool = True):
    ns, nd = len(p.sources), len(p.dests)
    n = ns * nd
    w = np.array([d.weight for d in p.dests])
    c = (-np.tile(w, ns) + s.distance_weight * p.dist.reshape(-1))  # minimise the negative objective
    A_sup = np.zeros((ns, n))
    A_dem = np.zeros((nd, n))
    for i in range(ns):
        A_sup[i, i * nd:(i + 1) * nd] = 1
    for j in range(nd):
        A_dem[j, j::nd] = 1
    sup = np.array([x.qty for x in p.sources], dtype=float)
    dem = np.array([x.qty for x in p.dests], dtype=float)
    floors = fairness_floors(p, s.fairness_floor) if with_fairness else np.zeros(nd)
    constraints = [LinearConstraint(A_sup, -np.inf, sup), LinearConstraint(A_dem, floors, dem)]
    ub = np.where(p.reachable.reshape(-1), np.inf, 0.0)
    res = milp(c, constraints=constraints, bounds=Bounds(np.zeros(n), ub), integrality=np.ones(n),
               options={"time_limit": 10.0})
    return res, floors


def optimise(p: Problem, s: OperationalSettings) -> tuple[np.ndarray, str, str, bool, str | None, np.ndarray]:
    """Returns (x, solver, status, fallback_used, fallback_reason, floors)."""
    ns, nd = len(p.sources), len(p.dests)
    if ns == 0 or nd == 0:
        return np.zeros((ns, nd)), "none", "trivial (no eligible sources or no shortages)", False, None, np.zeros(nd)
    try:
        res, floors = solve_milp(p, s, True)
        if res.status == 0:
            return res.x.reshape(ns, nd), "HiGHS MILP (scipy.optimize.milp)", "optimal", False, None, floors
        res2, _ = solve_milp(p, s, False)
        if res2.status == 0:
            return (res2.x.reshape(ns, nd), "HiGHS MILP (scipy.optimize.milp)", "optimal without fairness floors",
                    True, f"Fairness floors infeasible ({res.message}); re-solved without them", np.zeros(nd))
        reason = f"Solver status {res2.status}: {res2.message}"
    except Exception as exc:  # noqa: BLE001 — any solver failure must degrade, not crash
        reason = f"Solver error: {exc}"
    return greedy_priority(p), "deterministic priority-greedy", "fallback", True, reason, np.zeros(nd)


def verify(p: Problem, x: np.ndarray) -> list[str]:
    """Independent post-solve checks of every hard constraint."""
    errs = []
    if (x < -1e-6).any():
        errs.append("negative allocation")
    for i, si in enumerate(p.sources):
        if x[i].sum() > si.qty + 1e-6:
            errs.append(f"source {si.id} over-allocated")
    for j, dj in enumerate(p.dests):
        if x[:, j].sum() > dj.qty + 1e-6:
            errs.append(f"destination {dj.id} over-supplied")
    if (x[~p.reachable] > 1e-6).any():
        errs.append("unreachable route used")
    return errs


def run_all(assessments: list[Assessment], s: OperationalSettings) -> dict:
    t0 = time.perf_counter()
    p = build_problem(assessments, s)
    x, solver, status, fb, fb_reason, floors = optimise(p, s)
    x = np.rint(x)
    errs = verify(p, x)
    if errs:  # should never happen; fall back rather than emit an invalid plan
        x, solver, status, fb, fb_reason = greedy_priority(p), "deterministic priority-greedy", "fallback", True, \
            "Post-solve verification failed: " + "; ".join(errs)
    runtime = (time.perf_counter() - t0) * 1000
    opt_lines = _lines(p, x)
    near_lines = _lines(p, nearest_source(p))
    prop_lines = _lines(p, proportional(p))
    digest = hashlib.sha256(json.dumps(
        {"s": [(n.id, n.qty) for n in p.sources], "d": [(n.id, n.qty, n.weight) for n in p.dests],
         "cfg": s.model_dump(mode="json")}, sort_keys=True).encode()).hexdigest()[:16]
    formulation = {
        "objective": "maximise Σ w_j·x_ij − λ·Σ c_ij·x_ij",
        "constraints": [
            "Σ_j x_ij ≤ s_i  (source inventory)", "Σ_i x_ij ≤ d_j  (destination gap)",
            "Σ_i x_ij ≥ f_j = ⌊φ·d_j·min(1,S/D)⌋  (fairness floor)", "x_ij = 0 if c_ij > max_route_km",
            "x_ij ≥ 0, integer",
        ],
        "parameters": {
            "lambda_distance_weight": s.distance_weight, "phi_fairness_floor": s.fairness_floor,
            "max_route_km": s.max_route_km, "road_factor": s.road_factor,
            "S_total_supply": p.total_supply, "D_total_demand": int(sum(d.qty for d in p.dests)),
        },
        "variables": len(p.sources) * len(p.dests),
        "sources": [{"id": n.id, "s_i": n.qty} for n in p.sources],
        "destinations": [{"id": n.id, "d_j": n.qty, "w_j": n.weight, "f_j": int(floors[j]) if len(floors) else 0}
                         for j, n in enumerate(p.dests)],
        "distance_matrix_km": {si.id: {dj.id: float(p.dist[i, j]) for j, dj in enumerate(p.dests)}
                               for i, si in enumerate(p.sources)},
    }
    return {
        "solver": solver, "solver_status": status, "fallback_used": fb, "fallback_reason": fb_reason,
        "runtime_ms": round(runtime, 1), "formulation": formulation, "inputs_digest": digest,
        "optimised": StrategyResult(metrics=evaluate(p, opt_lines, "optimised", "WarmthGrid optimised"), lines=opt_lines),
        "baselines": {
            "nearest": StrategyResult(metrics=evaluate(p, near_lines, "nearest", "Nearest-source"), lines=near_lines),
            "proportional": StrategyResult(metrics=evaluate(p, prop_lines, "proportional", "Proportional"), lines=prop_lines),
        },
        "excluded_sources": p.excluded_sources, "excluded_destinations": p.excluded_destinations,
        "total_supply": p.total_supply, "total_demand": int(sum(d.qty for d in p.dests)),
    }
