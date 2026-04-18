"""Aviation Weather Center METAR API — free, no key required.

Decision thresholds used by LoadIQ to determine weight_balance_ok:
  visibility < VISIBILITY_MIN_M  →  flag condition, escalate
  wind_speed  > CROSSWIND_MAX_KT →  flag condition, escalate
  flight category LIFR or IFR    →  flag condition, escalate
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

logger = logging.getLogger(__name__)

# IATA → ICAO mapping for common cargo hubs
IATA_TO_ICAO: dict[str, str] = {
    "JFK": "KJFK", "LAX": "KLAX", "ORD": "KORD", "MIA": "KMIA",
    "ATL": "KATL", "DFW": "KDFW", "SEA": "KSEA", "SFO": "KSFO",
    "ANC": "PANC", "CVG": "KCVG", "MEM": "KMEM", "BOS": "KBOS",
    "LHR": "EGLL", "LGW": "EGKK", "MAN": "EGCC",
    "CDG": "LFPG", "ORY": "LFPO",
    "FRA": "EDDF", "MUC": "EDDM",
    "AMS": "EHAM",
    "DXB": "OMDB", "AUH": "OMAA",
    "HKG": "VHHH",
    "SIN": "WSSS",
    "NRT": "RJAA", "KIX": "RJBB",
    "ICN": "RKSI",
    "PVG": "ZSPD", "PEK": "ZBAA",
    "SYD": "YSSY", "MEL": "YMML",
    "GRU": "SBGR",
    "MEX": "MMMX",
    "DOH": "OTHH",
    "IST": "LTFM",
    "JNB": "FAOR",
    "NBO": "HKJK",
    "BOM": "VABB", "DEL": "VIDP",
    "CAI": "HECA",
}

AVWX_METAR_URL = "https://aviationweather.gov/api/data/metar"

# Load-planning thresholds
VISIBILITY_MIN_M: float = 800.0    # below this: low-vis condition
CROSSWIND_MAX_KT: float = 15.0     # above this: high crosswind condition


async def fetch_metar(iata: str) -> dict[str, Any] | None:
    """Fetch latest METAR for an airport by IATA code.

    Returns a parsed dict with normalised keys, or None if unavailable.
    """
    icao = IATA_TO_ICAO.get(iata.strip().upper())
    if not icao:
        logger.debug("No ICAO mapping for IATA %s", iata)
        return None
    try:
        async with httpx.AsyncClient(timeout=12.0) as client:
            r = await client.get(AVWX_METAR_URL, params={"ids": icao, "format": "json"})
            r.raise_for_status()
            data: Any = r.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.debug("METAR fetch failed for %s (%s): %s", iata, icao, exc)
        return None

    if not isinstance(data, list) or not data:
        return None

    obs: dict[str, Any] = data[0]
    return {
        "icao": icao,
        "iata": iata.upper(),
        "raw": obs.get("rawOb") or obs.get("rawob") or "",
        "visibility_m": _parse_visibility(obs),
        "wind_speed_kt": _parse_wind(obs, "wspd", "windSpeed"),
        "wind_gust_kt": _parse_wind(obs, "wgst", "windGust"),
        "temp_c": _safe_float(obs.get("temp")),
        "wx_string": obs.get("wxString") or obs.get("wxstring") or "",
        "flight_category": (obs.get("fltcat") or obs.get("flightCategory") or "UNKN").upper(),
    }


def assess_load_conditions(metar: dict[str, Any]) -> tuple[bool, list[str]]:
    """Evaluate METAR against load-planning thresholds.

    Returns (weight_balance_ok, list_of_issues).
    A non-empty issues list should trigger crew_instructions and may require escalation.
    """
    issues: list[str] = []
    ok = True

    vis = metar.get("visibility_m")
    if vis is not None and vis < VISIBILITY_MIN_M:
        issues.append(
            f"Low visibility at {metar['iata']}: {vis:.0f} m "
            f"(threshold {VISIBILITY_MIN_M:.0f} m) — verify CAT approach capability"
        )
        ok = False

    wind = metar.get("wind_speed_kt")
    if wind is not None and wind > CROSSWIND_MAX_KT:
        issues.append(
            f"High wind at {metar['iata']}: {wind:.0f} kt "
            f"(threshold {CROSSWIND_MAX_KT:.0f} kt) — adjust fuel/payload margin"
        )
        ok = False

    cat = metar.get("flight_category", "")
    if cat in ("LIFR", "IFR"):
        issues.append(
            f"Flight category {cat} at {metar['iata']}: "
            "instrument conditions — confirm equipment and alternate"
        )
        ok = False

    return ok, issues


# ── helpers ──────────────────────────────────────────────────────────────────

def _parse_visibility(obs: dict[str, Any]) -> float | None:
    """Parse visibility from METAR JSON.  Aviation Weather returns statute miles."""
    raw = obs.get("visib") or obs.get("visibility")
    if raw is None:
        return None
    try:
        miles = float(str(raw).replace("+", "").replace("SM", "").strip())
        return round(miles * 1609.34)   # convert statute miles → metres
    except (ValueError, TypeError):
        return None


def _parse_wind(obs: dict[str, Any], *keys: str) -> float | None:
    for k in keys:
        v = obs.get(k)
        if v is not None:
            return _safe_float(v)
    return None


def _safe_float(val: Any) -> float | None:
    try:
        return float(val) if val is not None else None
    except (ValueError, TypeError):
        return None
