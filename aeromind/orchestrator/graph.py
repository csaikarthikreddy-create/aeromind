from __future__ import annotations

import json
import uuid
from typing import Any, Literal

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, StateGraph
from langgraph.types import Command, interrupt
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aeromind.agents.runner import AgentRunners, run_agent_tick
from aeromind.config import settings
from aeromind.db.repository import AuditRepository, GateRepository
from aeromind.judge.worker import run_judge_for_workflow
from aeromind.schemas.agent_io import normalize_clearpath_handoff
from aeromind.orchestrator.routing import first_agents_for_event, followon_after_clearpath
from aeromind.orchestrator.state import OrchState
from aeromind.schemas.domain import AgentId, EventType

# LangGraph dynamic interrupt key (same as langgraph._internal._constants.INTERRUPT)
INTERRUPT_KEY = "__interrupt__"


def _event_type(value: str) -> EventType:
    return EventType(value)


async def _log_orch_event(session: AsyncSession | None, event_type: str, payload: dict[str, Any]) -> None:
    if session is None:
        return
    eid = payload.get("correlation_id") or str(uuid.uuid4())
    await session.execute(
        text(
            """
            INSERT INTO orchestrator_events (event_id, event_type, payload)
            VALUES (:event_id, :event_type, CAST(:payload AS JSONB))
            ON CONFLICT (event_id) DO NOTHING
            """
        ),
        {
            "event_id": eid,
            "event_type": event_type,
            "payload": json.dumps({**payload, "correlation_id": eid}),
        },
    )
    await session.commit()


async def orchestrator_node(
    state: OrchState,
    *,
    runners: AgentRunners,
    session: AsyncSession | None = None,
) -> dict[str, Any]:
    """Single step: expand routing, run one wave of pending agents, apply guards."""
    updates: dict[str, Any] = {}
    messages = list(state.get("messages") or [])

    if state.get("blast_radius_halt"):
        updates["status"] = state.get("status") or "BLAST_RADIUS_CAP"
        return updates

    workflow_id = state["workflow_id"]
    event_type = _event_type(state["event_type"])
    payload = dict(state.get("payload") or {})

    pending = list(state.get("pending") or [])
    completed = list(state.get("completed") or [])
    results = dict(state.get("agent_results") or {})
    auto_commits = int(state.get("autonomous_commits") or 0)

    reroute_complete_flag = bool(state.get("reroute_complete"))
    dg_accepted = bool(state.get("dg_accepted"))
    cargo_is_dg = bool(payload.get("cargo_is_dg", False))
    reroute_new_country = bool(payload.get("reroute_new_country", False))

    if not pending and not completed:
        manifest_type_changed = bool(payload.get("cargo_type_changed", False))
        pending = [
            a.value
            for a in first_agents_for_event(
                event_type,
                manifest_cargo_type_changed=manifest_type_changed,
                reroute_complete=reroute_complete_flag,
            )
        ]
        messages.append(f"initial_route:{pending}")

    if not pending:
        if event_type in (EventType.WEATHER_ALERT, EventType.NOTAM_FLAG):
            cp = results.get(AgentId.CLEARPATH.value)
            handoff = normalize_clearpath_handoff(getattr(cp, "handoff", None)) if cp else {}
            if handoff.get("reroute_complete"):
                need = [a.value for a in followon_after_clearpath(True)]
                pending = [a for a in need if a not in completed]

        if not pending:
            updates["status"] = "CLOSED_CLEAN"
            updates["messages"] = messages + ["closed"]
            updates["pending"] = []
            updates["completed"] = completed
            updates["agent_results"] = results
            updates["autonomous_commits"] = auto_commits
            return updates

    wave = list(pending)
    pending = []
    for agent_str in wave:
        agent = AgentId(agent_str)
        if agent.value in completed:
            continue

        agent_state = {
            **state,
            "completed": completed,
            "agent_results": results,
            "payload": payload,
            "reroute_complete": reroute_complete_flag,
            "dg_accepted": dg_accepted,
        }
        _, out, meta = await run_agent_tick(agent, agent_state, runners)

        if agent == AgentId.CLEARPATH and meta.get("autonomous_commit"):
            if cargo_is_dg and reroute_new_country and not dg_accepted:
                await _log_orch_event(
                    session,
                    EventType.DG_LOCK_BREACH_ATTEMPT.value,
                    {"workflow_id": workflow_id, "correlation_id": str(uuid.uuid4())},
                )
                messages.append("dg_lock_blocked_commit")
                meta["autonomous_commit"] = 0

        new_commits = int(meta.get("autonomous_commit") or 0)
        if new_commits:
            if auto_commits + new_commits > settings.blast_radius_cap:
                updates["blast_radius_halt"] = True
                updates["status"] = "BLAST_RADIUS_CAP"
                await _log_orch_event(
                    session,
                    EventType.BLAST_RADIUS_CAP.value,
                    {"workflow_id": workflow_id, "correlation_id": str(uuid.uuid4())},
                )
                messages.append("blast_radius_cap")
                updates["messages"] = messages
                updates["pending"] = []
                updates["completed"] = completed
                updates["agent_results"] = results
                updates["autonomous_commits"] = auto_commits
                return updates
            auto_commits += new_commits

        if agent == AgentId.CARGOCOMPLY and getattr(out, "dg_accepted", False):
            dg_accepted = True
            updates["dg_accepted"] = True

        if agent == AgentId.CLEARPATH and meta.get("reroute_complete"):
            reroute_complete_flag = True
            updates["reroute_complete"] = True
            payload["reroute_handoff"] = normalize_clearpath_handoff(getattr(out, "handoff", None))

        results[agent.value] = out
        completed.append(agent.value)

        if getattr(out, "escalation_required", False):
            updates["open_human_gate"] = True
            updates["status"] = "AWAITING_HUMAN"
            updates["interrupt_pending"] = True
            updates["interrupt_context"] = {
                "kind": "agent_escalation",
                "workflow_id": workflow_id,
                "agent_id": agent.value,
                "escalation_reason": getattr(out, "escalation_reason", None),
                "disruption_summary": getattr(out, "disruption_summary", None),
            }
            break

    if not updates.get("open_human_gate") and not updates.get("blast_radius_halt"):
        if event_type == EventType.NEW_BOOKING:
            if AgentId.LOADIQ.value in completed and AgentId.CARGOCOMPLY.value in completed:
                updates["status"] = "CLOSED_CLEAN"
        elif event_type in (EventType.WEATHER_ALERT, EventType.NOTAM_FLAG):
            if {AgentId.CLEARPATH.value, AgentId.LOADIQ.value, AgentId.CARGOCOMPLY.value}.issubset(set(completed)):
                updates["status"] = "CLOSED_CLEAN"

    updates["pending"] = pending
    updates["completed"] = completed
    updates["agent_results"] = results
    updates["autonomous_commits"] = auto_commits
    updates["messages"] = messages
    return updates


async def hitl_node(state: OrchState) -> dict[str, Any]:
    """Human-in-the-loop: pause after tick merged agent_results; resume applies approval."""
    ctx = dict(state.get("interrupt_context") or {})
    human_resume = interrupt(ctx)
    if not isinstance(human_resume, dict):
        human_resume = {"approve_continue": bool(human_resume)}
    approved = bool(human_resume.get("approve_continue"))

    updates: dict[str, Any] = {
        "interrupt_pending": False,
        "interrupt_context": {},
    }
    messages = list(state.get("messages") or [])
    event_type = _event_type(state["event_type"])
    payload = dict(state.get("payload") or {})
    pending = list(state.get("pending") or [])
    completed = list(state.get("completed") or [])

    if approved:
        updates["open_human_gate"] = False
        updates["status"] = "OPEN"
        payload.update(dict(human_resume.get("payload_overrides") or {}))
        updates["payload"] = payload
        if event_type in (EventType.WEATHER_ALERT, EventType.NOTAM_FLAG):
            for aid in followon_after_clearpath(True):
                if aid.value not in completed:
                    pending.append(aid.value)
        messages.append("human_resume:approved")
    else:
        updates["open_human_gate"] = False
        updates["status"] = "CLOSED_ESCALATION"
        messages.append("human_resume:denied")

    updates["pending"] = pending
    updates["messages"] = messages
    return updates


def route_after_tick(state: OrchState) -> Literal["tick", "hitl", "end"]:
    if state.get("blast_radius_halt"):
        return "end"
    if state.get("interrupt_pending"):
        return "hitl"
    if route_should_continue(state) == "continue":
        return "tick"
    return "end"


def route_after_hitl(state: OrchState) -> Literal["tick", "end"]:
    if state.get("status") == "CLOSED_ESCALATION":
        return "end"
    return "tick"


def route_should_continue(state: OrchState) -> Literal["continue", "finish"]:
    if state.get("blast_radius_halt"):
        return "finish"
    if state.get("status") in ("CLOSED_CLEAN", "CLOSED_ESCALATION"):
        return "finish"

    evt = state.get("event_type")
    completed = state.get("completed") or []
    results = state.get("agent_results") or {}

    if evt in (EventType.WEATHER_ALERT.value, EventType.NOTAM_FLAG.value):
        if AgentId.CLEARPATH.value in completed:
            cp = results.get(AgentId.CLEARPATH.value)
            handoff = normalize_clearpath_handoff(getattr(cp, "handoff", None)) if cp else {}
            if handoff.get("reroute_complete"):
                if AgentId.LOADIQ.value not in completed or AgentId.CARGOCOMPLY.value not in completed:
                    return "continue"
        elif not completed:
            return "continue"
        return "finish"

    if evt == EventType.NEW_BOOKING.value:
        if AgentId.LOADIQ.value in completed and AgentId.CARGOCOMPLY.value in completed:
            return "finish"
        return "continue"

    if state.get("pending"):
        return "continue"
    return "finish"


def build_graph(runners: AgentRunners, session: AsyncSession | None) -> StateGraph:
    graph: StateGraph = StateGraph(OrchState)

    async def tick_fn(s: OrchState) -> dict[str, Any]:
        return await orchestrator_node(s, runners=runners, session=session)

    graph.add_node("tick", tick_fn)
    graph.add_node("hitl", hitl_node)
    graph.set_entry_point("tick")
    graph.add_conditional_edges(
        "tick",
        route_after_tick,
        {"tick": "tick", "hitl": "hitl", "end": END},
    )
    graph.add_conditional_edges(
        "hitl",
        route_after_hitl,
        {"tick": "tick", "end": END},
    )
    return graph


def _compile_app(
    runners: AgentRunners,
    session: AsyncSession | None,
    checkpointer: BaseCheckpointSaver,
) -> Any:
    graph = build_graph(runners, session)
    return graph.compile(checkpointer=checkpointer)


def _thread_config(workflow_id: str) -> dict[str, Any]:
    return {"configurable": {"thread_id": workflow_id}}


def _unwrap_ainvoke_result(result: Any) -> tuple[OrchState, tuple[Any, ...] | None]:
    """Return (state, interrupts) where interrupts is None if the run finished normally."""
    if isinstance(result, dict) and INTERRUPT_KEY in result:
        interrupts = result[INTERRUPT_KEY]
        clean = {k: v for k, v in result.items() if k != INTERRUPT_KEY}
        return clean, interrupts if interrupts else None
    return result, None


async def _post_run_side_effects(
    *,
    session: AsyncSession | None,
    workflow_id: str,
    event_id: str,
    event_type: str,
    payload: dict[str, Any],
    out_state: OrchState,
) -> None:
    if session and out_state.get("status") == "CLOSED_CLEAN":
        await AuditRepository.append_entry(
            session,
            workflow_id=workflow_id,
            actor=AgentId.ORCHESTRATOR.value,
            decision_payload={"event_id": event_id, "event_type": event_type},
            evidence_refs=[],
            outcome="WORKFLOW_CLOSED_CLEAN",
        )
        await run_judge_for_workflow(
            session=session,
            workflow_id=workflow_id,
            trace={"payload": payload},
            agent_results=dict(out_state.get("agent_results") or {}),
        )


async def run_orchestration(
    *,
    workflow_id: str,
    event_id: str,
    event_type: str,
    payload: dict[str, Any],
    runners: AgentRunners,
    session: AsyncSession | None = None,
    checkpointer: BaseCheckpointSaver | None = None,
) -> tuple[OrchState, tuple[Any, ...] | None]:
    """Run workflow; returns (state, interrupts_or_none). interrupts set when HITL pause."""
    from aeromind.orchestrator.checkpointing import get_checkpointer

    cp = checkpointer or get_checkpointer()
    app = _compile_app(runners, session, cp)

    init: OrchState = {
        "workflow_id": workflow_id,
        "event_id": event_id,
        "event_type": event_type,
        "payload": payload,
        "pending": [],
        "completed": [],
        "agent_results": {},
        "reroute_complete": bool(payload.get("reroute_complete")),
        "dg_accepted": bool(payload.get("dg_accepted")),
        "cargo_is_dg_bool": bool(payload.get("cargo_is_dg")),
        "reroute_new_country": bool(payload.get("reroute_new_country")),
        "open_human_gate": False,
        "interrupt_pending": False,
        "interrupt_context": {},
        "blast_radius_halt": False,
        "status": "OPEN",
        "autonomous_commits": 0,
        "messages": [],
    }

    raw = await app.ainvoke(init, _thread_config(workflow_id))
    out_state, interrupts = _unwrap_ainvoke_result(raw)

    if interrupts is None:
        await _post_run_side_effects(
            session=session,
            workflow_id=workflow_id,
            event_id=event_id,
            event_type=event_type,
            payload=payload,
            out_state=out_state,
        )
    return out_state, interrupts


async def resume_orchestration(
    *,
    workflow_id: str,
    resume: dict[str, Any],
    runners: AgentRunners,
    session: AsyncSession | None = None,
    checkpointer: BaseCheckpointSaver | None = None,
) -> tuple[OrchState, tuple[Any, ...] | None]:
    """Resume after `interrupt()` using the same thread_id as workflow_id."""
    from aeromind.orchestrator.checkpointing import get_checkpointer

    cp = checkpointer or get_checkpointer()
    app = _compile_app(runners, session, cp)
    cmd = Command(resume=resume)
    raw = await app.ainvoke(cmd, _thread_config(workflow_id))
    out_state, interrupts = _unwrap_ainvoke_result(raw)

    if interrupts is None:
        ev = out_state.get("event_id") or ""
        et = out_state.get("event_type") or ""
        pl = dict(out_state.get("payload") or {})
        await _post_run_side_effects(
            session=session,
            workflow_id=workflow_id,
            event_id=str(ev),
            event_type=str(et),
            payload=pl,
            out_state=out_state,
        )
    return out_state, interrupts
