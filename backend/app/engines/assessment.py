"""Engines 2 & 3 — Warmth-gap detection and winter vulnerability scoring.

Expected People = Latest Headcount + Explicit Scenario Adjustment
Estimated Gap   = MAX(0, Expected People − Available Blankets)

Every input carries a provenance (VERIFIED / ESTIMATED / STALE / UNKNOWN).
Unknown values are never silently treated as zero: an unknown headcount makes
the gap UNKNOWN; an unknown street blanket count is assumed 0 *explicitly*
(conservative) and raised as a warning.

The priority score is an explainable *prototype* index for ordering relief
work. It is not a medically validated risk assessment.
"""
from __future__ import annotations

import math
from datetime import datetime

from app.domain.models import (
    Assessment, Location, LocationKind, Observation, OperationalSettings, Provenance,
    ScoreFactor, ValueWithProvenance, WeatherSnapshot,
)
from app.engines.scenarios import Scenario

CONFIDENCE = {Provenance.VERIFIED: 1.0, Provenance.ESTIMATED: 0.7, Provenance.STALE: 0.45, Provenance.UNKNOWN: 0.2}
EXPOSURE = {LocationKind.STREET: 1.0, LocationKind.SHELTER: 0.45, LocationKind.DEPOT: 0.0}
WEIGHTS = {"cold_exposure": 0.35, "gap_ratio": 0.35, "unmet_scale": 0.15, "data_uncertainty": 0.15}


def _age_h(now: datetime, t: datetime | None) -> float | None:
    return None if t is None else round(max(0.0, (now - t).total_seconds() / 3600), 1)


def classify_provenance(verified: bool, age_h: float | None, s: OperationalSettings) -> Provenance:
    if age_h is None:
        return Provenance.UNKNOWN
    if age_h > s.stale_hours:
        return Provenance.STALE
    if verified and age_h <= s.fresh_hours:
        return Provenance.VERIFIED
    return Provenance.ESTIMATED


def headcount_value(loc: Location, obs: Observation | None, now: datetime, s: OperationalSettings) -> ValueWithProvenance:
    if obs is not None:
        age = _age_h(now, obs.observed_at)
        prov = classify_provenance(obs.verified, age, s)
        note = None if obs.verified else "Field report not yet verified by a coordinator"
        return ValueWithProvenance(value=obs.headcount, provenance=prov, as_of=obs.observed_at, age_hours=age, note=note)
    if loc.baseline_headcount is not None:
        return ValueWithProvenance(value=loc.baseline_headcount, provenance=Provenance.ESTIMATED,
                                   note="No field observation — documented baseline estimate")
    return ValueWithProvenance(value=None, provenance=Provenance.UNKNOWN, note="No observation and no baseline")


def stock_value(loc: Location, obs: Observation | None, now: datetime, s: OperationalSettings,
                scenario: Scenario) -> ValueWithProvenance:
    mult = scenario.stock_multipliers.get(loc.id, 1.0)
    sim_note = f"Scenario adjustment ×{mult}" if mult != 1.0 else None
    if loc.kind == LocationKind.STREET:
        # stock at a street site = last observed blankets + deliveries recorded since (kept in loc.stock)
        if obs is None or obs.blankets_observed is None:
            return ValueWithProvenance(value=None, provenance=Provenance.UNKNOWN,
                                       note="Blankets on site never observed")
        age = _age_h(now, obs.observed_at)
        return ValueWithProvenance(value=loc.stock, provenance=classify_provenance(obs.verified, age, s),
                                   as_of=obs.observed_at, age_hours=age)
    if loc.stock_counted_at is None:
        # never counted: unknown, not zero (real shelters start here)
        return ValueWithProvenance(value=None, provenance=Provenance.UNKNOWN, note="Blanket stock never counted")
    age = _age_h(now, loc.stock_counted_at)
    return ValueWithProvenance(value=math.floor(loc.stock * mult), provenance=classify_provenance(loc.stock_verified, age, s),
                               as_of=loc.stock_counted_at, age_hours=age, note=sim_note)


def assess(
    locations: list[Location], latest_obs: dict[str, Observation], weather: WeatherSnapshot,
    scenario: Scenario, s: OperationalSettings, now: datetime,
) -> list[Assessment]:
    out: list[Assessment] = []
    sev = weather.severity.value
    cold_index = min(1.0, max(0.0, (14.0 - weather.tonight_min_c) / 14.0))

    for loc in locations:
        obs = latest_obs.get(loc.id)
        warnings: list[str] = []
        stock = stock_value(loc, obs, now, s, scenario)
        offline = (not loc.operational) or loc.id in scenario.offline_locations

        if loc.kind == LocationKind.DEPOT:
            hc = ValueWithProvenance(value=0, provenance=Provenance.VERIFIED, note="Collection point — no residents")
        else:
            hc = headcount_value(loc, obs, now, s)

        # ---------------------------------------------------------- expected people & gap
        expected = adjustment = gap = None
        if loc.kind != LocationKind.DEPOT and hc.value is not None:
            surge = s.surge_pct.get(loc.kind.value, {}).get(sev, 0.0)
            h = int(hc.value)
            expected = math.ceil(h * (1 + surge) * scenario.headcount_multiplier)
            adjustment = expected - h
        stock_for_gap = stock.value
        if loc.kind == LocationKind.STREET and stock.provenance == Provenance.UNKNOWN:
            stock_for_gap = 0
            warnings.append("Blanket count unknown — gap assumes 0 blankets on site (conservative); verify on arrival.")
        if expected is not None and stock_for_gap is not None:
            gap = max(0, expected - int(stock_for_gap))

        # ---------------------------------------------------------- surplus / supply
        surplus = 0
        if loc.kind == LocationKind.DEPOT:
            surplus = int(stock.value or 0)
        elif loc.kind == LocationKind.SHELTER and expected is not None and stock.value is not None:
            reserve = math.ceil(expected * s.shelter_reserve_pct)
            surplus = max(0, int(stock.value) - expected - reserve)
        if offline:
            surplus = 0
            warnings.append("Location offline in this scenario — stock cannot be dispatched.")

        placed = loc.lat is not None and loc.lon is not None
        if not placed:
            surplus = 0
            warnings.append("No map position yet — excluded from optimisation until a coordinator sets one.")

        block = None
        if surplus > 0:
            if stock.provenance != Provenance.VERIFIED and loc.id not in s.approved_unverified_sources:
                block = ("Stock count is stale" if stock.provenance == Provenance.STALE else "Stock not verified") + \
                        ". Requires coordinator approval before allocation."
        eligible = surplus > 0 and block is None

        # ---------------------------------------------------------- data-quality warnings
        if hc.provenance == Provenance.STALE:
            warnings.append(f"Headcount is {hc.age_hours} h old (stale > {s.stale_hours} h).")
        if hc.provenance == Provenance.UNKNOWN:
            warnings.append("Headcount unknown — demand cannot be estimated; excluded from optimisation.")
        if hc.note and hc.provenance == Provenance.ESTIMATED:
            warnings.append(hc.note + ".")
        if stock.provenance == Provenance.STALE and loc.kind != LocationKind.STREET:
            warnings.append(f"Stock count is {stock.age_hours} h old.")
        if loc.capacity and expected and expected > loc.capacity:
            warnings.append(f"Expected people ({expected}) exceed registered capacity ({loc.capacity}).")

        confidence = min(CONFIDENCE[hc.provenance], CONFIDENCE[stock.provenance])
        if loc.kind == LocationKind.STREET and stock.provenance == Provenance.UNKNOWN:
            confidence = min(confidence, CONFIDENCE[Provenance.UNKNOWN])

        # ---------------------------------------------------------- vulnerability score
        factors: list[ScoreFactor] = []
        score = None
        tier = "N/A"
        if loc.kind != LocationKind.DEPOT and expected is not None and gap is not None:
            gap_ratio = gap / expected if expected else 0.0
            unmet = min(1.0, math.log1p(gap) / math.log1p(100))
            exposure = EXPOSURE[loc.kind]
            raw = {
                "cold_exposure": (round(weather.tonight_min_c, 1), cold_index * exposure,
                                  f"Tonight's minimum {weather.tonight_min_c} °C → cold index {cold_index:.2f}; "
                                  f"{loc.kind.value} exposure factor {exposure}"),
                "gap_ratio": (gap_ratio, gap_ratio, f"{gap} of {expected} expected people lack a blanket"),
                "unmet_scale": (gap, unmet, f"log-scaled size of the unmet need ({gap} people, saturates at 100)"),
                "data_uncertainty": (confidence, 1 - confidence,
                                     f"Data confidence {confidence:.2f} — uncertain sites rank higher to prompt verification"),
            }
            labels = {"cold_exposure": "Cold exposure", "gap_ratio": "Warmth gap ratio",
                      "unmet_scale": "Scale of unmet need", "data_uncertainty": "Data uncertainty"}
            total = 0.0
            for key, (r, n, expl) in raw.items():
                c = WEIGHTS[key] * n * 100
                total += c
                factors.append(ScoreFactor(key=key, label=labels[key], raw=round(float(r), 3), normalised=round(n, 3),
                                           weight=WEIGHTS[key], contribution=round(c, 1), explanation=expl))
            score = round(total, 1)
            tier = "CRITICAL" if score >= 65 else "HIGH" if score >= 45 else "MODERATE" if score >= 25 else "LOW"

        if loc.kind == LocationKind.DEPOT:
            status = "SOURCE"
        elif gap is None:
            status = "UNKNOWN"
        elif gap > 0:
            status = "SHORTAGE"
        else:
            status = "SOURCE" if surplus > 0 else "COVERED"

        out.append(Assessment(
            location_id=loc.id, name=loc.name, kind=loc.kind, area=loc.area, lat=loc.lat, lon=loc.lon,
            headcount=hc, scenario_adjustment=adjustment, expected_people=expected, stock=stock, gap=gap,
            gap_status=status, surplus=surplus, supply_eligible=eligible, supply_block_reason=block,
            priority_score=score, priority_tier=tier, factors=factors,
            severity_weight=round(1 + 4 * (score or 0) / 100, 3), confidence=round(confidence, 2),
            warnings=warnings, simulated=loc.simulated,
        ))
    return out
