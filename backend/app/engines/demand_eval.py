"""Score past demand estimates against the headcounts reported after them.

Pairing: each later observation at a site is matched with the most recent
estimate made before it (within max_lag_hours) and built from an earlier
headcount. One pair per observation, so repeated planning runs between two
reports are not counted several times.

The current estimator (latest headcount + stated weather surge) is compared
with a persistence baseline (the headcount the estimate was built from) on the
same pairs. Nothing is retrained or changed automatically: this only measures.
"""
from __future__ import annotations

from datetime import timedelta

from app.domain.models import DemandEstimate, Observation

MIN_PRELIMINARY = 10
MIN_MEASURED = 30


def evaluate(estimates: list[DemandEstimate], observations: list[Observation], max_lag_hours: float = 48.0) -> dict:
    by_id = {o.id: o for o in observations}
    by_loc: dict[str, list[DemandEstimate]] = {}
    for e in estimates:
        by_loc.setdefault(e.location_id, []).append(e)
    for lst in by_loc.values():
        lst.sort(key=lambda e: e.estimated_at)
    lag = timedelta(hours=max_lag_hours)
    pairs = []
    for o in sorted(observations, key=lambda x: x.observed_at):
        cands = [e for e in by_loc.get(o.location_id, [])
                 if e.estimated_at < o.observed_at <= e.estimated_at + lag and e.basis_observation_id != o.id
                 and (e.basis_observed_at is None or e.basis_observed_at < o.observed_at)]
        if not cands:
            continue
        e = cands[-1]
        basis = by_id.get(e.basis_observation_id or "")
        pairs.append({
            "location_id": o.location_id, "estimate_id": e.id, "observation_id": o.id,
            "estimated_at": e.estimated_at, "observed_at": o.observed_at,
            "lag_hours": round((o.observed_at - e.estimated_at).total_seconds() / 3600, 1),
            "low": e.low, "base": e.base, "high": e.high, "actual": o.headcount,
            "persistence": basis.headcount if basis else None, "verified": o.verified,
        })
    n = len(pairs)
    status = ("INSUFFICIENT_DATA" if n < MIN_PRELIMINARY else "PRELIMINARY" if n < MIN_MEASURED else "MEASURED")
    out = {"pairs_found": n, "status": status, "max_lag_hours": max_lag_hours,
           "estimates_stored": len(estimates), "observations_considered": len(observations),
           "thresholds": {"preliminary": MIN_PRELIMINARY, "measured": MIN_MEASURED},
           "metrics": None, "baseline": None, "recent_pairs": pairs[-50:],
           "note": ("Accuracy is not claimed until enough later headcounts exist." if n < MIN_PRELIMINARY else
                    "Measured on stored estimates and later field headcounts; no model is changed automatically.")}
    if n == 0:
        return out
    err = [p["actual"] - p["base"] for p in pairs]
    out["metrics"] = {
        "mae": round(sum(abs(x) for x in err) / n, 2),
        "bias_actual_minus_estimate": round(sum(err) / n, 2),
        "mape_pct": _mape([(p["actual"], p["base"]) for p in pairs]),
        "band_coverage_pct": round(100 * sum(p["low"] <= p["actual"] <= p["high"] for p in pairs) / n, 1),
        "above_high_pct": round(100 * sum(p["actual"] > p["high"] for p in pairs) / n, 1),
        "below_low_pct": round(100 * sum(p["actual"] < p["low"] for p in pairs) / n, 1),
    }
    same = [p for p in pairs if p["persistence"] is not None]
    if same:
        m = len(same)
        out["baseline"] = {
            "name": "persistence (last headcount, no surge)", "pairs": m,
            "mae_current": round(sum(abs(p["actual"] - p["base"]) for p in same) / m, 2),
            "mae_persistence": round(sum(abs(p["actual"] - p["persistence"]) for p in same) / m, 2),
        }
    return out


def _mape(rows: list[tuple[int, int]]) -> float | None:
    rows = [(a, b) for a, b in rows if a > 0]
    return round(100 * sum(abs(a - b) / a for a, b in rows) / len(rows), 1) if rows else None
