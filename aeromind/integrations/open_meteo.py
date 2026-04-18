"""Open-Meteo public API — no key. Hobby/demo use only.

Provides two functions:
  fetch_airport_weather_line(iata)  → human-readable one-liner for prompt context
  fetch_weather_detail(iata)        → raw numeric dict for agent threshold decisions
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

from aeromind.config import settings

logger = logging.getLogger(__name__)

# IATA → (latitude, longitude) — extended to cover common cargo hubs
IATA_COORDS: dict[str, tuple[float, float]] = {
    "ORD": (41.9786, -87.9048),
    "FRA": (50.0379, 8.5622),
    "AMS": (52.3105, 4.7683),
    "CDG": (49.0097, 2.5479),
    "JFK": (40.6413, -73.7781),
    "LAX": (33.9425, -118.4081),
    "LHR": (51.4700, -0.4543),
    "DXB": (25.2532, 55.3657),
    "MIA": (25.7959, -80.2870),
    "ATL": (33.6407, -84.4277),
    "DFW": (32.8998, -97.0403),
    "SEA": (47.4502, -122.3088),
    "SFO": (37.6213, -122.3790),
    "ANC": (61.1743, -149.9963),
    "CVG": (39.0489, -84.6678),
    "MEM": (35.0424, -89.9767),
    "NRT": (35.7720,  140.3929),
    "ICN": (37.4691,  126.4510),
    "PVG": (31.1443,  121.8083),
    "SIN": (1.3644,   103.9915),
    "HKG": (22.3080,  113.9185),
    "SYD": (-33.9399, 151.1753),
    "GRU": (-23.4356, -46.4731),
    "MEX": (19.4363,  -99.0721),
    "DOH": (25.2609,   51.6138),
    "IST": (41.2608,   28.7418),
    "NBO": (-1.3192,   36.9275),
    "JNB": (-26.1336,  28.2416),
    "DEL": (28.5665,   77.1031),
    "BOM": (19.0896,   72.8656),
}

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"


# WMO weather codes ≥ 80 indicate heavy precipitation or thunderstorms
SEVERE_WEATHER_CODE_THRESHOLD: int = 80
# Wind speed in m/s above which ClearPath should escalate (≈30 knots)
SEVERE_WIND_MS_THRESHOLD: float = 15.0


async def fetch_weather_detail(iata: str) -> dict[str, Any] | None:
    """Return raw numeric weather fields for agent threshold decisions.

    Keys: iata, temperature_2m, wind_speed_10m, weather_code, severe_wind, severe_weather
    Returns None if the airport is not in IATA_COORDS or the API call fails.
    """
    key = iata.strip().upper()
    coords = IATA_COORDS.get(key)
    if not coords:
        return None
    lat, lon = coords
    try:
        async with httpx.AsyncClient(timeout=12.0) as client:
            r = await client.get(
                OPEN_METEO_URL,
                params={
                    "latitude": lat,
                    "longitude": lon,
                    "current": "temperature_2m,wind_speed_10m,weather_code",
                },
            )
            r.raise_for_status()
            data: dict[str, Any] = r.json()
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        logger.debug("Open-Meteo detail fetch failed for %s: %s", key, exc)
        return None

    cur = data.get("current") or {}
    temp: float | None = cur.get("temperature_2m")
    wind: float | None = cur.get("wind_speed_10m")
    code: int | None = cur.get("weather_code")

    return {
        "iata": key,
        "temperature_2m": temp,
        "wind_speed_10m": wind,
        "weather_code": code,
        "severe_wind": (wind is not None and wind > SEVERE_WIND_MS_THRESHOLD),
        "severe_weather": (code is not None and code >= SEVERE_WEATHER_CODE_THRESHOLD),
    }


async def fetch_airport_weather_line(iata: str) -> str | None:
    """Return one human-readable line for current conditions, or None if unavailable."""
    key = iata.strip().upper()
    coords = IATA_COORDS.get(key)
    if not coords:
        return None
    lat, lon = coords
    try:
        async with httpx.AsyncClient(timeout=12.0) as client:
            r = await client.get(
                OPEN_METEO_URL,
                params={
                    "latitude": lat,
                    "longitude": lon,
                    "current": "temperature_2m,wind_speed_10m,weather_code",
                },
            )
            r.raise_for_status()
            data: dict[str, Any] = r.json()
    except (httpx.HTTPError, ValueError, KeyError) as e:
        logger.debug("Open-Meteo fetch failed for %s: %s", key, e)
        return None

    cur = data.get("current") or {}
    temp = cur.get("temperature_2m")
    wind = cur.get("wind_speed_10m")
    if temp is None and wind is None:
        return None
    parts = [key]
    if temp is not None:
        parts.append(f"{temp:.0f}°C")
    if wind is not None:
        parts.append(f"wind {wind:.0f} m/s")
    return " ".join(parts)


async def enrich_payload_weather_context(payload: dict[str, Any]) -> dict[str, Any]:
    """Copy payload and add ``weather_context`` from Open-Meteo at origin/destination if IATA known."""
    if not settings.open_meteo_enabled:
        return dict(payload)
    out = dict(payload)
    lines: list[str] = []
    for field in ("origin_iata", "destination_iata"):
        code = out.get(field)
        if not code or not isinstance(code, str):
            continue
        line = await fetch_airport_weather_line(code)
        if line:
            lines.append(line)
    if lines:
        out["weather_context"] = " | ".join(lines)
    return out
