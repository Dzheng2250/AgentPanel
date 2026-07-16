"""Context snapshot construction for A2A control-plane wake requests."""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_panel.control_plane.constants import COORDINATOR_PROFILE_ID
from agent_panel.control_plane.policy import COLLAB_BRIEF_MAX_CHARS, COORDINATOR_HISTORY_LIMIT
from agent_panel.control_plane.prompts import COORDINATOR_ROUTING_POLICY, WORKER_ROUTING_POLICY
from agent_panel.db.control_plane_models import A2AMessage, TaskWorkflow
from agent_panel.db.models import AgentGroupMembership, AgentProfile, Task


def route_envelope(route_message: A2AMessage) -> dict[str, str | None]:
    return {
        "message_id": route_message.id,
        "conversation_id": route_message.conversation_id,
        "kind": route_message.kind,
        "logical_from_id": route_message.logical_from_id,
        "logical_to_id": route_message.logical_to_id,
        "return_to_profile_id": route_message.return_to_profile_id,
        "in_reply_to_id": route_message.in_reply_to_id,
        "content": route_message.content,
    }


async def build_conversation_history(
    session: AsyncSession,
    conversation_id: str,
    *,
    exclude_message_id: str | None = None,
) -> list[dict[str, str]]:
    filters = [A2AMessage.conversation_id == conversation_id]
    if exclude_message_id is not None:
        filters.append(A2AMessage.id != exclude_message_id)
    rows = (
        (
            await session.execute(
                select(A2AMessage)
                .where(*filters)
                .order_by(A2AMessage.created_at.desc())
                .limit(COORDINATOR_HISTORY_LIMIT)
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            "message_id": item.id,
            "kind": item.kind,
            "logical_from_id": item.logical_from_id,
            "logical_to_id": item.logical_to_id,
            "content": item.content,
        }
        for item in reversed(rows)
    ]


async def build_group_roster(session: AsyncSession, group_id: str | None) -> list[dict]:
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
            "collaboration_brief": profile.description
            or profile.system_prompt[:COLLAB_BRIEF_MAX_CHARS],
        }
        for profile, role_in_group in rows
    ]
    if not any(member["profile_id"] == COORDINATOR_PROFILE_ID for member in roster):
        coordinator = await session.get(AgentProfile, COORDINATOR_PROFILE_ID)
        if coordinator is not None and coordinator.is_active:
            roster.append(
                {
                    "profile_id": coordinator.id,
                    "display_name": coordinator.display_name,
                    "role": coordinator.role,
                    "role_in_group": "coordinator",
                    "capabilities": json.loads(coordinator.capabilities_json or "[]"),
                    "collaboration_brief": coordinator.description
                    or coordinator.system_prompt[:COLLAB_BRIEF_MAX_CHARS],
                }
            )
    return roster


async def build_snapshot_content(
    session: AsyncSession,
    *,
    task: Task,
    workflow: TaskWorkflow,
    route_message: A2AMessage,
    objective: str,
    is_coordinator: bool,
) -> dict[str, Any]:
    task_context = (
        {"id": task.id, "title": task.title, "description": task.description}
        if is_coordinator
        else {"id": task.id, "title": task.title}
    )
    content: dict[str, Any] = {
        "contract_version": "2.1",
        "task": task_context,
        "objective": objective,
        "inbound_message": route_envelope(route_message),
        "workflow": {
            "status": workflow.status,
            "phase": workflow.phase,
            "state_version": workflow.state_version,
        },
        "collaboration": {
            "routing_policy": COORDINATOR_ROUTING_POLICY
            if is_coordinator
            else WORKER_ROUTING_POLICY,
        },
    }
    if is_coordinator:
        content["conversation_history"] = await build_conversation_history(
            session,
            route_message.conversation_id,
            exclude_message_id=route_message.id,
        )
        content["collaboration"]["members"] = await build_group_roster(session, task.group_id)
    return content


__all__ = [
    "build_context_snapshot_content",
    "build_conversation_history",
    "build_group_roster",
    "build_snapshot_content",
    "route_envelope",
]

# Backward-compatible export name for callers that want the explicit context term.
build_context_snapshot_content = build_snapshot_content
