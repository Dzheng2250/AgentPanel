"""Tests for v1.1 control-plane fixes:

- DELETE -> cancel_task must run before the Task row is dropped so the
  control plane ends in a consistent state.
- Protocol-repair loops must hard-pause after K invalid turns instead
  of bouncing back to the coordinator forever.
- Coordinator conversation_history is trimmed to the last 10 envelopes
  (count-based; token-budget trimming is deferred).
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from agent_panel.backends.types import ProviderCapabilities, ProviderSessionRef, RuntimeEvent
from agent_panel.control_plane.dispatcher import Dispatcher
from agent_panel.control_plane.service import ControlPlaneService
from agent_panel.db.control_plane_models import (
    A2AMessage,
    AgentRun,
    SessionBinding,
    SessionOutput,
    TaskWorkflow,
    ToolApprovalRequest,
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
async def test_coordinator_snapshot_does_not_duplicate_current_inbound(session_factory) -> None:
    """A new user conversation has no prior recovery history.

    The current inbound is stored separately and must not be repeated in
    ``conversation_history``.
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

        content = json.loads(snapshot.content_json)
        history = content.get("conversation_history", [])
        assert history == []
        assert all(item["message_id"] != new_request.route_message_id for item in history)


@pytest.mark.asyncio
async def test_submit_result_rejects_empty_routing_proposal_string(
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

    result = await service.submit_result(
        wake_request_id=initial_request_id,
        payload=payload,
    )
    assert result == {
        "accepted": False,
        "error": "coordinator_routing_proposal_object_required",
    }

    async with session_factory() as session:
        outputs = (await session.execute(select(SessionOutput))).scalars().all()
        wake_requests = (
            (await session.execute(select(WakeRequest).where(WakeRequest.task_id == "task-1")))
            .scalars()
            .all()
        )
        request = await session.get(WakeRequest, initial_request_id)

    assert outputs == []
    assert len(wake_requests) == 1
    assert request is not None and request.status == "running"


@pytest.mark.asyncio
async def test_coordinator_tool_schema_uses_flat_routing_fields(session_factory) -> None:
    """Coordinator MCP schema must not expose nested routing_proposal.

    Nested object fields caused repeated MCP-layer failures when the model sent
    routing_proposal="". The model-facing contract is now flat; the service
    assembles the internal RoutingProposal object.
    """
    from jsonschema import Draft202012Validator

    from agent_panel.db.control_plane_models import ContextSnapshot

    dispatcher = Dispatcher(session_factory, ControlPlaneService(session_factory))
    snapshot = ContextSnapshot(
        task_id="task-1",
        agent_run_id="run-1",
        state_version=1,
        content_json=json.dumps(
            {
                "inbound_message": {"message_id": "inbound-1"},
                "collaboration": {
                    "members": [
                        {"profile_id": "coordinator"},
                        {"profile_id": "writer"},
                        {"profile_id": "reviewer"},
                    ]
                },
            }
        ),
    )
    schema = dispatcher._submission_tool("coordinator", snapshot).input_schema

    assert "routing_proposal" not in schema["properties"]
    assert "routing_proposal" not in schema.get("required", [])
    assert "routing_action" in schema["required"]
    assert "reason" in schema["required"]

    forward_payload = {
        "state": "completed",
        "summary": "Route to writer",
        "routing_action": "forward",
        "target_profile_id": "writer",
        "objective": "Lead the routine",
        "forwarded_content": "The opener",
        "reason": "Lead opener",
    }
    missing_action_payload = {
        "state": "completed",
        "summary": "I have no decision",
        "reason": "No action selected",
    }
    missing_forward_fields_payload = {
        "state": "completed",
        "summary": "Route to writer",
        "routing_action": "forward",
        "reason": "Lead opener",
    }

    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(forward_payload)
    target_schema = schema["properties"]["target_profile_id"]
    assert target_schema["enum"] == ["reviewer", "writer"]
    encoded_schema = json.dumps(schema)
    assert "$defs" not in schema
    assert "$ref" not in encoded_schema
    assert '"anyOf"' not in encoded_schema
    assert '"allOf"' not in encoded_schema
    assert '"if"' not in encoded_schema
    assert '"then"' not in encoded_schema

    missing_action_errors = list(Draft202012Validator(schema).iter_errors(missing_action_payload))
    assert missing_action_errors, "expected schema to reject missing routing_action"

    # Conditional forward requirements are intentionally enforced by the server-side
    # validator. The MCP schema stays simple so Claude Code reliably exposes the tool.
    Draft202012Validator(schema).validate(missing_forward_fields_payload)


@pytest.mark.asyncio
async def test_coordinator_tool_schema_target_profile_id_uses_dynamic_group_members(
    session_factory,
) -> None:
    """The MCP schema exposes exact selectable profile_id values to the model."""
    from agent_panel.db.control_plane_models import ContextSnapshot

    dispatcher = Dispatcher(session_factory, ControlPlaneService(session_factory))
    snapshot = ContextSnapshot(
        task_id="task-1",
        agent_run_id="run-1",
        state_version=1,
        content_json=json.dumps(
            {
                "collaboration": {
                    "members": [
                        {"profile_id": "coordinator"},
                        {"profile_id": "writer"},
                        {"profile_id": "reviewer"},
                        {"profile_id": "user"},
                    ]
                }
            }
        ),
    )
    schema = dispatcher._submission_tool("coordinator", snapshot).input_schema
    target_schema = schema["properties"]["target_profile_id"]
    description = target_schema["description"]

    assert target_schema["enum"] == ["reviewer", "writer"]
    assert "coordinator" not in target_schema["enum"]
    assert "user" not in target_schema["enum"]
    assert "registered profile_id" in description
    assert "message_id" not in description
    assert "in_reply_to_message_id" not in description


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

    assert '"routing_proposal"' not in prompt
    assert '"routing_action": "forward"' in prompt
    assert '"target_profile_id":' in prompt
    assert '"objective":' in prompt
    assert '"forwarded_content":' in prompt
    assert "in_reply_to_message_id" not in prompt
    assert "message-exact" not in prompt
    assert "do not use empty strings" in prompt.lower()
    # v1.4.x: complete_task is the documented escape hatch when no legal
    # target exists. The repair prompt must show it so a stuck coordinator
    # has a concrete shape to copy instead of submitting null again.
    assert '"routing_action": "complete_task"' in prompt
    assert "Forward:" in prompt
    assert "Complete_task:" in prompt


@pytest.mark.asyncio
async def test_build_prompt_hides_internal_control_metadata(session_factory) -> None:
    from agent_panel.db.control_plane_models import AgentRun, ContextSnapshot, WakeRequest

    snapshot = ContextSnapshot(
        task_id="task-secret",
        agent_run_id="run-secret",
        state_version=42,
        content_json=json.dumps(
            {
                "contract_version": "2.1",
                "task": {"id": "task-secret", "title": "相声", "description": "写一段"},
                "objective": "Route the current request.",
                "inbound_message": {
                    "message_id": "message-secret",
                    "conversation_id": "conversation-secret",
                    "kind": "delegation",
                    "logical_from_id": "new_dou",
                    "logical_to_id": "coordinator",
                    "return_to_profile_id": "new_dou",
                    "in_reply_to_id": "previous-secret",
                    "content": "请让捧哏接一句。",
                },
                "workflow": {"status": "active", "phase": "routing", "state_version": 42},
                "collaboration": {
                    "members": [
                        {"profile_id": "coordinator"},
                        {
                            "profile_id": "new_peng",
                            "display_name": "孙越",
                            "role": "custom",
                            "role_in_group": "performer",
                            "capabilities": ["funny"],
                            "collaboration_brief": "捧哏",
                        },
                    ]
                },
            }
        ),
    )
    request = WakeRequest(
        id="wake-secret",
        agent_run_id="run-secret",
        task_id="task-secret",
        target_session_binding_id="binding-secret",
        dispatch_decision_id="decision-secret",
        context_snapshot_id="snapshot-secret",
        route_message_id="message-secret",
        dedupe_key="dedupe-secret",
        deadline_at="2099-01-01T00:00:00+00:00",
    )
    run = AgentRun(
        id="run-secret",
        task_id="task-secret",
        agent_profile_id="coordinator",
        objective="Route the current request.",
    )

    prompt = Dispatcher._build_prompt(request, run, snapshot)

    assert "```json" not in prompt
    assert "## 可路由角色目录" in prompt
    assert "`new_peng`" in prompt
    assert "请让捧哏接一句" in prompt
    assert "new_peng" in prompt
    for hidden in [
        "message-secret",
        "conversation-secret",
        "previous-secret",
        "wake-secret",
        "run-secret",
        "binding-secret",
        "decision-secret",
        "state_version",
        "request_id",
        "agent_run_id",
        "in_reply_to_id",
    ]:
        assert hidden not in prompt


@pytest.mark.asyncio
async def test_bad_coordinator_proposal_is_rejected_without_state_advance(
    session_factory,
) -> None:
    """Bad coordinator tool payloads fail at the tool boundary.

    Dispatcher owns the one-shot repair prompt when a tool call is rejected.
    ControlPlaneService must not persist SessionOutput, create a second
    WakeRequest, or infer a route from summary/outbound_message.
    """
    service = ControlPlaneService(session_factory)
    initial_request_id = await service.bootstrap_task("task-1")

    async with session_factory() as session, session.begin():
        request = await session.get(WakeRequest, initial_request_id)
        assert request is not None
        request.status = "running"
        binding = await session.get(SessionBinding, request.target_session_binding_id)
        assert binding is not None
        binding.status = "running"
        binding.current_request_id = request.id

    result = await service.submit_result(
        wake_request_id=initial_request_id,
        payload={
            "state": "completed",
            "summary": "Routing concluded for this turn.",
            "outbound_message": "Outbound summary text.",
            "routing_proposal": "",
        },
    )
    assert result["accepted"] is False
    assert result["error"] == "coordinator_routing_proposal_object_required"

    async with session_factory() as session:
        requests = (await session.execute(select(WakeRequest))).scalars().all()
        outputs = (await session.execute(select(SessionOutput))).scalars().all()
        request = await session.get(WakeRequest, initial_request_id)

    assert len(requests) == 1
    assert outputs == []
    assert request is not None and request.status == "running"


@pytest.mark.asyncio
async def test_protocol_invalid_preserves_provider_session_binding(
    session_factory,
) -> None:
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
        binding.external_session_id = "recoverable-session"
        binding.metadata_json = '{"prompt_version":"current"}'
        session.add(
            AgentSession(
                agent_profile_id="coordinator",
                session_id="recoverable-session",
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
                select(AgentSession).where(AgentSession.session_id == "recoverable-session")
            )
        ).scalar_one()
    assert binding.external_session_id == "recoverable-session"
    assert binding.metadata_json == '{"prompt_version":"current"}'
    assert binding.status == "sleeping"
    assert binding.current_request_id is None
    assert provider_session.is_active is True


@pytest.mark.asyncio
async def test_no_submit_turn_marks_protocol_invalid_without_closing_session(
    session_factory,
    monkeypatch,
) -> None:
    class NoSubmitProvider:
        name = "claude-code"

        def __init__(self) -> None:
            self.created = 0
            self.closed = 0
            self.turns = 0

        def capabilities(self):
            return ProviderCapabilities()

        async def health_check(self):
            return True

        async def create_session(self, request):
            self.created += 1
            return ProviderSessionRef(
                provider="claude-code",
                external_id="no-submit-session",
                profile_id=request.profile_id,
                cwd=request.cwd,
                metadata={"model": "fake"},
            )

        async def restore_session(self, session):
            return session

        async def rename_session(self, session, title):
            return session

        async def run_turn(self, session, request):
            self.turns += 1
            yield RuntimeEvent("text_delta", "natural-language only")
            yield RuntimeEvent("completed", {"total_cost_usd": 0, "duration_ms": 1})

        async def cancel_turn(self, session):
            return None

        async def close_session(self, session):
            self.closed += 1

        async def list_sessions(self, *, task_id=None, profile_id=None):
            return []

    provider = NoSubmitProvider()
    monkeypatch.setattr("agent_panel.control_plane.dispatcher.get_provider", lambda _: provider)
    service = ControlPlaneService(session_factory)
    request_id = await service.bootstrap_task("task-1")
    dispatcher = Dispatcher(session_factory, service)

    leased_id = await dispatcher.lease_next()
    assert leased_id == request_id
    await dispatcher.execute(request_id)

    async with session_factory() as session:
        request = await session.get(WakeRequest, request_id)
        assert request is not None
        binding = await session.get(SessionBinding, request.target_session_binding_id)
        provider_session = (
            await session.execute(
                select(AgentSession).where(AgentSession.session_id == "no-submit-session")
            )
        ).scalar_one()
        output = (
            await session.execute(
                select(SessionOutput).where(SessionOutput.wake_request_id == request_id)
            )
        ).scalar_one()

    assert provider.created == 1
    assert provider.turns == 2
    assert provider.closed == 0
    assert request.status == "failed"
    assert request.repair_count == 1
    assert binding is not None
    assert binding.external_session_id == "no-submit-session"
    assert binding.status == "sleeping"
    assert binding.current_request_id is None
    assert provider_session.is_active is True
    assert output.protocol_status == "invalid"


@pytest.mark.asyncio
async def test_user_message_recovers_protocol_invalid_without_replacing_session(
    session_factory,
) -> None:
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
        binding.metadata_json = '{"prompt_version":"current"}'
        session.add(
            AgentSession(
                agent_profile_id="coordinator",
                session_id="legacy-poisoned-session",
                cwd=".",
                task_id="task-1",
            )
        )

    new_request_id = await service.route_user_message(
        task_id="task-1", content="Continue with the same coordinator session"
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
    assert binding.external_session_id == "legacy-poisoned-session"
    assert binding.metadata_json == '{"prompt_version":"current"}'
    assert binding.status == "sleeping"
    assert binding.current_request_id is None
    assert provider_session.is_active is True
    assert new_request.status == "pending"


@pytest.mark.asyncio
async def test_protocol_invalid_replay_uses_failed_route_message_instead_of_new_user_request(
    session_factory,
) -> None:
    service = ControlPlaneService(session_factory)
    initial_request_id = await service.bootstrap_task("task-1")

    async with session_factory() as session, session.begin():
        task = await session.get(Task, "task-1")
        workflow = await session.get(TaskWorkflow, "task-1")
        initial_request = await session.get(WakeRequest, initial_request_id)
        assert task is not None and workflow is not None and initial_request is not None
        initial_request.status = "completed"
        coordinator = await session.get(AgentProfile, "coordinator")
        assert coordinator is not None

        # Simulate a worker result that already reached the coordinator and
        # then failed during the coordinator's routing-proposal submission.
        inbound = A2AMessage(
            task_id="task-1",
            conversation_id="conv-1",
            author_id="writer",
            logical_from_id="writer",
            logical_to_id="coordinator",
            return_to_profile_id="writer",
            kind="result",
            content="Worker result that still needs routing.",
        )
        session.add(inbound)
        await session.flush()
        failed_request_id = await service._create_run_and_request(
            session,
            task=task,
            workflow=workflow,
            profile=coordinator,
            objective="Route worker result",
            action="wake_coordinator",
            reason_code="worker_result_requires_routing",
            reference_agent_run_id=None,
            route_message=inbound,
        )
        failed_request = await session.get(WakeRequest, failed_request_id)
        assert failed_request is not None
        failed_run = await session.get(AgentRun, failed_request.agent_run_id)
        assert failed_run is not None
        binding = await session.get(SessionBinding, failed_request.target_session_binding_id)
        assert binding is not None
        task.status = "in_progress"
        workflow.status = "paused"
        workflow.phase = "routing"
        failed_request.status = "failed"
        failed_request.last_error_json = '{"code":"protocol_invalid"}'
        failed_run.state = "failed"
        failed_run.status_reason = "protocol_invalid"
        failed_run.finished_at = _utcnow()
        binding.status = "sleeping"
        binding.external_session_id = "replay-coordinator-session"
        binding.metadata_json = '{"prompt_version":"current"}'
        session.add(
            AgentSession(
                agent_profile_id="coordinator",
                session_id="replay-coordinator-session",
                cwd=".",
                task_id="task-1",
            )
        )

    replay_request_id = await service.route_user_message(task_id="task-1", content="继续推进")

    async with session_factory() as session:
        replay_request = await session.get(WakeRequest, replay_request_id)
        assert replay_request is not None
        replay_run = await session.get(AgentRun, replay_request.agent_run_id)
        user_requests = (
            (
                await session.execute(
                    select(A2AMessage).where(
                        A2AMessage.task_id == "task-1",
                        A2AMessage.kind == "user_request",
                        A2AMessage.content == "继续推进",
                    )
                )
            )
            .scalars()
            .all()
        )
        workflow = await session.get(TaskWorkflow, "task-1")
        binding = await session.get(SessionBinding, replay_request.target_session_binding_id)
        provider_session = (
            await session.execute(
                select(AgentSession).where(AgentSession.session_id == "replay-coordinator-session")
            )
        ).scalar_one()

    assert replay_request.route_message_id == inbound.id
    assert replay_request.status == "pending"
    assert replay_run is not None
    assert replay_run.inbound_message_id == inbound.id
    assert binding is not None
    assert binding.external_session_id == "replay-coordinator-session"
    assert binding.metadata_json == '{"prompt_version":"current"}'
    assert provider_session.is_active is True
    assert user_requests == []
    assert workflow is not None
    assert workflow.status == "active"


@pytest.mark.asyncio
async def test_tool_approval_timeout_pauses_without_consuming_dispatch_retry(
    session_factory, monkeypatch
) -> None:
    """An unattended approval must remain actionable after the turn deadline."""

    service = ControlPlaneService(session_factory)
    request_id = await service.bootstrap_task("task-1")
    async with session_factory() as session, session.begin():
        request = await session.get(WakeRequest, request_id)
        assert request is not None
        request.status = "approval_required"
        request.deadline_at = datetime.now(UTC).isoformat()
        binding = await session.get(SessionBinding, request.target_session_binding_id)
        assert binding is not None
        binding.status = "running"
        binding.current_request_id = request.id
        session.add(
            ToolApprovalRequest(
                task_id=request.task_id,
                wake_request_id=request.id,
                agent_run_id=request.agent_run_id,
                session_binding_id=binding.id,
                profile_id="coordinator",
                provider="claude-code",
                tool_name="Bash",
                tool_use_id="approval-timeout-test",
                status="pending",
            )
        )

    dispatcher = Dispatcher(session_factory, service)

    async def wait_forever(*_args, **_kwargs):
        await asyncio.Event().wait()

    monkeypatch.setattr(dispatcher, "_run_provider_turn", wait_forever)
    monkeypatch.setattr(dispatcher, "_remaining_seconds", lambda _deadline: 0.01)

    paused = await dispatcher._run_turn_with_deadline(
        request_id=request_id,
        provider=None,  # type: ignore[arg-type]
        session_ref=None,  # type: ignore[arg-type]
        prompt="unused",
        runtime_tool=None,  # type: ignore[arg-type]
        context=None,  # type: ignore[arg-type]
        permission_policy=None,  # type: ignore[arg-type]
        deadline_at=datetime.now(UTC).isoformat(),
    )

    assert paused is True
    async with session_factory() as session:
        request = await session.get(WakeRequest, request_id)
        assert request is not None
        assert request.status == "approval_required"
        assert request.attempt == 0


@pytest.mark.asyncio
async def test_approved_lost_tool_callback_requeues_with_fresh_deadline(session_factory) -> None:
    """Approval after a timeout/restart must make the same request runnable again."""

    service = ControlPlaneService(session_factory)
    request_id = await service.bootstrap_task("task-1")
    async with session_factory() as session, session.begin():
        request = await session.get(WakeRequest, request_id)
        assert request is not None
        request.status = "approval_required"
        request.deadline_at = datetime.now(UTC).isoformat()
        binding = await session.get(SessionBinding, request.target_session_binding_id)
        assert binding is not None
        binding.status = "running"
        binding.current_request_id = request.id
        approval = ToolApprovalRequest(
            task_id=request.task_id,
            wake_request_id=request.id,
            agent_run_id=request.agent_run_id,
            session_binding_id=binding.id,
            profile_id="coordinator",
            provider="claude-code",
            tool_name="Bash",
            tool_use_id="approval-recovery-test",
            status="pending",
        )
        session.add(approval)
        await session.flush()
        approval_id = approval.id

    approvals = Dispatcher(session_factory, service).approvals
    result = await approvals.decide(approval_id, approved=True, reason="reviewed")

    assert result["status"] == "approved"
    async with session_factory() as session:
        request = await session.get(WakeRequest, request_id)
        assert request is not None
        binding = await session.get(SessionBinding, request.target_session_binding_id)
        assert binding is not None
        assert request.status == "retry_pending"
        assert request.attempt == 0
        assert datetime.fromisoformat(request.deadline_at) > datetime.now(UTC)
        assert binding.status == "sleeping"
        assert binding.current_request_id is None
