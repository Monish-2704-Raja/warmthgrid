"""Data modes and winter scenarios.

REAL is the live-data mode: only real sources (Open-Meteo, SACHET, DUSIB shelters, real field reports and
stock counts). Nothing simulated is shown and unknown values stay unknown.
Every other scenario is DEMO mode on the simulated pilot dataset: LIVE applies the real forecast to the
simulated sites; A/B/C overlay clearly-labelled simulated conditions."""
from __future__ import annotations

from pydantic import BaseModel


class Scenario(BaseModel):
    id: str
    name: str
    description: str
    simulated_weather: bool
    tonight_min_c: float | None = None
    today_max_c: float | None = None
    wind_kmh: float | None = None
    humidity_pct: float | None = None
    # stock multipliers applied to named locations (inventory disruption)
    stock_multipliers: dict[str, float] = {}
    offline_locations: list[str] = []
    headcount_multiplier: float = 1.0
    incoming_delayed: bool = False  # confirmed supplier deliveries slip beyond the planning horizon
    real_data: bool = False  # True only for REAL: real locations and records, never simulated ones


SCENARIOS: dict[str, Scenario] = {
    "REAL": Scenario(
        id="REAL", name="Live data",
        description="Real sources only: Open-Meteo forecast, SACHET alerts, DUSIB shelter occupancy and real field "
                    "reports. Blanket stock is unknown until counted; sites need a map position before optimisation.",
        simulated_weather=False, real_data=True,
    ),
    "LIVE": Scenario(
        id="LIVE", name="Real forecast, demo sites",
        description="Real Open-Meteo forecast for Delhi applied to the simulated pilot dataset.",
        simulated_weather=False,
    ),
    "A": Scenario(
        id="A", name="Normal winter night",
        description="Typical December night: minimum 9 °C, light wind. No disruption.",
        simulated_weather=True, tonight_min_c=9.0, today_max_c=21.0, wind_kmh=6.0, humidity_pct=70,
    ),
    "B": Scenario(
        id="B", name="Severe cold wave",
        description="Minimum 2.5 °C with northwesterly wind; more people seek shelter and street counts rise 15%.",
        simulated_weather=True, tonight_min_c=2.5, today_max_c=13.0, wind_kmh=14.0, humidity_pct=88,
        headcount_multiplier=1.15,
    ),
    "C": Scenario(
        id="C", name="Inventory disruption",
        description="Cold night (5 °C). Karol Bagh warehouse inaccessible; Lajpat Nagar stock halved after water damage.",
        simulated_weather=True, tonight_min_c=5.0, today_max_c=16.0, wind_kmh=10.0, humidity_pct=82,
        stock_multipliers={"D2": 0.5}, offline_locations=["D1"],
    ),
    "D": Scenario(
        id="D", name="Sudden population increase",
        description="Cold night (5 °C). An eviction drive and the cold push 35% more people to every site tonight.",
        simulated_weather=True, tonight_min_c=5.0, today_max_c=15.0, wind_kmh=9.0, humidity_pct=80,
        headcount_multiplier=1.35,
    ),
    "E": Scenario(
        id="E", name="Delayed incoming stock",
        description="Cold night (5 °C). Every confirmed supplier delivery slips beyond the 24 h planning horizon, so "
                    "shelters waiting for jackets and mats cannot count on them.",
        simulated_weather=True, tonight_min_c=5.0, today_max_c=16.0, wind_kmh=10.0, humidity_pct=82,
        incoming_delayed=True,
    ),
    "F": Scenario(
        id="F", name="Warehouse stock loss",
        description="Cold, windy night (4 °C, 16 km/h). A roof collapse at the Karol Bagh warehouse destroys 60% of "
                    "its usable stock of every resource.",
        simulated_weather=True, tonight_min_c=4.0, today_max_c=14.0, wind_kmh=16.0, humidity_pct=85,
        stock_multipliers={"D1": 0.4},
    ),
}


def get_scenario(scenario_id: str) -> Scenario:
    return SCENARIOS.get(scenario_id, SCENARIOS["LIVE"])


def mode_of(scenario: Scenario) -> str:
    return "LIVE" if scenario.real_data else "DEMO"
