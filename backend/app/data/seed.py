"""Simulated Delhi pilot dataset.

SIMULATED DATA — NOT VERIFIED FIELD OBSERVATIONS.

Location names refer to *neighbourhoods* (coordinates are approximate
neighbourhood centroids taken from OpenStreetMap). They are NOT records of
real operating shelters. Delhi's government night shelters are run by the
Delhi Urban Shelter Improvement Board (DUSIB, https://delhishelterboard.in);
no DUSIB operational figures are reproduced here. Headcounts, stock levels,
timestamps and verification states are generated for demonstration only.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.domain.models import Location, LocationKind, Observation

SIM = "SIMULATED DATA — NOT VERIFIED FIELD OBSERVATIONS. Coordinates: approximate OSM neighbourhood centroid."

# id, name, kind, area, lat, lon, capacity, baseline, stock, stock_verified, stock_age_h
_LOCATIONS: list[tuple] = [
    ("S1", "Yamuna Pushta shelter", "shelter", "North-East", 28.6608, 77.2410, 120, None, 112, True, 2),
    ("S2", "Sarai Kale Khan shelter", "shelter", "South-East", 28.5893, 77.2575, 100, None, 70, True, 5),
    ("S3", "Jama Masjid shelter", "shelter", "Central", 28.6507, 77.2334, 80, None, 92, False, 9),
    ("S4", "Kashmere Gate shelter", "shelter", "North", 28.6675, 77.2283, 150, None, 120, True, 16),
    ("S5", "Connaught Place shelter", "shelter", "Central", 28.6315, 77.2167, 60, None, 78, True, 1),
    ("S6", "Okhla shelter", "shelter", "South", 28.5308, 77.2710, 70, None, 40, True, 3),
    ("S7", "Shahdara shelter", "shelter", "East", 28.6730, 77.2890, 90, 65, 60, True, 4),
    ("T1", "ISBT flyover", "street", "North", 28.6670, 77.2320, None, None, 5, False, 1),
    ("T2", "Nizamuddin flyover", "street", "South-East", 28.5880, 77.2460, None, None, 4, False, 4),
    ("T3", "AIIMS hospital perimeter", "street", "South", 28.5672, 77.2100, None, None, 10, False, 2),
    ("T4", "New Delhi Railway Station", "street", "Central", 28.6430, 77.2195, None, None, 12, False, 14),
    ("T5", "Chandni Chowk", "street", "Central", 28.6562, 77.2300, None, None, 2, False, 6),
    ("T6", "ITO bridge underpass", "street", "Central", 28.6280, 77.2490, None, None, 0, False, 30),
    ("T7", "Azadpur Mandi", "street", "North-West", 28.7070, 77.1760, None, 25, 0, False, 40),
    ("D1", "Karol Bagh warehouse", "depot", "Central-West", 28.6519, 77.1909, None, None, 180, True, 1),
    ("D2", "Lajpat Nagar collection point", "depot", "South", 28.5677, 77.2433, None, None, 90, True, 3),
    ("D3", "Laxmi Nagar collection point", "depot", "East", 28.6304, 77.2773, None, None, 60, False, 20),
]

# location_id, headcount, blankets_observed, age_h, verified, reporter
_OBSERVATIONS: list[tuple] = [
    ("S1", 70, None, 2, True, "sim-volunteer-01"),
    ("S2", 85, None, 5, True, "sim-volunteer-02"),
    ("S3", 60, None, 9, False, "sim-volunteer-03"),
    ("S4", 130, None, 16, True, "sim-volunteer-04"),
    ("S5", 40, None, 1, True, "sim-volunteer-05"),
    ("S6", 55, None, 3, True, "sim-volunteer-06"),
    # S7: no headcount observation — baseline estimate only
    ("T1", 30, 5, 1, True, "sim-volunteer-07"),
    ("T2", 22, 4, 4, False, "sim-volunteer-08"),
    ("T3", 45, 10, 2, True, "sim-volunteer-09"),
    ("T4", 38, 12, 14, True, "sim-volunteer-10"),
    ("T5", 18, 2, 6, True, "sim-volunteer-11"),
    ("T6", 15, 0, 30, False, "sim-volunteer-12"),
    # T7: no observation — baseline estimate only
]


def build_seed(now: datetime | None = None) -> tuple[list[Location], list[Observation]]:
    now = now or datetime.now(timezone.utc)
    locations = [
        Location(
            id=i, name=n, kind=LocationKind(k), area=a, lat=la, lon=lo, capacity=cap,
            baseline_headcount=base, stock=st, stock_verified=sv,
            stock_counted_at=now - timedelta(hours=age), source_note=SIM,
        )
        for (i, n, k, a, la, lo, cap, base, st, sv, age) in _LOCATIONS
    ]
    observations = [
        Observation(
            id=f"OBS-SEED-{loc}", location_id=loc, headcount=h, blankets_observed=b,
            observed_at=now - timedelta(hours=age), reporter=rep, verified=v,
            verified_by="sim-coordinator" if v else None, notes="Seeded simulated observation",
        )
        for (loc, h, b, age, v, rep) in _OBSERVATIONS
    ]
    return locations, observations
