"""Open-Meteo forecast as a connector. Reuses the existing weather engine's fetch and normaliser.

A successful refresh also feeds the weather engine's cache, so a scheduled refresh updates what
the app shows. Open-Meteo's free API is for non-commercial use; commercial use needs their
paid plan (flagged in docs/DATA_SOURCES.md).
"""
from __future__ import annotations

from datetime import datetime

from app.connectors.base import Collected, Connector, ConnectorSpec, SourceState, utcnow
from app.engines.weather import OPEN_METEO_URL, WeatherService, normalise


class OpenMeteoConnector(Connector):
    spec = ConnectorSpec(
        id="open-meteo", name="Open-Meteo forecast", publisher="Open-Meteo.com (CC BY 4.0 data)",
        url=OPEN_METEO_URL, schedule_s=900, max_age_s=3 * 3600, schema_version="open-meteo-forecast-v1/1",
        terms="Free API for non-commercial use with attribution; commercial use needs a paid plan.",
        kind="forecast", timeout_s=6.0)

    def __init__(self, settings, weather: WeatherService, client=None):
        super().__init__(settings, client)
        self.weather = weather

    def enabled(self):
        if self.settings.weather_offline:
            return False, "offline mode (WG_WEATHER_OFFLINE=true)"
        return True, None

    def collect(self, prev: SourceState | None) -> Collected:
        raw = self.weather._fetch()  # existing timeout + retry policy
        snap = normalise(raw, self.settings, utcnow())
        self.weather.ingest(snap)
        cur_time = (raw.get("current") or {}).get("time")
        source_time = None
        if cur_time:
            source_time = datetime.fromisoformat(cur_time + ("+05:30" if "+" not in cur_time else ""))
        return Collected(payload={"tonight_min_c": snap.tonight_min_c, "today_max_c": snap.today_max_c,
                                  "current_temp_c": snap.current_temp_c, "humidity_pct": snap.humidity_pct,
                                  "wind_kmh": snap.wind_kmh, "weather_code": snap.weather_code,
                                  "severity": snap.severity.value, "imd_reference": snap.imd_reference},
                         items=1, source_time=source_time, http_status=200, attempts=1)
