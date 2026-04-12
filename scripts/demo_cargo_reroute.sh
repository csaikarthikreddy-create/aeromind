#!/usr/bin/env bash
# Repeatable cargo reroute demo against local FastAPI.
# Prereq: uvicorn aeromind.api.main:app --host 0.0.0.0 --port 8080
#
# Optional live weather snippets (Open-Meteo, no API key):
#   export AEROMIND_OPEN_METEO_ENABLED=true
#
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
API="${AEROMIND_API:-http://127.0.0.1:8080}"

echo "POST $API/v1/workflows/run (cargo reroute golden payload)"
RESP="$(curl -sS -X POST "$API/v1/workflows/run" \
  -H "Content-Type: application/json" \
  -d @"$ROOT/examples/cargo_reroute_payload.json")"

echo "$RESP" | python3 -m json.tool 2>/dev/null || echo "$RESP"

WF="$(echo "$RESP" | python3 -c "import sys,json; print(json.load(sys.stdin).get('workflow_id',''))" 2>/dev/null || true)"
if [[ -z "$WF" ]]; then
  echo "Could not parse workflow_id; fix API URL or response." >&2
  exit 1
fi

INT="$(echo "$RESP" | python3 -c "import sys,json; print(json.load(sys.stdin).get('interrupted', False))" 2>/dev/null || echo false)"
if [[ "$INT" == "True" || "$INT" == "true" ]]; then
  echo ""
  echo "Workflow paused for HITL. Resume with:"
  echo "  curl -sS -X POST $API/v1/workflows/$WF/resume -H 'Content-Type: application/json' \\"
  echo "    -d '{\"approve_continue\": true, \"payload_overrides\": {}}'"
fi
