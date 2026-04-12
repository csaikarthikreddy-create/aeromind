"""Cargo move / reroute demo: payload contract and golden example.

Use with ``WEATHER_ALERT`` or ``NOTAM_FLAG`` so the graph runs
ClearPath → LoadIQ → CargoComply after ``reroute_complete``.

All fields are optional for the engine; include them for a realistic prototype.
"""

from __future__ import annotations

from typing import Any

# --- Documented keys (single source of truth for the demo story) ---

scenario_payload_keys_doc = """
Recommended payload keys for cargo reroute prototype:

- origin_iata (str): departure airport IATA, e.g. "ORD"
- destination_iata (str): arrival airport IATA, e.g. "FRA"
- flight_number (str): marketing flight, e.g. "AA100"
- awb_or_shipment_id (str): air waybill or internal shipment id
- manifest_item_ids (list[str]): ULD/cargo line ids for LoadIQ
- manifest_notes (str): free text for manifest context
- notam_text (str): pasted NOTAM or disruption narrative (sanitized in agents)
- disruption_summary (str): short human summary if no NOTAM paste
- cargo_is_dg (bool): dangerous goods — affects DG lock rules in orchestrator
- reroute_new_country (bool): reroute crosses into new country — DG lock pairing
- autonomous_booking_ok (bool): whether ClearPath may request booking commit (stub)
- force_escalation (bool): force HITL on stub path for demos
- zone2_open (bool): if true, stub LoadIQ may skip ground crew notify request
- shipper_doc_excerpt (str): CargoComply grounding text
- dg_lane_ok / rag_has_coverage / expected_chunk_id: stub CargoComply toggles

Enriched at runtime (do not set manually):

- weather_context (str): filled by Open-Meteo when enabled in ClearPath
"""

# Golden JSON-compatible dict for curl / reports (ORD–FRA cargo reroute story)
GOLDEN_DEMO_PAYLOAD: dict[str, Any] = {
    "origin_iata": "ORD",
    "destination_iata": "FRA",
    "flight_number": "AA100",
    "awb_or_shipment_id": "AWB-016-12345675",
    "manifest_item_ids": ["ULD-447121", "ULD-447122"],
    "manifest_notes": "Pharma temp-controlled; priority connect at hub.",
    "notam_text": "RWY 09L/27R CLSD 1200-1800Z DUE WIP — expect ground delays at departure.",
    "autonomous_booking_ok": True,
    "cargo_is_dg": False,
    "reroute_new_country": False,
    "force_escalation": False,
    "zone2_open": False,
    "shipper_doc_excerpt": "Shipper declares general cargo; lithium batteries Class 9 not present on this AWB.",
    "rag_has_coverage": True,
    "dg_lane_ok": True,
}
