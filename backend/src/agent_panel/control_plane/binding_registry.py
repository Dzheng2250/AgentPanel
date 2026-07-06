"""SessionBinding registration helpers for task-scoped A2A members."""

from __future__ import annotations

from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_panel.control_plane.constants import COORDINATOR_PROFILE_ID, BindingState
from agent_panel.db.control_plane_models import SessionBinding
from agent_panel.db.models import AgentGroupMembership, AgentProfile, Task


async def seed_member_bindings(session: AsyncSession, task: Task) -> None:
    """Eagerly register sleeping bindings for every active non-system group member.

    Provider sessions remain lazy: this only makes the Control Plane aware of
    routable task members before the coordinator picks a target.
    """
    member_ids = (
        (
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
        )
        .scalars()
        .all()
    )

    for member_id in member_ids:
        if member_id == COORDINATOR_PROFILE_ID:
            continue
        profile = await session.get(AgentProfile, member_id)
        if profile is None:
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
                provider=profile.backend,
                cwd=task.workspace_path,
                status=BindingState.SLEEPING.value,
                external_session_id=None,
                metadata_json="{}",
            )
        )


__all__ = ["seed_member_bindings"]
