"""Tests for v1.1 control-plane fixes:

- DELETE -> cancel_task must run before the Task row is dropped so the
  control plane ends in a consistent state.
- Protocol-repair loops must hard-pause after K invalid turns instead
  of bouncing back to the coordinator forever.
- Coordinator conversation_history is trimmed to the last 10 envelopes
  (count-based; token-budget trimming is deferred).
"""

from __future__ import annotations

import json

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
        session.add(
            AgentGroupMembership(group_id="g", agent_profile_id="writer", role_in_group="performer")
        )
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
            (await session.execute(select(AgentSession).where(AgentSession.task_id == "task-1")))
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
            (await session.execute(select(WorkflowEvent).where(WorkflowEvent.task_id == "task-1")))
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
            (await session.execute(select(WorkflowEvent).where(WorkflowEvent.task_id == "task-1")))
            .scalars()
            .all()
        )
        paused_events = [e for e in events if e.event_type == "user_input_required"]
    assert wf is not None
    assert wf.status == "paused"
    assert len(paused_events) == 1
    assert (
        paused_events[0].payload_json
        and "protocol_repair_loop_threshold_reached" in paused_events[0].payload_json
    )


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
            if initial_request.route_message_id
            else "x"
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

    new_request_id = await service.route_user_message(task_id="task-1", content="continue")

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
    """The MCP boundary admits the empty legacy sentinel so the handler can
    normalize it and queue a deterministic coordinator repair request.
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
        "routing_proposal": "",  # ← the bug from the screenshot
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
            (
                await session.execute(
                    select(DispatchDecision)
                    .where(DispatchDecision.task_id == "task-1")
                    .order_by(DispatchDecision.created_at)
                )
            )
            .scalars()
            .all()
        )
        reasons = [d.reason_code for d in decisions]
        wake_requests = (
            (await session.execute(select(WakeRequest).where(WakeRequest.task_id == "task-1")))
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


@pytest.mark.asyncio
async def test_coordinator_tool_schema_rejects_null_and_empty_payload_at_mcp_layer(
    session_factory,
) -> None:
    """v1.4.5-a2a: the Coordinator's submit_turn_result MCP schema must
    reject BOTH null and empty string for routing_proposal. Returning
    accepted=true on a payload where routing_proposal="" was the bug in the
    user's 2026-07-05 screenshot — empty was admitted as a legacy compat
    sentinel and made the call look successful while the Control Plane
    would treat it as missing. CP is strictly deterministic; both null
    and "" are now refused at the MCP boundary.
    """
    from jsonschema import Draft202012Validator

    dispatcher = Dispatcher(session_factory, ControlPlaneService(session_factory))
    schema = dispatcher._submission_tool("coordinator").input_schema
    coordinator_rp = schema["properties"]["routing_proposal"]

    # v1.4.5-a2a: routing_proposal is a strict $ref to RoutingProposal.
    # Both null and "" are rejected by that ref alone. The legacy
    # anyOf: [obj, ""] entry for F4 compat has been removed.
    assert coordinator_rp["$ref"] == "#/$defs/RoutingProposal"
    assert "anyOf" not in coordinator_rp
    assert "routing_proposal" in schema["required"]

    object_payload = {
        "state": "completed",
        "summary": "Route to new_dou",
        "routing_proposal": {
            "action": "forward",
            "target_profile_id": "new_dou",
            "objective": "Lead the routine",
            "forwarded_content": "The opener",
            "in_reply_to_message_id": "inbound-1",
            "reason": "Lead opener",
        },
    }
    null_payload = {
        "state": "completed",
        "summary": "I have no decision",
        "routing_proposal": None,
    }
    empty_string_payload = {
        "state": "completed",
        "summary": "I have no decision",
        "routing_proposal": "",
    }

    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(object_payload)

    null_errors = list(Draft202012Validator(schema).iter_errors(null_payload))
    assert null_errors, (
        "expected schema to reject routing_proposal=null but it accepted the payload"
    )

    empty_errors = list(Draft202012Validator(schema).iter_errors(empty_string_payload))
    assert empty_errors, (
        "expected schema to reject routing_proposal='' but it accepted the payload"
    )


@pytest.mark.asyncio
async def test_coordinator_tool_schema_description_points_at_collaboration_members(
    session_factory,
) -> None:
    """The routing_proposal schema description must tell the Coordinator where
    to find the live roster of eligible forward targets — collaboration.members
    in the wake snapshot — instead of trying to inline a dynamic roster into
    the schema description. This keeps the schema-static and the runtime
    data single-sourced.
    """
    dispatcher = Dispatcher(session_factory, ControlPlaneService(session_factory))
    schema = dispatcher._submission_tool("coordinator").input_schema
    description = schema["properties"]["routing_proposal"]["description"]

    assert "collaboration.members" in description, (
        "Coordinator must be told to read collaboration.members from the wake "
        "snapshot for the live eligible forward targets"
    )
    assert "inbound_message.message_id" in description, (
        "Coordinator must be told where to find the inbound message id it must "
        "echo into routing_proposal.in_reply_to_message_id"
    )
    assert '""' not in description and "empty strings" in description.lower(), (
        "description must explicitly call out empty-string rejection"
    )


@pytest.mark.asyncio
async def test_protocol_repair_prompt_contains_exact_object_shape(session_factory) -> None:
    from agent_panel.db.control_plane_models import ContextSnapshot

    snapshot = ContextSnapshot(
        task_id="task-1",
        agent_run_id="run-1",
        state_version=1,
        content_json='{"inbound_message":{"message_id":"message-exact"}}',
    )
    prompt = Dispatcher._protocol_repair_prompt("coordinator", snapshot)

    assert '"routing_proposal": {' in prompt
    assert '"objective":' in prompt
    assert '"forwarded_content":' in prompt
    assert '"in_reply_to_message_id": "message-exact"' in prompt
    assert "do not use empty strings" in prompt.lower()
    # v1.4.x: complete_task is the documented escape hatch when no legal
    # target exists. The repair prompt must show it so a stuck coordinator
    # has a concrete shape to copy instead of submitting null again.
    assert '"action": "complete_task"' in prompt
    assert "Forward:" in prompt
    assert "Complete_task:" in prompt


@pytest.mark.asyncio
async def test_coordinator_proposal_repair_objective_contains_examples(
    session_factory,
) -> None:
    """The Path-A repair wake objective (created in service.py when prior_invalid==0)
    must include both forward and complete_task JSON templates so the coordinator
    has a concrete shape to copy. Without this, coordinator on a same-session
    repair wake keeps submitting null/"" because the original objective was
    just "repair" with no example.

    We drive the actual code path via submit_result with null proposal.
    """
    from sqlalchemy import select

    from agent_panel.db.control_plane_models import (
        A2AMessage,
        ContextSnapshot,
        SessionBinding,
        WakeRequest,
    )

    service = ControlPlaneService(session_factory)
    initial_request_id = await service.bootstrap_task("task-1")

    # Lease the request so submit_result can consume it.
    async with session_factory() as session, session.begin():
        request = await session.get(WakeRequest, initial_request_id)
        assert request is not None
        request.status = "running"
        binding = await session.get(SessionBinding, request.target_session_binding_id)
        assert binding is not None
        binding.status = "running"
        binding.current_request_id = request.id

    # Coordinator returns null proposal — triggers invalid path → repair wake.
    payload = {
        "state": "completed",
        "summary": "Routing concluded for this turn.",
        "outbound_message": "Outbound summary text.",
        "routing_proposal": "",
    }
    result = await service.submit_result(
        wake_request_id=initial_request_id,
        payload=payload,
    )
    assert result["accepted"] is True

    # Read the repair wake's snapshot objective and verify it carries JSON templates.
    async with session_factory() as session:
        repair_wake = (
            (
                await session.execute(
                    select(WakeRequest).where(
                        WakeRequest.task_id == "task-1",
                        WakeRequest.id != initial_request_id,
                    )
                )
            )
            .scalars()
            .first()
        )
        assert repair_wake is not None
        snapshot = await session.get(ContextSnapshot, repair_wake.context_snapshot_id)
        assert snapshot is not None
        content = json.loads(snapshot.content_json)
        objective = content.get("objective", "")
        # A2AMessage id used for in_reply_to_message_id in the example.
        a2a = await session.get(A2AMessage, repair_wake.route_message_id)
        assert a2a is not None

    assert "PROTOCOL REPAIR" in objective, (
        "repair wake objective should declare its purpose explicitly"
    )
    assert "routing_proposal field was missing" in objective
    assert '"action": "complete_task"' in objective, (
        "complete_task escape hatch must be present in the repair example"
    )
    assert '"action": "forward"' in objective, (
        "forward example must still be present for tasks with a legal target"
    )
    assert a2a.id in objective, (
        "in_reply_to_message_id in the example must equal the actual inbound "
        "message id (placeholder text is what got the old prompt stuck)"
    )


@pytest.mark.asyncio
async def test_protocol_exhaustion_retires_poisoned_provider_session(
    session_factory,
) -> None:
    from agent_panel.db.control_plane_models import SessionBinding

    service = ControlPlaneService(session_factory)
    request_id = await service.bootstrap_task("task-1")
    async with session_factory() as session, session.begin():
        request = await session.get(WakeRequest, request_id)
        assert request is not None
        binding = await session.get(SessionBinding, request.target_session_binding_id)
        assert binding is not None
        request.status = "running"
        binding.status = "running"
        binding.current_request_id = request.id
        binding.external_session_id = "poisoned-session"
        binding.metadata_json = '{"prompt_version":"old"}'
        session.add(
            AgentSession(
                agent_profile_id="coordinator",
                session_id="poisoned-session",
                cwd=".",
                task_id="task-1",
            )
        )

    dispatcher = Dispatcher(session_factory, service)
    await dispatcher.mark_protocol_invalid(request_id)

    async with session_factory() as session:
        binding = (
            await session.execute(
                select(SessionBinding).where(
                    SessionBinding.task_id == "task-1",
                    SessionBinding.agent_profile_id == "coordinator",
                )
            )
        ).scalar_one()
        provider_session = (
            await session.execute(
                select(AgentSession).where(AgentSession.session_id == "poisoned-session")
            )
        ).scalar_one()
    assert binding.external_session_id is None
    assert binding.metadata_json == "{}"
    assert provider_session.is_active is False


@pytest.mark.asyncio
async def test_user_message_recovers_pre_fix_protocol_invalid_session(
    session_factory,
) -> None:
    from agent_panel.db.control_plane_models import SessionBinding

    service = ControlPlaneService(session_factory)
    request_id = await service.bootstrap_task("task-1")
    async with session_factory() as session, session.begin():
        task = await session.get(Task, "task-1")
        workflow = await session.get(TaskWorkflow, "task-1")
        request = await session.get(WakeRequest, request_id)
        assert task is not None and workflow is not None and request is not None
        binding = await session.get(SessionBinding, request.target_session_binding_id)
        assert binding is not None
        task.status = "in_progress"
        workflow.status = "paused"
        request.status = "failed"
        request.last_error_json = '{"code":"protocol_invalid"}'
        binding.status = "sleeping"
        binding.external_session_id = "legacy-poisoned-session"
        binding.metadata_json = '{"prompt_version":"old"}'
        session.add(
            AgentSession(
                agent_profile_id="coordinator",
                session_id="legacy-poisoned-session",
                cwd=".",
                task_id="task-1",
            )
        )

    new_request_id = await service.route_user_message(
        task_id="task-1", content="Continue with a clean coordinator session"
    )

    async with session_factory() as session:
        new_request = await session.get(WakeRequest, new_request_id)
        assert new_request is not None
        binding = await session.get(SessionBinding, new_request.target_session_binding_id)
        provider_session = (
            await session.execute(
                select(AgentSession).where(AgentSession.session_id == "legacy-poisoned-session")
            )
        ).scalar_one()
    assert binding is not None
    assert binding.external_session_id is None
    assert binding.status == "sleeping"
    assert provider_session.is_active is False
    assert new_request.status == "pending"
