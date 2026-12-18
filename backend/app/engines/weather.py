"""Engine 1 — Weather intelligence (Open-Meteo).

Fetch → normalise → classify, with timeout, bounded retries with backoff,
an in-process TTL cache, last-good fallback and finally a clearly labelled
bundled reference snapshot. Classification is split into:

* ``imd_reference`` – IMD's *actual-temperature* criterion for the plains
  (cold wave when minimum ≤ 4 °C, severe cold wave when ≤ 2 °C). IMD's
  departure-from-normal criterion needs station climatology and is NOT
  computed here, so this is a reference indicator, not an official warning.
* ``severity`` – WarmthGrid's internal *prototype* class used for planning.
"""
from __future__ import annotations

import logging
import math
import threading
import time
from datetime import datetime, timedelta, timezone

import httpx

from app.config import Settings
from app.domain.models import Severity, WeatherSnapshot
from app.engines.scenarios import Scenario

log = logging.getLogger("warmthgrid.weather")

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"

WMO_LABELS = {
    0: "Clear sky", 1: "Mainly clear", 2: "Partly cloudy", 3: "Overcast", 45: "Fog", 48: "Depositing rime fog",
    51: "Light drizzle", 53: "Drizzle", 55: "Dense drizzle", 61: "Slight rain", 63: "Rain", 65: "Heavy rain",
    71: "Slight snow", 73: "Snow", 75: "Heavy snow", 80: "Rain showers", 81: "Rain showers", 82: "Violent showers",
    95: "Thunderstorm", 96: "Thunderstorm with hail", 99: "Thunderstorm with hail",
}

INTERNAL_BASIS = (
    "WarmthGrid prototype class (not an official warning): SEVERE when tonight's minimum ≤ 4 °C, "
    "or ≤ 6 °C with wind ≥ 15 km/h; COLD when minimum ≤ 10 °C; otherwise NORMAL."
)
IMD_BASIS = (
    "IMD plains actual-temperature criterion: cold wave when minimum ≤ 4 °C, severe cold wave when ≤ 2 °C. "
    "Departure-from-normal criterion not evaluated (requires station normals)."
)


def classify(min_c: float, wind_kmh: float | None) -> Severity:
    wind = wind_kmh or 0.0
    if min_c <= 4.0 or (min_c <= 6.0 and wind >= 15.0):
        return Severity.SEVERE
    if min_c <= 10.0:
        return Severity.COLD
    return Severity.NORMAL


def imd_reference(min_c: float) -> str:
    if min_c <= 2.0:
        return "SEVERE_COLD_WAVE"
    if min_c <= 4.0:
        return "COLD_WAVE"
    return "NONE"


def normalise(payload: dict, settings: Settings, now: datetime) -> WeatherSnapshot:
    """Turn an Open-Meteo response into a WeatherSnapshot. Raises ValueError on malformed data."""
    try:
        cur = payload["current"]
        hourly = payload["hourly"]
        daily = payload["daily"]
        times = hourly["time"]
        temps = hourly["temperature_2m"]
    except (KeyError, TypeError) as exc:
        raise ValueError(f"malformed Open-Meteo payload: {exc}") from exc

    offset = timedelta(seconds=int(payload.get("utc_offset_seconds", 19800)))
    local_now = (now + offset).replace(tzinfo=None)
    rows = []
    for i, t in enumerate(times):
        ts = datetime.fromisoformat(t)
        if local_now - timedelta(hours=1) <= ts <= local_now + timedelta(hours=36):
            rows.append({
                "time": t,
                "temp_c": temps[i],
                "apparent_c": (hourly.get("apparent_temperature") or [None] * len(times))[i],
                "wind_kmh": (hourly.get("wind_speed_10m") or [None] * len(times))[i],
            })
    next24 = [r["temp_c"] for r in rows[:25] if r["temp_c"] is not None]
    if not next24:
        raise ValueError("no hourly temperatures in forecast window")
    tonight_min = round(min(next24), 1)
    night_wind = max((r["wind_kmh"] or 0) for r in rows[:25]) if rows else cur.get("wind_speed_10m")
    daily_rows = [
        {"date": d, "min_c": daily["temperature_2m_min"][i], "max_c": daily["temperature_2m_max"][i],
         "weather_code": (daily.get("weather_code") or [None] * len(daily["time"]))[i],
         "precipitation_mm": (daily.get("precipitation_sum") or [None] * len(daily["time"]))[i]}
        for i, d in enumerate(daily["time"])
    ]
    code = cur.get("weather_code")
    sev = classify(tonight_min, night_wind)
    return WeatherSnapshot(
        source="open-meteo", simulated=False, fetched_at=now, forecast_for="Delhi (city centroid)",
        latitude=payload.get("latitude", settings.weather_lat), longitude=payload.get("longitude", settings.weather_lon),
        current_temp_c=cur.get("temperature_2m"), apparent_temp_c=cur.get("apparent_temperature"),
        humidity_pct=cur.get("relative_humidity_2m"), wind_kmh=cur.get("wind_speed_10m"), weather_code=code,
        weather_label=WMO_LABELS.get(code, "Unknown"), tonight_min_c=tonight_min,
        today_max_c=daily_rows[0]["max_c"] if daily_rows else tonight_min,
        daily=daily_rows, hourly=rows, severity=sev, severity_basis=INTERNAL_BASIS,
        imd_reference=imd_reference(tonight_min), imd_basis=IMD_BASIS,
    )


def reference_snapshot(settings: Settings, now: datetime) -> WeatherSnapshot:
    """Bundled values used only when Open-Meteo has never been reachable. Labelled as such."""
    hourly = []
    base = now.replace(minute=0, second=0, microsecond=0)
    for h in range(36):
        hour = (base + timedelta(hours=h, minutes=330)).hour  # IST
        temp = 13.5 + 7.5 * math.cos((hour - 15) / 24 * 2 * 3.14159)
        hourly.append({"time": (base + timedelta(hours=h, minutes=330)).strftime("%Y-%m-%dT%H:%M"),
                       "temp_c": round(temp, 1), "apparent_c": round(temp - 1.5, 1), "wind_kmh": 6.0})
    mn = min(r["temp_c"] for r in hourly[:25])
    return WeatherSnapshot(
        source="reference-snapshot", simulated=True, fetched_at=now, forecast_for="Delhi (city centroid)",
        latitude=settings.weather_lat, longitude=settings.weather_lon, current_temp_c=hourly[0]["temp_c"],
        apparent_temp_c=hourly[0]["apparent_c"], humidity_pct=75, wind_kmh=6.0, weather_code=45,
        weather_label="Fog", tonight_min_c=mn, today_max_c=21.0,
        daily=[{"date": (now + timedelta(days=d)).date().isoformat(), "min_c": mn, "max_c": 21.0, "weather_code": 45}
               for d in range(3)],
        hourly=hourly, severity=classify(mn, 6.0), severity_basis=INTERNAL_BASIS,
        imd_reference=imd_reference(mn), imd_basis=IMD_BASIS, stale=True,
        note="Open-Meteo unreachable — bundled reference values, NOT a live forecast.",
    )


class WeatherService:
    def __init__(self, settings: Settings, client: httpx.Client | None = None):
        self.settings = settings
        self.client = client
        self._lock = threading.Lock()
        self._cache: tuple[float, WeatherSnapshot] | None = None
        self._last_good: WeatherSnapshot | None = None
        self.last_error: str | None = None

    def _fetch(self) -> dict:
        params = {
            "latitude": self.settings.weather_lat, "longitude": self.settings.weather_lon,
            "current": "temperature_2m,apparent_temperature,relative_humidity_2m,wind_speed_10m,weather_code",
            "hourly": "temperature_2m,apparent_temperature,wind_speed_10m",
            "daily": "temperature_2m_min,temperature_2m_max,weather_code,precipitation_sum",
            "timezone": "Asia/Kolkata", "forecast_days": 3,
        }
        client = self.client or httpx.Client(timeout=self.settings.weather_timeout_s)
        last_exc: Exception | None = None
        try:
            for attempt in range(self.settings.weather_retries + 1):
                try:
                    r = client.get(OPEN_METEO_URL, params=params, timeout=self.settings.weather_timeout_s)
                    if r.status_code >= 500 or r.status_code == 429:
                        raise httpx.HTTPStatusError(f"status {r.status_code}", request=r.request, response=r)
                    r.raise_for_status()
                    return r.json()
                except (httpx.HTTPError, ValueError) as exc:
                    last_exc = exc
                    log.warning("open-meteo attempt failed", extra={"attempt": attempt + 1, "error": str(exc)})
                    if attempt < self.settings.weather_retries:
                        time.sleep(0.3 * (2 ** attempt))
        finally:
            if self.client is None:
                client.close()
        raise RuntimeError(f"Open-Meteo unavailable: {last_exc}")

    def ingest(self, snap: WeatherSnapshot) -> None:
        """Accept a forecast fetched by the Open-Meteo connector (scheduled refresh)."""
        with self._lock:
            self._cache = (time.time(), snap)
            self._last_good = snap
            self.last_error = None

    def live(self, force: bool = False) -> WeatherSnapshot:
        now = datetime.now(timezone.utc)
        with self._lock:
            # Wall clock, not time.monotonic(): on macOS the monotonic clock stops while the
            # machine sleeps, which would keep a forecast "fresh" across hours of sleep.
            age = time.time() - self._cache[0] if self._cache else None
            if not force and age is not None and 0 <= age < self.settings.weather_cache_ttl_s:
                return self._cache[1]
        if self.settings.weather_offline:
            snap = reference_snapshot(self.settings, now)
        else:
            try:
                snap = normalise(self._fetch(), self.settings, now)
                self._last_good = snap
                self.last_error = None
            except (RuntimeError, ValueError) as exc:
                self.last_error = str(exc)
                log.error("weather fetch failed, using fallback", extra={"error": str(exc)})
                if self._last_good is not None:
                    snap = self._last_good.model_copy(update={
                        "stale": True, "note": f"Live refresh failed; showing last good forecast from {self._last_good.fetched_at.isoformat()}"})
                else:
                    snap = reference_snapshot(self.settings, now)
        with self._lock:
            self._cache = (time.time(), snap)
        return snap

    def for_scenario(self, scenario: Scenario) -> WeatherSnapshot:
        live = self.live()
        if not scenario.simulated_weather:
            return live
        mn = scenario.tonight_min_c
        mx = scenario.today_max_c
        # reshape the live diurnal curve onto the scenario's min/max so charts stay realistic
        temps = [r["temp_c"] for r in live.hourly] or [mn]
        lo, hi = min(temps), max(temps)
        span = (hi - lo) or 1.0
        hourly = [{**r, "temp_c": round(mn + (r["temp_c"] - lo) / span * (mx - mn), 1),
                   "apparent_c": round(mn - 1.5 + (r["temp_c"] - lo) / span * (mx - mn), 1),
                   "wind_kmh": scenario.wind_kmh} for r in live.hourly]
        return live.model_copy(update={
            "source": "scenario", "simulated": True, "current_temp_c": hourly[0]["temp_c"] if hourly else mn,
            "apparent_temp_c": hourly[0]["apparent_c"] if hourly else mn, "wind_kmh": scenario.wind_kmh,
            "humidity_pct": scenario.humidity_pct, "tonight_min_c": mn, "today_max_c": mx, "hourly": hourly,
            "daily": [{**d, "min_c": mn, "max_c": mx} for d in live.daily],
            "severity": classify(mn, scenario.wind_kmh), "imd_reference": imd_reference(mn),
            "note": f"SIMULATED WEATHER — {scenario.name}. Not a forecast.",
        })
