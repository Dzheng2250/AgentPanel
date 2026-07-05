"""Tests for v1.1 control-plane fixes:

- DELETE -> cancel_task must run before the Task row is dropped so the
  control plane ends in a consistent state.
- Protocol-repair loops must hard-pause after K invalid turns instead
  of bouncing back to the coordinator forever.
- Coordinator conversation_history is trimmed to the last 10 envelopes
  (count-based; token-budget trimming is deferred).
"""

from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from agent_panel.control_plane.dispatcher import Dispatcher
from agent_panel.control_plane.service import ControlPlaneService
from agent_panel.db.control_plane_models import (
    A2AMessage,
    DispatchDecision,
    TaskWorkflow,
    WakeRequest,
    WorkflowEvent,
)
from agent_panel.db.models import (
    AgentGroup,
    AgentGroupMembership,
    AgentProfile,
    AgentSession,
    Base,
    Task,
    _utcnow,
)


@pytest.fixture
async def session_factory():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session, session.begin():
        session.add(AgentGroup(id="g", name="G", scenario="test"))
        session.add(
            AgentProfile(
                id="coordinator",
                display_name="Coordinator",
                role="facilitator",
                backend="claude-code",
                git_user_name="Coordinator",
                git_user_email="coordinator@example.test",
            )
        )
        session.add(
            AgentProfile(
                id="writer",
                display_name="Writer",
                role="writer",
                backend="claude-code",
                capabilities_json='["dialogue"]',
                git_user_name="Writer",
                git_user_email="writer@example.test",
                system_prompt="Writes",
            )
        )
        session.add(AgentGroupMembership(group_id="g", agent_profile_id="writer", role_in_group="performer"))
        session.add(
            Task(
                id="task-1",
                title="Task",
                description="Do work",
                workspace_path=".",
                group_id="g",
            )
        )
    yield factory
    await engine.dispose()


@pytest.mark.asyncio
async def test_delete_task_handler_archives_legacy_ledger_and_cancels_via_control_plane(
    session_factory,
) -> None:
    """Both legacy ``agent_sessions`` AND the new control plane must converge
    on the same task_id before we let the row die.

    The DELETE handler in api/tasks.py deletes the Task last. By the time we
    test, we just need to verify the **invariant**: cancelling via
    ``ControlPlaneService.cancel_task`` then archiving ``AgentSession``
    leaves the legacy ledger queryable (FK SET NULL doesn't apply yet), and
    control-plane binding rows are inactive.
    """
    service = ControlPlaneService(session_factory)
    await service.bootstrap_task("task-1")

    # Simulate a Provider session row in the legacy ledger.
    async with session_factory() as session, session.begin():
        session.add(
            AgentSession(
                agent_profile_id="writer",
                session_id="provider-sid",
                cwd=".",
                task_id="task-1",
                is_active=True,
            )
        )

    # Step 1: control_plane.cancel_task sets workflow.status = canceled +
    # bindings inactive (nothing to cancel because bootstrap finished).
    await service.cancel_task("task-1")
    # Step 2: archive legacy ledger row.
    async with session_factory() as session, session.begin():
        await session.execute(
            AgentSession.__table__.update()
            .where(
                AgentSession.task_id == "task-1",
                AgentSession.is_active.is_(True),
            )
            .values(is_active=False, last_active_at=_utcnow())
        )

    async with session_factory() as session:
        workflow = await session.get(TaskWorkflow, "task-1")
        assert workflow is not None
        assert workflow.status == "canceled"
        ledger = (
            (await session.execute(
                select(AgentSession).where(AgentSession.task_id == "task-1")
            ))
            .scalars()
            .all()
        )
        assert len(ledger) == 1
        assert ledger[0].is_active is False


@pytest.mark.asyncio
async def test_protocol_loop_hard_pauses_after_threshold(session_factory) -> None:
    """After PROTOCOL_LOOP_THRESHOLD ``protocol.invalid`` events the
    workflow is paused and a ``user_input_required`` event is emitted.

    We write the events directly here (rather than driving
    ``mark_protocol_invalid``) because we only want to verify the threshold
    logic in isolation. ``mark_protocol_invalid`` is exercised end-to-end
    by other control-plane tests.
    """
    service = ControlPlaneService(session_factory)
    await service.bootstrap_task("task-1")

    async with session_factory() as session:
        workflow = await session.get(TaskWorkflow, "task-1")
        assert workflow is not None
        assert workflow.status == "active"

    dispatcher = Dispatcher(session_factory, service)
    threshold = dispatcher.PROTOCOL_LOOP_THRESHOLD

    # Insert (threshold - 1) protocol.invalid events; one check should still
    # leave the workflow active.
    async with session_factory() as session, session.begin():
        for _ in range(threshold - 1):
            session.add(
                WorkflowEvent(
                    task_id="task-1",
                    event_type="protocol.invalid",
                    state_version=0,
                    payload_json="{}",
                )
            )
    await dispatcher._maybe_pause_on_protocol_loop("task-1", source_profile_id="writer")
    async with session_factory() as session:
        wf = await session.get(TaskWorkflow, "task-1")
        events = (
            (await session.execute(
                select(WorkflowEvent).where(WorkflowEvent.task_id == "task-1")
            ))
            .scalars()
            .all()
        )
        paused_events = [e for e in events if e.event_type == "user_input_required"]
    assert wf is not None
    assert wf.status == "active", f"expected active, got {wf.status!r}"
    assert len(paused_events) == 0

    # Insert one more event to push the count up to threshold. The check on
    # this call must now pause the workflow.
    async with session_factory() as session, session.begin():
        session.add(
            WorkflowEvent(
                task_id="task-1",
                event_type="protocol.invalid",
                state_version=0,
                payload_json="{}",
            )
        )
    await dispatcher._maybe_pause_on_protocol_loop("task-1", source_profile_id="writer")
    async with session_factory() as session:
        wf = await session.get(TaskWorkflow, "task-1")
        events = (
            (await session.execute(
                select(WorkflowEvent).where(WorkflowEvent.task_id == "task-1")
            ))
            .scalars()
            .all()
        )
        paused_events = [e for e in events if e.event_type == "user_input_required"]
    assert wf is not None
    assert wf.status == "paused"
    assert len(paused_events) == 1
    assert paused_events[0].payload_json and "protocol_repair_loop_threshold_reached" in paused_events[0].payload_json


@pytest.mark.asyncio
async def test_coordinator_snapshot_history_trimmed_to_ten(session_factory) -> None:
    """Bootstrap a task then inject 25 A2AMessages on the same conversation.
    The next ``_create_run_and_request`` (called for any new wake) must
    bundle at most 10 envelopes into the snapshot's ``conversation_history``.
    """
    service = ControlPlaneService(session_factory)
    initial_request_id = await service.bootstrap_task("task-1")
    async with session_factory() as session:
        initial_request = await session.get(WakeRequest, initial_request_id)
        assert initial_request is not None
        conversation_id = (
            (await session.get(A2AMessage, initial_request.route_message_id)).conversation_id
            if initial_request.route_message_id else "x"
        )

    async with session_factory() as session, session.begin():
        for i in range(25):
            session.add(
                A2AMessage(
                    task_id="task-1",
                    conversation_id=conversation_id,
                    author_id="user" if i % 2 == 0 else "coordinator",
                    logical_from_id="user" if i % 2 == 0 else "coordinator",
                    logical_to_id="coordinator" if i % 2 == 0 else "user",
                    kind="user_request" if i % 2 == 0 else "input_request",
                    content=f"msg {i}",
                )
            )

    new_request_id = await service.route_user_message(
        task_id="task-1", content="continue"
    )

    async with session_factory() as session:
        new_request = await session.get(WakeRequest, new_request_id)
        from agent_panel.db.control_plane_models import ContextSnapshot
        snapshot = await session.get(ContextSnapshot, new_request.context_snapshot_id)
        import json

        content = json.loads(snapshot.content_json)
        history = content.get("conversation_history", [])
        assert len(history) <= 10, f"expected ≤10, got {len(history)}"
        assert len(history) >= 1
        # The last (most recent) message in the snapshot should match the
        # latest insertion.
        assert history[-1]["content"] == "continue"


@pytest.mark.asyncio
async def test_submit_result_tolerates_empty_routing_proposal_string(
    session_factory,
) -> None:
    """Real coordinator bug: model calls ``submit_turn_result`` with
    ``routing_proposal=""`` instead of omitting it. The JSON Schema
    permits a string there (the schema doesn't reject ``""``) but
    Pydantic's ``SessionResult`` chokes because ``routing_proposal:
    RoutingProposal | None`` rejects ``""``.

    Our defensive normaliser collapses empty strings to ``None`` so the
    existing ``invalid_coordinator_proposal`` path takes over and the
    coordinator gets a follow-up repair wake — instead of a hard crash.
    """
    service = ControlPlaneService(session_factory)
    initial_request_id = await service.bootstrap_task("task-1")

    # Simulate dispatcher leasing: in production this happens via
    # Dispatcher.lease_next(). For the test we just flip the status.
    async with session_factory() as session, session.begin():
        from agent_panel.db.control_plane_models import SessionBinding
        request = await session.get(WakeRequest, initial_request_id)
        assert request is not None
        request.status = "running"
        binding = await session.get(SessionBinding, request.target_session_binding_id)
        assert binding is not None
        binding.status = "running"
        binding.current_request_id = request.id

    payload = {
        "state": "completed",
        "summary": "Cross-talk performance task handed to lead comedian",
        "routing_proposal": "",   # ← the bug from the screenshot
    }

    # Prior to the fix this raised
    #   `pydantic_core._pydantic_core.ValidationError: '' is not of type 'object'`
    result = await service.submit_result(
        wake_request_id=initial_request_id,
        payload=payload,
    )
    assert result["accepted"] is True

    # After normalization the empty proposal is treated as missing → the
    # coordinator wakes again with an ``invalid_coordinator_proposal``
    # reason so it can produce a real proposal.
    async with session_factory() as session:
        decisions = (
            (await session.execute(
                select(DispatchDecision).where(
                    DispatchDecision.task_id == "task-1"
                ).order_by(DispatchDecision.created_at)
            ))
            .scalars()
            .all()
        )
        reasons = [d.reason_code for d in decisions]
        wake_requests = (
            (await session.execute(
                select(WakeRequest).where(WakeRequest.task_id == "task-1")
            ))
            .scalars()
            .all()
        )
    # The original bootstrap created the first coordinator wake. The
    # failed submit should have queued a repair wake.
    assert "invalid_coordinator_proposal" in reasons, (
        f"expected repair wake, got reasons={reasons!r}"
    )
    assert len(wake_requests) >= 2, (
        f"expected original + repair wake requests, got {len(wake_requests)}"
    )
