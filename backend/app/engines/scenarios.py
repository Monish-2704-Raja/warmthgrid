"""Winter scenario simulator. LIVE uses the real Open-Meteo forecast and the
current dataset; A/B/C overlay clearly-labelled simulated conditions."""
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


SCENARIOS: dict[str, Scenario] = {
    "LIVE": Scenario(
        id="LIVE", name="Live forecast",
        description="Real Open-Meteo forecast for Delhi applied to the pilot dataset.",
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
}


def get_scenario(scenario_id: str) -> Scenario:
    return SCENARIOS.get(scenario_id, SCENARIOS["LIVE"])
