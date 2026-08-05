"""Transactional application service for the A2A control plane."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_panel.control_plane.binding_registry import seed_member_bindings
from agent_panel.control_plane.constants import (
    CONTROL_PLANE_PROFILE_ID,
    COORDINATOR_PROFILE_ID,
    INPUT_REQUIRED_RUN_STATES,
    INVALID_COORDINATOR_REASON_LIKE,
    OPEN_REQUEST_STATES,
    TERMINAL_TASK_STATES,
    USER_PROFILE_ID,
    WAKE_REQUEST_FAILED_STATES,
    WORKFLOW_TERMINAL_STATES,
    A2AMessageKind,
    BindingState,
    ChatMessageType,
    ControlPlaneErrorCode,
    DecisionAction,
    ReasonCode,
    RunState,
    TaskState,
    WakeRequestState,
    WorkflowEventType,
    WorkflowState,
)
from agent_panel.control_plane.context_builder import build_group_roster, build_snapshot_content
from agent_panel.control_plane.domain import DecisionState, SessionResult, decide_next
from agent_panel.control_plane.policy import (
    DEFAULT_DEADLINE_MINUTES,
    DUPLICATE_ROUTING_THRESHOLD,
)
from agent_panel.control_plane.prompts import (
    COORDINATOR_REPAIR_OBJECTIVE_COMPLETE_TASK_EXAMPLE,
    COORDINATOR_REPAIR_OBJECTIVE_FORWARD_EXAMPLE,
    COORDINATOR_REPAIR_OBJECTIVE_TEMPLATE,
    FIRST_TURN_OBJECTIVE,
    RESOLVE_FAILURE_OBJECTIVE,
    ROUTE_USER_MESSAGE_OBJECTIVE,
)
from agent_panel.control_plane.submission_validator import validate_submission_payload
from agent_panel.db.control_plane_models import (
    A2AMessage,
    AgentDescriptor,
    AgentRun,
    AgentRunMessage,
    Artifact,
    ContextSnapshot,
    DispatchDecision,
    SessionBinding,
    SessionOutput,
    TaskWorkflow,
    WakeRequest,
    WorkflowEvent,
)
from agent_panel.db.models import (
    AgentGroupMembership,
    AgentProfile,
    Message,
    Task,
    _utcnow,
)


def _deadline(minutes: int = DEFAULT_DEADLINE_MINUTES) -> str:
    return (datetime.now(UTC) + timedelta(minutes=minutes)).isoformat()


class ControlPlaneError(RuntimeError):
    pass


class ControlPlaneService:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self.session_factory = session_factory

    async def bootstrap_task(
        self,
        task_id: str,
        coordinator_profile_id: str = COORDINATOR_PROFILE_ID,
        *,
        session: AsyncSession | None = None,
    ) -> str:
        """Create the initial coordinator run and durable request atomically."""
        if session is not None:
            return await self._bootstrap_task_in_session(session, task_id, coordinator_profile_id)
        async with self.session_factory() as owned_session, owned_session.begin():
            return await self._bootstrap_task_in_session(
                owned_session, task_id, coordinator_profile_id
            )
    async def reconcile_task_statuses(self) -> int:
        """Repair stale public task projections for active workflows."""
        async with self.session_factory() as session, session.begin():
            tasks = (
                await session.execute(
                    select(Task)
                    .join(TaskWorkflow, TaskWorkflow.task_id == Task.id)
                    .where(
                        Task.status == "pending",
                        TaskWorkflow.status.in_(
                            {
                                WorkflowState.ACTIVE.value,
                                WorkflowState.ROUTING.value,
                            }
                        ),
                    )
                )
            ).scalars()
            repaired = 0
            for task in tasks:
                task.status = TaskState.IN_PROGRESS.value
                task.updated_at = _utcnow()
                repaired += 1
            return repaired

    async def _bootstrap_task_in_session(
        self,
        session: AsyncSession,
        task_id: str,
        coordinator_profile_id: str,
    ) -> str:
        existing = await session.get(TaskWorkflow, task_id)
        if existing is not None:
            request = (
                await session.execute(
                    select(WakeRequest)
                    .where(WakeRequest.task_id == task_id)
                    .order_by(WakeRequest.created_at)
                    .limit(1)
                )
            ).scalar_one()
            if request.route_message_id is None:
                task = await session.get(Task, task_id)
                assert task is not None
                legacy_message = A2AMessage(
                    task_id=task.id,
                    conversation_id=str(uuid4()),
                    author_id=USER_PROFILE_ID,
                    logical_from_id=USER_PROFILE_ID,
                    logical_to_id=COORDINATOR_PROFILE_ID,
                    return_to_profile_id=USER_PROFILE_ID,
                    kind=A2AMessageKind.USER_REQUEST.value,
                    content=f"{task.title}\n\n{task.description}",
                )
                session.add(legacy_message)
                await session.flush()
                request.route_message_id = legacy_message.id
                run = await session.get(AgentRun, request.agent_run_id)
                snapshot = await session.get(ContextSnapshot, request.context_snapshot_id)
                if run is not None:
                    run.inbound_message_id = legacy_message.id
                if snapshot is not None:
                    content = json.loads(snapshot.content_json)
                    content["contract_version"] = "2.0"
                    content["inbound_message"] = {
                        "message_id": legacy_message.id,
                        "conversation_id": legacy_message.conversation_id,
                        "kind": legacy_message.kind,
                        "logical_from_id": "user",
                        "logical_to_id": "coordinator",
                        "return_to_profile_id": "user",
                        "in_reply_to_id": None,
                        "content": legacy_message.content,
                    }
                    content["conversation_history"] = [content["inbound_message"]]
                    snapshot.content_json = json.dumps(content, ensure_ascii=False)
            return request.id
        task = await session.get(Task, task_id)
        profile = await session.get(AgentProfile, coordinator_profile_id)
        if task is None:
            raise ControlPlaneError(ControlPlaneErrorCode.TASK_NOT_FOUND.value)
        if profile is None or not profile.is_active:
            raise ControlPlaneError(ControlPlaneErrorCode.COORDINATOR_UNAVAILABLE.value)
        # Creating the first durable WakeRequest means work has started. Keep the
        # public Task projection aligned with the authoritative workflow.
        if task.status == "pending":
            task.status = TaskState.IN_PROGRESS.value
            task.updated_at = _utcnow()
        workflow = TaskWorkflow(task_id=task_id)
        session.add(workflow)
        inbound = A2AMessage(
            task_id=task.id,
            conversation_id=str(uuid4()),
            author_id=USER_PROFILE_ID,
            logical_from_id=USER_PROFILE_ID,
            logical_to_id=COORDINATOR_PROFILE_ID,
            kind="user_request",
            content=f"{task.title}\n\n{task.description}",
            return_to_profile_id=USER_PROFILE_ID,
        )
        session.add(inbound)
        await session.flush()
        await self._seed_member_bindings(session, task)
        return await self._create_run_and_request(
            session,
            task=task,
            workflow=workflow,
            profile=profile,
            objective=FIRST_TURN_OBJECTIVE,
            action=DecisionAction.WAKE_COORDINATOR.value,
            reason_code=ReasonCode.TASK_CREATED.value,
            reference_agent_run_id=None,
            route_message=inbound,
        )

    async def _seed_member_bindings(self, session: AsyncSession, task: Task) -> None:
        await seed_member_bindings(session, task)

    async def _create_run_and_request(
        self,
        session: AsyncSession,
        *,
        task: Task,
        workflow: TaskWorkflow,
        profile: AgentProfile,
        objective: str,
        action: str,
        reason_code: str,
        reference_agent_run_id: str | None,
        route_message: A2AMessage,
        existing_run: AgentRun | None = None,
    ) -> str:
        if existing_run is None:
            waiting_runs = (
                await session.execute(
                    select(AgentRun).where(
                        AgentRun.task_id == task.id,
                        AgentRun.agent_profile_id == profile.id,
                        AgentRun.state.in_(INPUT_REQUIRED_RUN_STATES),
                    )
                )
            ).scalars()
            for waiting_run in waiting_runs:
                waiting_run.state = WakeRequestState.COMPLETED.value
                waiting_run.status_reason = "resolved_by_new_route_message"
                waiting_run.finished_at = _utcnow()
                waiting_run.updated_at = _utcnow()
        run = existing_run or AgentRun(
            task_id=task.id,
            agent_profile_id=profile.id,
            objective=objective,
            reference_agent_run_id=reference_agent_run_id,
            inbound_message_id=route_message.id,
        )
        if existing_run is None:
            session.add(run)
            await session.flush()
        else:
            run.inbound_message_id = route_message.id
        descriptor = await session.get(AgentDescriptor, profile.id)
        if descriptor is None:
            session.add(
                AgentDescriptor(
                    agent_profile_id=profile.id,
                    capabilities_json=profile.capabilities_json or "[]",
                )
            )
        run_message = AgentRunMessage(
            agent_run_id=run.id,
            role="user",
            purpose="objective",
            content_json=json.dumps(
                {"text": objective, "route_message_id": route_message.id}, ensure_ascii=False
            ),
        )
        session.add(run_message)
        binding = (
            await session.execute(
                select(SessionBinding).where(
                    SessionBinding.task_id == task.id,
                    SessionBinding.agent_profile_id == profile.id,
                )
            )
        ).scalar_one_or_none()
        if binding is None:
            binding = SessionBinding(
                task_id=task.id,
                agent_profile_id=profile.id,
                provider=profile.backend,
                cwd=task.workspace_path,
            )
            session.add(binding)
            await session.flush()
        decision = DispatchDecision(
            task_id=task.id,
            based_on_event_id=route_message.id,
            based_on_state_version=workflow.state_version,
            action=action,
            target_profile_id=profile.id,
            objective=objective,
            reason_code=reason_code,
        )
        session.add(decision)
        await session.flush()
        snapshot_content = await build_snapshot_content(
            session,
            task=task,
            workflow=workflow,
            route_message=route_message,
            objective=objective,
            is_coordinator=profile.id == COORDINATOR_PROFILE_ID,
        )
        snapshot = ContextSnapshot(
            task_id=task.id,
            agent_run_id=run.id,
            state_version=workflow.state_version,
            content_json=json.dumps(snapshot_content, ensure_ascii=False),
        )
        session.add(snapshot)
        await session.flush()
        request = WakeRequest(
            agent_run_id=run.id,
            task_id=task.id,
            target_session_binding_id=binding.id,
            dispatch_decision_id=decision.id,
            context_snapshot_id=snapshot.id,
            route_message_id=route_message.id,
            dedupe_key=f"{run.id}:{run_message.id}",
            deadline_at=_deadline(),
        )
        session.add(request)
        session.add(
            WorkflowEvent(
                task_id=task.id,
                event_type=WorkflowEventType.WAKE_REQUEST_CREATED.value,
                actor_id=profile.id,
                state_version=workflow.state_version,
                payload_json=json.dumps(
                    {
                        "request_id": request.id,
                        "route_message_id": route_message.id,
                        "reason": reason_code,
                    }
                ),
            )
        )
        await session.flush()
        return request.id

    @staticmethod
    async def _build_group_roster(session: AsyncSession, group_id: str | None) -> list[dict]:
        return await build_group_roster(session, group_id)

    async def submit_result(
        self,
        *,
        wake_request_id: str,
        payload: dict,
        raw_text: str = "",
        cost_usd: float = 0.0,
        duration_ms: int = 0,
    ) -> dict:
        """Persist one authoritative result and advance the central router."""
        async with self.session_factory() as session, session.begin():
            request = await session.get(WakeRequest, wake_request_id)
            if request is None:
                raise ControlPlaneError(ControlPlaneErrorCode.WAKE_REQUEST_NOT_FOUND.value)
            existing = (
                await session.execute(
                    select(SessionOutput).where(SessionOutput.wake_request_id == request.id)
                )
            ).scalar_one_or_none()
            if existing is not None:
                return {"accepted": True, "duplicate": True, "response_id": existing.response_id}
            if request.status not in {
                WakeRequestState.LEASED.value,
                WakeRequestState.RUNNING.value,
            }:
                raise ControlPlaneError(
                    f"{ControlPlaneErrorCode.WAKE_REQUEST_NOT_RUNNING.value}:{request.status}"
                )
            run = await session.get(AgentRun, request.agent_run_id)
            binding = await session.get(SessionBinding, request.target_session_binding_id)
            workflow = await session.get(TaskWorkflow, request.task_id)
            task = await session.get(Task, request.task_id)
            inbound = await session.get(A2AMessage, request.route_message_id)
            source_profile_id = run.agent_profile_id if run is not None else ""
            validated = validate_submission_payload(
                payload,
                source_profile_id=source_profile_id,
                route_message_id=request.route_message_id,
            )
            if isinstance(validated, dict):
                return validated
            result = validated
            if not all((run, binding, workflow, task, inbound)):
                raise ControlPlaneError(ControlPlaneErrorCode.CONTROL_PLANE_STATE_MISSING.value)
            assert run is not None and binding is not None
            assert workflow is not None and task is not None and inbound is not None
            if (
                run.agent_profile_id != COORDINATOR_PROFILE_ID
                and result.routing_proposal is not None
            ):
                raise ControlPlaneError(
                    ControlPlaneErrorCode.WORKER_CANNOT_SUBMIT_ROUTING_PROPOSAL.value
                )
            if run.agent_profile_id != COORDINATOR_PROFILE_ID and not result.outbound_message:
                raise ControlPlaneError(
                    ControlPlaneErrorCode.WORKER_OUTBOUND_MESSAGE_REQUIRED.value
                )

            output = SessionOutput(
                response_id=str(uuid4()),
                task_id=request.task_id,
                agent_run_id=run.id,
                session_binding_id=binding.id,
                wake_request_id=request.id,
                raw_text=raw_text,
                envelope_json=result.model_dump_json(),
                contract_version="2.0",
                protocol_status="valid",
                cost_usd=cost_usd,
                duration_ms=duration_ms,
            )
            session.add(output)
            await session.flush()
            for item in result.artifacts:
                session.add(
                    Artifact(
                        task_id=request.task_id,
                        agent_run_id=run.id,
                        session_output_id=output.id,
                        artifact_type=item.artifact_type,
                        name=item.name,
                        description=item.description,
                        data_json=json.dumps(item.data, ensure_ascii=False),
                    )
                )
            request.status = WakeRequestState.COMPLETED.value
            request.lease_owner = None
            request.lease_until = None
            request.updated_at = _utcnow()
            binding.current_request_id = None
            binding.status = BindingState.SLEEPING.value
            binding.last_active_at = _utcnow()
            binding.total_cost_usd += cost_usd
            run.state = result.state
            run.status_reason = result.status_reason
            run.state_version += 1
            run.updated_at = _utcnow()
            if result.final:
                run.finished_at = _utcnow()
            workflow.state_version += 1
            workflow.last_progress_at = _utcnow()
            workflow.updated_at = _utcnow()
            session.add(
                Message(
                    task_id=request.task_id,
                    work_item_id=run.work_item_id,
                    author_id=run.agent_profile_id,
                    author_type="agent",
                    type=ChatMessageType.SUMMARY.value
                    if result.final
                    else ChatMessageType.TEXT.value,
                    content=result.outbound_message or result.summary,
                )
            )
            session.add(
                WorkflowEvent(
                    task_id=request.task_id,
                    event_type=f"session.{result.state}",
                    actor_id=run.agent_profile_id,
                    state_version=workflow.state_version,
                    payload_json=json.dumps(
                        {"request_id": request.id, "response_id": output.response_id},
                        ensure_ascii=False,
                    ),
                )
            )

            routed_input = inbound
            if run.agent_profile_id != "coordinator":
                kind = (
                    A2AMessageKind.INPUT_REQUEST.value
                    if result.state in INPUT_REQUIRED_RUN_STATES
                    else A2AMessageKind.RESULT.value
                    if result.state == "completed"
                    else A2AMessageKind.ERROR.value
                )
                routed_input = A2AMessage(
                    task_id=task.id,
                    conversation_id=inbound.conversation_id,
                    author_id=run.agent_profile_id,
                    logical_from_id=run.agent_profile_id,
                    logical_to_id=COORDINATOR_PROFILE_ID,
                    source_run_id=run.id,
                    source_output_id=output.id,
                    in_reply_to_id=inbound.id,
                    return_to_profile_id=inbound.return_to_profile_id or inbound.logical_from_id,
                    kind=kind,
                    content=result.outbound_message or result.summary,
                    context_refs_json=json.dumps(
                        [f"output:{output.response_id}"], ensure_ascii=False
                    ),
                )
                session.add(routed_input)
                await session.flush()
            await self._apply_next_decision(
                session,
                task=task,
                workflow=workflow,
                source_run=run,
                inbound=routed_input,
                result=result,
            )
            return {"accepted": True, "duplicate": False, "response_id": output.response_id}

    async def _apply_next_decision(
        self,
        session: AsyncSession,
        *,
        task: Task,
        workflow: TaskWorkflow,
        source_run: AgentRun,
        inbound: A2AMessage,
        result: SessionResult,
    ) -> None:
        group_profiles = (
            await session.execute(
                select(AgentProfile.id)
                .join(
                    AgentGroupMembership,
                    AgentGroupMembership.agent_profile_id == AgentProfile.id,
                )
                .where(
                    AgentGroupMembership.group_id == task.group_id,
                    AgentProfile.is_active.is_(True),
                )
            )
        ).scalars()
        profile_ids = frozenset({*group_profiles, COORDINATOR_PROFILE_ID})
        open_count = (
            await session.execute(
                select(func.count(WakeRequest.id)).where(
                    WakeRequest.task_id == task.id,
                    WakeRequest.status.in_(OPEN_REQUEST_STATES),
                )
            )
        ).scalar_one()
        input_count = (
            await session.execute(
                select(func.count(AgentRun.id)).where(
                    AgentRun.task_id == task.id,
                    AgentRun.state.in_(INPUT_REQUIRED_RUN_STATES),
                    AgentRun.id != source_run.id,
                )
            )
        ).scalar_one()
        decision = decide_next(
            DecisionState(
                task_terminal=task.status in TERMINAL_TASK_STATES,
                source_profile_id=source_run.agent_profile_id,
                coordinator_profile_id=COORDINATOR_PROFILE_ID,
                available_profiles=profile_ids,
                inbound_message_id=inbound.id,
                default_return_profile_id=inbound.return_to_profile_id,
                has_open_requests=bool(open_count),
                has_input_required_runs=bool(input_count),
            ),
            result,
        )
        if decision.action == "complete_task":
            task.status = "done"
            workflow.status = "completed"
            workflow.phase = "completed"
            session.add(
                DispatchDecision(
                    task_id=task.id,
                    based_on_event_id=inbound.id,
                    based_on_state_version=workflow.state_version,
                    action=decision.action,
                    reason_code=decision.reason_code,
                    proposal_json=result.routing_proposal.model_dump_json()
                    if result.routing_proposal
                    else "{}",
                )
            )
            return

        if decision.reason_code.startswith(ReasonCode.INVALID_COORDINATOR_PROPOSAL.value):
            prior_invalid = (
                await session.execute(
                    select(func.count(DispatchDecision.id)).where(
                        DispatchDecision.task_id == task.id,
                        DispatchDecision.reason_code.like(INVALID_COORDINATOR_REASON_LIKE),
                    )
                )
            ).scalar_one()
            session.add(
                DispatchDecision(
                    task_id=task.id,
                    based_on_event_id=inbound.id,
                    based_on_state_version=workflow.state_version,
                    action=DecisionAction.WAIT.value
                    if prior_invalid == 0
                    else DecisionAction.ASK_USER.value,
                    reason_code=decision.reason_code,
                )
            )
            if prior_invalid == 0:
                coordinator = await session.get(AgentProfile, COORDINATOR_PROFILE_ID)
                assert coordinator is not None
                example_complete_task = json.dumps(
                    COORDINATOR_REPAIR_OBJECTIVE_COMPLETE_TASK_EXAMPLE,
                    ensure_ascii=False,
                    indent=2,
                )
                example_forward = json.dumps(
                    COORDINATOR_REPAIR_OBJECTIVE_FORWARD_EXAMPLE,
                    ensure_ascii=False,
                    indent=2,
                )
                objective = COORDINATOR_REPAIR_OBJECTIVE_TEMPLATE.format(
                    repair_example_complete_task_json=example_complete_task,
                    repair_example_forward_json=example_forward,
                )
                await self._create_run_and_request(
                    session,
                    task=task,
                    workflow=workflow,
                    profile=coordinator,
                    objective=objective,
                    action=DecisionAction.WAKE_COORDINATOR.value,
                    reason_code=ReasonCode.PROPOSAL_REPAIR.value,
                    reference_agent_run_id=source_run.id,
                    route_message=inbound,
                )
            else:
                workflow.status = WorkflowState.PAUSED.value
                session.add(
                    WorkflowEvent(
                        task_id=task.id,
                        event_type=WorkflowEventType.USER_INPUT_REQUIRED.value,
                        state_version=workflow.state_version,
                        payload_json=json.dumps({"reason": decision.reason_code}),
                    )
                )
            return

        if decision.action in {
            DecisionAction.ASK_USER.value,
            DecisionAction.WAIT.value,
            DecisionAction.PAUSE_TASK.value,
        }:
            session.add(
                DispatchDecision(
                    task_id=task.id,
                    based_on_event_id=inbound.id,
                    based_on_state_version=workflow.state_version,
                    action=decision.action,
                    reason_code=decision.reason_code,
                    proposal_json=result.routing_proposal.model_dump_json()
                    if result.routing_proposal
                    else "{}",
                )
            )
            if decision.action == DecisionAction.PAUSE_TASK.value:
                workflow.status = WorkflowState.PAUSED.value
            if decision.action == DecisionAction.ASK_USER.value and decision.forwarded_content:
                user_message = A2AMessage(
                    task_id=task.id,
                    conversation_id=inbound.conversation_id,
                    author_id=COORDINATOR_PROFILE_ID,
                    logical_from_id=inbound.logical_from_id,
                    logical_to_id="user",
                    in_reply_to_id=inbound.id,
                    return_to_profile_id=inbound.logical_from_id,
                    kind=decision.message_kind or A2AMessageKind.INPUT_REQUEST.value,
                    content=decision.forwarded_content,
                    context_refs_json=json.dumps([f"message:{inbound.id}"]),
                )
                session.add(user_message)
                session.add(
                    Message(
                        task_id=task.id,
                        author_id=COORDINATOR_PROFILE_ID,
                        author_type="agent",
                        type=ChatMessageType.CLARIFICATION.value,
                        content=decision.forwarded_content,
                    )
                )
            return

        target_id = (
            COORDINATOR_PROFILE_ID
            if decision.action == DecisionAction.WAKE_COORDINATOR.value
            else decision.target_profile_id
        )
        profile = await session.get(AgentProfile, target_id)
        if profile is None or not profile.is_active:
            workflow.status = WorkflowState.PAUSED.value
            session.add(
                WorkflowEvent(
                    task_id=task.id,
                    event_type=WorkflowEventType.WORKFLOW_STALLED.value,
                    state_version=workflow.state_version,
                    payload_json=json.dumps({"reason": "target_unavailable", "target": target_id}),
                )
            )
            return

        if decision.action == DecisionAction.WAKE_COORDINATOR.value:
            route_message = inbound
        else:
            assert decision.forwarded_content is not None
            logical_from = inbound.logical_from_id
            route_message = A2AMessage(
                task_id=task.id,
                conversation_id=inbound.conversation_id,
                author_id=COORDINATOR_PROFILE_ID,
                logical_from_id=logical_from,
                logical_to_id=profile.id,
                in_reply_to_id=inbound.id,
                return_to_profile_id=logical_from,
                kind=decision.message_kind or A2AMessageKind.DELEGATION.value,
                content=decision.forwarded_content,
                context_refs_json=json.dumps([f"message:{inbound.id}"]),
            )
            duplicate_count = (
                await session.execute(
                    select(func.count(A2AMessage.id)).where(
                        A2AMessage.task_id == task.id,
                        A2AMessage.logical_from_id == route_message.logical_from_id,
                        A2AMessage.logical_to_id == route_message.logical_to_id,
                        A2AMessage.content == route_message.content,
                    )
                )
            ).scalar_one()
            if duplicate_count >= DUPLICATE_ROUTING_THRESHOLD:
                workflow.status = WorkflowState.PAUSED.value
                session.add(
                    WorkflowEvent(
                        task_id=task.id,
                        event_type=WorkflowEventType.WORKFLOW_STALLED.value,
                        state_version=workflow.state_version,
                        payload_json=json.dumps({"reason": "routing_loop_detected"}),
                    )
                )
                return
            session.add(route_message)
            session.add(
                Message(
                    task_id=task.id,
                    author_id=COORDINATOR_PROFILE_ID,
                    author_type="agent",
                    type=ChatMessageType.INSTRUCTION.value,
                    content=(
                        f"Route {route_message.logical_from_id} → {profile.id}: "
                        f"{route_message.content}"
                    ),
                )
            )
            await session.flush()
        await self._create_run_and_request(
            session,
            task=task,
            workflow=workflow,
            profile=profile,
            objective=decision.objective or f"Route message from {inbound.logical_from_id}",
            action=decision.action,
            reason_code=decision.reason_code,
            reference_agent_run_id=source_run.id,
            route_message=route_message,
        )

    async def cancel_task(self, task_id: str) -> None:
        async with self.session_factory() as session, session.begin():
            workflow = await session.get(TaskWorkflow, task_id)
            if workflow is None:
                return
            workflow.status = WorkflowState.CANCELED.value
            workflow.phase = WorkflowState.CANCELED.value
            workflow.state_version += 1
            requests = list(
                (
                    await session.execute(
                        select(WakeRequest).where(
                            WakeRequest.task_id == task_id,
                            WakeRequest.status.in_(OPEN_REQUEST_STATES),
                        )
                    )
                ).scalars()
            )
            busy_binding_ids = {
                request.target_session_binding_id
                for request in requests
                if request.status in {WakeRequestState.LEASED.value, WakeRequestState.RUNNING.value}
            }
            for request in requests:
                request.status = WakeRequestState.CANCELED.value
                request.lease_owner = None
                request.lease_until = None
            bindings = (
                await session.execute(
                    select(SessionBinding).where(SessionBinding.task_id == task_id)
                )
            ).scalars()
            for binding in bindings:
                if binding.id in busy_binding_ids:
                    # The provider may not support cancellation. Keep the lease-visible busy
                    # marker until execute() returns so a resumed task cannot overlap turns.
                    continue
                binding.status = BindingState.INACTIVE.value
                binding.current_request_id = None
            runs = (
                await session.execute(select(AgentRun).where(AgentRun.task_id == task_id))
            ).scalars()
            for run in runs:
                if run.state not in {"completed", "failed", "rejected", "canceled"}:
                    run.state = "canceled"
                    run.finished_at = _utcnow()

    @staticmethod
    def _is_replay_user_command(content: str) -> bool:
        normalized = content.strip().lower()
        return normalized in {
            "continue",
            "retry",
            "replay",
            "resume",
            "\u7ee7\u7eed",
            "\u7ee7\u7eed\u63a8\u8fdb",
            "\u91cd\u8bd5",
            "\u6062\u590d",
        }

    async def _latest_replayable_failed_route_request(
        self,
        session: AsyncSession,
        task_id: str,
    ) -> WakeRequest | None:
        open_request = (
            await session.execute(
                select(WakeRequest)
                .where(
                    WakeRequest.task_id == task_id,
                    WakeRequest.status.in_(OPEN_REQUEST_STATES),
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if open_request is not None:
            return None
        candidates = (
            await session.execute(
                select(WakeRequest)
                .where(
                    WakeRequest.task_id == task_id,
                    WakeRequest.route_message_id.is_not(None),
                    WakeRequest.status.in_(
                        {
                            WakeRequestState.FAILED.value,
                            WakeRequestState.DEAD_LETTER.value,
                            WakeRequestState.CANCELED.value,
                        }
                    ),
                )
                .order_by(WakeRequest.updated_at.desc(), WakeRequest.created_at.desc())
            )
        ).scalars()
        for request in candidates:
            last_error = json.loads(request.last_error_json or "{}")
            if last_error.get("code") != "protocol_invalid":
                continue
            run = await session.get(AgentRun, request.agent_run_id)
            if run is None or run.agent_profile_id != COORDINATOR_PROFILE_ID:
                continue
            route_message = await session.get(A2AMessage, request.route_message_id)
            if route_message is None or route_message.kind == A2AMessageKind.USER_REQUEST.value:
                continue
            routed_child = (
                await session.execute(
                    select(A2AMessage)
                    .where(
                        A2AMessage.task_id == task_id,
                        A2AMessage.in_reply_to_id == request.route_message_id,
                        A2AMessage.kind.in_(
                            {
                                A2AMessageKind.DELEGATION.value,
                                A2AMessageKind.REPLY.value,
                                A2AMessageKind.INPUT_REQUEST.value,
                                A2AMessageKind.ERROR.value,
                            }
                        ),
                    )
                    .limit(1)
                )
            ).scalar_one_or_none()
            if routed_child is None:
                return request
        return None

    async def _replay_failed_route_request(
        self,
        session: AsyncSession,
        *,
        task: Task,
        workflow: TaskWorkflow,
        coordinator: AgentProfile,
        failed_request: WakeRequest,
    ) -> str:
        route_message = await session.get(A2AMessage, failed_request.route_message_id)
        failed_run = await session.get(AgentRun, failed_request.agent_run_id)
        binding = await session.get(SessionBinding, failed_request.target_session_binding_id)
        if route_message is None:
            raise ControlPlaneError(ControlPlaneErrorCode.CONTROL_PLANE_STATE_MISSING.value)
        task.status = TaskState.IN_PROGRESS.value
        workflow.status = WorkflowState.ACTIVE.value
        workflow.phase = WorkflowState.ROUTING.value
        workflow.state_version += 1
        workflow.last_progress_at = _utcnow()
        workflow.updated_at = _utcnow()
        if failed_run is not None and failed_run.state not in {
            RunState.COMPLETED.value,
            RunState.FAILED.value,
            RunState.REJECTED.value,
            WakeRequestState.CANCELED.value,
        }:
            failed_run.state = RunState.FAILED.value
            failed_run.status_reason = "protocol_invalid"
            failed_run.finished_at = failed_run.finished_at or _utcnow()
            failed_run.updated_at = _utcnow()
        if binding is not None:
            binding.status = BindingState.SLEEPING.value
            binding.current_request_id = None
        session.add(
            WorkflowEvent(
                task_id=task.id,
                event_type=WorkflowEventType.WORKFLOW_RESUMED.value,
                actor_id=USER_PROFILE_ID,
                state_version=workflow.state_version,
                payload_json=json.dumps(
                    {
                        "reason": "replay_failed_route",
                        "failed_request_id": failed_request.id,
                        "route_message_id": route_message.id,
                    }
                ),
            )
        )
        return await self._create_run_and_request(
            session,
            task=task,
            workflow=workflow,
            profile=coordinator,
            objective=f"Retry routing failed message from {route_message.logical_from_id}.",
            action=DecisionAction.WAKE_COORDINATOR.value,
            reason_code=ReasonCode.PROPOSAL_REPAIR.value,
            reference_agent_run_id=failed_run.id if failed_run is not None else None,
            route_message=route_message,
        )

    async def route_control_plane_error(
        self,
        *,
        task_id: str,
        source_profile_id: str | None,
        reason: str,
    ) -> str:
        async with self.session_factory() as session, session.begin():
            task = await session.get(Task, task_id)
            workflow = await session.get(TaskWorkflow, task_id)
            coordinator = await session.get(AgentProfile, COORDINATOR_PROFILE_ID)
            if not all((task, workflow, coordinator)):
                raise ControlPlaneError(ControlPlaneErrorCode.CONTROL_PLANE_STATE_MISSING.value)
            assert task is not None and workflow is not None and coordinator is not None
            route_message = A2AMessage(
                task_id=task.id,
                conversation_id=str(uuid4()),
                author_id=CONTROL_PLANE_PROFILE_ID,
                logical_from_id=source_profile_id or CONTROL_PLANE_PROFILE_ID,
                logical_to_id=COORDINATOR_PROFILE_ID,
                return_to_profile_id=USER_PROFILE_ID,
                kind=A2AMessageKind.ERROR.value,
                content=f"Control-plane failure: {reason}",
            )
            session.add(route_message)
            await session.flush()
            return await self._create_run_and_request(
                session,
                task=task,
                workflow=workflow,
                profile=coordinator,
                objective=RESOLVE_FAILURE_OBJECTIVE,
                action=DecisionAction.WAKE_COORDINATOR.value,
                reason_code=reason,
                reference_agent_run_id=None,
                route_message=route_message,
            )

    async def route_user_message(
        self,
        *,
        task_id: str,
        content: str,
        mentions: list[str] | None = None,
        in_reply_to_id: str | None = None,
        return_to_profile_id: str = USER_PROFILE_ID,
    ) -> str:
        """Route every user message through the task coordinator."""
        async with self.session_factory() as session, session.begin():
            task = await session.get(Task, task_id)
            workflow = await session.get(TaskWorkflow, task_id)
            coordinator = await session.get(AgentProfile, COORDINATOR_PROFILE_ID)
            if task is None or workflow is None:
                raise ControlPlaneError(ControlPlaneErrorCode.TASK_NOT_INITIALIZED.value)
            if coordinator is None or not coordinator.is_active:
                raise ControlPlaneError(ControlPlaneErrorCode.COORDINATOR_UNAVAILABLE.value)
            if self._is_replay_user_command(content):
                failed_route = await self._latest_replayable_failed_route_request(session, task.id)
                if failed_route is not None:
                    return await self._replay_failed_route_request(
                        session,
                        task=task,
                        workflow=workflow,
                        coordinator=coordinator,
                        failed_request=failed_route,
                    )
            if task.status == "pending":
                task.status = TaskState.IN_PROGRESS.value
                task.updated_at = _utcnow()
            if task.status in TERMINAL_TASK_STATES or workflow.status in WORKFLOW_TERMINAL_STATES:
                task.status = TaskState.IN_PROGRESS.value
                task.updated_at = _utcnow()
                workflow.status = WorkflowState.ACTIVE.value
                workflow.phase = WorkflowState.ROUTING.value
                workflow.state_version += 1
                workflow.last_progress_at = _utcnow()
                bindings = (
                    await session.execute(
                        select(SessionBinding).where(SessionBinding.task_id == task.id)
                    )
                ).scalars()
                for binding in bindings:
                    if binding.status == BindingState.INACTIVE.value:
                        binding.status = BindingState.SLEEPING.value
                        binding.current_request_id = None
                    latest_request = (
                        await session.execute(
                            select(WakeRequest)
                            .where(
                                WakeRequest.target_session_binding_id == binding.id,
                                WakeRequest.status.in_(WAKE_REQUEST_FAILED_STATES),
                            )
                            .order_by(WakeRequest.created_at.desc())
                            .limit(1)
                        )
                    ).scalar_one_or_none()
                    last_error = (
                        json.loads(latest_request.last_error_json or "{}")
                        if latest_request is not None
                        else {}
                    )
                    if last_error.get("code") == "protocol_invalid":
                        binding.status = BindingState.SLEEPING.value
                        binding.current_request_id = None
                session.add(
                    WorkflowEvent(
                        task_id=task.id,
                        event_type=WorkflowEventType.WORKFLOW_RESUMED.value,
                        actor_id=USER_PROFILE_ID,
                        state_version=workflow.state_version,
                        payload_json=json.dumps({"reason": "user_message"}),
                    )
                )
            parent = await session.get(A2AMessage, in_reply_to_id) if in_reply_to_id else None
            route_message = A2AMessage(
                task_id=task.id,
                conversation_id=parent.conversation_id if parent else str(uuid4()),
                author_id=USER_PROFILE_ID,
                logical_from_id=USER_PROFILE_ID,
                logical_to_id=COORDINATOR_PROFILE_ID,
                in_reply_to_id=in_reply_to_id,
                return_to_profile_id=return_to_profile_id,
                kind="user_request",
                content=content,
                context_refs_json=json.dumps(
                    [f"suggested_target:{item}" for item in (mentions or [])],
                    ensure_ascii=False,
                ),
            )
            session.add(route_message)
            await session.flush()
            return await self._create_run_and_request(
                session,
                task=task,
                workflow=workflow,
                profile=coordinator,
                objective=ROUTE_USER_MESSAGE_OBJECTIVE,
                action=DecisionAction.WAKE_COORDINATOR.value,
                reason_code=ReasonCode.USER_MESSAGE.value,
                reference_agent_run_id=None,
                route_message=route_message,
            )

    async def dispatch_to_profile(
        self,
        *,
        task_id: str,
        profile_id: str,
        objective: str,
        reason_code: str = ReasonCode.USER_MENTION.value,
    ) -> str:
        """Compatibility entrypoint: an explicit target is only a coordinator suggestion."""
        return await self.route_user_message(
            task_id=task_id,
            content=objective,
            mentions=[profile_id],
        )

    async def append_user_input(self, agent_run_id: str, text: str) -> str:
        async with self.session_factory() as session:
            run = await session.get(AgentRun, agent_run_id)
            if run is None:
                raise ControlPlaneError(ControlPlaneErrorCode.AGENT_RUN_NOT_FOUND.value)
            if run.state not in INPUT_REQUIRED_RUN_STATES:
                raise ControlPlaneError(ControlPlaneErrorCode.AGENT_RUN_NOT_WAITING_FOR_INPUT.value)
            inbound_message_id = run.inbound_message_id
            target_profile_id = run.agent_profile_id
            task_id = run.task_id
        return await self.route_user_message(
            task_id=task_id,
            content=text,
            mentions=[target_profile_id],
            in_reply_to_id=inbound_message_id,
            return_to_profile_id=target_profile_id,
        )
