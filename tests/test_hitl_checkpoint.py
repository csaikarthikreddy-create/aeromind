"""LangGraph interrupt + resume (human-in-the-loop)."""

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from aeromind.agents.impl import build_default_runners
from aeromind.agents.runner import AgentRunners
from aeromind.orchestrator.graph import resume_orchestration, run_orchestration
from aeromind.schemas.agent_io import ClearPathHandoff, ClearPathOutput
from aeromind.schemas.domain import EventType


@pytest.mark.asyncio
async def test_escalation_interrupts_then_resume_approves_followon():
    async def cp_escalate(_):
        return ClearPathOutput(
            disruption_summary="blocked corridor",
            ranked_options=[],
            escalation_required=True,
            escalation_reason="Need ops approval",
            handoff=ClearPathHandoff(reroute_complete=False),
        )

    base = build_default_runners()
    r = AgentRunners(clearpath=cp_escalate, loadiq=base.loadiq, cargocomply=base.cargocomply)
    mem = InMemorySaver()
    wf = "W-hitl-1"
    state, interrupts = await run_orchestration(
        workflow_id=wf,
        event_id="E-hitl-1",
        event_type=EventType.WEATHER_ALERT.value,
        payload={},
        runners=r,
        session=None,
        checkpointer=mem,
    )
    assert interrupts is not None
    # Interrupt payload includes escalation context for the client
    assert interrupts[0].value.get("kind") == "agent_escalation"

    state2, interrupts2 = await resume_orchestration(
        workflow_id=wf,
        resume={"approve_continue": True, "payload_overrides": {}},
        runners=r,
        session=None,
        checkpointer=mem,
    )
    assert interrupts2 is None
    completed = state2.get("completed") or []
    assert "CLEARPATH" in completed
    assert "LOADIQ" in completed
    assert "CARGOCOMPLY" in completed
    assert state2.get("status") == "CLOSED_CLEAN"


@pytest.mark.asyncio
async def test_resume_deny_closes_escalation():
    async def cp_escalate(_):
        return ClearPathOutput(
            disruption_summary="x",
            ranked_options=[],
            escalation_required=True,
            escalation_reason="ops",
            handoff=ClearPathHandoff(),
        )

    base = build_default_runners()
    r = AgentRunners(clearpath=cp_escalate, loadiq=base.loadiq, cargocomply=base.cargocomply)
    mem = InMemorySaver()
    wf = "W-hitl-2"
    state, interrupts = await run_orchestration(
        workflow_id=wf,
        event_id="E-hitl-2",
        event_type=EventType.WEATHER_ALERT.value,
        payload={},
        runners=r,
        session=None,
        checkpointer=mem,
    )
    assert interrupts is not None

    state2, interrupts2 = await resume_orchestration(
        workflow_id=wf,
        resume={
            "approve_continue": False,
            "rationale": "Cannot approve reroute at this time — insufficient capacity.",
        },
        runners=r,
        session=None,
        checkpointer=mem,
    )
    assert interrupts2 is None
    assert state2.get("status") == "CLOSED_ESCALATION"
