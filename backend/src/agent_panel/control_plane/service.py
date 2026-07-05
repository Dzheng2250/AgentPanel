"""Transactional application service for the A2A control plane."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_panel.control_plane.domain import DecisionState, SessionResult, decide_next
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
    AgentSession,
    Message,
    Task,
    _utcnow,
)

TERMINAL_TASK_STATES = {"completed", "failed", "canceled", "aborted", "done"}
OPEN_REQUEST_STATES = {"pending", "leased", "running", "retry_pending"}


def _deadline(minutes: int = 15) -> str:
    return (datetime.now(UTC) + timedelta(minutes=minutes)).isoformat()


def _normalize_empty_payload(payload: dict) -> dict:
    """Collapse legacy empty placeholders before Pydantic validation.

    The role-specific MCP schema deliberately admits only the empty string as a
    compatibility value for nullable structured fields. This function runs inside
    the tool handler, converts that sentinel to ``None``, and lets the deterministic
    invalid-proposal path create a repair request instead of raising a hard error.
    """

    def _walk(value):
        if isinstance(value, dict):
            return {k: _walk(v) for k, v in value.items()}
        if isinstance(value, list):
            return [_walk(item) for item in value]
        if value == "":
            return None
        return value

    return _walk(payload)


class ControlPlaneError(RuntimeError):
    pass


class ControlPlaneService:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self.session_factory = session_factory

    async def bootstrap_task(
        self,
        task_id: str,
        coordinator_profile_id: str = "coordinator",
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
                    author_id="user",
                    logical_from_id="user",
                    logical_to_id="coordinator",
                    return_to_profile_id="user",
                    kind="user_request",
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
            raise ControlPlaneError("task_not_found")
        if profile is None or not profile.is_active:
            raise ControlPlaneError("coordinator_unavailable")
        workflow = TaskWorkflow(task_id=task_id)
        session.add(workflow)
        inbound = A2AMessage(
            task_id=task.id,
            conversation_id=str(uuid4()),
            author_id="user",
            logical_from_id="user",
            logical_to_id="coordinator",
            kind="user_request",
            content=f"{task.title}\n\n{task.description}",
            return_to_profile_id="user",
        )
        session.add(inbound)
        await session.flush()
        await self._seed_member_bindings(session, task)
        return await self._create_run_and_request(
            session,
            task=task,
            workflow=workflow,
            profile=profile,
            objective="Analyze the task and choose the first single routing action.",
            action="wake_coordinator",
            reason_code="task_created",
            reference_agent_run_id=None,
            route_message=inbound,
        )

    async def _seed_member_bindings(self, session: AsyncSession, task: Task) -> None:
        """Eagerly register SessionBinding rows for every active group member.

        Without this, the Control Plane only knows about role bindings that
        a prior dispatch already created — leaving the coordinator blind to
        "is new_dou available?" until it first forwards to new_dou. That
        makes routing unobservable to the user (UI sees 1 binding, not N)
        and creates a single point of failure: if the coordinator is busy
        or buggy, no other role is registered to be dispatched.

        v1.4.0+: every active member of the task's group (excluding
        ``coordinator`` and ``user``) gets a SessionBinding row at
        bootstrap time, with ``status='sleeping'`` and
        ``external_session_id=None``. The actual Claude provider session
        is created lazily by ``dispatcher.execute`` on first wake, so
        cold-start cost stays bounded.

        Idempotency: existing rows are left untouched, so re-bootstrap
        (or resume of a paused task via ``route_user_message``) is safe.
        """
        member_ids = (
            await session.execute(
                select(AgentProfile.id)
                .join(
                    AgentGroupMembership,
                    AgentGroupMembership.agent_profile_id == AgentProfile.id,
                )
                .where(
                    AgentGroupMembership.group_id == task.group_id,
                    AgentProfile.is_active.is_(True),
                    AgentProfile.id != "user",
                )
            )
        ).scalars().all()

        for member_id in member_ids:
            if member_id == "coordinator":
                # Coordinator binding is created by _create_run_and_request
                # below; keep that single source of truth.
                continue
            profile_row = await session.get(AgentProfile, member_id)
            if profile_row is None:
                continue
            existing = (
                await session.execute(
                    select(SessionBinding).where(
                        SessionBinding.task_id == task.id,
                        SessionBinding.agent_profile_id == member_id,
                    )
                )
            ).scalar_one_or_none()
            if existing is not None:
                continue
            session.add(
                SessionBinding(
                    id=str(uuid4()),
                    task_id=task.id,
                    agent_profile_id=member_id,
                    provider=profile_row.backend,
                    cwd=task.workspace_path,
                    status="sleeping",
                    external_session_id=None,
                    metadata_json="{}",
                )
            )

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
                        AgentRun.state.in_({"input_required", "auth_required"}),
                    )
                )
            ).scalars()
            for waiting_run in waiting_runs:
                waiting_run.state = "completed"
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
        is_coordinator = profile.id == "coordinator"
        members = await self._build_group_roster(session, task.group_id) if is_coordinator else []
        conversation_history: list[dict[str, str]] = []
        if is_coordinator:
            conversation_rows = (
                (
                    await session.execute(
                        select(A2AMessage)
                        .where(A2AMessage.conversation_id == route_message.conversation_id)
                        .order_by(A2AMessage.created_at.desc())
                        .limit(10)
                    )
                )
                .scalars()
                .all()
            )
            conversation_history = [
                {
                    "message_id": item.id,
                    "kind": item.kind,
                    "logical_from_id": item.logical_from_id,
                    "logical_to_id": item.logical_to_id,
                    "content": item.content,
                }
                for item in reversed(conversation_rows)
            ]
        route_envelope = {
            "message_id": route_message.id,
            "conversation_id": route_message.conversation_id,
            "kind": route_message.kind,
            "logical_from_id": route_message.logical_from_id,
            "logical_to_id": route_message.logical_to_id,
            "return_to_profile_id": route_message.return_to_profile_id,
            "in_reply_to_id": route_message.in_reply_to_id,
            "content": route_message.content,
        }
        task_context = (
            {"id": task.id, "title": task.title, "description": task.description}
            if is_coordinator
            else {"id": task.id, "title": task.title}
        )
        snapshot_content: dict[str, Any] = {
            "contract_version": "2.1",
            "task": task_context,
            "objective": objective,
            "inbound_message": route_envelope,
            "workflow": {
                "status": workflow.status,
                "phase": workflow.phase,
                "state_version": workflow.state_version,
            },
            "collaboration": {
                "routing_policy": (
                    "You are the only semantic router. Return one routing_proposal."
                    if is_coordinator
                    else "Respond only to this inbound request. Your result returns through coordinator."
                ),
            },
        }
        if is_coordinator:
            snapshot_content["conversation_history"] = conversation_history
            snapshot_content["collaboration"]["members"] = members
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
                event_type="wake_request.created",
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
        rows = (
            await session.execute(
                select(AgentProfile, AgentGroupMembership.role_in_group)
                .join(
                    AgentGroupMembership,
                    AgentGroupMembership.agent_profile_id == AgentProfile.id,
                )
                .where(
                    AgentGroupMembership.group_id == group_id,
                    AgentProfile.is_active.is_(True),
                )
                .order_by(AgentProfile.id)
            )
        ).all()
        roster = [
            {
                "profile_id": profile.id,
                "display_name": profile.display_name,
                "role": profile.role,
                "role_in_group": role_in_group,
                "capabilities": json.loads(profile.capabilities_json or "[]"),
                "collaboration_brief": profile.description or profile.system_prompt[:500],
            }
            for profile, role_in_group in rows
        ]
        if not any(member["profile_id"] == "coordinator" for member in roster):
            coordinator = await session.get(AgentProfile, "coordinator")
            if coordinator is not None and coordinator.is_active:
                roster.append(
                    {
                        "profile_id": coordinator.id,
                        "display_name": coordinator.display_name,
                        "role": coordinator.role,
                        "role_in_group": "coordinator",
                        "capabilities": json.loads(coordinator.capabilities_json or "[]"),
                        "collaboration_brief": coordinator.description
                        or coordinator.system_prompt[:500],
                    }
                )
        return roster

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
        payload = _normalize_empty_payload(payload)
        result = SessionResult.model_validate(payload)
        async with self.session_factory() as session, session.begin():
            request = await session.get(WakeRequest, wake_request_id)
            if request is None:
                raise ControlPlaneError("wake_request_not_found")
            existing = (
                await session.execute(
                    select(SessionOutput).where(SessionOutput.wake_request_id == request.id)
                )
            ).scalar_one_or_none()
            if existing is not None:
                return {"accepted": True, "duplicate": True, "response_id": existing.response_id}
            if request.status not in {"leased", "running"}:
                raise ControlPlaneError(f"wake_request_not_running:{request.status}")
            run = await session.get(AgentRun, request.agent_run_id)
            binding = await session.get(SessionBinding, request.target_session_binding_id)
            workflow = await session.get(TaskWorkflow, request.task_id)
            task = await session.get(Task, request.task_id)
            inbound = await session.get(A2AMessage, request.route_message_id)
            if not all((run, binding, workflow, task, inbound)):
                raise ControlPlaneError("control_plane_state_missing")
            assert run is not None and binding is not None
            assert workflow is not None and task is not None and inbound is not None
            if run.agent_profile_id != "coordinator" and result.routing_proposal is not None:
                raise ControlPlaneError("worker_cannot_submit_routing_proposal")
            if run.agent_profile_id != "coordinator" and not result.outbound_message:
                raise ControlPlaneError("worker_outbound_message_required")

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
            request.status = "completed"
            request.lease_owner = None
            request.lease_until = None
            request.updated_at = _utcnow()
            binding.current_request_id = None
            binding.status = "sleeping"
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
                    type="summary" if result.final else "text",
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
                    "input_request"
                    if result.state in {"input_required", "auth_required"}
                    else "result"
                    if result.state == "completed"
                    else "error"
                )
                routed_input = A2AMessage(
                    task_id=task.id,
                    conversation_id=inbound.conversation_id,
                    author_id=run.agent_profile_id,
                    logical_from_id=run.agent_profile_id,
                    logical_to_id="coordinator",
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
        profile_ids = frozenset({*group_profiles, "coordinator"})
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
                    AgentRun.state.in_({"input_required", "auth_required"}),
                    AgentRun.id != source_run.id,
                )
            )
        ).scalar_one()
        decision = decide_next(
            DecisionState(
                task_terminal=task.status in TERMINAL_TASK_STATES,
                source_profile_id=source_run.agent_profile_id,
                coordinator_profile_id="coordinator",
                available_profiles=profile_ids,
                inbound_message_id=inbound.id,
                default_return_profile_id=inbound.return_to_profile_id,
                has_open_requests=bool(open_count),
                has_input_required_runs=bool(input_count),
                inbound_logical_from_id=inbound.logical_from_id,
            ),
            result,
        )
        if decision.was_salvaged:
            session.add(
                WorkflowEvent(
                    task_id=task.id,
                    event_type="coordinator_proposal_salvaged",
                    actor_id=source_run.agent_profile_id,
                    state_version=workflow.state_version,
                    payload_json=json.dumps(
                        {
                            "request_id": source_run.id,
                            "salvaged_target": decision.target_profile_id,
                            "reason": decision.reason_code,
                        },
                        ensure_ascii=False,
                    ),
                )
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

        if decision.reason_code.startswith("invalid_coordinator"):
            prior_invalid = (
                await session.execute(
                    select(func.count(DispatchDecision.id)).where(
                        DispatchDecision.task_id == task.id,
                        DispatchDecision.reason_code.like("invalid_coordinator%"),
                    )
                )
            ).scalar_one()
            session.add(
                DispatchDecision(
                    task_id=task.id,
                    based_on_event_id=inbound.id,
                    based_on_state_version=workflow.state_version,
                    action="wait" if prior_invalid == 0 else "ask_user",
                    reason_code=decision.reason_code,
                )
            )
            if prior_invalid == 0:
                coordinator = await session.get(AgentProfile, "coordinator")
                assert coordinator is not None
                inbound_id = inbound.id
                example_complete_task = json.dumps(
                    {
                        "state": "completed",
                        "summary": "Task distributed; awaiting performers' outputs.",
                        "outbound_message": (
                            "Routing concluded for this turn; further dispatch waits for "
                            "the next user message."
                        ),
                        "routing_proposal": {
                            "action": "complete_task",
                            "in_reply_to_message_id": inbound_id,
                            "reason": (
                                "All active group members are accounted for in subsequent "
                                "delegations; this turn has no remaining dispatch."
                            ),
                        },
                    },
                    ensure_ascii=False,
                    indent=2,
                )
                example_forward = json.dumps(
                    {
                        "state": "completed",
                        "summary": "Hand the message to <target_profile_id> for this turn.",
                        "routing_proposal": {
                            "action": "forward",
                            "target_profile_id": "<one of the active members>",
                            "objective": "One concrete sentence: what this role should do.",
                            "forwarded_content": "The complete content the target role will see.",
                            "in_reply_to_message_id": inbound_id,
                            "reason": "Why this target should handle the message.",
                        },
                    },
                    ensure_ascii=False,
                    indent=2,
                )
                objective = (
                    "PROTOCOL REPAIR — prior submit_turn_result was rejected because the "
                    "routing_proposal field was missing, null, an empty string, or otherwise "
                    "not a structured object. The MCP server's 'accepted' response only "
                    "confirms the call landed; the Control Plane validates the proposal "
                    "AFTER the handler returns.\n\n"
                    "You MUST call submit_turn_result exactly ONCE with a routing_proposal "
                    "object. Pick the action that fits this turn:\n"
                    "  - forward to a known active member (set target_profile_id + objective "
                    "+ forwarded_content + in_reply_to_message_id + reason)\n"
                    "  - ask_user when you genuinely need more input (set forwarded_content + "
                    "in_reply_to_message_id + reason)\n"
                    "  - complete_task when the task is done or there is no legal target to "
                    "dispatch to next (set in_reply_to_message_id + reason; forwarded_content "
                    "optional)\n"
                    "  - pause_task when the workflow should hold for external reasons\n\n"
                    "Replace every placeholder with the correct value; the placeholder "
                    "in_reply_to_message_id below equals the literal inbound message id of "
                    "this wake.\n\n"
                    f"Example — complete_task:\n```json\n{example_complete_task}\n```\n\n"
                    f"Example — forward:\n```json\n{example_forward}\n```"
                )
                await self._create_run_and_request(
                    session,
                    task=task,
                    workflow=workflow,
                    profile=coordinator,
                    objective=objective,
                    action="wake_coordinator",
                    reason_code="proposal_repair",
                    reference_agent_run_id=source_run.id,
                    route_message=inbound,
                )
            else:
                workflow.status = "paused"
                session.add(
                    WorkflowEvent(
                        task_id=task.id,
                        event_type="user_input_required",
                        state_version=workflow.state_version,
                        payload_json=json.dumps({"reason": decision.reason_code}),
                    )
                )
            return

        if decision.action in {"ask_user", "wait", "pause_task"}:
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
            if decision.action == "pause_task":
                workflow.status = "paused"
            if decision.action == "ask_user" and decision.forwarded_content:
                user_message = A2AMessage(
                    task_id=task.id,
                    conversation_id=inbound.conversation_id,
                    author_id="coordinator",
                    logical_from_id=inbound.logical_from_id,
                    logical_to_id="user",
                    in_reply_to_id=inbound.id,
                    return_to_profile_id=inbound.logical_from_id,
                    kind=decision.message_kind or "input_request",
                    content=decision.forwarded_content,
                    context_refs_json=json.dumps([f"message:{inbound.id}"]),
                )
                session.add(user_message)
                session.add(
                    Message(
                        task_id=task.id,
                        author_id="coordinator",
                        author_type="agent",
                        type="clarification",
                        content=decision.forwarded_content,
                    )
                )
            return

        target_id = (
            "coordinator" if decision.action == "wake_coordinator" else decision.target_profile_id
        )
        profile = await session.get(AgentProfile, target_id)
        if profile is None or not profile.is_active:
            workflow.status = "paused"
            session.add(
                WorkflowEvent(
                    task_id=task.id,
                    event_type="workflow.stalled",
                    state_version=workflow.state_version,
                    payload_json=json.dumps({"reason": "target_unavailable", "target": target_id}),
                )
            )
            return

        if decision.action == "wake_coordinator":
            route_message = inbound
        else:
            assert decision.forwarded_content is not None
            logical_from = inbound.logical_from_id
            route_message = A2AMessage(
                task_id=task.id,
                conversation_id=inbound.conversation_id,
                author_id="coordinator",
                logical_from_id=logical_from,
                logical_to_id=profile.id,
                in_reply_to_id=inbound.id,
                return_to_profile_id=logical_from,
                kind=decision.message_kind or "delegation",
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
            if duplicate_count >= 2:
                workflow.status = "paused"
                session.add(
                    WorkflowEvent(
                        task_id=task.id,
                        event_type="workflow.stalled",
                        state_version=workflow.state_version,
                        payload_json=json.dumps({"reason": "routing_loop_detected"}),
                    )
                )
                return
            session.add(route_message)
            session.add(
                Message(
                    task_id=task.id,
                    author_id="coordinator",
                    author_type="agent",
                    type="instruction",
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
            workflow.status = "canceled"
            workflow.phase = "canceled"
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
                if request.status in {"leased", "running"}
            }
            for request in requests:
                request.status = "canceled"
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
                binding.status = "inactive"
                binding.current_request_id = None
            runs = (
                await session.execute(select(AgentRun).where(AgentRun.task_id == task_id))
            ).scalars()
            for run in runs:
                if run.state not in {"completed", "failed", "rejected", "canceled"}:
                    run.state = "canceled"
                    run.finished_at = _utcnow()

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
            coordinator = await session.get(AgentProfile, "coordinator")
            if not all((task, workflow, coordinator)):
                raise ControlPlaneError("control_plane_state_missing")
            assert task is not None and workflow is not None and coordinator is not None
            route_message = A2AMessage(
                task_id=task.id,
                conversation_id=str(uuid4()),
                author_id="control-plane",
                logical_from_id=source_profile_id or "control-plane",
                logical_to_id="coordinator",
                return_to_profile_id="user",
                kind="error",
                content=f"Control-plane failure: {reason}",
            )
            session.add(route_message)
            await session.flush()
            return await self._create_run_and_request(
                session,
                task=task,
                workflow=workflow,
                profile=coordinator,
                objective="Resolve the control-plane failure or ask the user for help.",
                action="wake_coordinator",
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
        return_to_profile_id: str = "user",
    ) -> str:
        """Route every user message through the task coordinator."""
        async with self.session_factory() as session, session.begin():
            task = await session.get(Task, task_id)
            workflow = await session.get(TaskWorkflow, task_id)
            coordinator = await session.get(AgentProfile, "coordinator")
            if task is None or workflow is None:
                raise ControlPlaneError("task_not_initialized")
            if coordinator is None or not coordinator.is_active:
                raise ControlPlaneError("coordinator_unavailable")
            if task.status in TERMINAL_TASK_STATES or workflow.status in {
                "completed",
                "canceled",
                "paused",
                "failed",
            }:
                task.status = "in_progress"
                workflow.status = "active"
                workflow.phase = "routing"
                workflow.state_version += 1
                workflow.last_progress_at = _utcnow()
                bindings = (
                    await session.execute(
                        select(SessionBinding).where(SessionBinding.task_id == task.id)
                    )
                ).scalars()
                for binding in bindings:
                    if binding.status == "inactive":
                        binding.status = "sleeping"
                        binding.current_request_id = None
                    latest_request = (
                        await session.execute(
                            select(WakeRequest)
                            .where(
                                WakeRequest.target_session_binding_id == binding.id,
                                WakeRequest.status.in_({"failed", "dead_letter"}),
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
                        external_session_id = binding.external_session_id
                        binding.external_session_id = None
                        binding.metadata_json = "{}"
                        binding.status = "sleeping"
                        binding.current_request_id = None
                        if external_session_id:
                            provider_session = (
                                await session.execute(
                                    select(AgentSession).where(
                                        AgentSession.session_id == external_session_id
                                    )
                                )
                            ).scalar_one_or_none()
                            if provider_session is not None:
                                provider_session.is_active = False
                                provider_session.last_active_at = _utcnow()
                session.add(
                    WorkflowEvent(
                        task_id=task.id,
                        event_type="workflow.resumed",
                        actor_id="user",
                        state_version=workflow.state_version,
                        payload_json=json.dumps({"reason": "user_message"}),
                    )
                )
            parent = await session.get(A2AMessage, in_reply_to_id) if in_reply_to_id else None
            route_message = A2AMessage(
                task_id=task.id,
                conversation_id=parent.conversation_id if parent else str(uuid4()),
                author_id="user",
                logical_from_id="user",
                logical_to_id="coordinator",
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
                objective="Route the user message. Treat mentions as suggestions only.",
                action="wake_coordinator",
                reason_code="user_message",
                reference_agent_run_id=None,
                route_message=route_message,
            )

    async def dispatch_to_profile(
        self,
        *,
        task_id: str,
        profile_id: str,
        objective: str,
        reason_code: str = "user_mention",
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
                raise ControlPlaneError("agent_run_not_found")
            if run.state not in {"input_required", "auth_required"}:
                raise ControlPlaneError("agent_run_not_waiting_for_input")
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
