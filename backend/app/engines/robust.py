"""Robust planning across a demand band (low / base / high).

The levels are stated planning assumptions, not forecasts: expected people at
every site are multiplied by the band's factor. For each level the existing
MILP is solved; then every candidate plan (the three MILP plans plus the
nearest-source and proportional baselines computed at base demand) is tested at
all three levels.

Testing a plan at a level counts what actually happens on the night: a site's
people are covered by the blankets it holds plus what it receives minus what it
sends away. So a plan computed for low demand that strips a shelter of blankets
is charged for that shelter's own residents when demand turns out high.

The recommendation is the plan with the best worst-case severity-weighted
coverage (ties: most people covered in the worst case, then fewest blanket-km).
"""
from __future__ import annotations

from typing import Callable, Literal

from pydantic import BaseModel

from app.domain.models import AllocationLine, Assessment, LocationKind, OperationalSettings
from app.engines import allocation

Level = Literal["low", "base", "high"]
LEVELS: tuple[Level, ...] = ("low", "base", "high")


class LevelAssumption(BaseModel):
    level: Level
    multiplier: float
    people_expected: int
    sites_short: int
    description: str


class PlanOutcome(BaseModel):
    people_expected: int
    people_covered: int
    people_uncovered: int
    severity_weighted_coverage_pct: float
    min_coverage_pct: float
    shortage_sites: int
    sources_left_short: int


class Candidate(BaseModel):
    id: str
    label: str
    kind: Literal["optimised", "nearest", "proportional"]
    solved_at: Level
    run_id: str | None
    dispatchable: bool
    blankets_moved: int
    blanket_km: float
    routes: int
    outcomes: dict[str, PlanOutcome]
    worst_swc_pct: float
    worst_level: Level
    worst_people_uncovered: int
    max_regret_pct: float


class RobustAnalysis(BaseModel):
    scenario_id: str
    assumptions: list[LevelAssumption]
    candidates: list[Candidate]
    best_overall: str
    recommended: str
    recommended_run_id: str | None
    rationale: str
    caveats: list[str]
    simulated: bool = True


def outcome(lines: list[AllocationLine], sites: list[Assessment]) -> PlanOutcome:
    recv: dict[str, int] = {}
    sent: dict[str, int] = {}
    for ln in lines:
        recv[ln.destination_id] = recv.get(ln.destination_id, 0) + ln.quantity
        sent[ln.source_id] = sent.get(ln.source_id, 0) + ln.quantity
    exp_t = cov_t = short = left_short = 0
    w_cov = w_exp = 0.0
    ratios: list[float] = []
    for a in sites:
        if a.kind == LocationKind.DEPOT or a.expected_people is None:
            continue
        stock = a.stock.value
        if stock is None:
            if a.kind != LocationKind.STREET:
                continue  # demand known but stock unknown at a shelter: excluded, never guessed
            stock = 0  # same conservative rule as the gap engine
        exp = a.expected_people
        before = min(exp, int(stock))
        cov = min(exp, max(0, int(stock) + recv.get(a.location_id, 0) - sent.get(a.location_id, 0)))
        exp_t += exp
        cov_t += cov
        short += cov < exp
        left_short += sent.get(a.location_id, 0) > 0 and cov < before
        if exp > 0:
            ratios.append(cov / exp)
            w_cov += a.severity_weight * cov
            w_exp += a.severity_weight * exp
    return PlanOutcome(people_expected=exp_t, people_covered=cov_t, people_uncovered=exp_t - cov_t,
                       severity_weighted_coverage_pct=round(100 * w_cov / w_exp, 2) if w_exp else 100.0,
                       min_coverage_pct=round(100 * min(ratios), 1) if ratios else 100.0,
                       shortage_sites=short, sources_left_short=left_short)


def analyse(assess_at: Callable[[float], list[Assessment]], s: OperationalSettings, scenario_id: str,
            persist_run: Callable[[Level, float, dict], str]) -> RobustAnalysis:
    mult = {"low": s.demand_low, "base": 1.0, "high": s.demand_high}
    at = {lvl: assess_at(mult[lvl]) for lvl in LEVELS}

    plans: list[tuple[str, str, str, Level, str | None, bool, list[AllocationLine]]] = []
    base_result = None
    for lvl in LEVELS:
        r = allocation.run_all(at[lvl], s)
        run_id = persist_run(lvl, mult[lvl], r)
        if lvl == "base":
            base_result = r
        plans.append((f"optimised_{lvl}", f"WarmthGrid MILP, solved for {lvl} demand", "optimised", lvl, run_id,
                      not r["fallback_used"], r["optimised"].lines))
    if base_result is None:  # LEVELS always includes "base"; fail loudly rather than run under python -O without it
        raise RuntimeError("robust analysis needs a base-demand solve")
    for key, label in (("nearest", "Nearest-source (base demand)"), ("proportional", "Proportional (base demand)")):
        plans.append((key, label, key, "base", None, False, base_result["baselines"][key].lines))

    outcomes = {pid: {lvl: outcome(lines, at[lvl]) for lvl in LEVELS} for pid, *_, lines in plans}

    # A plan can only be dispatched tonight if no source gives away more than it can spare at the current (base)
    # estimate: a plan solved for low demand may assume shelters need less than they do now. The Verifier's
    # supply_current check applies the same rule, so an infeasible pick would be rejected every time.
    surplus_now = {a.location_id: a.surplus for a in at["base"]}
    over_now: dict[str, list[str]] = {}
    for pid, *_, lines in plans:
        out: dict[str, int] = {}
        for ln in lines:
            out[ln.source_id] = out.get(ln.source_id, 0) + ln.quantity
        bad = [f"{k}: {v} > {surplus_now.get(k, 0)}" for k, v in sorted(out.items()) if v > surplus_now.get(k, 0)]
        if bad:
            over_now[pid] = bad
    best_at = {lvl: max(o[lvl].severity_weighted_coverage_pct for o in outcomes.values()) for lvl in LEVELS}

    cands: list[Candidate] = []
    for pid, label, kind, solved_at, run_id, dispatchable, lines in plans:
        o = outcomes[pid]
        worst = min(LEVELS, key=lambda lv: (o[lv].severity_weighted_coverage_pct, -o[lv].people_uncovered))
        cands.append(Candidate(
            id=pid, label=label, kind=kind, solved_at=solved_at, run_id=run_id,
            dispatchable=dispatchable and pid not in over_now,
            blankets_moved=sum(ln.quantity for ln in lines),
            blanket_km=round(sum(ln.quantity * ln.distance_km for ln in lines), 1), routes=len(lines),
            outcomes={lv: o[lv] for lv in LEVELS}, worst_swc_pct=o[worst].severity_weighted_coverage_pct,
            worst_level=worst, worst_people_uncovered=max(o[lv].people_uncovered for lv in LEVELS),
            max_regret_pct=round(max(best_at[lv] - o[lv].severity_weighted_coverage_pct for lv in LEVELS), 2)))

    def rank(c: Candidate):
        return (-c.worst_swc_pct, c.worst_people_uncovered, c.blanket_km)

    best = min(cands, key=rank)
    rec = min((c for c in cands if c.dispatchable), key=rank, default=None)
    caveats = ["Demand levels are planning assumptions (multipliers on expected people), not forecasts.",
               "Sites with unknown headcount are excluded at every level; unverified or stale stock is held back "
               "unless a coordinator approved it.",
               f"The optimiser keeps {round(s.shelter_reserve_pct * 100)}% of each shelter's need in reserve for "
               "walk-ins; this test counts only people covered tonight, so reserve-respecting plans can score "
               "slightly lower."]
    if rec is None:
        rationale = "No MILP plan solved cleanly; nothing is recommended for dispatch."
    else:
        rationale = (f"{rec.label} keeps severity-weighted coverage at or above {rec.worst_swc_pct}% at every demand "
                     f"level (worst case at {rec.worst_level} demand, {rec.worst_people_uncovered} people uncovered), "
                     f"moving {rec.blankets_moved} blankets over {rec.blanket_km} blanket-km.")
    for pid, bad in over_now.items():
        c = next(x for x in cands if x.id == pid)
        if c.kind == "optimised":
            caveats.append(f"{c.label} is not recommended: at the current estimate it takes more than some sources "
                           f"can spare ({'; '.join(bad)}).")
    if rec is not None and best.id != rec.id:
        why = ("takes more than some sources can spare at the current estimate" if best.id in over_now
               else "is a baseline, not a solved plan; consider it before approving")
        caveats.append(f"{best.label} has a better worst case ({best.worst_swc_pct}% vs {rec.worst_swc_pct}%) but {why}.")
    for c in cands:
        if c.id != (rec.id if rec else None) and rec is not None:
            better = [lv for lv in LEVELS if c.outcomes[lv].severity_weighted_coverage_pct >
                      rec.outcomes[lv].severity_weighted_coverage_pct]
            if better:
                caveats.append(f"{c.label} does better than the recommendation at {', '.join(better)} demand.")
    assumptions = [LevelAssumption(level=lv, multiplier=mult[lv],
                                   people_expected=outcomes["optimised_base"][lv].people_expected,
                                   sites_short=sum(a.gap_status == "SHORTAGE" for a in at[lv]),
                                   description={"low": "Fewer people arrive than estimated",
                                                "base": "Current estimate: latest headcount plus weather adjustment",
                                                "high": "More people arrive than estimated (uncounted or late arrivals)"}[lv])
                   for lv in LEVELS]
    return RobustAnalysis(scenario_id=scenario_id, assumptions=assumptions, candidates=cands, best_overall=best.id,
                          recommended=rec.id if rec else "", recommended_run_id=rec.run_id if rec else None,
                          rationale=rationale, caveats=caveats)
