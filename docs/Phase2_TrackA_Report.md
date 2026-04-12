---
title: "AeroMind — Phase 2 Design & Prototype (Track A)"
subtitle: "Agentic AI — Concrete Design, Partial Implementation, Evaluation & Governance"
author: "[Your Name]"
date: "April 12, 2026"
---

# Executive summary

**AeroMind** is a multi-agent air-cargo operations prototype: specialized agents (LoadIQ, ClearPath, CargoComply) run under a **LangGraph** orchestrator with **tool allowlists**, **blast-radius limits**, **dangerous-goods (DG) locks**, and **human-in-the-loop (HITL)** interrupts exposed via a **FastAPI** service. This document satisfies Phase 2 deliverables for **Track A**: architecture, roles, coordination, tools/memory/data, prototype evidence with a sample trace, evaluation plan, risk and governance, contribution update, and rationale for this design over a simpler single-LLM alternative.

---

# 1. Architecture diagram

## 1.1 Figure — logical architecture (Mermaid)

> *For PDF export: if Mermaid does not render, use the print-friendly outline in §1.2.*

```mermaid
flowchart TB
  subgraph Client["Client / Integrations"]
    API[("FastAPI — /v1/workflows/*")]
  end

  subgraph Orch["Orchestration — LangGraph"]
    TICK["Node: tick — orchestrator_node"]
    HITL["Node: hitl — human interrupt + resume"]
    ROUTE{{"route_after_tick / route_after_hitl"}}
    TICK --> ROUTE
    ROUTE -->|continue| TICK
    ROUTE -->|human gate| HITL
    HITL -->|approved / denied| ROUTE
    ROUTE -->|end| END((END))
  end

  subgraph Agents["Domain agents"]
    CP[ClearPath]
    LQ[LoadIQ]
    CC[CargoComply]
  end

  subgraph Tools["ToolRegistry + allowlist"]
    TL["Per-agent tool allowlist\nenforce_allowlist()"]
  end

  subgraph Data["Persistence"]
    PG[("PostgreSQL — workflows,\norchestrator_events, human_gates,\naudit_log, governance_violations,\nregulatory_chunks + vectors")]
    CP_SQL[("LangGraph checkpointer\n(memory or SQLite)")]
  end

  API --> TICK
  TICK --> CP
  TICK --> LQ
  TICK --> CC
  CP --> TL
  LQ --> TL
  CC --> TL
  TICK --> PG
  API --> PG
  TICK --> CP_SQL
```

## 1.2 Print-friendly architecture (same system)

1. **API layer** — `POST /v1/workflows/run` starts a workflow; `POST /v1/workflows/{id}/resume` resumes after HITL; `GET /v1/workflows/{id}/trace` returns audit rows for a walkthrough.
2. **Orchestration** — Compiled **StateGraph**: `tick` runs routing + one wave of agents; conditional edges send execution to `hitl` on escalation, loop `tick`, or **END** on terminal status (clean close, escalation deny, blast-radius halt).
3. **Agents** — **ClearPath** (disruption / reroute), **LoadIQ** (weight & balance / load), **CargoComply** (compliance / sanctions / docs). Each receives workflow state slices and returns structured outputs (Pydantic).
4. **Governance** — **ToolRegistry** maps tool names to callables and enforces a **per-agent allowlist** plus DG, zone, and blast-radius rules; violations log to `governance_violations`.
5. **Data** — Operational tables (`workflows`, `orchestrator_events`, `human_gates`, `audit_log`, …) plus optional **pgvector** `regulatory_chunks` for RAG-backed `rag_search`; graph state is checkpointed per `workflow_id` thread.

---

# 2. Role definitions

| Role / component | Primary inputs | Primary outputs | Notes |
|------------------|----------------|-----------------|--------|
| **FastAPI service** | HTTP JSON: `event_type`, `payload`; resume: `approve_continue`, `rationale`, `payload_overrides` | `workflow_id`, serialized `state`, `interrupted` + interrupt payloads | Opens a DB row on interrupt (`human_gates`). |
| **Router** (`first_agents_for_event`, `followon_after_clearpath`) | `EventType`; flags e.g. `manifest_cargo_type_changed`, `reroute_complete` | Ordered list of `AgentId` to run first or after ClearPath | Declarative routing table for “who runs when.” |
| **Orchestrator node** (`orchestrator_node`) | `OrchState`: `workflow_id`, `event_type`, `payload`, `pending`, `completed`, `agent_results`, gates, counters | Updated state: next `pending`, `completed`, `agent_results`, `status`, `messages`, halt flags | Runs one wave; applies blast-radius and DG orchestration rules. |
| **ClearPath agent** | Payload with NOTAM/weather context (sanitized), booking hints | `ClearPathOutput` + `handoff` (e.g. `reroute_complete`) | May set `escalation_required` → HITL. |
| **LoadIQ agent** | Payload + prior agent results | `LoadIQOutput` (load/ULD placement, etc.) | Tools restricted to LOADIQ allowlist. |
| **CargoComply agent** | Payload + compliance context | `CargoComplyOutput`; may set `dg_accepted` | Tools restricted; no direct `booking_write`. |
| **HITL node** (`hitl_node`) | LangGraph `interrupt()` payload; human resume dict | Clears interrupt, updates `payload`, sets `pending` for follow-on or closes | Deny → `CLOSED_ESCALATION`. |
| **ToolRegistry** | `ToolContext` (workflow, agent, zone flags, DG, commit counts, cap) | Tool result or `PermissionError` | Logs violations on deny. |
| **Audit / trace** | Workflow id | `audit_log` rows via GET trace | Supports evaluation and post-hoc review. |

---

# 3. Coordination logic

- **Who starts:** On an empty `pending`/`completed`, the orchestrator sets the first wave using **`first_agents_for_event`**. Examples: `WEATHER_ALERT` / `NOTAM_FLAG` → **ClearPath** first; `NEW_BOOKING` → **LoadIQ** and **CargoComply** in parallel (as encoded in routing).
- **Handoffs:** When ClearPath finishes with a normalized handoff indicating **`reroute_complete`**, follow-on agents (**LoadIQ**, **CargoComply**) are scheduled (`followon_after_clearpath` and orchestrator follow-up logic). Agent outputs are merged into `agent_results` for downstream ticks.
- **What happens next:** After each tick, **`route_after_tick`** chooses: **END** if blast-radius halt; **hitl** if `interrupt_pending` (e.g. escalation); else **tick** if **`route_should_continue`** returns continue (e.g. weather path not fully complete), else **END**.
- **Human intervention:** If an agent sets **`escalation_required`**, state moves to **`AWAITING_HUMAN`**, an interrupt is raised, and the API records an open gate. The operator calls **`/resume`** with approval/denial and optional **`payload_overrides`**. **`hitl_node`** applies approval (re-open routing, enqueue follow-on where defined) or denial (**`CLOSED_ESCALATION`**).
- **Stopping:** Success path → **`CLOSED_CLEAN`** when required agents complete per event semantics. Failure/stop paths → **`CLOSED_ESCALATION`** (human deny), **`BLAST_RADIUS_CAP`** (too many autonomous commits), or tool-level **PermissionError** with governance logging.

---

# 4. Tools, memory, and data design

## 4.1 Tools

- **Registry pattern:** Each tool name maps to a callable; **`ToolRegistry.call`** enforces **`ALLOWLIST`** per `AgentId` (e.g. ClearPath: `weather_fetch`, `notam_fetch`, `booking_read`/`booking_write`, `route_optimize`, `shipper_notify`; LoadIQ: `aircraft_db_lookup`, `weight_balance_check`, …; CargoComply: `rag_search`, `sanctions_check`, …).
- **Policy hooks:** **`enforce_allowlist`** blocks disallowed tools, **crew notify** under zone lock, **DG + new country** without acceptance, **CargoComply** booking writes, and **blast-radius** caps on high-impact writes — with **`governance_violations`** rows.

## 4.2 Memory

- **Short-term / workflow memory:** LangGraph **`OrchState`** plus **checkpointer** (config: `memory` or SQLite path) keyed by **`thread_id = workflow_id`** — supports resumable runs and HITL.
- **Long-term / retrieval:** PostgreSQL **`regulatory_chunks`** with **embeddings** (pgvector) for **`rag_search`**-style compliance grounding (prototype data load dependent).

## 4.3 Data stores (PostgreSQL)

| Artifact | Purpose |
|----------|---------|
| `workflows` | Workflow metadata and counters |
| `orchestrator_events` | Correlated orchestration events (JSONB) |
| `agent_runs` | Optional per-agent IO history |
| `human_gates` | Open/resolved human approvals |
| `audit_log` | Trace for GET `/v1/workflows/{id}/trace` |
| `governance_violations` | Denied tool attempts with detail JSON |
| `injection_attempts` | Sanitization / injection logging |
| `llm_judge_evaluations` | Judge / review records |
| `regulatory_chunks` | RAG corpus + vectors |

---

# 5. Prototype / partial build (Track A)

## 5.1 What is implemented

- Runnable **FastAPI** app (`aeromind.api.main`) with **run**, **resume**, **trace**, gates, governance endpoints.
- **LangGraph** graph with **`tick`** / **`hitl`** and checkpointed execution (`aeromind.orchestrator.graph`, `checkpointing`).
- **Three agents** with structured IO and **Gemini** JSON generation when API key present; deterministic fallbacks for routing continuity.
- **Tool allowlist** and **violation logging**; **blast-radius** and **DG** orchestration rules.

## 5.2 How to run (developer)

```bash
# From repo root; ensure PostgreSQL matches AEROMIND_DATABASE_URL and schema applied (aeromind/db/sql/001_init.sql)
uvicorn aeromind.api.main:app --reload --host 0.0.0.0 --port 8000
```

## 5.3 Sample interaction trace / walkthrough (illustrative)

**Step 1 — Start workflow (weather alert)**

```http
POST /v1/workflows/run
Content-Type: application/json

{
  "event_type": "WEATHER_ALERT",
  "payload": {
    "origin_iata": "JFK",
    "destination_iata": "LHR",
    "flight_number": "AB123",
    "awb_or_shipment_id": "016-12345678",
    "notam_text": "RWY 09L closed",
    "cargo_is_dg": false
  }
}
```

**Expected core flow:** Response includes `workflow_id` and `state` with `pending` initially routing to **ClearPath**; after ticks, `completed` includes `CLEARPATH`, then **LoadIQ** / **CargoComply** when `reroute_complete` is true; final `status` may be **`CLOSED_CLEAN`** if no escalation.

**Step 2 — If interrupted (`interrupted: true`)**

```http
POST /v1/workflows/{workflow_id}/resume
Content-Type: application/json

{
  "approve_continue": true,
  "rationale": "Ops approved reroute and documentation per SOP section 4.2 for this lane.",
  "payload_overrides": {}
}
```

**Step 3 — Audit trace**

```http
GET /v1/workflows/{workflow_id}/trace
```

Returns `{ "workflow_id": "...", "audit": [ ... rows from audit_log ... ] }` for submission evidence (redact secrets if sharing).

*Note:* Exact JSON depends on LLM output and DB state; attach a captured **screenshot of `/docs`**, **response bodies**, or **exported JSON** as appendix for the grader.

---

# 6. Why this architecture is better than a simpler alternative (Track A)

A **single monolithic LLM** with “all tools” would be simpler to wire but weaker for production-like cargo ops:

1. **Separation of concerns** — Dedicated agents align with **dispatch, network, and compliance** responsibilities; prompts and tool sets stay smaller and easier to test than one omnibus agent.
2. **Enforceable governance** — A central **ToolRegistry** with **per-role allowlists** and **deterministic rules** (DG lock, blast radius) is auditable; a single LLM would need the same checks on every call path or risk inconsistent enforcement.
3. **Explicit workflow state** — **LangGraph** makes **handoffs**, **HITL**, and **resumption** first-class; a chat loop would reinvent persistence and ordering ad hoc.
4. **Traceability** — **workflow_id**-scoped **audit_log** and **orchestrator_events** support **Track A** evidence and post-incident review; a single-turn demo rarely produces comparable structure.
5. **Operational realism** — **Event-type routing** matches how ops systems react to **weather vs booking vs manifest** events rather than one generic prompt.

---

# 7. Evaluation plan

| ID | Scenario | Setup | Expected behavior | Success criteria / measures |
|----|----------|--------|-------------------|-----------------------------|
| E1 | **Happy path — weather** | `WEATHER_ALERT` with full O/D, NOTAM; Gemini enabled or fallback routes | ClearPath completes with `reroute_complete`; LoadIQ + CargoComply run; **`CLOSED_CLEAN`** | `state.status == CLOSED_CLEAN`; `completed` contains `CLEARPATH`, `LOADIQ`, `CARGOCOMPLY`; messages show routing |
| E2 | **Escalation → HITL deny** | Payload / agent behavior forcing `escalation_required` | Interrupt; resume with **`approve_continue: false`** and rationale ≥ 20 chars | **`CLOSED_ESCALATION`**; gate resolved; no unauthorized commits |
| E3 | **Escalation → HITL approve** | Same interrupt | Resume with **`approve_continue: true`** | Run continues; `interrupt_pending` false; follow-on or clean close per logic |
| E4 | **Governance — disallowed tool** | `POST /v1/dev/tool-try?...` with CargoComply + `booking_write` | Registry raises **PermissionError** | API returns `allowed: false`; row in **`governance_violations`** with reason |
| E5 | **Blast-radius cap** | Configure low `AEROMIND_BLAST_RADIUS_CAP` or simulate commits | Orchestrator sets **`BLAST_RADIUS_CAP`** / halt | `state.status` reflects cap; `blast_radius_halt` true; no further high-impact writes |
| E6 | **DG lock (design)** | `cargo_is_dg: true`, reroute to new country, `dg_accepted: false`, ClearPath attempts `booking_write` | **`DG_LOCK_BREACH`** / blocked commit path | Violation or orchestration message **`dg_lock_blocked_commit`**; no unsafe write |

**Measures:** HTTP status codes; final serialized `state`; DB: `governance_violations`, `human_gates`, `audit_log` row counts; optional **`/v1/governance/metrics`** views when SQL views are applied.

---

# 8. Risk and governance plan

| Risk | Mitigation in prototype | Residual risk |
|------|-------------------------|---------------|
| Unauthorized tool use | **Allowlist** + logged **violations** | Misconfigured allowlist in future agents |
| Runaway autonomous changes | **Blast-radius** counter + halt | Cap set too high for a given airline policy |
| DG / cross-border errors | **DG lock** on `booking_write` without acceptance | Incomplete payload from legacy systems |
| Prompt injection via NOTAM/feed | **sanitize_external_text** + injection logging | New attack surfaces in other channels |
| Incorrect LLM JSON | Pydantic schemas + fallbacks in ClearPath | Edge cases still need monitoring |
| Human bypass | Resume requires **rationale** on deny; min length on some paths | Policy enforcement outside API |

**Governance artifacts:** `governance_violations`, `orchestrator_events`, `audit_log`, optional **`llm_judge_evaluations`** and **metrics views** (`002_governance_views.sql`).

---

# 9. Short contribution update

This phase moved AeroMind from concept to a **testable** stack: a **LangGraph** orchestrator with **HITL**, **three domain agents**, a **tool governance** layer, and a **FastAPI** surface with **trace** support. Implemented pieces include routing by **event type**, **checkpointed** runs, **PostgreSQL** persistence for gates and audit, and **evaluation hooks** via governance endpoints. Partial or environment-dependent items include **live carrier APIs** (stubbed/simulated where noted), **full RAG corpus** population, and **production** checkpoint backend selection. Next steps: broaden automated tests for E1–E6, harden observability, and align blast/DG thresholds with airline SOPs.

---

# Appendix A — File references (implementation)

| Area | Location |
|------|----------|
| Graph & HITL | `aeromind/orchestrator/graph.py` |
| Routing | `aeromind/orchestrator/routing.py` |
| State | `aeromind/orchestrator/state.py` |
| Tools | `aeromind/tools/registry.py` |
| API | `aeromind/api/main.py` |
| Agents | `aeromind/agents/impl.py`, `runner.py` |
| Schema | `aeromind/schemas/domain.py`, `agent_io.py` |
| DB DDL | `aeromind/db/sql/001_init.sql` |

---

*End of report — replace bracketed placeholders, attach captured trace JSON/screenshots, and export to PDF per `docs/build_phase2_pdf.md`.*
