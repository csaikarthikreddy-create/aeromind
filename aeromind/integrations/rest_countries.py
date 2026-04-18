"""REST Countries API v3 — free, no API key required.

Used by CargoComply to ground compliance decisions in real country data
instead of pure LLM knowledge:
  - Restricted countries → immediate hold + escalation
  - Non-independent / non-UN-member → manual review required
  - High-scrutiny subregion + DG cargo → enhanced document screening
  - No recognised currency → trade-lane validation required
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

logger = logging.getLogger(__name__)

# IATA airport → ISO 3166-1 alpha-2 country code
IATA_TO_COUNTRY: dict[str, str] = {
    # North America
    "JFK": "US", "LAX": "US", "ORD": "US", "MIA": "US", "ATL": "US",
    "DFW": "US", "SEA": "US", "SFO": "US", "ANC": "US", "CVG": "US",
    "MEM": "US", "BOS": "US", "IAH": "US", "EWR": "US", "YYZ": "CA",
    "YVR": "CA", "YUL": "CA", "MEX": "MX",
    # Europe
    "LHR": "GB", "LGW": "GB", "MAN": "GB",
    "CDG": "FR", "ORY": "FR",
    "FRA": "DE", "MUC": "DE", "CGN": "DE",
    "AMS": "NL",
    "BRU": "BE", "LGG": "BE",
    "MAD": "ES", "BCN": "ES",
    "FCO": "IT", "MXP": "IT",
    "ZRH": "CH", "GVA": "CH",
    "VIE": "AT",
    "ARN": "SE",
    "CPH": "DK",
    "HEL": "FI",
    "LIS": "PT",
    "WAW": "PL",
    "PRG": "CZ",
    "BUD": "HU",
    "OTP": "RO",
    "SOF": "BG",
    "ATH": "GR",
    "IST": "TR",
    "SVO": "RU", "LED": "RU", "DME": "RU",
    "KIV": "MD",
    "BEG": "RS",
    "EVN": "AM",
    # Middle East & Central Asia
    "DXB": "AE", "AUH": "AE", "SHJ": "AE",
    "DOH": "QA",
    "RUH": "SA", "JED": "SA",
    "KWI": "KW",
    "BAH": "BH",
    "MCT": "OM",
    "AMM": "JO",
    "BEY": "LB",
    "TLV": "IL",
    "BGW": "IQ", "BSR": "IQ",
    "THR": "IR", "IKA": "IR",
    "DAM": "SY",
    "TAS": "UZ",
    "ALA": "KZ",
    "KBL": "AF",
    "KHI": "PK", "LHE": "PK",
    # Asia-Pacific
    "HKG": "HK",
    "SIN": "SG",
    "NRT": "JP", "KIX": "JP", "HND": "JP",
    "ICN": "KR", "GMP": "KR",
    "PVG": "CN", "PEK": "CN", "CAN": "CN",
    "TPE": "TW",
    "BKK": "TH",
    "KUL": "MY",
    "CGK": "ID",
    "MNL": "PH",
    "SGN": "VN", "HAN": "VN",
    "RGN": "MM",
    "PNH": "KH",
    "VTE": "LA",
    "DEL": "IN", "BOM": "IN", "MAA": "IN", "CCU": "IN",
    "CMB": "LK",
    "DAC": "BD",
    "KTM": "NP",
    "SYD": "AU", "MEL": "AU", "BNE": "AU", "PER": "AU",
    "AKL": "NZ",
    # Africa
    "CAI": "EG",
    "JNB": "ZA", "CPT": "ZA",
    "NBO": "KE",
    "ADD": "ET",
    "LOS": "NG", "ABV": "NG",
    "ACC": "GH",
    "DKR": "SN",
    "ABJ": "CI",
    "CMN": "MA",
    "ALG": "DZ",
    "TUN": "TN",
    "TIP": "LY",
    "KRT": "SD",
    "HAV": "CU",
    # South America
    "GRU": "BR", "GIG": "BR",
    "EZE": "AR",
    "SCL": "CL",
    "LIM": "PE",
    "BOG": "CO",
    "CCS": "VE",
    "UIO": "EC",
    "ASU": "PY",
    "MVD": "UY",
}

# Countries subject to broad trade/cargo restrictions (OFAC-aligned list for prototype)
RESTRICTED_COUNTRIES: frozenset[str] = frozenset({"IR", "KP", "SY", "CU", "SD", "LY", "MM"})

# Subregions where DG cargo triggers enhanced screening
HIGH_SCRUTINY_SUBREGIONS: frozenset[str] = frozenset({
    "Western Asia",
    "Central Asia",
    "Eastern Africa",
    "Middle Africa",
    "Western Africa",
    "Northern Africa",
})

REST_COUNTRIES_URL = "https://restcountries.com/v3.1/alpha/{code}"


async def fetch_country(iata: str) -> dict[str, Any] | None:
    """Fetch country data for an airport via REST Countries API.

    Returns a normalised dict or None if unavailable.
    """
    code = IATA_TO_COUNTRY.get(iata.strip().upper())
    if not code:
        logger.debug("No country mapping for IATA %s", iata)
        return None
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            r = await client.get(REST_COUNTRIES_URL.format(code=code))
            r.raise_for_status()
            data: Any = r.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.debug("REST Countries fetch failed for %s (%s): %s", iata, code, exc)
        return None

    if not isinstance(data, list) or not data:
        return None

    entry: dict[str, Any] = data[0]
    subregion: str = entry.get("subregion") or ""
    return {
        "country_code": code,
        "iata": iata.upper(),
        "name": (entry.get("name") or {}).get("common") or code,
        "region": entry.get("region") or "",
        "subregion": subregion,
        "independent": entry.get("independent", True),
        "un_member": entry.get("unMember", True),
        "currencies": list((entry.get("currencies") or {}).keys()),
        "restricted": code in RESTRICTED_COUNTRIES,
        "high_scrutiny": subregion in HIGH_SCRUTINY_SUBREGIONS,
    }


def assess_compliance(
    country: dict[str, Any],
    *,
    cargo_is_dg: bool,
) -> tuple[str, list[str], bool, bool]:
    """Evaluate country data against compliance rules.

    Returns:
        status            – "pass" | "flag" | "hold"
        statements        – list of human-readable compliance findings
        escalation_required
        dg_accepted       – True only when no compliance issue blocks the lane
    """
    findings: list[str] = []
    escalate = False

    if country.get("restricted"):
        findings.append(
            f"Destination country {country['name']} ({country['country_code']}) "
            "is subject to trade/export controls — shipment blocked."
        )
        return "hold", findings, True, False

    if not country.get("independent"):
        findings.append(
            f"{country['name']} is a non-independent territory — "
            "manual regulatory review required before clearance."
        )
        escalate = True

    if not country.get("un_member"):
        findings.append(
            f"{country['name']} is not a UN member state — "
            "compliance officer sign-off required."
        )
        escalate = True

    if cargo_is_dg and country.get("high_scrutiny"):
        findings.append(
            f"DG cargo to high-scrutiny subregion ({country['subregion']}) — "
            "enhanced document screening and dual-approval required."
        )
        escalate = True

    if not country.get("currencies"):
        findings.append(
            f"No recognised currency found for {country['name']} — "
            "trade-lane financial validation required."
        )
        escalate = True

    if not findings:
        return "pass", [], False, True

    status = "hold" if escalate else "flag"
    dg_accepted = not escalate
    return status, findings, escalate, dg_accepted
