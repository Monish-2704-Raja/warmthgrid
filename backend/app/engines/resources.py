"""Multi-resource catalogue, daily demand and shortage/surplus engine.

PLANNING ASSUMPTION — NOT AN OFFICIAL STANDARD. Every ratio, share, factor and load unit below is a configurable
prototype operating policy chosen by the WarmthGrid team for planning. None is a humanitarian or government standard,
and none is learned from data: there is no historical distribution data to learn from.

REUSABLE (blankets, mats): a service level held at a site, not consumed nightly.
    target       = ceil(expected_people × per_person × weather_factor) + reserve
    net_shortage = max(0, target − projected_usable_supply)
ISSUED (clothing): handed out and kept.
    issue_target = ceil(eligible_people × per_person × weather_factor),  eligible = ceil(expected × share × factor)
    remaining    = max(0, issue_target − confirmed issues in the last ``issue_window_days``)
    net_shortage = max(0, remaining + reserve − projected_usable_supply)
projected_usable_supply = on_hand − quarantined − reserved + confirmed incoming (inside the horizon)
                          + quantities already in transit to the site.
Expected people come from the existing assessment engine (headcount + explicit scenario surge), unchanged.
"""
from __future__ import annotations

import math
from collections import defaultdict
from datetime import datetime, timedelta

from app.domain.models import Assessment, OperationalSettings, Provenance, WeatherSnapshot
from app.domain.resources import (
    PLANNING_ASSUMPTION, STATE_RANK, IssueRecord, ResourceClass, ResourceDef, ResourceRequirement,
    SiteResourceSummary, StockRecord,
)
from app.engines.assessment import classify_provenance

R, I = ResourceClass.REUSABLE, ResourceClass.ISSUED

CATALOGUE: list[ResourceDef] = [
    ResourceDef(id="blankets", name="Blankets and quilts", category="bedding", resource_class=R, reusable=True,
                description="Blankets and quilts held at a site for people sleeping there.",
                suitability="All adults and children; shelters and street sites.", per_person=1.0, load_units=1.0,
                issue_policy="Held as a service level: 1 per expected person (1.5 in a severe cold wave) plus the "
                             "shelter reserve. Not consumed nightly."),
    ResourceDef(id="mats", name="Sleeping mats", category="bedding", resource_class=R, reusable=True,
                description="Insulating mats that keep people off cold floors.",
                suitability="Shelters and street sites where people sleep on the ground.", per_person=1.0,
                load_units=1.5, issue_policy="Held as a service level: 1 per expected person plus the reserve."),
    ResourceDef(id="jackets", name="Jackets and coats", category="outerwear", resource_class=I, reusable=False,
                description="Warm outer jackets and coats.", sizes=["S", "M", "L", "XL"],
                suitability="Adults; sizes S–XL recorded but not optimised.", per_person=1.0, load_units=0.8,
                eligible_share={"shelter": 0.3, "street": 0.8},
                issue_policy="1 per eligible person per issue window; eligible = 30 % of shelter / 80 % of street "
                             "expected people (×1.25 in a severe cold wave, capped at 100 %)."),
    ResourceDef(id="thermals", name="Sweaters and thermal wear", category="clothing", resource_class=I, reusable=False,
                description="Sweaters and thermal inner wear.", sizes=["S", "M", "L", "XL"],
                suitability="Adults and older children.", per_person=1.0, load_units=0.4,
                eligible_share={"shelter": 0.4, "street": 0.8},
                issue_policy="1 per eligible person per window; eligible 40 % shelter / 80 % street "
                             "(×1.25 when tonight's minimum is 4 °C or lower)."),
    ResourceDef(id="socks", name="Socks", category="clothing", resource_class=I, reusable=False,
                description="Woollen or thick socks (pairs).", unit="pair", suitability="Everyone.",
                per_person=1.0, load_units=0.05, eligible_share={"shelter": 0.5, "street": 1.0},
                issue_policy="1 pair per eligible person per window (2 when rain is forecast); eligible 50 % "
                             "shelter / 100 % street."),
    ResourceDef(id="caps", name="Winter caps", category="accessories", resource_class=I, reusable=False,
                description="Woollen caps.", suitability="Everyone.", per_person=1.0, load_units=0.08,
                eligible_share={"shelter": 0.3, "street": 0.7},
                issue_policy="1 per eligible person per window; eligible 30 % shelter / 70 % street "
                             "(×1.25 when wind is 15 km/h or more)."),
    ResourceDef(id="gloves", name="Gloves", category="accessories", resource_class=I, reusable=False,
                description="Gloves (pairs).", unit="pair", suitability="Everyone.", per_person=1.0,
                load_units=0.05, eligible_share={"shelter": 0.2, "street": 0.6},
                issue_policy="1 pair per eligible person per window; eligible 20 % shelter / 60 % street "
                             "(×1.25 when wind is 15 km/h or more)."),
    ResourceDef(id="shawls", name="Shawls and scarves", category="accessories", resource_class=I, reusable=False,
                description="Shawls, mufflers and scarves.", suitability="Everyone.", per_person=1.0,
                load_units=0.3, eligible_share={"shelter": 0.3, "street": 0.6},
                issue_policy="1 per eligible person per window; eligible 30 % shelter / 60 % street "
                             "(×1.25 when wind is 15 km/h or more)."),
]
CATALOGUE_BY_ID = {r.id: r for r in CATALOGUE}
TIER1 = ["blankets", "jackets"]

# Severity multiplies REUSABLE per-person coverage and ISSUED eligibility. PLANNING ASSUMPTION.
SEVERITY_FACTOR: dict[str, dict[str, float]] = {
    "blankets": {"NORMAL": 1.0, "COLD": 1.0, "SEVERE": 1.5},
    "mats": {"NORMAL": 1.0, "COLD": 1.0, "SEVERE": 1.0},
    "jackets": {"NORMAL": 1.0, "COLD": 1.0, "SEVERE": 1.25},
    "thermals": {"NORMAL": 1.0, "COLD": 1.0, "SEVERE": 1.0},
    "socks": {"NORMAL": 1.0, "COLD": 1.0, "SEVERE": 1.0},
    "caps": {"NORMAL": 1.0, "COLD": 1.0, "SEVERE": 1.0},
    "gloves": {"NORMAL": 1.0, "COLD": 1.0, "SEVERE": 1.0},
    "shawls": {"NORMAL": 1.0, "COLD": 1.0, "SEVERE": 1.0},
}

# Extra weather rules. ``applies`` = "eligibility" (ISSUED share) or "quantity" (items per person). PLANNING ASSUMPTION.
WEATHER_RULES: list[dict] = [
    {"id": "cold-night-thermals", "resources": ["thermals"], "field": "tonight_min_c", "op": "<=", "threshold": 4.0,
     "factor": 1.25, "applies": "eligibility", "reason": "Tonight's minimum is 4 °C or lower"},
    {"id": "wind-head-hands", "resources": ["caps", "gloves", "shawls"], "field": "wind_kmh", "op": ">=",
     "threshold": 15.0, "factor": 1.25, "applies": "eligibility", "reason": "Wind is 15 km/h or more"},
    {"id": "rain-socks", "resources": ["socks"], "field": "precipitation_mm", "op": ">=", "threshold": 1.0,
     "factor": 2.0, "applies": "quantity", "reason": "Rain of 1 mm or more is forecast today (wet socks)"},
]


def catalogue() -> dict:
    return {"resources": [r.model_dump() for r in CATALOGUE], "severity_factor": SEVERITY_FACTOR,
            "weather_rules": WEATHER_RULES, "label": PLANNING_ASSUMPTION}


def weather_inputs(w: WeatherSnapshot) -> dict:
    precip = None
    if w.daily:
        precip = w.daily[0].get("precipitation_mm")
    return {"severity": w.severity.value, "tonight_min_c": w.tonight_min_c, "today_max_c": w.today_max_c,
            "wind_kmh": w.wind_kmh, "precipitation_mm": precip, "source": w.source, "simulated": w.simulated,
            "stale": w.stale, "fetched_at": w.fetched_at.isoformat()}


def _factors(res: ResourceDef, wx: dict) -> tuple[float, float, list[str]]:
    """(eligibility_or_coverage factor, quantity factor, reasons) for one resource under the weather inputs."""
    sev = wx["severity"]
    f_cov = SEVERITY_FACTOR.get(res.id, {}).get(sev, 1.0)
    f_qty = 1.0
    reasons = []
    if f_cov != 1.0:
        what = "coverage per person" if res.resource_class == R else "eligible share"
        reasons.append(f"{sev} night: {what} ×{f_cov}")
    for rule in WEATHER_RULES:
        if res.id not in rule["resources"]:
            continue
        v = wx.get(rule["field"])
        if v is None:
            continue
        hit = v <= rule["threshold"] if rule["op"] == "<=" else v >= rule["threshold"]
        if hit:
            if rule["applies"] == "quantity":
                f_qty *= rule["factor"]
            else:
                f_cov *= rule["factor"]
            reasons.append(f"{rule['reason']} ({rule['field']} = {v}): ×{rule['factor']} {rule['applies']}")
    return f_cov, f_qty, reasons


def aggregate_stock(records: list[StockRecord], s: OperationalSettings, now: datetime,
                    stock_multiplier: float = 1.0, incoming_delayed: bool = False) -> dict:
    """Sum the size records of one (site, resource). Provenance is the weakest of the records."""
    if not records:
        return {"on_hand": None, "usable": None, "reserved": 0, "quarantined": 0, "incoming": 0,
                "provenance": Provenance.UNKNOWN, "age": None}
    worst, age_max = Provenance.VERIFIED, 0.0
    order = [Provenance.VERIFIED, Provenance.ESTIMATED, Provenance.STALE, Provenance.UNKNOWN]
    on_hand = reserved = quarantined = incoming = 0
    for r in records:
        age = None if r.counted_at is None else max(0.0, (now - r.counted_at).total_seconds() / 3600)
        prov = classify_provenance(r.verified, age, s)
        if order.index(prov) > order.index(worst):
            worst = prov
        age_max = max(age_max, age or 0.0)
        on_hand += r.on_hand
        reserved += r.reserved
        quarantined += r.quarantined
        if r.incoming_confirmed and not incoming_delayed and (
                r.incoming_eta is None or r.incoming_eta <= now + timedelta(hours=s.incoming_horizon_hours)):
            incoming += r.incoming_confirmed
    if stock_multiplier != 1.0:  # scenario: lost or damaged stock (simulated)
        good = on_hand - quarantined
        on_hand = quarantined + math.floor(good * stock_multiplier)
        reserved = min(reserved, on_hand - quarantined)
    return {"on_hand": on_hand, "usable": max(0, on_hand - quarantined - reserved), "reserved": reserved,
            "quarantined": quarantined, "incoming": incoming, "provenance": worst,
            "age": round(age_max, 1) if worst != Provenance.UNKNOWN else None}


def requirements(
    assessments: list[Assessment], stock: list[StockRecord], issues: list[IssueRecord],
    inbound: dict[tuple[str, str], int], weather: WeatherSnapshot, s: OperationalSettings, now: datetime,
    scenario, resources: list[str] | None = None, demand_multiplier: float = 1.0,
    approved_unverified: list[str] | None = None,
) -> list[ResourceRequirement]:
    """Daily requirement, supply and shortage/surplus state for every (site, resource)."""
    res_ids = list(dict.fromkeys(resources or [r.id for r in CATALOGUE if r.active]))  # a repeat is not more demand
    wx = weather_inputs(weather)
    by_key: dict[tuple[str, str], list[StockRecord]] = defaultdict(list)
    for r in stock:
        by_key[(r.location_id, r.resource_id)].append(r)
    window_start = now - timedelta(days=s.issue_window_days)
    issued: dict[tuple[str, str], int] = defaultdict(int)
    for x in issues:
        if x.issued_at >= window_start:
            issued[(x.location_id, x.resource_id)] += x.quantity
    approved = set(s.approved_unverified_sources) | set(approved_unverified or [])
    offline_ids = set(getattr(scenario, "offline_locations", []) or [])
    mults = getattr(scenario, "stock_multipliers", {}) or {}
    delayed = bool(getattr(scenario, "incoming_delayed", False))
    date = now.date().isoformat()
    out: list[ResourceRequirement] = []
    for a in assessments:
        kind = a.kind.value
        expected = None
        if a.expected_people is not None:
            expected = math.ceil(a.expected_people * demand_multiplier) if kind != "depot" else 0
        offline = a.location_id in offline_ids or any(w.startswith("Location offline") for w in a.warnings)
        placed = a.lat is not None and a.lon is not None
        for rid in res_ids:
            res = CATALOGUE_BY_ID[rid]
            f_cov, f_qty, wreasons = _factors(res, wx)
            notes: list[str] = []
            complete = True
            # ---------------------------------------------------- supply at the site
            if kind == "street" and rid == "blankets":
                # legacy semantics: blankets observed in people's hands at a street site
                sv = a.stock
                st = {"on_hand": None if sv.value is None else int(sv.value), "reserved": 0, "quarantined": 0,
                      "incoming": 0, "provenance": sv.provenance, "age": sv.age_hours}
                st["usable"] = st["on_hand"]
                if st["on_hand"] is None:
                    st["on_hand"] = st["usable"] = 0
                    complete = False
                    notes.append("Blankets in people's hands never observed — assumed 0 (conservative).")
            elif kind == "street":
                st = {"on_hand": 0, "usable": 0, "reserved": 0, "quarantined": 0, "incoming": 0,
                      "provenance": Provenance.VERIFIED, "age": None}
                if res.resource_class == R:
                    complete = False
                    notes.append(f"{res.name} in people's hands are not tracked at street sites — assumed 0.")
            else:
                st = aggregate_stock(by_key.get((a.location_id, rid), []), s, now, mults.get(a.location_id, 1.0),
                                     delayed)
            inb = inbound.get((a.location_id, rid), 0)
            # ---------------------------------------------------- demand
            reserve = 0
            eligible = target = remaining = None
            issued_w = issued.get((a.location_id, rid), 0)
            if kind == "depot":
                target = remaining = 0
            elif expected is not None:
                if res.resource_class == R:
                    base = math.ceil(expected * res.per_person * f_cov * f_qty)
                    reserve = math.ceil(base * s.shelter_reserve_pct) if kind == "shelter" else 0
                    target = base + reserve
                    remaining = target
                    eligible = expected
                else:
                    share = min(1.0, res.eligible_share.get(kind, 0.0) * f_cov)
                    eligible = math.ceil(expected * share)
                    target = math.ceil(eligible * res.per_person * f_qty)
                    remaining = max(0, target - issued_w)
                    reserve = math.ceil(remaining * s.shelter_reserve_pct) if kind == "shelter" else 0
                    remaining += reserve
            # ---------------------------------------------------- shortage / surplus
            projected = None
            if st["usable"] is not None:
                projected = st["usable"] + st["incoming"] + inb
            net = None if (remaining is None or projected is None) else max(0, remaining - projected)
            surplus = 0
            if st["usable"] is not None and remaining is not None and kind != "street":
                surplus = max(0, st["usable"] - remaining)
            block = None
            if surplus > 0:
                if offline:
                    block = "Site offline in this scenario"
                elif not placed:
                    block = "No map position"
                elif st["provenance"] == Provenance.STALE:
                    block = f"Stock count is stale ({st['age']} h old) — recount before moving it"
                elif st["provenance"] != Provenance.VERIFIED and a.location_id not in approved:
                    block = "Stock count not verified — needs coordinator approval"
            # ---------------------------------------------------- state and explanation
            if kind != "depot" and expected is None:
                state, why = "UNKNOWN", "Headcount unknown — requirement cannot be calculated."
                complete = False
            elif st["on_hand"] is None:
                state, why = "UNKNOWN", f"{res.name} stock never counted here — not treated as available."
                complete = False
            elif st["provenance"] == Provenance.STALE:
                state = "STALE"
                why = (f"Stock count is {st['age']} h old (stale > {s.stale_hours:g} h); "
                       f"estimated shortage {net}. Recount before relying on it.")
                complete = False
            elif net and net > 0:
                ratio = net / remaining if remaining else 1.0
                state = "CRITICAL_SHORTAGE" if ratio >= s.critical_shortage_ratio else "MODERATE_SHORTAGE"
                why = (f"Needs {remaining}, projected supply {projected} → short {net} "
                       f"({ratio:.0%} of requirement; critical at ≥{s.critical_shortage_ratio:.0%}).")
            elif surplus > 0:
                state = "SURPLUS"
                why = f"Holds {st['usable']} usable against a requirement of {remaining}: {surplus} could move" + (
                    f", but blocked: {block}." if block else ".")
            else:
                state = "ADEQUATE"
                why = (f"Requirement {remaining} covered by projected supply {projected}." if kind != "depot"
                       else "Collection point with no usable surplus.")
            if res.resource_class == I and kind != "depot" and expected is not None:
                why += (f" Issue target {target} for {eligible} eligible people; {issued_w} already issued in the "
                        f"last {s.issue_window_days} days are not counted again.")
            if wreasons:
                why += " Weather: " + "; ".join(wreasons) + "."
            if notes:
                why += " " + " ".join(notes)
            out.append(ResourceRequirement(
                location_id=a.location_id, location_name=a.name, kind=kind, resource_id=rid,
                resource_class=res.resource_class, planning_date=date, expected_people=expected,
                eligible_people=eligible, target=target, reserve=reserve, issued_in_window=issued_w,
                remaining_requirement=remaining, on_hand=st["on_hand"], usable=st["usable"], reserved=st["reserved"],
                quarantined=st["quarantined"], incoming_confirmed=st["incoming"], in_transit_inbound=inb,
                projected_supply=projected, net_shortage=net, surplus=surplus,
                surplus_eligible=surplus > 0 and block is None, surplus_block_reason=block,
                stock_provenance=st["provenance"], stock_age_hours=st["age"], state=state, explanation=why,
                weather_adjustments=wreasons, data_complete=complete, simulated=a.simulated,
            ))
    return out


def with_bands(base: list[ResourceRequirement], low: list[ResourceRequirement],
               high: list[ResourceRequirement]) -> list[ResourceRequirement]:
    lo = {(r.location_id, r.resource_id): r.net_shortage for r in low}
    hi = {(r.location_id, r.resource_id): r.net_shortage for r in high}
    return [r.model_copy(update={"low": lo.get((r.location_id, r.resource_id)),
                                 "high": hi.get((r.location_id, r.resource_id))}) for r in base]


def site_summaries(reqs: list[ResourceRequirement]) -> list[SiteResourceSummary]:
    """A site's state is its worst essential resource: plenty of one item never hides a critical shortage of another."""
    by_site: dict[str, list[ResourceRequirement]] = defaultdict(list)
    for r in reqs:
        by_site[r.location_id].append(r)
    out = []
    for sid, rs in by_site.items():
        essential = [r for r in rs if CATALOGUE_BY_ID[r.resource_id].essential]
        worst = min(essential, key=lambda r: STATE_RANK[r.state])
        crit = [r.resource_id for r in essential if r.state == "CRITICAL_SHORTAGE"]
        unk = [r.resource_id for r in essential if r.state in ("UNKNOWN", "STALE")]
        state = worst.state
        expl = (f"Worst resource: {CATALOGUE_BY_ID[worst.resource_id].name} ({worst.state.replace('_', ' ')})."
                + (f" Critical: {', '.join(crit)}." if crit else "")
                + (f" Unknown or stale: {', '.join(unk)}." if unk else ""))
        out.append(SiteResourceSummary(location_id=sid, location_name=rs[0].location_name, kind=rs[0].kind,
                                       state=state, explanation=expl, critical_resources=crit,
                                       unknown_resources=unk))
    return sorted(out, key=lambda x: (STATE_RANK[x.state], x.location_id))
