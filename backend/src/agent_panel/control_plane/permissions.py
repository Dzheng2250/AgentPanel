"""Task-scoped Claude permission modes and tool approval orchestration."""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_panel.control_plane.constants import (
    COORDINATOR_PROFILE_ID,
    ClaudePermissionMode,
    RunState,
    ToolApprovalStatus,
    WakeRequestState,
)
from agent_panel.control_plane.policy import DEFAULT_DEADLINE_MINUTES
from agent_panel.db.control_plane_models import (
    AgentRun,
    SessionBinding,
    TaskAgentPermission,
    ToolApprovalRequest,
    WakeRequest,
)
from agent_panel.db.models import AgentGroupMembership, AgentProfile, Task, _utcnow

log = logging.getLogger(__name__)

VALID_PERMISSION_MODES = {item.value for item in ClaudePermissionMode}
DEFAULT_PERMISSION_MODE = ClaudePermissionMode.DEFAULT.value
PROTOCOL_TOOL_NAMES = {"submit_turn_result", "mcp__editboard__submit_turn_result"}


@dataclass(frozen=True)
class ApprovalDecision:
    decision: str
    reason: str = ""


def _execution_deadline() -> str:
    return (datetime.now(UTC) + timedelta(minutes=DEFAULT_DEADLINE_MINUTES)).isoformat()


class ToolApprovalService:
    """Durable approval requests plus in-process waiters for SDK callbacks."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession], event_sink=None):
        self.session_factory = session_factory
        self.event_sink = event_sink
        self._pending: dict[str, asyncio.Future[ApprovalDecision]] = {}

    async def ensure_task_permissions(self, task_id: str) -> list[TaskAgentPermission]:
        async with self.session_factory() as session, session.begin():
            await ensure_task_agent_permissions(session, task_id)
            return list(await list_task_agent_permissions(session, task_id))

    async def get_permission_mode(self, task_id: str, profile_id: str) -> str:
        async with self.session_factory() as session, session.begin():
            await ensure_task_agent_permissions(session, task_id)
            row = (
                await session.execute(
                    select(TaskAgentPermission).where(
                        TaskAgentPermission.task_id == task_id,
                        TaskAgentPermission.agent_profile_id == profile_id,
                    )
                )
            ).scalar_one_or_none()
            return row.permission_mode if row else DEFAULT_PERMISSION_MODE

    async def set_permission_mode(
        self, task_id: str, profile_id: str, permission_mode: str
    ) -> TaskAgentPermission:
        if permission_mode not in VALID_PERMISSION_MODES:
            raise ValueError(f"invalid permission_mode: {permission_mode}")
        async with self.session_factory() as session, session.begin():
            await ensure_task_agent_permissions(session, task_id)
            row = (
                await session.execute(
                    select(TaskAgentPermission).where(
                        TaskAgentPermission.task_id == task_id,
                        TaskAgentPermission.agent_profile_id == profile_id,
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                profile = await session.get(AgentProfile, profile_id)
                task = await session.get(Task, task_id)
                if profile is None or task is None:
                    raise LookupError("task or profile not found")
                row = TaskAgentPermission(
                    task_id=task_id,
                    agent_profile_id=profile_id,
                    provider=profile.backend,
                    permission_mode=permission_mode,
                )
                session.add(row)
            else:
                row.permission_mode = permission_mode
                row.updated_at = _utcnow()
            await session.flush()
            return row

    async def request_tool_approval(self, payload: dict[str, Any]) -> dict[str, str]:
        """Persist a request and block until a REST approval resolves it."""

        tool_name = str(payload.get("tool_name") or "")
        if tool_name in PROTOCOL_TOOL_NAMES or tool_name.endswith("__submit_turn_result"):
            return {"decision": "allow", "reason": "control-plane protocol tool"}

        approval_id = await self._persist_pending_request(payload)
        loop = asyncio.get_running_loop()
        future: asyncio.Future[ApprovalDecision] = loop.create_future()
        self._pending[approval_id] = future
        await self._notify(payload.get("task_id"), approval_id, ToolApprovalStatus.PENDING.value)
        try:
            decision = await future
            return {"decision": decision.decision, "reason": decision.reason}
        finally:
            self._pending.pop(approval_id, None)

    async def decide(self, approval_id: str, *, approved: bool, reason: str = "") -> dict[str, str]:
        status = ToolApprovalStatus.APPROVED.value if approved else ToolApprovalStatus.DENIED.value
        task_id: str | None = None
        request_id: str | None = None
        async with self.session_factory() as session, session.begin():
            row = await session.get(ToolApprovalRequest, approval_id)
            if row is None:
                raise LookupError("tool approval not found")
            if row.status != ToolApprovalStatus.PENDING.value:
                return {"id": row.id, "status": row.status}
            row.status = status
            row.decision_reason = reason
            row.decided_at = _utcnow()
            task_id = row.task_id
            request_id = row.wake_request_id

        future = self._pending.get(approval_id)
        if future is not None and not future.done():
            # The SDK callback is still alive. Restore the normal execution
            # state before releasing it: the agent may submit immediately.
            await self._resume_live_request(request_id)
            future.set_result(ApprovalDecision("allow" if approved else "deny", reason))
        else:
            await self._recover_lost_callback(request_id, approved=approved, reason=reason)
        await self._notify(task_id, approval_id, status)
        return {"id": approval_id, "status": status}

    async def has_pending_approval(self, request_id: str) -> bool:
        """Whether a timed-out provider turn is paused for a user decision.

        An approval wait is not a provider error and must not consume a retry.
        Check both durable records to avoid treating an already-decided approval
        as a pause.
        """

        async with self.session_factory() as session:
            request = await session.get(WakeRequest, request_id)
            if request is None or request.status != WakeRequestState.APPROVAL_REQUIRED.value:
                return False
            approval = (
                await session.execute(
                    select(ToolApprovalRequest.id).where(
                        ToolApprovalRequest.wake_request_id == request_id,
                        ToolApprovalRequest.status == ToolApprovalStatus.PENDING.value,
                    )
                )
            ).scalar_one_or_none()
            return approval is not None

    async def _resume_live_request(self, request_id: str | None) -> None:
        """Restore the state expected by a still-connected SDK callback."""

        if not request_id:
            return
        async with self.session_factory() as session, session.begin():
            request = await session.get(WakeRequest, request_id)
            if request is None or request.status != WakeRequestState.APPROVAL_REQUIRED.value:
                return
            run = await session.get(AgentRun, request.agent_run_id)
            request.status = WakeRequestState.RUNNING.value
            request.last_error_json = None
            request.deadline_at = _execution_deadline()
            request.updated_at = _utcnow()
            if run is not None:
                run.state = RunState.WORKING.value
                run.status_reason = None
                run.updated_at = _utcnow()

    async def _persist_pending_request(self, payload: dict[str, Any]) -> str:
        context = payload.get("execution_context") or {}
        task_id = str(context.get("task_id") or payload.get("task_id") or "")
        request_id = str(context.get("wake_request_id") or payload.get("wake_request_id") or "")
        run_id = str(context.get("agent_run_id") or payload.get("agent_run_id") or "")
        binding_id = str(
            context.get("session_binding_id") or payload.get("session_binding_id") or ""
        )
        profile_id = str(context.get("profile_id") or payload.get("profile_id") or "")
        tool_use_id = str(payload.get("tool_use_id") or f"tool-{id(payload)}")
        provider = str(payload.get("provider") or "claude-code")
        async with self.session_factory() as session, session.begin():
            existing = (
                await session.execute(
                    select(ToolApprovalRequest).where(
                        ToolApprovalRequest.wake_request_id == request_id,
                        ToolApprovalRequest.tool_use_id == tool_use_id,
                    )
                )
            ).scalar_one_or_none()
            if existing is not None:
                approval_id = existing.id
            else:
                row = ToolApprovalRequest(
                    task_id=task_id,
                    wake_request_id=request_id,
                    agent_run_id=run_id,
                    session_binding_id=binding_id,
                    profile_id=profile_id,
                    provider=provider,
                    tool_name=str(payload.get("tool_name") or ""),
                    tool_input_json=json.dumps(payload.get("tool_input") or {}, ensure_ascii=False),
                    tool_use_id=tool_use_id,
                    permission_context_json=json.dumps(
                        payload.get("permission_context") or {}, ensure_ascii=False
                    ),
                    status=ToolApprovalStatus.PENDING.value,
                )
                session.add(row)
                await session.flush()
                approval_id = row.id
            request = await session.get(WakeRequest, request_id)
            if request is not None:
                request.status = WakeRequestState.APPROVAL_REQUIRED.value
                request.last_error_json = json.dumps(
                    {"code": "tool_approval_required", "approval_id": approval_id},
                    ensure_ascii=False,
                )
                request.updated_at = _utcnow()
            run = await session.get(AgentRun, run_id)
            if run is not None:
                run.state = RunState.AUTH_REQUIRED.value
                run.status_reason = "tool_approval_required"
                run.updated_at = _utcnow()
        return approval_id

    async def _recover_lost_callback(
        self, request_id: str | None, *, approved: bool, reason: str
    ) -> None:
        if not request_id:
            return
        async with self.session_factory() as session, session.begin():
            request = await session.get(WakeRequest, request_id)
            if request is None or request.status not in {
                WakeRequestState.APPROVAL_REQUIRED.value,
                WakeRequestState.RUNNING.value,
                WakeRequestState.LEASED.value,
            }:
                return
            binding = await session.get(SessionBinding, request.target_session_binding_id)
            run = await session.get(AgentRun, request.agent_run_id)
            request.lease_owner = None
            request.lease_until = None
            request.updated_at = _utcnow()
            if approved:
                request.status = WakeRequestState.RETRY_PENDING.value
                # The previous deadline applied to the provider turn that was
                # canceled while waiting. A replay needs a new full window.
                request.deadline_at = _execution_deadline()
                request.last_error_json = json.dumps(
                    {"code": "tool_approval_approved_after_restart"}, ensure_ascii=False
                )
                if run is not None:
                    run.state = RunState.WORKING.value
                    run.status_reason = None
            else:
                request.status = WakeRequestState.FAILED.value
                request.last_error_json = json.dumps(
                    {"code": "tool_approval_denied", "reason": reason}, ensure_ascii=False
                )
                if run is not None:
                    run.state = RunState.FAILED.value
                    run.status_reason = "tool_approval_denied"
                    run.finished_at = run.finished_at or _utcnow()
            if binding is not None:
                binding.status = "sleeping"
                binding.current_request_id = None

    async def _notify(self, task_id: str | None, approval_id: str, status: str) -> None:
        if self.event_sink is None:
            return
        await self.event_sink(
            {
                "type": "control_plane_updated",
                "task_id": task_id,
                "approval_id": approval_id,
                "status": status,
            }
        )


async def ensure_task_agent_permissions(session: AsyncSession, task_id: str) -> None:
    task = await session.get(Task, task_id)
    if task is None:
        raise LookupError("task not found")
    profile_ids: list[str] = []
    coordinator = await session.get(AgentProfile, COORDINATOR_PROFILE_ID)
    if coordinator is not None and coordinator.is_active:
        profile_ids.append(COORDINATOR_PROFILE_ID)
    rows = (
        await session.execute(
            select(AgentProfile)
            .join(AgentGroupMembership, AgentGroupMembership.agent_profile_id == AgentProfile.id)
            .where(
                AgentGroupMembership.group_id == task.group_id,
                AgentProfile.is_active.is_(True),
                AgentProfile.id != "user",
            )
            .order_by(AgentProfile.id)
        )
    ).scalars()
    for profile in rows:
        if profile.id not in profile_ids:
            profile_ids.append(profile.id)
    for profile_id in profile_ids:
        profile_row = await session.get(AgentProfile, profile_id)
        if profile_row is None:
            continue
        existing = (
            await session.execute(
                select(TaskAgentPermission).where(
                    TaskAgentPermission.task_id == task_id,
                    TaskAgentPermission.agent_profile_id == profile_id,
                )
            )
        ).scalar_one_or_none()
        if existing is None:
            session.add(
                TaskAgentPermission(
                    task_id=task_id,
                    agent_profile_id=profile_id,
                    provider=profile_row.backend,
                    permission_mode=DEFAULT_PERMISSION_MODE,
                )
            )


async def list_task_agent_permissions(
    session: AsyncSession, task_id: str
) -> list[TaskAgentPermission]:
    return list(
        (
            await session.execute(
                select(TaskAgentPermission)
                .where(TaskAgentPermission.task_id == task_id)
                .order_by(TaskAgentPermission.agent_profile_id)
            )
        ).scalars()
    )
