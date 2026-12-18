"""Optimisation experiments: identical inputs, several strategies, sampled uncertainty.

Nothing here replaces the dispatch optimiser (allocation.run_all). This module
answers "how do the plans compare when demand and stock are uncertain?" and
"how sensitive is the MILP to its parameters?", and records enough to repeat
the calculation exactly.

Uncertainty model (stated assumptions, not forecasts)
-----------------------------------------------------
For sample k a city-wide factor c_k ~ U(demand_low, demand_high) is drawn and
each site j gets e_jk = round(expected_j · c_k · n_jk), n_jk ~ U(0.9, 1.1)
(local noise). Counted stock may be overstated: b_jk = floor(stock_j · u_jk),
u_jk ~ U(1 − supply_error, 1). A source that holds less than it was asked to
send ships proportionally less on every line.

Unmet people in sample k:  U_k = Σ_j max(0, e_jk − (b_jk + recv_jk − sent_jk)).
CVaR_α(U) = mean of the worst ⌈(1−α)·K⌉ samples (the expected unmet demand in
the worst (1−α) tail); VaR_α is the smallest of those samples.

CVaR-MILP (Rockafellar–Uryasev, scenario form)
----------------------------------------------
    minimise   η + 1/((1−α)K) Σ_k z_k  +  λ'·Σ c_ij x_ij
    s.t.       z_k ≥ Σ_j w_j·u_jk − η,  z_k ≥ 0
               u_jk ≥ e_jk − b_jk − Σ_i x_ij        (destination j)
               u_ik ≥ e_ik − b_ik + Σ_j x_ij        (source i keeps fewer for its own people)
               u ≥ 0, plus the dispatch MILP's supply, gap and route constraints.
It is solved on a TRAINING sample set and every strategy is scored on a
separate HELD-OUT sample set, so it is not graded on the samples it saw.
"""
from __future__ import annotations

import hashlib
import json
import math
import time
from typing import Callable

import numpy as np
import scipy
from scipy.optimize import Bounds, LinearConstraint, milp

from app.domain.models import AllocationLine, Assessment, LocationKind, OperationalSettings
from app.engines import allocation, robust

SCHEMA_VERSION = "experiment-1"


# ------------------------------------------------------------------ uncertainty samples
def demand_sites(sites: list[Assessment]) -> list[Assessment]:
    """Sites whose coverage can be counted: same rule as robust.outcome."""
    out = []
    for a in sites:
        if a.kind == LocationKind.DEPOT or a.expected_people is None:
            continue
        if a.stock.value is None and a.kind != LocationKind.STREET:
            continue
        out.append(a)
    return out


def draw_samples(sites: list[Assessment], s: OperationalSettings, n: int, seed: int,
                 supply_error: float) -> tuple[np.ndarray, np.ndarray]:
    """Returns (demand[k, j], stock[k, j]) for the counted sites, reproducible from the seed."""
    rng = np.random.default_rng(seed)
    exp = np.array([a.expected_people for a in sites], dtype=float)
    stock = np.array([a.stock.value or 0 for a in sites], dtype=float)
    city = rng.uniform(s.demand_low, s.demand_high, size=(n, 1))
    noise = rng.uniform(0.9, 1.1, size=(n, len(sites)))
    shrink = rng.uniform(1 - supply_error, 1.0, size=(n, len(sites)))
    return np.rint(exp * city * noise), np.floor(stock * shrink)


def unmet(lines: list[AllocationLine], sites: list[Assessment], demand: np.ndarray, stock: np.ndarray,
          weighted: bool = False) -> np.ndarray:
    """Unmet people (or severity-weighted unmet) in every sample."""
    idx = {a.location_id: j for j, a in enumerate(sites)}
    w = np.array([a.severity_weight for a in sites]) if weighted else np.ones(len(sites))
    out = np.zeros(demand.shape[0])
    for k in range(demand.shape[0]):
        sent_plan: dict[str, int] = {}
        for ln in lines:
            sent_plan[ln.source_id] = sent_plan.get(ln.source_id, 0) + ln.quantity
        ratio = {sid: min(1.0, stock[k, idx[sid]] / q) if sid in idx and q else 1.0 for sid, q in sent_plan.items()}
        have = stock[k].copy()
        for ln in lines:
            q = math.floor(ln.quantity * ratio.get(ln.source_id, 1.0))
            if ln.source_id in idx:
                have[idx[ln.source_id]] -= q
            if ln.destination_id in idx:
                have[idx[ln.destination_id]] += q
        out[k] = float((w * np.maximum(0.0, demand[k] - np.maximum(0.0, have))).sum())
    return out


def tail(values: np.ndarray, alpha: float) -> tuple[float, float]:
    """(VaR_α, CVaR_α) of a loss sample: the worst ⌈(1−α)K⌉ outcomes."""
    m = max(1, math.ceil((1 - alpha) * len(values)))
    worst = np.sort(values)[-m:]
    return float(worst.min()), float(worst.mean())


# ------------------------------------------------------------------ CVaR MILP
def solve_cvar(p: allocation.Problem, sites: list[Assessment], demand: np.ndarray, stock: np.ndarray,
               s: OperationalSettings, alpha: float, time_limit: float = 20.0) -> tuple[np.ndarray, dict]:
    ns, nd, K, m = len(p.sources), len(p.dests), demand.shape[0], len(sites)
    if ns == 0 or nd == 0:
        return np.zeros((ns, nd)), {"status": "trivial", "runtime_ms": 0.0}
    nx = ns * nd
    nu = K * m
    n = nx + nu + K + 1  # x, u[k,j], z[k], η
    iz, ie = nx + nu, nx + nu + K
    site = {a.location_id: j for j, a in enumerate(sites)}
    w = np.array([a.severity_weight for a in sites])
    c = np.zeros(n)
    # Small distance tie-break, scaled so a blanket-km never outweighs one weighted person.
    c[:nx] = (s.distance_weight / max(1.0, (1 - alpha) * K)) * p.dist.reshape(-1)
    c[iz:iz + K] = 1.0 / ((1 - alpha) * K)
    c[ie] = 1.0
    rows, lo, hi = [], [], []

    def row():
        r = np.zeros(n)
        rows.append(r)
        return r
    for i in range(ns):  # supply
        r = row(); r[i * nd:(i + 1) * nd] = 1; lo.append(-np.inf); hi.append(p.sources[i].qty)
    for j in range(nd):  # gap
        r = row(); r[j:nx:nd] = 1; lo.append(0); hi.append(p.dests[j].qty)
    for k in range(K):
        for a in sites:
            jj = site[a.location_id]
            r = row(); r[nx + k * m + jj] = 1  # u_jk ≥ e − b ∓ flows  →  u ± flows ≥ e − b
            d_idx = next((t for t, d in enumerate(p.dests) if d.id == a.location_id), None)
            s_idx = next((t for t, q in enumerate(p.sources) if q.id == a.location_id), None)
            if d_idx is not None:
                r[d_idx:nx:nd] += 1
            if s_idx is not None:
                r[s_idx * nd:(s_idx + 1) * nd] -= 1
            lo.append(demand[k, jj] - stock[k, jj]); hi.append(np.inf)
        r = row(); r[iz + k] = 1; r[ie] = 1; r[nx + k * m: nx + (k + 1) * m] = -w  # z + η − Σ w u ≥ 0
        lo.append(0); hi.append(np.inf)
    ub = np.full(n, np.inf)
    ub[:nx] = np.where(p.reachable.reshape(-1), np.inf, 0.0)
    lb = np.zeros(n)
    lb[ie] = -np.inf
    integrality = np.zeros(n)
    integrality[:nx] = 1
    t0 = time.perf_counter()
    res = milp(c, constraints=[LinearConstraint(np.array(rows), lo, hi)], bounds=Bounds(lb, ub),
               integrality=integrality, options={"time_limit": time_limit})
    ms = round((time.perf_counter() - t0) * 1000, 1)
    if res.x is None:
        return np.zeros((ns, nd)), {"status": f"failed ({res.message})", "runtime_ms": ms, "variables": n}
    x = np.rint(res.x[:nx].reshape(ns, nd))
    errs = allocation.verify(p, x)
    return x, {"status": "optimal" if res.status == 0 else f"status {res.status}: {res.message}",
               "runtime_ms": ms, "variables": n, "constraints": len(rows), "constraint_errors": errs,
               "training_cvar_weighted": round(float(res.fun), 3)}


# ------------------------------------------------------------------ experiment
def _score(name: str, label: str, lines: list[AllocationLine], p: allocation.Problem, sites: list[Assessment],
           levels: dict[str, list[Assessment]], held: tuple[np.ndarray, np.ndarray], alpha: float,
           solve_ms: float | None, status: str) -> dict:
    m = allocation.evaluate(p, lines, "optimised", label)
    outs = {lvl: robust.outcome(lines, a) for lvl, a in levels.items()}
    u = unmet(lines, sites, *held)
    uw = unmet(lines, sites, *held, weighted=True)
    var, cvar = tail(u, alpha)
    _, cvar_w = tail(uw, alpha)
    reached = sum(1 for a in p.demand_sites if (a.expected_people or 0) > 0) or 1
    covered_sites = reached - m.shortage_locations
    return {
        "id": name, "label": label, "solver_status": status, "solve_ms": solve_ms,
        "base": {"people_covered": m.people_covered, "people_uncovered": m.people_uncovered,
                 "blanket_km": m.blanket_km, "blankets_moved": m.blankets_moved, "routes": m.routes,
                 "location_coverage_pct": round(100 * covered_sites / reached, 1),
                 "severity_weighted_coverage_pct": m.severity_weighted_coverage_pct,
                 "utilisation_pct": m.utilisation_pct, "fairness_jain": m.fairness_jain},
        "worst_level_swc_pct": min(o.severity_weighted_coverage_pct for o in outs.values()),
        "worst_level_people_uncovered": max(o.people_uncovered for o in outs.values()),
        "held_out": {"mean_unmet": round(float(u.mean()), 2), "p50_unmet": float(np.median(u)),
                     "var_unmet": var, "cvar_unmet": round(cvar, 2), "max_unmet": float(u.max()),
                     "cvar_weighted_unmet": round(cvar_w, 2)},
    }


def sensitivity(base_sites: list[Assessment], s: OperationalSettings) -> dict:
    """One-at-a-time sweeps of the MILP's parameters on identical inputs."""
    grids = {
        "fairness_floor": [0.0, 0.25, 0.5, 0.75, 1.0],
        "distance_weight": [0.0, 0.005, 0.01, 0.02, 0.04],
        "max_route_km": [15.0, 25.0, 35.0, 50.0],
        "supply_factor": [0.7, 0.85, 1.0],
    }
    out: dict[str, list[dict]] = {}
    runs = fallbacks = 0
    for param, values in grids.items():
        rows = []
        for v in values:
            ss = s if param == "supply_factor" else s.model_copy(update={param: v})
            p = allocation.build_problem(base_sites, ss)
            if param == "supply_factor":
                for node in p.sources:
                    node.qty = int(math.floor(node.qty * v))
                p.total_supply = sum(node.qty for node in p.sources)
            t0 = time.perf_counter()
            x, solver, status, fb, _, _ = allocation.optimise(p, ss)
            ms = round((time.perf_counter() - t0) * 1000, 1)
            x = np.rint(x)
            met = allocation.evaluate(p, allocation._lines(p, x), "optimised", "MILP")
            runs += 1
            fallbacks += bool(fb)
            rows.append({"value": v, "solver_status": status, "fallback": fb, "solve_ms": ms,
                         "people_uncovered": met.people_uncovered,
                         "severity_weighted_coverage_pct": met.severity_weighted_coverage_pct,
                         "blanket_km": met.blanket_km, "fairness_jain": met.fairness_jain,
                         "min_coverage_pct": met.min_coverage_pct,
                         "constraint_errors": allocation.verify(p, x)})
        out[param] = rows
    return {"sweeps": out, "runs": runs, "fallback_or_infeasible": fallbacks,
            "infeasibility_rate": round(fallbacks / runs, 3) if runs else 0.0}


def run_experiment(assess_at: Callable[[float], list[Assessment]], s: OperationalSettings, scenario_id: str,
                   seed: int = 20261218, train_samples: int = 30, test_samples: int = 300, alpha: float = 0.9,
                   supply_error: float = 0.10) -> dict:
    t_start = time.perf_counter()
    mult = {"low": s.demand_low, "base": 1.0, "high": s.demand_high}
    levels = {lvl: assess_at(m) for lvl, m in mult.items()}
    base = levels["base"]
    p = allocation.build_problem(base, s)
    sites = demand_sites(base)
    train = draw_samples(sites, s, train_samples, seed, supply_error)
    held = draw_samples(sites, s, test_samples, seed + 1, supply_error)

    strategies: list[dict] = []
    r = allocation.run_all(base, s)
    strategies.append(_score("nearest", "Nearest-source", r["baselines"]["nearest"].lines, p, sites, levels, held,
                             alpha, None, "heuristic"))
    strategies.append(_score("proportional", "Proportional", r["baselines"]["proportional"].lines, p, sites, levels,
                             held, alpha, None, "heuristic"))
    strategies.append(_score("milp", "WarmthGrid MILP (base demand)", r["optimised"].lines, p, sites, levels, held,
                             alpha, r["runtime_ms"], r["solver_status"]))

    kept: dict[str, list[AllocationLine]] = {}

    def keep(level, _m, rr):
        kept[f"RUN-{level}"] = rr["optimised"].lines
        return f"RUN-{level}"
    t0 = time.perf_counter()
    ra = robust.analyse(assess_at, s, scenario_id, keep)
    rob_ms = round((time.perf_counter() - t0) * 1000, 1)
    rob_lines = kept.get(ra.recommended_run_id or "", None)
    if rob_lines is None:
        rob_lines = r["baselines"][ra.recommended].lines if ra.recommended in r["baselines"] else r["optimised"].lines
    strategies.append(_score("robust", f"Robust worst-case pick ({ra.recommended})", rob_lines, p, sites, levels,
                             held, alpha, rob_ms, "optimal"))

    x, info = solve_cvar(p, sites, *train, s, alpha)
    cvar_lines = allocation._lines(p, x)
    if info.get("constraint_errors"):
        info["status"] = "rejected: " + "; ".join(info["constraint_errors"])
        cvar_lines = []
    strategies.append(_score("cvar", f"CVaR-MILP (α={alpha}, {train_samples} training samples)", cvar_lines, p,
                             sites, levels, held, alpha, info["runtime_ms"], info["status"]))

    digest = hashlib.sha256(json.dumps({
        "sites": [(a.location_id, a.expected_people, a.stock.value, a.severity_weight, a.lat, a.lon) for a in base],
        "settings": s.model_dump(mode="json"), "seed": seed, "train": train_samples, "test": test_samples,
        "alpha": alpha, "supply_error": supply_error}, sort_keys=True, default=str).encode()).hexdigest()

    # Severity-weighted tail risk is what the dispatch objective weighs; ties are reported, not broken.
    low = min(x["held_out"]["cvar_weighted_unmet"] for x in strategies)
    lowest = [x["id"] for x in strategies if x["held_out"]["cvar_weighted_unmet"] <= low + 1e-9]
    return {
        "schema_version": SCHEMA_VERSION, "scenario_id": scenario_id, "inputs_digest": digest,
        "reproduce": {"seed": seed, "train_samples": train_samples, "test_samples": test_samples, "alpha": alpha,
                      "supply_error": supply_error, "numpy": np.__version__, "scipy": scipy.__version__},
        "assumptions": [
            f"Demand per sample: city factor U({s.demand_low}, {s.demand_high}) × site noise U(0.9, 1.1) on expected people.",
            f"Counted stock may be overstated by up to {int(supply_error * 100)}%; short sources ship proportionally less.",
            "Training and held-out samples use different seeds; every strategy is scored on the same held-out set.",
            "These are planning assumptions, not calibrated forecasts.",
        ],
        "sites_counted": len(sites), "total_supply": p.total_supply,
        "cvar_solver": info, "strategies": strategies,
        "lowest_tail_risk": lowest,
        "tail_risk_measure": f"CVaR {alpha} of severity-weighted unmet people on the held-out samples",
        "sensitivity": sensitivity(base, s),
        "runtime_ms": round((time.perf_counter() - t_start) * 1000, 1),
    }
