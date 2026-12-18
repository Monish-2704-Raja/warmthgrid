"""Multi-resource allocation MILP (HiGHS via scipy.optimize.milp) with staged (lexicographic) objectives.

Decision variable  x[i,j,r] ∈ ℤ≥0 : items of resource r moved from source site i to destination site j.
A variable exists only when i holds eligible surplus of r, j has a net shortage of r and the estimated road distance is
within ``max_route_km``. Resources never substitute: supply and demand are indexed by r.

Hard constraints
    Σ_j x[i,j,r] ≤ s[i,r]                          source surplus of r (verified, fresh, reserve kept, not reserved)
    Σ_i x[i,j,r] ≤ d[j,r]                          destination net shortage of r
    Σ_r ℓ_r · x[i,j,r] ≤ V                         one vehicle trip per route, in load units (ℓ_r blanket-equivalents)
    Σ_{j,r} ℓ_r · x[i,j,r] ≤ C                     dispatch capacity per source per planning cycle (load units)
    Σ_{i,r} ℓ_r · x[i,j,r] ≤ K_j                   free storage at destination j, only where its capacity was entered
    Σ_i x[i,j,r] ≥ f[j,r] = ⌊φ·d[j,r]·min(1, S_r/D_r)⌋   fairness floor (reachable destinations only)
Stages (each fixes the previous optimum)
    1. maximise Σ w[j,r]·x  — w = site severity weight (1–5) × 2 for a CRITICAL shortage of r
    2. minimise Σ ℓ_r·c_ij·x (load-km)
    3. minimise Σ y_ij (routes used; x ≤ M·y) — avoids fragmenting dispatches
If the floors make stage 1 infeasible, a stage 0 finds the largest t ≤ 1 for which floors t·f are feasible; every
reduced floor is reported. A failed solve falls back to a labelled priority-greedy heuristic that is never called optimal.
"""
from __future__ import annotations

import hashlib
import json
import math
import time
from dataclasses import dataclass, field

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import lil_matrix

from app.domain.models import OperationalSettings
from app.domain.resources import MultiAllocationLine, MultiStrategyResult, ResourceMetrics, ResourceRequirement
from app.engines.geo import road_km
from app.engines.resources import CATALOGUE_BY_ID

TIME_LIMIT = 10.0


@dataclass
class Var:
    i: str  # source location
    j: str  # destination location
    r: str
    dist: float
    load: float  # load units per item


@dataclass
class MProblem:
    vars: list[Var]
    supply: dict[tuple[str, str], int]  # (loc, r)
    demand: dict[tuple[str, str], int]
    weight: dict[tuple[str, str], float]
    state: dict[tuple[str, str], str]
    names: dict[str, str]
    coords: dict[str, tuple[float, float]]
    resources: list[str]
    excluded_sources: list[dict]
    excluded_destinations: list[dict]
    unreachable: list[dict]
    dest_free: dict[str, float] = field(default_factory=dict)  # free storage (load units); absent = unconstrained


def build(reqs: list[ResourceRequirement], coords: dict[str, tuple[float | None, float | None]],
          severity_weight: dict[str, float], s: OperationalSettings, resources: list[str],
          dest_free: dict[str, float] | None = None) -> MProblem:
    supply, demand, weight, state, names = {}, {}, {}, {}, {}
    ex_s, ex_d = [], []
    for q in reqs:
        if q.resource_id not in resources:
            continue
        names[q.location_id] = q.location_name
        key = (q.location_id, q.resource_id)
        state[key] = q.state
        if q.surplus > 0:
            if q.surplus_eligible:
                supply[key] = q.surplus
            else:
                ex_s.append({"id": q.location_id, "name": q.location_name, "resource": q.resource_id,
                             "surplus": q.surplus, "reason": q.surplus_block_reason})
        if q.state == "UNKNOWN":
            if q.kind != "depot":
                ex_d.append({"id": q.location_id, "name": q.location_name, "resource": q.resource_id,
                             "reason": q.explanation.split(".")[0]})
            continue
        if q.net_shortage and q.net_shortage > 0:
            lat, lon = coords.get(q.location_id, (None, None))
            if lat is None or lon is None:
                ex_d.append({"id": q.location_id, "name": q.location_name, "resource": q.resource_id,
                             "reason": "No map position — distance unknown"})
                continue
            demand[key] = q.net_shortage
            weight[key] = severity_weight.get(q.location_id, 1.0) * (2.0 if q.state == "CRITICAL_SHORTAGE" else 1.0)
    vars_: list[Var] = []
    unreachable = []
    for (j, r), d in sorted(demand.items()):
        reach = 0
        for (i, r2), _ in sorted(supply.items()):
            if r2 != r or i == j:
                continue
            (la1, lo1), (la2, lo2) = coords[i], coords[j]
            km = road_km(la1, lo1, la2, lo2, s.road_factor)
            if km <= s.max_route_km:
                vars_.append(Var(i, j, r, km, CATALOGUE_BY_ID[r].load_units))
                reach += 1
        if reach == 0:
            unreachable.append({"id": j, "resource": r, "reason": "no eligible source of this resource within range"})
    return MProblem(vars_, supply, demand, weight, state, names, {k: v for k, v in coords.items() if v[0] is not None},
                    resources, ex_s, ex_d, unreachable,
                    {j: max(0.0, f) for j, f in (dest_free or {}).items() if j in {k[0] for k in demand}})


def floors(p: MProblem, phi: float) -> dict[tuple[str, str], int]:
    out = {}
    reachable = {(v.j, v.r) for v in p.vars}
    for r in p.resources:
        S = sum(q for (i, rr), q in p.supply.items() if rr == r)
        D = sum(q for (j, rr), q in p.demand.items() if rr == r)
        if D == 0:
            continue
        ratio = min(1.0, S / D)
        for (j, rr), d in p.demand.items():
            if rr == r:
                out[(j, r)] = math.floor(phi * d * ratio) if (j, r) in reachable else 0
    return out


# ------------------------------------------------------------------ MILP stages
def _base_constraints(p: MProblem, s: OperationalSettings, floor_vals: dict, scale: float | None = None):
    n = len(p.vars)
    rows: list[tuple[np.ndarray | lil_matrix, np.ndarray, np.ndarray]] = []
    groups: dict[str, dict] = {"sup": {}, "dem": {}, "route": {}, "src": {}, "dst": {}}
    for k, v in enumerate(p.vars):
        groups["sup"].setdefault((v.i, v.r), []).append(k)
        groups["dem"].setdefault((v.j, v.r), []).append(k)
        groups["route"].setdefault((v.i, v.j), []).append(k)
        groups["src"].setdefault(v.i, []).append(k)
        if v.j in p.dest_free:
            groups["dst"].setdefault(v.j, []).append(k)
    cons = []

    def add(group: dict, coef, lo_fn, hi_fn):
        keys = list(group)
        if not keys:
            return
        A = lil_matrix((len(keys), n))
        lo, hi = np.zeros(len(keys)), np.zeros(len(keys))
        for row, key in enumerate(keys):
            for k in group[key]:
                A[row, k] = coef(k)
            lo[row], hi[row] = lo_fn(key), hi_fn(key)
        cons.append(LinearConstraint(A.tocsr(), lo, hi))

    add(groups["sup"], lambda k: 1.0, lambda key: -np.inf, lambda key: p.supply[key])
    if scale is None:
        add(groups["dem"], lambda k: 1.0, lambda key: floor_vals.get(key, 0), lambda key: p.demand[key])
    else:
        add(groups["dem"], lambda k: 1.0, lambda key: math.floor(scale * floor_vals.get(key, 0)),
            lambda key: p.demand[key])
    add(groups["route"], lambda k: p.vars[k].load, lambda key: -np.inf, lambda key: s.vehicle_capacity_units)
    add(groups["src"], lambda k: p.vars[k].load, lambda key: -np.inf, lambda key: s.source_dispatch_capacity_units)
    add(groups["dst"], lambda k: p.vars[k].load, lambda key: -np.inf, lambda key: p.dest_free[key])
    return cons, groups


def _ub(p: MProblem) -> np.ndarray:
    return np.array([min(p.supply[(v.i, v.r)], p.demand[(v.j, v.r)]) for v in p.vars], dtype=float)


def _fairness_scale(p: MProblem, s: OperationalSettings, fl: dict) -> float:
    """Largest t in [0,1] such that floors t·f are feasible (continuous relaxation of t, integer x)."""
    n = len(p.vars)
    cons, groups = _base_constraints(p, s, {}, None)
    keys = [k for k in groups["dem"] if fl.get(k, 0) > 0]
    if not keys:
        return 1.0
    A = lil_matrix((len(keys), n + 1))
    for row, key in enumerate(keys):
        for k in groups["dem"][key]:
            A[row, k] = 1.0
        A[row, n] = -fl[key]
    cons = [LinearConstraint(_pad(c.A, 1), c.lb, c.ub) for c in cons] + [LinearConstraint(A.tocsr(), 0, np.inf)]
    c = np.zeros(n + 1)
    c[n] = -1.0
    res = milp(c, constraints=cons, bounds=Bounds(np.zeros(n + 1), np.append(_ub(p), 1.0)),
               integrality=np.append(np.ones(n), 0), options={"time_limit": TIME_LIMIT})
    return float(res.x[n]) if res.status == 0 else 0.0


def _pad(A, extra: int):
    from scipy.sparse import csr_matrix, hstack
    return hstack([csr_matrix(A), csr_matrix((A.shape[0], extra))]).tocsr()


def solve(p: MProblem, s: OperationalSettings) -> dict:
    n = len(p.vars)
    fl = floors(p, s.fairness_floor)
    stages: list[dict] = []
    relaxed: list[dict] = []
    if n == 0:
        return {"x": np.zeros(0), "status": "trivial (no eligible source–destination pair)", "stages": stages,
                "relaxed": relaxed, "floors": fl, "fallback": False, "fallback_reason": None, "optimal": True}
    w = np.array([p.weight[(v.j, v.r)] for v in p.vars])
    ub = _ub(p)
    bounds = Bounds(np.zeros(n), ub)
    integ = np.ones(n)
    cons, _ = _base_constraints(p, s, fl)
    t0 = time.perf_counter()
    r1 = milp(-w, constraints=cons, bounds=bounds, integrality=integ, options={"time_limit": TIME_LIMIT})
    stages.append({"stage": 1, "objective": "maximise severity-weighted fulfilment", "status": r1.message,
                   "optimal": r1.status == 0, "ms": round((time.perf_counter() - t0) * 1000, 1)})
    used_floors = fl
    if r1.status == 2 or (r1.status != 0 and r1.x is None):  # infeasible: scale the floors down explicitly
        t = _fairness_scale(p, s, fl)
        used_floors = {k: math.floor(t * v) for k, v in fl.items()}
        relaxed = [{"destination": k[0], "resource": k[1], "floor": v, "relaxed_to": used_floors[k],
                    "reason": f"Floors at φ={s.fairness_floor:g} are jointly infeasible under supply, reach and "
                              f"transport capacity; the largest feasible share is {t:.0%} of each floor."}
                   for k, v in fl.items() if used_floors[k] < v]
        cons, _ = _base_constraints(p, s, used_floors)
        r1 = milp(-w, constraints=cons, bounds=bounds, integrality=integ, options={"time_limit": TIME_LIMIT})
        stages.append({"stage": "1b", "objective": "stage 1 with relaxed fairness floors", "status": r1.message,
                       "optimal": r1.status == 0})
    if r1.x is None:
        return {"x": None, "status": "failed", "stages": stages, "relaxed": relaxed, "floors": used_floors,
                "fallback": True, "fallback_reason": f"Stage 1 did not solve: {r1.message}", "optimal": False}
    x, all_opt = r1.x, r1.status == 0
    z1 = float(w @ r1.x)
    # stage 2: min load-km with fulfilment fixed
    cost = np.array([v.load * v.dist for v in p.vars])
    c2 = cons + [LinearConstraint(w.reshape(1, -1), z1 - 1e-6 * max(1.0, abs(z1)), np.inf)]
    t0 = time.perf_counter()
    r2 = milp(cost, constraints=c2, bounds=bounds, integrality=integ, options={"time_limit": TIME_LIMIT})
    stages.append({"stage": 2, "objective": "minimise load-km at the stage-1 fulfilment", "status": r2.message,
                   "optimal": r2.status == 0, "ms": round((time.perf_counter() - t0) * 1000, 1)})
    if r2.x is not None:
        x, all_opt = r2.x, all_opt and r2.status == 0
        z2 = float(cost @ r2.x)
        # stage 3: fewest routes at the stage-1 fulfilment and stage-2 load-km
        routes = sorted({(v.i, v.j) for v in p.vars})
        ridx = {rt: k for k, rt in enumerate(routes)}
        m = len(routes)
        link = lil_matrix((n, n + m))
        for k, v in enumerate(p.vars):
            link[k, k] = 1.0
            link[k, n + ridx[(v.i, v.j)]] = -ub[k]
        c3 = [LinearConstraint(_pad(c.A, m), c.lb, c.ub) for c in c2]
        c3.append(LinearConstraint(np.append(cost, np.zeros(m)).reshape(1, -1), -np.inf, z2 * (1 + 1e-6) + 1e-6))
        c3.append(LinearConstraint(link.tocsr(), -np.inf, 0))
        obj3 = np.append(np.zeros(n), np.ones(m))
        t0 = time.perf_counter()
        r3 = milp(obj3, constraints=c3, bounds=Bounds(np.zeros(n + m), np.append(ub, np.ones(m))),
                  integrality=np.ones(n + m), options={"time_limit": TIME_LIMIT})
        ok3 = r3.status == 0
        stages.append({"stage": 3, "objective": "minimise routes used at stages 1–2 optimum", "status": r3.message,
                       "optimal": ok3, "ms": round((time.perf_counter() - t0) * 1000, 1)})
        if r3.x is not None:
            x = r3.x[:n]
            all_opt = all_opt and ok3
        else:
            stages[-1]["note"] = "stage 3 not solved; stage-2 solution kept"
            all_opt = False
    status = "optimal" if all_opt else "feasible (not proven optimal at every stage)"
    if relaxed:
        status += "; fairness floors relaxed"
    return {"x": np.rint(x), "status": status, "stages": stages, "relaxed": relaxed, "floors": used_floors,
            "fallback": False, "fallback_reason": None, "optimal": all_opt}


# ------------------------------------------------------------------ heuristics (baselines and fallback)
def _fill(p: MProblem, s: OperationalSettings, order: list[tuple[str, str]], targets: dict, x: np.ndarray) -> None:
    left = dict(p.supply)
    route_load: dict[tuple[str, str], float] = {}
    src_load: dict[str, float] = {}
    dst_load: dict[str, float] = {}
    by_dest: dict[tuple[str, str], list[int]] = {}
    for k, v in enumerate(p.vars):
        by_dest.setdefault((v.j, v.r), []).append(k)
    for key in order:
        need = targets.get(key, 0)
        for k in sorted(by_dest.get(key, []), key=lambda k: (p.vars[k].dist, p.vars[k].i)):
            if need <= 0:
                break
            v = p.vars[k]
            cap_r = (s.vehicle_capacity_units - route_load.get((v.i, v.j), 0.0)) / v.load
            cap_s = (s.source_dispatch_capacity_units - src_load.get(v.i, 0.0)) / v.load
            cap_d = (p.dest_free[v.j] - dst_load.get(v.j, 0.0)) / v.load if v.j in p.dest_free else math.inf
            q = int(max(0, min(need, left.get((v.i, v.r), 0), math.floor(cap_r + 1e-9), math.floor(cap_s + 1e-9),
                               math.floor(cap_d + 1e-9) if cap_d != math.inf else need)))
            if q <= 0:
                continue
            x[k] += q
            left[(v.i, v.r)] -= q
            route_load[(v.i, v.j)] = route_load.get((v.i, v.j), 0.0) + q * v.load
            src_load[v.i] = src_load.get(v.i, 0.0) + q * v.load
            dst_load[v.j] = dst_load.get(v.j, 0.0) + q * v.load
            need -= q


def nearest(p: MProblem, s: OperationalSettings) -> np.ndarray:
    """Requests served in site-id order per resource, each from its nearest source with stock and capacity left."""
    x = np.zeros(len(p.vars))
    order = [k for r in p.resources for k in sorted(p.demand) if k[1] == r]
    _fill(p, s, order, p.demand, x)
    return x


def proportional(p: MProblem, s: OperationalSettings) -> np.ndarray:
    """Each site gets the same share of its shortage per resource (largest remainder), filled from nearest stock."""
    targets: dict = {}
    for r in p.resources:
        keys = sorted(k for k in p.demand if k[1] == r)
        D = sum(p.demand[k] for k in keys)
        S = sum(q for (i, rr), q in p.supply.items() if rr == r)
        if not D or not S:
            continue
        ratio = min(1.0, S / D)
        raw = {k: p.demand[k] * ratio for k in keys}
        tgt = {k: math.floor(v) for k, v in raw.items()}
        left = min(S, D) - sum(tgt.values())
        for k in sorted(keys, key=lambda k: (-(raw[k] - tgt[k]), k))[:max(0, left)]:
            tgt[k] += 1
        targets.update(tgt)
    x = np.zeros(len(p.vars))
    _fill(p, s, [k for r in p.resources for k in sorted(targets) if k[1] == r], targets, x)
    return x


def greedy(p: MProblem, s: OperationalSettings) -> np.ndarray:
    x = np.zeros(len(p.vars))
    _fill(p, s, sorted(p.demand, key=lambda k: (-p.weight[k], k)), p.demand, x)
    return x


# ------------------------------------------------------------------ verification and reporting
def verify(p: MProblem, s: OperationalSettings, x: np.ndarray) -> list[str]:
    errs = []
    if (x < -1e-6).any():
        errs.append("negative quantity")
    if not np.allclose(x, np.rint(x)):
        errs.append("non-integer quantity")
    agg: dict = {}
    for k, v in enumerate(p.vars):
        q = x[k]
        for key, add in (((("s", v.i, v.r)), q), (("d", v.j, v.r), q), (("route", v.i, v.j), q * v.load),
                         (("src", v.i), q * v.load), (("dst", v.j), q * v.load)):
            agg[key] = agg.get(key, 0.0) + add
        if v.dist > s.max_route_km and q > 0:
            errs.append(f"unreachable route {v.i}->{v.j}")
    for key, q in agg.items():
        if key[0] == "s" and q > p.supply[(key[1], key[2])] + 1e-6:
            errs.append(f"source {key[1]} over-allocated for {key[2]}")
        if key[0] == "d" and q > p.demand[(key[1], key[2])] + 1e-6:
            errs.append(f"destination {key[1]} over-supplied with {key[2]}")
        if key[0] == "route" and q > s.vehicle_capacity_units + 1e-6:
            errs.append(f"route {key[1]}->{key[2]} exceeds vehicle capacity")
        if key[0] == "src" and q > s.source_dispatch_capacity_units + 1e-6:
            errs.append(f"source {key[1]} exceeds dispatch capacity")
        if key[0] == "dst" and key[1] in p.dest_free and q > p.dest_free[key[1]] + 1e-6:
            errs.append(f"destination {key[1]} exceeds its free storage")
    return errs


def _lines(p: MProblem, s: OperationalSettings, x: np.ndarray, fl: dict, solver_status: str) -> list[MultiAllocationLine]:
    got: dict = {}
    for k, v in enumerate(p.vars):
        got[(v.j, v.r)] = got.get((v.j, v.r), 0) + int(x[k])
    used_s: dict = {}
    for k, v in enumerate(p.vars):
        used_s[(v.i, v.r)] = used_s.get((v.i, v.r), 0) + int(x[k])
    nearest_d: dict = {}
    for v in p.vars:
        nearest_d[(v.j, v.r)] = min(nearest_d.get((v.j, v.r), 1e9), v.dist)
    out = []
    for k, v in enumerate(p.vars):
        q = int(x[k])
        if q <= 0:
            continue
        res = CATALOGUE_BY_ID[v.r]
        d = p.demand[(v.j, v.r)]
        st = p.state.get((v.j, v.r), "")
        f = fl.get((v.j, v.r), 0)
        fair = (f"fairness floor {f} met ({got[(v.j, v.r)]} allocated)" if f and got[(v.j, v.r)] >= f
                else f"fairness floor {f}" if f else "no fairness floor (proportional share rounds to 0)")
        why = (f"{p.names.get(v.j, v.j)} is short {d} {res.name.lower()} ({st.replace('_', ' ').lower()}); "
               f"{p.names.get(v.i, v.i)} holds verified surplus. {v.dist} km est. road distance"
               + (" — the nearest eligible source." if v.dist <= nearest_d[(v.j, v.r)] + 1e-9
                  else f"; a nearer source (min {nearest_d[(v.j, v.r)]} km) had less stock or capacity left."))
        comp = None
        if got[(v.j, v.r)] < d:
            limit = ("total surplus of this resource ran out"
                     if sum(used_s.get((i, v.r), 0) for (i, r2) in p.supply if r2 == v.r) >=
                     sum(q2 for (i, r2), q2 in p.supply.items() if r2 == v.r)
                     else "transport capacity, reach or higher-priority sites limited it")
            comp = f"Covers {got[(v.j, v.r)]} of {d}; {d - got[(v.j, v.r)]} still unmet — {limit}."
        out.append(MultiAllocationLine(source_id=v.i, destination_id=v.j, resource_id=v.r, quantity=q,
                                       distance_km=round(v.dist, 2), load_units=round(q * v.load, 2),
                                       demand_addressed=d, priority=st, fairness=fair,
                                       reason=f"[{solver_status}] " + why, compromise=comp))
    return out


def metrics(p: MProblem, s: OperationalSettings, x: np.ndarray, strategy: str, label: str,
            reqs: list[ResourceRequirement], fl: dict, solver_status: str) -> MultiStrategyResult:
    lines = _lines(p, s, x, fl, solver_status)
    rem = {q.location_id + "|" + q.resource_id: q.remaining_requirement or 0 for q in reqs}
    by_r = []
    for r in p.resources:
        dk = [k for k in p.demand if k[1] == r]
        D = sum(p.demand[k] for k in dk)
        S = sum(q for (i, rr), q in p.supply.items() if rr == r)
        rl = [ln for ln in lines if ln.resource_id == r]
        got: dict = {}
        for ln in rl:
            got[ln.destination_id] = got.get(ln.destination_id, 0) + ln.quantity
        F = sum(got.values())
        ratios = [min(1.0, got.get(j, 0) / p.demand[(j, r)]) for (j, _) in dk if p.demand[(j, r)]]
        arr = np.array(ratios) if ratios else np.array([1.0])
        jain = float(arr.sum() ** 2 / (len(arr) * (arr ** 2).sum())) if (arr ** 2).sum() > 0 else 0.0
        crit = [j for (j, _) in dk if p.state.get((j, r)) == "CRITICAL_SHORTAGE"]
        unresolved = [j for j in crit
                      if (p.demand[(j, r)] - got.get(j, 0)) >= s.critical_shortage_ratio * max(1, rem.get(f"{j}|{r}", 1))]
        by_r.append(ResourceMetrics(
            resource_id=r, demand=D, supply=S, fulfilled=F, unmet=D - F,
            coverage_pct=round(100 * F / D, 1) if D else 100.0,
            item_km=round(sum(ln.quantity * ln.distance_km for ln in rl), 1),
            load_km=round(sum(ln.load_units * ln.distance_km for ln in rl), 1),
            utilisation_pct=round(100 * F / S, 1) if S else 0.0, fairness_jain=round(jain, 4),
            critical_sites_total=len(crit), critical_sites_unresolved=len(unresolved)))
    return MultiStrategyResult(strategy=strategy, label=label, lines=lines, by_resource=by_r,
                               routes=len({(ln.source_id, ln.destination_id) for ln in lines}),
                               load_km=round(sum(ln.load_units * ln.distance_km for ln in lines), 1))


def limiting_constraints(p: MProblem, s: OperationalSettings, x: np.ndarray) -> list[str]:
    out = []
    for r in p.resources:
        D = sum(q for (j, rr), q in p.demand.items() if rr == r)
        S = sum(q for (i, rr), q in p.supply.items() if rr == r)
        if D > S:
            out.append(f"{r}: eligible surplus {S} < net shortage {D} — supply-limited")
    route: dict = {}
    src: dict = {}
    for k, v in enumerate(p.vars):
        route[(v.i, v.j)] = route.get((v.i, v.j), 0.0) + x[k] * v.load
        src[v.i] = src.get(v.i, 0.0) + x[k] * v.load
    dst: dict = {}
    smallest: dict = {}  # heaviest per-item load among resources bound for j
    for k, v in enumerate(p.vars):
        if v.j in p.dest_free:
            dst[v.j] = dst.get(v.j, 0.0) + x[k] * v.load
            smallest[v.j] = max(smallest.get(v.j, 0.0), v.load)
    for j, ld in sorted(dst.items()):
        if ld > p.dest_free[j] - smallest[j] + 1e-6:  # the heaviest item it was due no longer fits
            out.append(f"destination {j}: free storage {p.dest_free[j]:g} load units binding")
    for (i, j), ld in route.items():
        if ld >= s.vehicle_capacity_units - 1e-6:
            out.append(f"route {i}→{j}: vehicle capacity {s.vehicle_capacity_units:g} load units binding")
    for i, ld in src.items():
        if ld >= s.source_dispatch_capacity_units - 1e-6:
            out.append(f"source {i}: dispatch capacity {s.source_dispatch_capacity_units:g} load units binding")
    for u in p.unreachable:
        out.append(f"{u['id']} / {u['resource']}: {u['reason']}")
    return out


def run_all(reqs: list[ResourceRequirement], coords: dict, severity_weight: dict, s: OperationalSettings,
            resources: list[str], dest_free: dict[str, float] | None = None) -> dict:
    t0 = time.perf_counter()
    p = build(reqs, coords, severity_weight, s, resources, dest_free)
    sol = solve(p, s)
    solver = "HiGHS MILP (scipy.optimize.milp), staged lexicographic"
    x, status, fb, fb_reason = sol["x"], sol["status"], sol["fallback"], sol["fallback_reason"]
    if x is not None and len(p.vars):
        errs = verify(p, s, x)
        if errs:
            x, fb, fb_reason = None, True, "Post-solve verification failed: " + "; ".join(errs)
    if x is None:
        x = greedy(p, s)
        solver, status = "deterministic priority-greedy (fallback heuristic)", "fallback — not optimal"
    runtime = (time.perf_counter() - t0) * 1000
    fl = sol["floors"]
    digest = hashlib.sha256(json.dumps({
        "s": sorted((k[0], k[1], v) for k, v in p.supply.items()),
        "d": sorted((k[0], k[1], v, round(p.weight[k], 4)) for k, v in p.demand.items()),
        "cfg": s.model_dump(mode="json"), "r": resources,
        **({"k": sorted((j, round(f, 3)) for j, f in p.dest_free.items())} if p.dest_free else {})}, sort_keys=True).encode()).hexdigest()[:16]
    formulation = {
        "variable": "x[i,j,r] ∈ ℤ≥0 items of resource r from source i to destination j",
        "stages": ["1: max Σ w[j,r]·x", "2: min Σ ℓ_r·c_ij·x | stage 1 fixed", "3: min Σ y_ij | stages 1–2 fixed"],
        "constraints": ["Σ_j x[i,j,r] ≤ s[i,r]", "Σ_i x[i,j,r] ≤ d[j,r]", "Σ_r ℓ_r·x[i,j,r] ≤ V (vehicle trip)",
                        "Σ_{j,r} ℓ_r·x[i,j,r] ≤ C (source dispatch)",
                        "Σ_{i,r} ℓ_r·x[i,j,r] ≤ K_j (destination free storage, only where entered)", "Σ_i x[i,j,r] ≥ f[j,r] (fairness floor)",
                        "x = 0 beyond max_route_km; no variable links different resources (no substitution)"],
        "parameters": {"phi_fairness_floor": s.fairness_floor, "V_vehicle_capacity_units": s.vehicle_capacity_units,
                       "C_source_dispatch_units": s.source_dispatch_capacity_units, "max_route_km": s.max_route_km,
                       "road_factor": s.road_factor,
                       "load_units": {r: CATALOGUE_BY_ID[r].load_units for r in resources},
                       "load_unit_definition": "1.0 = volume of one folded blanket (PLANNING ASSUMPTION)"},
        "variables": len(p.vars),
        "weights": "w[j,r] = site severity weight (1–5, from the priority score) × 2 if CRITICAL for r",
        "distance": "haversine × road_factor (estimated road km; no road routing)",
    }
    return {
        "solver": solver, "solver_status": status, "stages": sol["stages"], "fallback_used": fb,
        "fallback_reason": fb_reason, "fairness_relaxed": sol["relaxed"],
        "limiting_constraints": limiting_constraints(p, s, x), "runtime_ms": round(runtime, 1),
        "formulation": formulation, "inputs_digest": digest,
        "optimised": metrics(p, s, x, "optimised", "WarmthGrid optimised", reqs, fl, status),
        "baselines": {
            "nearest": metrics(p, s, nearest(p, s), "nearest", "Nearest-source", reqs, fl, "baseline"),
            "proportional": metrics(p, s, proportional(p, s), "proportional", "Proportional", reqs, fl, "baseline"),
        },
        "excluded_sources": p.excluded_sources, "excluded_destinations": p.excluded_destinations,
    }
