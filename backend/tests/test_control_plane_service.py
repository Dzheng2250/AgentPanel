from __future__ import annotations

import json

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from agent_panel.control_plane.dispatcher import Dispatcher
from agent_panel.control_plane.service import ControlPlaneService
from agent_panel.db.control_plane_models import (
    A2AMessage,
    AgentRun,
    ContextSnapshot,
    SessionBinding,
    SessionOutput,
    TaskWorkflow,
    WakeRequest,
)
from agent_panel.db.models import (
    AgentGroup,
    AgentGroupMembership,
    AgentProfile,
    AgentSession,
    Base,
    Task,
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
                capabilities_json='["dialogue", "comedy"]',
                git_user_name="Writer",
                git_user_email="writer@example.test",
                system_prompt="Writes the first half of a dialogue",
            )
        )
        session.add(
            AgentGroupMembership(group_id="g", agent_profile_id="writer", role_in_group="performer")
        )
        session.add(
            AgentProfile(
                id="reviewer",
                display_name="Reviewer",
                role="reviewer",
                backend="claude-code",
                git_user_name="Reviewer",
                git_user_email="reviewer@example.test",
                system_prompt="Responds to the writer",
            )
        )
        session.add(
            AgentGroupMembership(
                group_id="g", agent_profile_id="reviewer", role_in_group="performer"
            )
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
async def test_bootstrap_is_idempotent_and_creates_coordinator_request(session_factory) -> None:
    service = ControlPlaneService(session_factory)

    first = await service.bootstrap_task("task-1")
    second = await service.bootstrap_task("task-1")

    assert first == second
    async with session_factory() as session:
        requests = (await session.execute(select(WakeRequest))).scalars().all()
        runs = (await session.execute(select(AgentRun))).scalars().all()
        task = await session.get(Task, "task-1")
    assert len(requests) == 1
    assert requests[0].status == "pending"
    assert runs[0].agent_profile_id == "coordinator"
    assert task is not None
    assert task.status == "in_progress"
@pytest.mark.asyncio
async def test_reconcile_repairs_pending_task_with_active_workflow(session_factory) -> None:
    service = ControlPlaneService(session_factory)
    await service.bootstrap_task("task-1")
    async with session_factory() as session, session.begin():
        task = await session.get(Task, "task-1")
        assert task is not None
        task.status = "pending"

    assert await service.reconcile_task_statuses() == 1

    async with session_factory() as session:
        task = await session.get(Task, "task-1")
    assert task is not None
    assert task.status == "in_progress"

@pytest.mark.asyncio
async def test_dispatch_notification_projects_current_task_status(session_factory) -> None:
    service = ControlPlaneService(session_factory)
    request_id = await service.bootstrap_task("task-1")
    events: list[dict] = []

    async def sink(event: dict) -> None:
        events.append(event)

    dispatcher = Dispatcher(session_factory, service, event_sink=sink)
    await dispatcher._notify(request_id)

    assert events[0] == {
        "type": "task_status",
        "task_id": "task-1",
        "status": "in_progress",
    }
    assert events[1]["type"] == "control_plane_updated"
    assert events[1]["task_id"] == "task-1"

@pytest.mark.asyncio
async def test_bootstrap_eagerly_registers_bindings_for_active_group_members(
    session_factory,
) -> None:
    """After bootstrap, the Control Plane knows the full roster.

    Every active member of the task's group (excluding ``coordinator``,
    which is created via ``_create_run_and_request``, and ``user``, which
    has no session) should have a SessionBinding row with
    ``status='sleeping'`` and ``external_session_id=None``. The actual
    Claude provider session is bootstrapped lazily on first wake so cold
    start stays bounded.
    """
    service = ControlPlaneService(session_factory)
    await service.bootstrap_task("task-1")

    async with session_factory() as session:
        bindings = (
            (
                await session.execute(
                    select(SessionBinding).where(SessionBinding.task_id == "task-1")
                )
            )
            .scalars()
            .all()
        )
    by_profile = {b.agent_profile_id: b for b in bindings}

    # Fixture has coordinator + writer + reviewer, all active group
    # members. user is excluded by definition.
    assert set(by_profile) == {"coordinator", "writer", "reviewer"}, (
        f"expected 3 bindings (coordinator+writer+reviewer); got {set(by_profile)}"
    )

    for profile_id, b in by_profile.items():
        if profile_id == "coordinator":
            # Coordinator binding may have an active Claude session if
            # dispatcher has run; the eager seed only asserts the others.
            continue
        assert b.status == "sleeping", f"{profile_id}: expected status='sleeping', got {b.status!r}"
        assert b.external_session_id is None, (
            f"{profile_id}: expected no Claude session yet, got sid={b.external_session_id!r}"
        )
        assert b.cwd, f"{profile_id}: cwd should be populated from task.workspace_path"


@pytest.mark.asyncio
async def test_bootstrap_member_bindings_are_idempotent(session_factory) -> None:
    """Re-bootstrapping the same task must not duplicate SessionBinding rows.

    The eager seed must be idempotent because the user can call
    ``route_user_message`` after a task was paused/canceled, which routes
    through ``_bootstrap_task_in_session`` for the resume path. We don't
    want that resume to add a second binding for ``writer``/``reviewer``.
    """
    service = ControlPlaneService(session_factory)
    await service.bootstrap_task("task-1")
    # Re-bootstrap (idempotency: same wake_request_id returned, no extra run)
    await service.bootstrap_task("task-1")

    async with session_factory() as session:
        bindings = (
            (
                await session.execute(
                    select(SessionBinding).where(SessionBinding.task_id == "task-1")
                )
            )
            .scalars()
            .all()
        )
    profile_ids = [b.agent_profile_id for b in bindings]
    # Each profile appears at most once.
    assert len(profile_ids) == len(set(profile_ids)) == 3, (
        f"expected exactly 3 unique bindings after re-bootstrap, got {profile_ids}"
    )


@pytest.mark.asyncio
async def test_wake_context_contains_actionable_group_roster(session_factory) -> None:
    service = ControlPlaneService(session_factory)
    request_id = await service.bootstrap_task("task-1")

    async with session_factory() as session:
        request = await session.get(WakeRequest, request_id)
        snapshot = await session.get(ContextSnapshot, request.context_snapshot_id)

    envelope = json.loads(snapshot.content_json)
    roster = {member["profile_id"]: member for member in envelope["collaboration"]["members"]}
    assert roster["writer"] == {
        "profile_id": "writer",
        "display_name": "Writer",
        "role": "writer",
        "role_in_group": "performer",
        "capabilities": ["dialogue", "comedy"],
        "collaboration_brief": "Writes the first half of a dialogue",
    }
    assert roster["coordinator"]["role_in_group"] == "coordinator"
    assert "only semantic router" in envelope["collaboration"]["routing_policy"]


@pytest.mark.asyncio
async def test_coordinator_proposal_is_idempotent_and_creates_delegation(session_factory) -> None:
    service = ControlPlaneService(session_factory)
    request_id = await service.bootstrap_task("task-1")
    async with session_factory() as session, session.begin():
        request = await session.get(WakeRequest, request_id)
        request.status = "running"

    async with session_factory() as session:
        initial_request = await session.get(WakeRequest, request_id)
        inbound_id = initial_request.route_message_id

    payload = {
        "state": "completed",
        "final": True,
        "summary": "Coordination complete",
        "routing_proposal": {
            "action": "forward",
            "target_profile_id": "writer",
            "objective": "Implement the task",
            "forwarded_content": "Write the requested dialogue",
            "in_reply_to_message_id": "agent-supplied-wrong-id",
            "reason": "Writer is the correct role",
        },
    }
    accepted = await service.submit_result(wake_request_id=request_id, payload=payload)
    duplicate = await service.submit_result(wake_request_id=request_id, payload=payload)

    assert accepted["duplicate"] is False
    assert duplicate["duplicate"] is True
    async with session_factory() as session:
        outputs = (await session.execute(select(SessionOutput))).scalars().all()
        requests = (
            (await session.execute(select(WakeRequest).order_by(WakeRequest.created_at)))
            .scalars()
            .all()
        )
    assert len(outputs) == 1
    assert len(requests) == 2
    assert requests[1].status == "pending"
    output_envelope = json.loads(outputs[0].envelope_json or "{}")
    assert output_envelope["summary"] == "Coordination complete"
    assert output_envelope["routing_proposal"]["in_reply_to_message_id"] == inbound_id


@pytest.mark.asyncio
async def test_worker_result_never_directly_dispatches_routing_hint(session_factory) -> None:
    service = ControlPlaneService(session_factory)
    coordinator_request = await service.bootstrap_task("task-1")
    async with session_factory() as session, session.begin():
        request = await session.get(WakeRequest, coordinator_request)
        request.status = "running"
    await service.submit_result(
        wake_request_id=coordinator_request,
        payload={
            "state": "completed",
            "final": True,
            "summary": "Delegate",
            "routing_proposal": {
                "action": "forward",
                "target_profile_id": "writer",
                "objective": "Write",
                "forwarded_content": "Write a line",
                "in_reply_to_message_id": "agent-supplied-wrong-id",
                "reason": "matching role",
            },
        },
    )
    async with session_factory() as session, session.begin():
        worker_request = (
            await session.execute(select(WakeRequest).where(WakeRequest.id != coordinator_request))
        ).scalar_one()
        worker_request.status = "running"
    await service.submit_result(
        wake_request_id=worker_request.id,
        payload={
            "state": "completed",
            "final": True,
            "summary": "Line ready",
            "outbound_message": "A worker result",
            "routing_hint": {"preferred_recipient_id": "writer", "reason": "ignored"},
        },
    )
    async with session_factory() as session:
        requests = (
            (await session.execute(select(WakeRequest).order_by(WakeRequest.created_at)))
            .scalars()
            .all()
        )
        runs = {run.id: run for run in (await session.execute(select(AgentRun))).scalars()}
        messages = (await session.execute(select(A2AMessage))).scalars().all()
    assert len(requests) == 3
    assert runs[requests[-1].agent_run_id].agent_profile_id == "coordinator"
    assert messages[-1].logical_to_id == "coordinator"
    assert messages[-1].content == "A worker result"


@pytest.mark.asyncio
async def test_worker_empty_routing_proposal_string_is_ignored(session_factory) -> None:
    service = ControlPlaneService(session_factory)
    coordinator_request = await service.bootstrap_task("task-1")
    async with session_factory() as session, session.begin():
        request = await session.get(WakeRequest, coordinator_request)
        request.status = "running"

    await service.submit_result(
        wake_request_id=coordinator_request,
        payload={
            "state": "completed",
            "summary": "Delegate",
            "routing_proposal": {
                "action": "forward",
                "target_profile_id": "writer",
                "objective": "Write",
                "forwarded_content": "Write a line",
                "reason": "matching role",
            },
        },
    )
    async with session_factory() as session, session.begin():
        worker_request = (
            await session.execute(select(WakeRequest).where(WakeRequest.id != coordinator_request))
        ).scalar_one()
        worker_request.status = "running"

    result = await service.submit_result(
        wake_request_id=worker_request.id,
        payload={
            "state": "completed",
            "summary": "Line ready",
            "outbound_message": "A worker result",
            "routing_hint": "",
            "routing_proposal": "",
        },
    )

    assert result["accepted"] is True
    async with session_factory() as session:
        outputs = (await session.execute(select(SessionOutput))).scalars().all()
        requests = (await session.execute(select(WakeRequest))).scalars().all()
    assert len(outputs) == 2
    worker_output = outputs[-1]
    assert worker_output.envelope_json is not None
    output_envelope = json.loads(worker_output.envelope_json)
    assert output_envelope["routing_proposal"] is None
    assert output_envelope["routing_hint"] is None
    assert len(requests) == 3


@pytest.mark.asyncio
async def test_worker_structured_routing_proposal_is_rejected(session_factory) -> None:
    service = ControlPlaneService(session_factory)
    coordinator_request = await service.bootstrap_task("task-1")
    async with session_factory() as session, session.begin():
        request = await session.get(WakeRequest, coordinator_request)
        request.status = "running"

    await service.submit_result(
        wake_request_id=coordinator_request,
        payload={
            "state": "completed",
            "summary": "Delegate",
            "routing_proposal": {
                "action": "forward",
                "target_profile_id": "writer",
                "objective": "Write",
                "forwarded_content": "Write a line",
                "reason": "matching role",
            },
        },
    )
    async with session_factory() as session, session.begin():
        worker_request = (
            await session.execute(select(WakeRequest).where(WakeRequest.id != coordinator_request))
        ).scalar_one()
        worker_request.status = "running"

    result = await service.submit_result(
        wake_request_id=worker_request.id,
        payload={
            "state": "completed",
            "summary": "Line ready",
            "outbound_message": "A worker result",
            "routing_proposal": {
                "action": "forward",
                "target_profile_id": "reviewer",
                "objective": "Bypass coordinator",
                "forwarded_content": "Do not allow this",
                "reason": "worker guessed",
            },
        },
    )

    assert result["accepted"] is False
    assert result["error"] == "worker_routing_proposal_forbidden"


async def _submit_running(service, factory, request_id: str, payload: dict) -> None:
    async with factory() as session, session.begin():
        request = await session.get(WakeRequest, request_id)
        request.status = "running"
    await service.submit_result(wake_request_id=request_id, payload=payload)


@pytest.mark.asyncio
async def test_hub_routes_worker_reply_back_to_original_requester(session_factory) -> None:
    service = ControlPlaneService(session_factory)
    initial = await service.bootstrap_task("task-1")

    async with session_factory() as session:
        request = await session.get(WakeRequest, initial)
    await _submit_running(
        service,
        session_factory,
        initial,
        {
            "state": "completed",
            "final": True,
            "summary": "start writer",
            "routing_proposal": {
                "action": "forward",
                "target_profile_id": "writer",
                "objective": "Ask reviewer",
                "forwarded_content": "Start the dialogue",
                "in_reply_to_message_id": request.route_message_id,
                "reason": "writer starts",
            },
        },
    )
    async with session_factory() as session:
        writer_request = (
            (
                await session.execute(
                    select(WakeRequest)
                    .where(WakeRequest.id != initial)
                    .order_by(WakeRequest.created_at)
                )
            )
            .scalars()
            .all()[-1]
        )
    await _submit_running(
        service,
        session_factory,
        writer_request.id,
        {
            "state": "input_required",
            "final": False,
            "summary": "ask reviewer",
            "outbound_message": "Please answer this setup",
        },
    )
    async with session_factory() as session:
        coordinator_request = (
            (await session.execute(select(WakeRequest).order_by(WakeRequest.created_at)))
            .scalars()
            .all()[-1]
        )
    await _submit_running(
        service,
        session_factory,
        coordinator_request.id,
        {
            "state": "completed",
            "final": True,
            "summary": "route reviewer",
            "routing_proposal": {
                "action": "forward",
                "target_profile_id": "reviewer",
                "objective": "Answer writer",
                "forwarded_content": "Please answer this setup",
                "in_reply_to_message_id": coordinator_request.route_message_id,
                "reason": "reviewer responds",
            },
        },
    )
    async with session_factory() as session:
        reviewer_request = (
            (await session.execute(select(WakeRequest).order_by(WakeRequest.created_at)))
            .scalars()
            .all()[-1]
        )
    await _submit_running(
        service,
        session_factory,
        reviewer_request.id,
        {
            "state": "completed",
            "final": True,
            "summary": "review response",
            "outbound_message": "Here is the response",
        },
    )
    async with session_factory() as session:
        return_coordinator = (
            (await session.execute(select(WakeRequest).order_by(WakeRequest.created_at)))
            .scalars()
            .all()[-1]
        )
    await _submit_running(
        service,
        session_factory,
        return_coordinator.id,
        {
            "state": "completed",
            "final": True,
            "summary": "reply writer",
            "routing_proposal": {
                "action": "reply",
                "objective": "Continue after reviewer response",
                "forwarded_content": "Here is the response",
                "in_reply_to_message_id": return_coordinator.route_message_id,
                "reason": "default return path",
            },
        },
    )
    async with session_factory() as session:
        requests = (
            (await session.execute(select(WakeRequest).order_by(WakeRequest.created_at)))
            .scalars()
            .all()
        )
        runs = {run.id: run for run in (await session.execute(select(AgentRun))).scalars()}
        messages = (
            (await session.execute(select(A2AMessage).order_by(A2AMessage.created_at)))
            .scalars()
            .all()
        )
    assert runs[requests[-1].agent_run_id].agent_profile_id == "writer"
    assert all(
        run.state != "input_required" for run in runs.values() if run.agent_profile_id == "writer"
    )
    logical_routes = [
        (message.logical_from_id, message.logical_to_id)
        for message in messages
        if message.kind in {"delegation", "reply"}
    ]
    assert logical_routes == [
        ("user", "writer"),
        ("writer", "reviewer"),
        ("reviewer", "writer"),
    ]


@pytest.mark.asyncio
async def test_user_mention_is_only_a_coordinator_suggestion(session_factory) -> None:
    service = ControlPlaneService(session_factory)
    await service.bootstrap_task("task-1")
    request_id = await service.route_user_message(
        task_id="task-1", content="Call writer", mentions=["writer"]
    )
    async with session_factory() as session:
        request = await session.get(WakeRequest, request_id)
        run = await session.get(AgentRun, request.agent_run_id)
        message = await session.get(A2AMessage, request.route_message_id)
    assert run.agent_profile_id == "coordinator"
    assert json.loads(message.context_refs_json) == ["suggested_target:writer"]


@pytest.mark.asyncio
async def test_worker_context_contains_only_current_request(session_factory) -> None:
    service = ControlPlaneService(session_factory)
    coordinator_request_id = await service.bootstrap_task("task-1")
    async with session_factory() as session, session.begin():
        request = await session.get(WakeRequest, coordinator_request_id)
        request.status = "running"
    await service.submit_result(
        wake_request_id=coordinator_request_id,
        payload={
            "state": "completed",
            "summary": "Delegate",
            "routing_proposal": {
                "action": "forward",
                "target_profile_id": "writer",
                "objective": "Write one response",
                "forwarded_content": "Only this request is relevant",
                "in_reply_to_message_id": "agent-supplied-wrong-id",
                "reason": "Writer owns it",
            },
        },
    )

    async with session_factory() as session:
        worker_request = (
            await session.execute(
                select(WakeRequest).order_by(WakeRequest.created_at.desc()).limit(1)
            )
        ).scalar_one()
        snapshot = await session.get(ContextSnapshot, worker_request.context_snapshot_id)

    envelope = json.loads(snapshot.content_json)
    assert envelope["contract_version"] == "2.1"
    assert envelope["task"] == {"id": "task-1", "title": "Task"}
    assert envelope["inbound_message"]["content"] == "Only this request is relevant"
    assert "conversation_history" not in envelope
    assert "members" not in envelope["collaboration"]


@pytest.mark.asyncio
async def test_user_message_resumes_completed_or_aborted_workflow(session_factory) -> None:
    service = ControlPlaneService(session_factory)
    await service.bootstrap_task("task-1")
    async with session_factory() as session, session.begin():
        task = await session.get(Task, "task-1")
        workflow = await session.get(TaskWorkflow, "task-1")
        binding = (
            await session.execute(
                select(SessionBinding).where(
                    SessionBinding.task_id == "task-1",
                    SessionBinding.agent_profile_id == "coordinator",
                )
            )
        ).scalar_one()
        task.status = "done"
        workflow.status = "completed"
        workflow.phase = "completed"
        binding.status = "inactive"

    request_id = await service.route_user_message(task_id="task-1", content="Continue")

    async with session_factory() as session:
        task = await session.get(Task, "task-1")
        workflow = await session.get(TaskWorkflow, "task-1")
        request = await session.get(WakeRequest, request_id)
        binding = await session.get(SessionBinding, request.target_session_binding_id)
    assert task.status == "in_progress"
    assert workflow.status == "active"
    assert workflow.phase == "routing"
    assert binding.status == "sleeping"
    assert request.status == "pending"


@pytest.mark.asyncio
async def test_session_binding_is_projected_to_provider_session_ledger(session_factory) -> None:
    service = ControlPlaneService(session_factory)
    await service.bootstrap_task("task-1")
    async with session_factory() as session, session.begin():
        binding = (
            await session.execute(
                select(SessionBinding).where(
                    SessionBinding.task_id == "task-1",
                    SessionBinding.agent_profile_id == "coordinator",
                )
            )
        ).scalar_one()
        binding.external_session_id = "claude-session-1"
        binding.metadata_json = json.dumps({"source": "test"})
        binding_id = binding.id

    dispatcher = Dispatcher(session_factory, service)
    assert await dispatcher.reconcile_session_ledger() == 1
    assert await dispatcher.reconcile_session_ledger() == 1

    async with session_factory() as session:
        rows = (await session.execute(select(AgentSession))).scalars().all()
    assert len(rows) == 1
    assert rows[0].session_id == "claude-session-1"
    assert rows[0].task_id == "task-1"
    assert json.loads(rows[0].metadata_json)["session_binding_id"] == binding_id


@pytest.mark.asyncio
async def test_submission_tool_schema_is_role_specific(session_factory) -> None:
    dispatcher = Dispatcher(session_factory, ControlPlaneService(session_factory))

    coordinator_schema = dispatcher._submission_tool("coordinator").input_schema
    worker_schema = dispatcher._submission_tool("writer").input_schema

    assert "final" not in coordinator_schema["properties"]
    assert "in_progress" not in coordinator_schema["properties"]["state"]["enum"]
    assert "routing_action" in coordinator_schema["required"]
    assert "reason" in coordinator_schema["required"]
    assert "routing_proposal" not in coordinator_schema["properties"]
    assert "routing_proposal" not in coordinator_schema.get("required", [])
    assert "outbound_message" not in coordinator_schema["properties"]
    assert "routing_hint" not in coordinator_schema["properties"]
    assert coordinator_schema["properties"]["routing_action"]["enum"] == [
        "forward",
        "reply",
        "ask_user",
        "complete_task",
        "pause_task",
    ]
    assert "outbound_message" in worker_schema["required"]
    assert "routing_proposal" not in worker_schema["properties"]
    assert "routing_proposal" not in worker_schema.get("required", [])
    assert "routing_hint" not in worker_schema["properties"]
    assert "routing_hint" not in worker_schema.get("required", [])


@pytest.mark.asyncio
async def test_abort_resume_does_not_overlap_uncancelable_provider_turn(session_factory) -> None:
    service = ControlPlaneService(session_factory)
    running_request_id = await service.bootstrap_task("task-1")
    async with session_factory() as session, session.begin():
        request = await session.get(WakeRequest, running_request_id)
        binding = await session.get(SessionBinding, request.target_session_binding_id)
        request.status = "running"
        binding.status = "running"
        binding.current_request_id = request.id

    await service.cancel_task("task-1")
    resumed_request_id = await service.route_user_message(task_id="task-1", content="Continue")

    async with session_factory() as session:
        old_request = await session.get(WakeRequest, running_request_id)
        resumed_request = await session.get(WakeRequest, resumed_request_id)
        binding = await session.get(SessionBinding, old_request.target_session_binding_id)
    assert old_request.status == "canceled"
    assert resumed_request.status == "pending"
    assert binding.status == "running"
    assert binding.current_request_id == running_request_id

    dispatcher = Dispatcher(session_factory, service)
    assert await dispatcher._release_if_canceled(running_request_id, binding.id) is True
    async with session_factory() as session:
        binding = await session.get(SessionBinding, binding.id)
    assert binding.status == "sleeping"
    assert binding.current_request_id is None
