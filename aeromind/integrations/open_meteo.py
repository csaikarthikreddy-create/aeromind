"""Open-Meteo public API — no key. Hobby/demo use only."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from aeromind.config import settings

logger = logging.getLogger(__name__)

# Small static table: IATA → (latitude, longitude) for demo airports
IATA_COORDS: dict[str, tuple[float, float]] = {
    "ORD": (41.9786, -87.9048),
    "FRA": (50.0379, 8.5622),
    "AMS": (52.3105, 4.7683),
    "CDG": (49.0097, 2.5479),
    "JFK": (40.6413, -73.7781),
    "LAX": (33.9425, -118.4081),
    "LHR": (51.4700, -0.4543),
    "DXB": (25.2532, 55.3657),
}

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"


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
