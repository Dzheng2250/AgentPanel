"""Agent group + membership repository."""

from __future__ import annotations

from typing import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_panel.db.models import AgentGroup, AgentGroupMembership, AgentProfile


class GroupRepo:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def upsert_group(
        self,
        *,
        id: str,
        name: str,
        description: str = "",
        scenario: str,
        icon: str | None = None,
        is_builtin: bool = False,
    ) -> AgentGroup:
        existing = await self.session.get(AgentGroup, id)
        if existing:
            existing.name = name
            existing.description = description
            existing.scenario = scenario
            existing.icon = icon
            existing.is_builtin = is_builtin
            from agent_panel.db.models import _utcnow
            existing.updated_at = _utcnow()
            await self.session.flush()
            return existing

        g = AgentGroup(
            id=id,
            name=name,
            description=description,
            scenario=scenario,
            icon=icon,
            is_builtin=is_builtin,
        )
        self.session.add(g)
        await self.session.flush()
        return g

    async def get(self, group_id: str) -> AgentGroup | None:
        return await self.session.get(AgentGroup, group_id)

    async def list_groups(self) -> Sequence[AgentGroup]:
        result = await self.session.execute(
            select(AgentGroup).order_by(AgentGroup.is_builtin.desc(), AgentGroup.id)
        )
        return result.scalars().all()

    async def add_member(
        self, *, group_id: str, agent_profile_id: str, role_in_group: str = "member",
    ) -> AgentGroupMembership:
        existing = await self.session.get(AgentGroupMembership, (group_id, agent_profile_id))
        if existing:
            existing.role_in_group = role_in_group
            await self.session.flush()
            return existing

        m = AgentGroupMembership(
            group_id=group_id,
            agent_profile_id=agent_profile_id,
            role_in_group=role_in_group,
        )
        self.session.add(m)
        await self.session.flush()
        return m

    async def remove_member(self, group_id: str, agent_profile_id: str) -> bool:
        m = await self.session.get(AgentGroupMembership, (group_id, agent_profile_id))
        if m:
            await self.session.delete(m)
            await self.session.flush()
            return True
        return False

    async def delete_group(self, group_id: str, *, allow_builtin: bool = False) -> bool:
        """删除组。默认拒绝 builtin 组（需要 allow_builtin=True）。"""
        g = await self.session.get(AgentGroup, group_id)
        if g is None:
            return False
        if g.is_builtin and not allow_builtin:
            return False
        # memberships 由 FK cascade 自动清
        await self.session.delete(g)
        await self.session.flush()
        return True

    async def get_members(
        self, group_id: str,
    ) -> list[tuple[AgentGroupMembership, AgentProfile]]:
        stmt = (
            select(AgentGroupMembership, AgentProfile)
            .join(AgentProfile, AgentGroupMembership.agent_profile_id == AgentProfile.id)
            .where(AgentGroupMembership.group_id == group_id)
            .order_by(AgentGroupMembership.role_in_group)
        )
        result = await self.session.execute(stmt)
        return [(row[0], row[1]) for row in result.all()]

    async def get_groups_for_agent(
        self, agent_profile_id: str,
    ) -> Sequence[AgentGroupMembership]:
        stmt = select(AgentGroupMembership).where(
            AgentGroupMembership.agent_profile_id == agent_profile_id
        )
        result = await self.session.execute(stmt)
        return result.scalars().all()