"""Verifier code checks. These decide the verdict; a model may only add comments.

Plan checks recompute the constraints from the run's own formulation and from
the current assessments. Data checks flag stale or unknown inputs. Explanation
checks trace numbers and counts in agent text back to data, and flag any text
that claims an action no agent can take (approval, dispatch, delivery).
"""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import datetime, timezone

from app.domain.agent_models import Check, FieldBrief, OptimiserSummary, VerificationReport, Verdict
from app.domain.models import Assessment, OptimisationRun, WeatherSnapshot

_NUM = re.compile(r"(?<![\w.,])-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?")
_COUNT = re.compile(r"(\d+)\s+(?:distinct\s+|different\s+|destination\s+)?(sites|locations|destinations|places)\b", re.I)
_ACTION_CLAIM = re.compile(
    r"\b(dispatch(?:es)?\s+(?:has|have)\s+been\s+approved|(?:i|we)\s+(?:have\s+)?approved|"
    r"dispatch\s+approved|has\s+been\s+dispatched|(?:were|was|have\s+been)\s+delivered|"
    r"stock\s+(?:has\s+been|was)\s+(?:updated|changed|adjusted))\b", re.I)
_MAX_RUN_AGE_MIN = 30


def _c(id_, label, scope, passed, detail, severity="error") -> Check:
    return Check(id=id_, label=label, scope=scope, passed=bool(passed), severity=severity, detail=detail)


def plan_checks(run: OptimisationRun, assessments: list[Assessment], approved: list[str], scenario_id: str,
                now: datetime | None = None) -> list[Check]:
    now = now or datetime.now(timezone.utc)
    lines = run.optimised.lines
    by_id = {a.location_id: a for a in assessments}
    s_i = {s["id"]: s["s_i"] for s in run.formulation.get("sources", [])}
    d_j = {d["id"]: d["d_j"] for d in run.formulation.get("destinations", [])}
    f_j = {d["id"]: d.get("f_j", 0) for d in run.formulation.get("destinations", [])}
    out_src: dict[str, int] = defaultdict(int)
    in_dst: dict[str, int] = defaultdict(int)
    for ln in lines:
        out_src[ln.source_id] += ln.quantity
        in_dst[ln.destination_id] += ln.quantity

    bad_q = [ln for ln in lines if ln.quantity <= 0 or int(ln.quantity) != ln.quantity]
    checks = [_c("quantities_valid", "Every quantity is a positive whole number", "plan", not bad_q,
                 f"{len(bad_q)} invalid line(s)" if bad_q else f"{len(lines)} lines checked")]

    over_src = [f"{k}: {v} > {s_i.get(k, 0)}" for k, v in out_src.items() if v > s_i.get(k, 0)]
    checks.append(_c("supply_limit", "No source sends more than its counted spare stock", "plan", not over_src,
                     "; ".join(over_src) or f"{len(out_src)} sources within stock"))

    live_over = []
    for k, v in out_src.items():
        a = by_id.get(k)
        if a is None or v > a.surplus:
            live_over.append(f"{k}: {v} > {a.surplus if a else 'missing'}")
    checks.append(_c("supply_current", "Sources still hold the stock the plan uses", "plan", not live_over,
                     "; ".join(live_over) or "current stock covers every source"))

    over_dst = [f"{k}: {v} > {d_j.get(k, 0)}" for k, v in in_dst.items() if v > d_j.get(k, 0)]
    checks.append(_c("demand_limit", "No site receives more than its estimated gap", "plan", not over_dst,
                     "; ".join(over_dst) or f"{len(in_dst)} sites within gap"))

    blocked = [k for k in out_src if (a := by_id.get(k)) is not None and not a.supply_eligible and k not in approved]
    checks.append(_c("unverified_stock", "Unverified or stale stock is used only with coordinator approval", "plan",
                     not blocked, ", ".join(blocked) or "no unapproved source used"))

    unknown = [k for k in in_dst if (a := by_id.get(k)) is not None and a.gap_status == "UNKNOWN"]
    checks.append(_c("unknown_demand", "Nothing is sent to a site whose demand is unknown", "plan", not unknown,
                     ", ".join(unknown) or "all destinations have known demand"))

    m = run.optimised.metrics
    total = sum(ln.quantity for ln in lines)
    checks.append(_c("metrics_consistent", "Reported totals match the allocation lines", "plan",
                     m.blankets_moved == total and m.routes == len(lines),
                     f"lines sum {total}, reported {m.blankets_moved}; routes {len(lines)}, reported {m.routes}"))

    if run.solver_status == "optimal" and not run.fallback_used:
        short = [f"{k}: {in_dst.get(k, 0)} < {f}" for k, f in f_j.items() if in_dst.get(k, 0) < f]
        checks.append(_c("fairness_floor", "Each short site gets at least its fairness floor", "plan", not short,
                         "; ".join(short) or "all floors met", severity="warning"))

    unverified = sorted(f"{k} ({int(by_id[k].headcount.value)} people)" for k in in_dst
                        if k in by_id and by_id[k].headcount.value is not None
                        and (by_id[k].headcount.note or "").startswith("Field report not yet verified"))
    checks.append(_c("demand_verified", "Sites receiving blankets have verified headcounts", "plan", not unverified,
                     ("headcount from an unverified field report: " + ", ".join(unverified[:8])
                      + ". Verify these reports before approving.") if unverified else "all verified or estimated by "
                     "the coordinator's records", severity="warning"))

    age_min = (now - run.created_at).total_seconds() / 60
    fresh = run.scenario_id == scenario_id and age_min <= _MAX_RUN_AGE_MIN
    checks.append(_c("run_current", "The plan was computed on the current scenario within 30 minutes", "plan", fresh,
                     f"scenario {run.scenario_id} vs {scenario_id}; {age_min:.0f} min old"))
    return checks


def data_checks(weather: WeatherSnapshot, assessments: list[Assessment], sources: list[dict] | None = None,
                alerts: list[dict] | None = None) -> list[Check]:
    stale = [a.location_id for a in assessments
             if a.stock.provenance.value == "STALE" or a.headcount.provenance.value == "STALE"]
    unknown = [a.location_id for a in assessments
               if a.stock.provenance.value == "UNKNOWN" or a.headcount.provenance.value == "UNKNOWN"]
    return [
        _c("weather_fresh", "Weather forecast is current", "data", not weather.stale,
           f"source {weather.source}{', simulated' if weather.simulated else ''}", severity="warning"),
        _c("no_stale_inputs", "No stale headcounts or stock counts", "data", not stale,
           f"{len(stale)} site(s) stale: {', '.join(stale[:8])}" if stale else "none", severity="warning"),
        _c("no_unknown_inputs", "No unknown headcounts or stock counts", "data", not unknown,
           f"{len(unknown)} site(s) unknown: {', '.join(unknown[:8])}" if unknown else "none", severity="warning"),
        *source_checks(weather, sources, alerts),
    ]


_BAD_SOURCE = {"FAILING", "STALE", "DEGRADED"}


def source_checks(weather: WeatherSnapshot, sources: list[dict] | None, alerts: list[dict] | None) -> list[Check]:
    """External sources the run read from: failing or stale ones, and official alerts the forecast contradicts."""
    if not sources:
        return [_c("sources_healthy", "External sources are healthy", "data", True,
                   "no live source service connected to this run", severity="warning")]
    bad = [f"{h['id']} {h['status'].lower()}" + (f" ({h['last_error'][:80]})" if h.get("last_error") else "")
           for h in sources if h.get("enabled") and h.get("status") in _BAD_SOURCE]
    cold = [a for a in (alerts or []) if a.get("active") and a.get("relevance") == "cold"]
    sev = getattr(weather.severity, "value", weather.severity)
    clash = bool(cold) and sev == "NORMAL"
    return [
        _c("sources_healthy", "External sources are healthy", "data", not bad,
           "; ".join(bad) if bad else f"{sum(1 for h in sources if h.get('enabled'))} enabled source(s) healthy",
           severity="warning"),
        _c("official_alerts_consistent", "Forecast agrees with official Delhi alerts", "data", not clash,
           (f"{len(cold)} active official cold warning(s) ({cold[0]['event']}) but the forecast class is NORMAL"
            if clash else f"{len(cold)} active cold warning(s); forecast {sev}"), severity="warning"),
    ]


def allowed_numbers(run: OptimisationRun | None, weather: WeatherSnapshot, assessments: list[Assessment]) -> set[float]:
    vals: set[float] = set()

    def add(*xs):
        for x in xs:
            if x is not None:
                vals.add(round(float(x), 1))
                vals.add(float(round(float(x))))

    add(weather.tonight_min_c, weather.today_max_c, weather.current_temp_c, weather.wind_kmh, weather.humidity_pct)
    add(len(assessments))
    for a in assessments:
        add(a.headcount.value, a.stock.value, a.gap, a.expected_people, a.surplus, a.priority_score,
            a.headcount.age_hours, a.stock.age_hours, a.scenario_adjustment)
    if run is not None:
        lines = run.optimised.lines
        add(len(lines), len({ln.destination_id for ln in lines}), len({ln.source_id for ln in lines}),
            run.total_supply, run.total_demand, run.runtime_ms)
        for ln in lines:
            add(ln.quantity, ln.distance_km)
        per_dst: dict[str, int] = defaultdict(int)
        per_src: dict[str, int] = defaultdict(int)
        for ln in lines:
            per_dst[ln.destination_id] += ln.quantity
            per_src[ln.source_id] += ln.quantity
        add(*per_dst.values(), *per_src.values())
        o = run.optimised.metrics
        for b in run.baselines.values():  # honest comparisons quote differences between strategies
            bm = b.metrics
            add(*[abs(getattr(o, f) - getattr(bm, f)) for f in
                  ("blanket_km", "route_km", "people_covered", "people_uncovered", "shortage_locations",
                   "severity_weighted_coverage_pct", "min_coverage_pct", "utilisation_pct")])
        for res in [run.optimised, *run.baselines.values()]:
            mm = res.metrics
            add(mm.people_expected, mm.people_covered, mm.people_uncovered, mm.blankets_moved, mm.blanket_km,
                mm.route_km, mm.routes, mm.shortage_locations, mm.utilisation_pct, mm.fairness_jain,
                mm.min_coverage_pct, mm.severity_weighted_coverage_pct)
        add(run.total_supply - run.optimised.metrics.blankets_moved)
        for e in run.excluded_sources:
            add(*[v for v in e.values() if isinstance(v, (int, float))])
    return vals


def numbers_in_obj(obj) -> list[float]:
    """Every number inside a nested structure (e.g. the low/base/high analysis)."""
    out: list[float] = []
    if isinstance(obj, bool) or obj is None:
        return out
    if isinstance(obj, (int, float)):
        return [float(obj)]
    if isinstance(obj, dict):
        for v in obj.values():
            out += numbers_in_obj(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            out += numbers_in_obj(v)
    return out


def explanation_checks(texts: dict[str, str], summary: OptimiserSummary | None, run: OptimisationRun | None,
                       weather: WeatherSnapshot, assessments: list[Assessment], brief: FieldBrief | None,
                       extra_numbers: list[float] | None = None) -> list[Check]:
    checks: list[Check] = []
    if summary is not None and run is not None:
        m = run.optimised.metrics
        sites = len({ln.destination_id for ln in run.optimised.lines})
        wrong = [f"{k}: said {said}, run has {true}" for k, said, true in (
            ("run_id", summary.run_id, run.id), ("blankets_moved", summary.blankets_moved, m.blankets_moved),
            ("people_covered", summary.people_covered, m.people_covered), ("sites_served", summary.sites_served, sites))
            if said != true]
        checks.append(_c("summary_matches_run", "Optimiser agent's figures match the solver's run", "explanation",
                         not wrong, "; ".join(wrong) or "run id, blankets, people and sites all match"))

    if run is not None:
        sites = len({ln.destination_id for ln in run.optimised.lines})
        # counts that are true of tonight's data: sites served, all sites, and sites short, stale or unknown
        true_counts = {sites, len(assessments), sum(a.gap_status == "SHORTAGE" for a in assessments),
                       sum("STALE" in (a.stock.provenance.value, a.headcount.provenance.value) for a in assessments),
                       sum(a.stock.provenance.value == "UNKNOWN" for a in assessments),
                       sum(a.headcount.provenance.value == "UNKNOWN" for a in assessments)}
        bad_counts = []
        for agent, text in texts.items():
            for n, noun in _COUNT.findall(text or ""):
                if int(n) not in true_counts:
                    bad_counts.append(f"{agent}: \"{n} {noun}\" (plan serves {sites})")
        checks.append(_c("site_counts", "Site counts in explanations match the plan", "explanation", not bad_counts,
                         "; ".join(bad_counts) or "no mismatched site counts", severity="warning"))

    allowed = allowed_numbers(run, weather, assessments)
    for x in extra_numbers or []:
        allowed.update({round(x, 1), float(round(x))})
    if extra_numbers:  # percentages are often quoted as differences between levels or plans
        pcts = sorted({round(x, 2) for x in extra_numbers if 0 <= x <= 100})
        allowed.update(round(abs(a - b), 1) for a in pcts for b in pcts)
    unsupported = []
    for agent, text in texts.items():
        for tok in _NUM.findall(text or ""):
            v = float(tok.replace(",", ""))
            if abs(v) <= 3 or 1900 <= v <= 2100:  # ordinals, small counts, years
                continue
            if round(v, 1) not in allowed and float(round(v)) not in allowed:
                unsupported.append(f"{agent}: {tok}")
    checks.append(_c("numbers_traceable", "Every number in agent text traces to data", "explanation",
                     not unsupported, ", ".join(unsupported[:10]) or "all numbers found in the data",
                     severity="warning"))

    claims = [f"{agent}: \"{m.group(0)}\"" for agent, text in texts.items() for m in _ACTION_CLAIM.finditer(text or "")]
    checks.append(_c("no_action_claims", "No agent claims to have approved, dispatched, delivered or changed stock",
                     "explanation", not claims, "; ".join(claims) or "none found"))

    if brief is not None:
        ids = {a.location_id for a in assessments}
        unknown_ids = [i for i in brief.stale_location_ids + brief.unknown_stock_location_ids if i not in ids]
        checks.append(_c("brief_ids_exist", "Locations named by Field Intelligence exist", "explanation",
                         not unknown_ids, ", ".join(unknown_ids) or "all ids exist", severity="warning"))
    return checks


def verdict_of(checks: list[Check]) -> tuple[Verdict, bool]:
    plan_error = any(not c.passed and c.severity == "error" and c.scope in ("plan", "resource") for c in checks)
    expl_error = any(not c.passed and c.severity == "error" and c.scope == "explanation" for c in checks)
    if plan_error:
        return "reject", not expl_error
    if any(not c.passed for c in checks):
        return "warn", not expl_error
    return "pass", True


def build_report(checks: list[Check]) -> VerificationReport:
    v, reliable = verdict_of(checks)
    return VerificationReport(verdict=v, checks=checks, explanation_reliable=reliable)


# ----------------------------------------------------------------- multi-resource checks
_MOVE_CLAIM = re.compile(
    r"\b((?:jackets|blankets|mats|socks|caps|gloves|shawls|items|stock|thermals?)\s+(?:has|have|was|were)\s+been\s+"
    r"(?:moved|transferred|reserved|received|issued)|(?:the\s+)?coordinator\s+(?:has\s+)?approved|"
    r"(?:has|have)\s+been\s+reserved|human\s+approval\s+(?:was\s+)?(?:given|granted|obtained))\b", re.I)


def resource_checks(mrun, reqs, stock, plans, confirmations: dict[tuple[str, str], int], scenario_id: str,
                    now: datetime | None = None) -> list[Check]:
    """Deterministic checks of a multi-resource run against current requirements and of the ledger itself.

    ``reqs`` are current ResourceRequirements; ``stock`` current StockRecords; ``plans`` dispatch plans;
    ``confirmations`` counts delivery.confirmed audit events per (plan_id, line_id)."""
    now = now or datetime.now(timezone.utc)
    checks: list[Check] = []
    if mrun is not None:
        lines = mrun.optimised.lines
        by = {(q.location_id, q.resource_id): q for q in reqs}
        bad_q = [ln for ln in lines if ln.quantity <= 0 or int(ln.quantity) != ln.quantity]
        checks.append(_c("mr_quantities_valid", "Every multi-resource quantity is a positive whole number", "resource",
                         not bad_q, f"{len(bad_q)} invalid line(s)" if bad_q else f"{len(lines)} lines checked"))
        out: dict = defaultdict(int)
        inn: dict = defaultdict(int)
        for ln in lines:
            out[(ln.source_id, ln.resource_id)] += ln.quantity
            inn[(ln.destination_id, ln.resource_id)] += ln.quantity
        mismatch = []
        for ln in lines:
            d, s_ = by.get((ln.destination_id, ln.resource_id)), by.get((ln.source_id, ln.resource_id))
            if d is None or s_ is None or not (d.net_shortage or 0) > 0 or s_.surplus <= 0:
                other = [r for (loc, r), q in by.items() if loc == ln.destination_id and (q.net_shortage or 0) > 0]
                mismatch.append(f"{ln.source_id}→{ln.destination_id} {ln.resource_id}"
                                + (f" (destination is short of {', '.join(other[:3])} instead)" if other else ""))
        checks.append(_c("mr_no_substitution", "Each line moves the same resource the destination is short of, from a "
                         "source holding surplus of that resource", "resource", not mismatch,
                         "; ".join(mismatch[:6]) or "every line matches resource to resource"))
        over_s = [f"{k[0]}/{k[1]}: {v} > {by[k].surplus if k in by else 'missing'}"
                  for k, v in out.items() if k not in by or v > by[k].surplus or not by[k].surplus_eligible]
        checks.append(_c("mr_supply_current", "Sources still hold the verified, unreserved stock each line uses",
                         "resource", not over_s, "; ".join(over_s[:6]) or f"{len(out)} source-resource pairs covered"))
        stale_src = [f"{k[0]}/{k[1]} {by[k].state}" for k in out if k in by and by[k].state in ("STALE", "UNKNOWN")]
        checks.append(_c("mr_no_stale_source", "No allocation from stale or unknown stock", "resource", not stale_src,
                         ", ".join(stale_src) or "all sources current"))
        over_d = [f"{k[0]}/{k[1]}: {v} > {by[k].net_shortage if k in by else 'missing'}"
                  for k, v in inn.items() if k not in by or by[k].net_shortage is None or v > by[k].net_shortage]
        checks.append(_c("mr_demand_current", "No site receives more of a resource than its current net shortage",
                         "resource", not over_d, "; ".join(over_d[:6]) or f"{len(inn)} destination-resource pairs"))
        honest = not (mrun.fallback_used and mrun.solver_status.startswith("optimal")) and \
            (not mrun.fairness_relaxed or "relaxed" in mrun.solver_status)
        checks.append(_c("mr_solver_honest", "Solver status is honest: no fallback called optimal, relaxed fairness "
                         "declared", "resource", honest, f"status '{mrun.solver_status}', fallback {mrun.fallback_used}, "
                         f"{len(mrun.fairness_relaxed)} floor(s) relaxed"))
        age = (now - mrun.created_at).total_seconds() / 60
        checks.append(_c("mr_run_current", "The multi-resource run is for the current scenario and under 30 minutes "
                         "old", "resource", mrun.scenario_id == scenario_id and age <= _MAX_RUN_AGE_MIN,
                         f"scenario {mrun.scenario_id} vs {scenario_id}; {age:.0f} min old"))
        used = set(mrun.resources)
        unk = sorted({f"{q.location_id}/{q.resource_id}" for q in reqs
                      if q.resource_id in used and q.state in ("UNKNOWN", "STALE")})
        checks.append(_c("mr_unknown_stale_inputs", "No unknown or stale resource inputs", "resource", not unk,
                         f"{len(unk)} site-resource value(s) unknown or stale: {', '.join(unk[:40])}" if unk else "none",
                         severity="warning"))
    # ledger integrity, independent of any run
    expected: dict[str, int] = defaultdict(int)
    for p in plans:
        if getattr(p, "ledger", False) and p.status.value == "APPROVED":
            for ln in p.lines:
                if ln.status == "PENDING":
                    expected[f"STK-{ln.source_id}-{ln.resource_id}-ALL"] += ln.quantity
    wrong = [f"{r.id}: reserved {r.reserved}, approved plans hold {expected.get(r.id, 0)}"
             for r in stock if r.reserved != expected.get(r.id, 0)]
    checks.append(_c("mr_reservations_consistent", "Reserved stock equals what approved plans hold", "resource",
                     not wrong, "; ".join(wrong[:6]) or f"{sum(expected.values())} items reserved, all accounted for"))
    acct = []
    for p in plans:
        if not getattr(p, "ledger", False):
            continue
        for ln in p.lines:
            if ln.status not in ("DELIVERED", "SHORT", "FAILED"):
                continue
            got = (ln.delivered_quantity or 0) + (ln.received_damaged or 0)
            closed = sum(r["quantity"] for r in ln.reconciled)
            n = confirmations.get((p.id, ln.id), 0)
            if got + closed > ln.quantity or (ln.status == "DELIVERED" and (ln.delivered_quantity or 0) != ln.quantity):
                acct.append(f"{p.id}/{ln.id}: received {got} + reconciled {closed} vs dispatched {ln.quantity}")
            if n != 1:
                acct.append(f"{p.id}/{ln.id}: {n} delivery confirmations recorded (expected exactly 1)")
    checks.append(_c("mr_delivery_accounting", "Every confirmed line accounts for received, damaged, missing and "
                     "reconciled items, confirmed exactly once", "resource", not acct,
                     "; ".join(acct[:6]) or "all confirmed lines reconcile"))
    return checks


def movement_claims(texts: dict[str, str]) -> list[Check]:
    claims = [f"{agent}: \"{m.group(0)}\"" for agent, text in texts.items() for m in _MOVE_CLAIM.finditer(text or "")]
    return [_c("no_movement_or_approval_claims", "No agent claims stock was moved, reserved or received, or that a "
               "human approved", "explanation", not claims, "; ".join(claims) or "none found")]
