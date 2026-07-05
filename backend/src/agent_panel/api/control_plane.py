"""REST diagnostics and operator actions for the A2A control plane."""

from __future__ import annotations

import json
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_panel.control_plane.service import ControlPlaneError, ControlPlaneService
from agent_panel.db.control_plane_models import (
    A2AMessage,
    AgentRun,
    Artifact,
    DispatchDecision,
    SessionBinding,
    SessionOutput,
    TaskWorkflow,
    WakeRequest,
    WorkflowEvent,
)
from agent_panel.db.models import _utcnow
from agent_panel.db.session import SessionLocal

router = APIRouter()
_service: ControlPlaneService | None = None


def set_service(service: ControlPlaneService) -> None:
    global _service
    _service = service


async def get_session():
    async with SessionLocal() as session:
        yield session


def _json(value: str | None, default):
    try:
        return json.loads(value or "")
    except (TypeError, json.JSONDecodeError):
        return default


@router.get("/tasks/{task_id}/control-plane")
async def task_control_plane(task_id: str, session: AsyncSession = Depends(get_session)):
    workflow = await session.get(TaskWorkflow, task_id)
    if workflow is None:
        raise HTTPException(404, "control plane task not found")
    runs = (
        (
            await session.execute(
                select(AgentRun).where(AgentRun.task_id == task_id).order_by(AgentRun.created_at)
            )
        )
        .scalars()
        .all()
    )
    bindings = (
        (
            await session.execute(
                select(SessionBinding)
                .where(SessionBinding.task_id == task_id)
                .order_by(SessionBinding.created_at)
            )
        )
        .scalars()
        .all()
    )
    requests = (
        (
            await session.execute(
                select(WakeRequest)
                .where(WakeRequest.task_id == task_id)
                .order_by(WakeRequest.created_at)
            )
        )
        .scalars()
        .all()
    )
    outputs = (
        (
            await session.execute(
                select(SessionOutput)
                .where(SessionOutput.task_id == task_id)
                .order_by(SessionOutput.created_at)
            )
        )
        .scalars()
        .all()
    )
    artifacts = (
        (
            await session.execute(
                select(Artifact).where(Artifact.task_id == task_id).order_by(Artifact.created_at)
            )
        )
        .scalars()
        .all()
    )
    decisions = (
        (
            await session.execute(
                select(DispatchDecision)
                .where(DispatchDecision.task_id == task_id)
                .order_by(DispatchDecision.created_at)
            )
        )
        .scalars()
        .all()
    )
    events = (
        (
            await session.execute(
                select(WorkflowEvent)
                .where(WorkflowEvent.task_id == task_id)
                .order_by(WorkflowEvent.created_at)
            )
        )
        .scalars()
        .all()
    )
    routed_messages = (
        (
            await session.execute(
                select(A2AMessage)
                .where(A2AMessage.task_id == task_id)
                .order_by(A2AMessage.created_at)
            )
        )
        .scalars()
        .all()
    )
    return {
        "workflow": {
            "task_id": workflow.task_id,
            "status": workflow.status,
            "phase": workflow.phase,
            "state_version": workflow.state_version,
            "last_progress_at": workflow.last_progress_at,
        },
        "session_bindings": [
            {
                "id": row.id,
                "profile_id": row.agent_profile_id,
                "provider": row.provider,
                "external_session_id": row.external_session_id,
                "status": row.status,
                "current_request_id": row.current_request_id,
                "failure_count": row.failure_count,
                "total_cost_usd": row.total_cost_usd,
                "last_active_at": row.last_active_at,
            }
            for row in bindings
        ],
        "agent_runs": [
            {
                "id": row.id,
                "profile_id": row.agent_profile_id,
                "state": row.state,
                "objective": row.objective,
                "status_reason": row.status_reason,
                "state_version": row.state_version,
                "reference_agent_run_id": row.reference_agent_run_id,
                "inbound_message_id": row.inbound_message_id,
                "created_at": row.created_at,
                "updated_at": row.updated_at,
            }
            for row in runs
        ],
        "wake_requests": [
            {
                "id": row.id,
                "agent_run_id": row.agent_run_id,
                "binding_id": row.target_session_binding_id,
                "decision_id": row.dispatch_decision_id,
                "route_message_id": row.route_message_id,
                "status": row.status,
                "attempt": row.attempt,
                "max_attempts": row.max_attempts,
                "repair_count": row.repair_count,
                "lease_owner": row.lease_owner,
                "lease_until": row.lease_until,
                "last_error": _json(row.last_error_json, None),
                "created_at": row.created_at,
            }
            for row in requests
        ],
        "outputs": [
            {
                "id": row.id,
                "response_id": row.response_id,
                "wake_request_id": row.wake_request_id,
                "agent_run_id": row.agent_run_id,
                "protocol_status": row.protocol_status,
                "result": _json(row.envelope_json, None),
                "validation_errors": _json(row.validation_errors_json, []),
                "raw_text": row.raw_text,
                "cost_usd": row.cost_usd,
                "duration_ms": row.duration_ms,
                "created_at": row.created_at,
            }
            for row in outputs
        ],
        "artifacts": [
            {
                "id": row.id,
                "agent_run_id": row.agent_run_id,
                "artifact_type": row.artifact_type,
                "name": row.name,
                "description": row.description,
                "data": _json(row.data_json, {}),
                "created_at": row.created_at,
            }
            for row in artifacts
        ],
        "decisions": [
            {
                "id": row.id,
                "action": row.action,
                "target_profile_id": row.target_profile_id,
                "objective": row.objective,
                "reason_code": row.reason_code,
                "based_on_message_id": row.based_on_event_id,
                "proposal": _json(row.proposal_json, {}),
                "based_on_state_version": row.based_on_state_version,
                "created_at": row.created_at,
            }
            for row in decisions
        ],
        "a2a_messages": [
            {
                "id": row.id,
                "conversation_id": row.conversation_id,
                "author_id": row.author_id,
                "logical_from_id": row.logical_from_id,
                "logical_to_id": row.logical_to_id,
                "routed_by_id": row.routed_by_id,
                "source_run_id": row.source_run_id,
                "source_output_id": row.source_output_id,
                "in_reply_to_id": row.in_reply_to_id,
                "return_to_profile_id": row.return_to_profile_id,
                "kind": row.kind,
                "content": row.content,
                "context_refs": _json(row.context_refs_json, []),
                "status": row.status,
                "created_at": row.created_at,
            }
            for row in routed_messages
        ],
        "events": [
            {
                "id": row.id,
                "event_type": row.event_type,
                "actor_id": row.actor_id,
                "state_version": row.state_version,
                "payload": _json(row.payload_json, {}),
                "created_at": row.created_at,
            }
            for row in events
        ],
    }


@router.get("/agent-runs/{run_id}")
async def get_agent_run(run_id: str, session: AsyncSession = Depends(get_session)):
    run = await session.get(AgentRun, run_id)
    if run is None:
        raise HTTPException(404, "agent run not found")
    requests = (
        (
            await session.execute(
                select(WakeRequest)
                .where(WakeRequest.agent_run_id == run_id)
                .order_by(WakeRequest.created_at)
            )
        )
        .scalars()
        .all()
    )
    return {
        "id": run.id,
        "task_id": run.task_id,
        "profile_id": run.agent_profile_id,
        "state": run.state,
        "objective": run.objective,
        "status_reason": run.status_reason,
        "state_version": run.state_version,
        "wake_request_ids": [item.id for item in requests],
    }


class RunMessageBody(BaseModel):
    content: str = Field(min_length=1)


@router.post("/agent-runs/{run_id}/messages", status_code=202)
async def append_run_message(run_id: str, body: RunMessageBody):
    if _service is None:
        raise HTTPException(503, "control plane not initialized")
    try:
        request_id = await _service.append_user_input(run_id, body.content)
    except ControlPlaneError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"wake_request_id": request_id}


async def _request_or_404(session: AsyncSession, request_id: str) -> WakeRequest:
    request = await session.get(WakeRequest, request_id)
    if request is None:
        raise HTTPException(404, "wake request not found")
    return request


@router.post("/wake-requests/{request_id}/retry", status_code=202)
async def retry_request(request_id: str, session: AsyncSession = Depends(get_session)):
    request = await _request_or_404(session, request_id)
    if request.status not in {"failed", "dead_letter", "retry_pending"}:
        raise HTTPException(409, f"cannot retry request in {request.status}")
    request.status = "pending"
    request.lease_owner = None
    request.lease_until = None
    request.updated_at = _utcnow()
    await session.commit()
    return {"id": request.id, "status": request.status}


@router.post("/wake-requests/{request_id}/cancel", status_code=202)
async def cancel_request(request_id: str, session: AsyncSession = Depends(get_session)):
    request = await _request_or_404(session, request_id)
    if request.status in {"completed", "canceled"}:
        raise HTTPException(409, f"cannot cancel request in {request.status}")
    request.status = "canceled"
    request.lease_owner = None
    request.lease_until = None
    binding = await session.get(SessionBinding, request.target_session_binding_id)
    if binding and binding.current_request_id == request.id:
        binding.current_request_id = None
        binding.status = "sleeping"
    await session.commit()
    return {"id": request.id, "status": request.status}


@router.post("/wake-requests/{request_id}/replay", status_code=201)
async def replay_request(request_id: str, session: AsyncSession = Depends(get_session)):
    source = await _request_or_404(session, request_id)
    if source.status not in {"failed", "dead_letter", "canceled"}:
        raise HTTPException(409, f"cannot replay request in {source.status}")
    replay = WakeRequest(
        agent_run_id=source.agent_run_id,
        task_id=source.task_id,
        target_session_binding_id=source.target_session_binding_id,
        dispatch_decision_id=source.dispatch_decision_id,
        context_snapshot_id=source.context_snapshot_id,
        priority=source.priority,
        max_attempts=source.max_attempts,
        dedupe_key=f"replay:{source.id}:{uuid4()}",
        deadline_at=source.deadline_at,
    )
    session.add(replay)
    await session.commit()
    return {"id": replay.id, "status": replay.status}
