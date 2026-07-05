"""Agent profile + session repository."""

from __future__ import annotations

import json
from typing import Sequence

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_panel.db.models import AgentProfile, AgentSession


class AgentRepo:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def upsert_profile(
        self,
        *,
        id: str,
        display_name: str,
        role: str,
        backend: str = "claude-code",
        backend_config: dict | None = None,
        capabilities: list[str] | None = None,
        git_user_name: str,
        git_user_email: str,
        system_prompt: str = "",
        is_builtin: bool = False,
        is_active: bool = True,
        avatar_emoji: str | None = None,
        color: str | None = None,
        description: str | None = None,
    ) -> AgentProfile:
        existing = await self.session.get(AgentProfile, id)
        if existing:
            existing.display_name = display_name
            existing.role = role
            existing.backend = backend
            existing.backend_config_json = json.dumps(backend_config or {})
            existing.capabilities_json = json.dumps(capabilities or [])
            existing.git_user_name = git_user_name
            existing.git_user_email = git_user_email
            existing.system_prompt = system_prompt
            existing.is_builtin = is_builtin
            existing.is_active = is_active
            existing.avatar_emoji = avatar_emoji
            existing.color = color
            existing.description = description
            from agent_panel.db.models import _utcnow

            existing.updated_at = _utcnow()
            await self.session.flush()
            return existing

        profile = AgentProfile(
            id=id,
            display_name=display_name,
            role=role,
            backend=backend,
            backend_config_json=json.dumps(backend_config or {}),
            capabilities_json=json.dumps(capabilities or []),
            git_user_name=git_user_name,
            git_user_email=git_user_email,
            system_prompt=system_prompt,
            is_builtin=is_builtin,
            is_active=is_active,
            avatar_emoji=avatar_emoji,
            color=color,
            description=description,
        )
        self.session.add(profile)
        await self.session.flush()
        return profile

    async def get_profile(self, profile_id: str) -> AgentProfile | None:
        return await self.session.get(AgentProfile, profile_id)

    async def list_profiles(
        self,
        *,
        role: str | None = None,
        builtin_only: bool = False,
        include_inactive: bool = False,
    ) -> Sequence[AgentProfile]:
        stmt = select(AgentProfile).order_by(AgentProfile.is_builtin.desc(), AgentProfile.id)
        if not include_inactive:
            stmt = stmt.where(AgentProfile.is_active.is_(True))
        if role:
            stmt = stmt.where(AgentProfile.role == role)
        if builtin_only:
            stmt = stmt.where(AgentProfile.is_builtin.is_(True))
        result = await self.session.execute(stmt)
        return result.scalars().all()

    async def delete_profile(self, profile_id: str) -> bool:
        profile = await self.session.get(AgentProfile, profile_id)
        if profile and not profile.is_builtin:
            # Preserve control-plane history while making the profile unavailable.
            from agent_panel.db.models import AgentGroupMembership, _utcnow

            await self.session.execute(
                delete(AgentGroupMembership).where(
                    AgentGroupMembership.agent_profile_id == profile_id
                )
            )
            profile.is_active = False
            profile.updated_at = _utcnow()
            await self.session.flush()
            return True
        return False

    async def upsert_session(
        self,
        *,
        agent_profile_id: str,
        session_id: str,
        cwd: str,
        task_id: str | None = None,
        metadata: dict | None = None,
    ) -> AgentSession:
        existing = await self.session.execute(
            select(AgentSession).where(AgentSession.session_id == session_id)
        )
        sess = existing.scalar_one_or_none()
        if sess:
            from agent_panel.db.models import _utcnow

            sess.last_active_at = _utcnow()
            sess.is_active = True
            if task_id:
                sess.task_id = task_id
            await self.session.flush()
            return sess

        s = AgentSession(
            agent_profile_id=agent_profile_id,
            session_id=session_id,
            cwd=cwd,
            task_id=task_id,
            metadata_json=json.dumps(metadata or {}),
        )
        self.session.add(s)
        await self.session.flush()
        return s

    async def add_session_cost(
        self,
        session_id: str,
        *,
        cost_usd: float,
        input_tokens: int = 0,
        output_tokens: int = 0,
    ) -> None:
        from agent_panel.db.models import _utcnow

        sess = (
            await self.session.execute(
                select(AgentSession).where(AgentSession.session_id == session_id)
            )
        ).scalar_one_or_none()
        if sess:
            sess.total_cost_usd = (sess.total_cost_usd or 0.0) + cost_usd
            sess.total_input_tokens += input_tokens
            sess.total_output_tokens += output_tokens
            sess.last_active_at = _utcnow()
            await self.session.flush()
