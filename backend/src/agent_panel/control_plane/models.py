"""Task-scoped model selection backed by provider model catalogs."""

from __future__ import annotations

import json
import os

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_panel.backends import AgentProvider, ProviderError, ProviderModelCatalog, get_provider
from agent_panel.control_plane.constants import COORDINATOR_PROFILE_ID
from agent_panel.db.control_plane_models import TaskAgentModel
from agent_panel.db.models import AgentGroupMembership, AgentProfile, Task, _utcnow


class TaskAgentModelService:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self.session_factory = session_factory
        self._providers: dict[str, AgentProvider] = {}

    def _provider(self, name: str) -> AgentProvider:
        provider = self._providers.get(name)
        if provider is None:
            provider = get_provider(name)
            self._providers[name] = provider
        return provider

    async def list_provider_models(
        self, provider: str, *, force_refresh: bool = False
    ) -> ProviderModelCatalog:
        adapter = self._provider(provider)
        if not adapter.capabilities().model_catalog:
            raise ProviderError(
                "unsupported_capability", f"Provider '{provider}' has no model catalog"
            )
        return await adapter.list_models(force_refresh=force_refresh)

    async def ensure_task_models(self, task_id: str) -> list[TaskAgentModel]:
        async with self.session_factory() as session, session.begin():
            await ensure_task_agent_models(session, task_id)
            return await list_task_agent_models(session, task_id)

    async def get_model_id(self, task_id: str, profile_id: str) -> str:
        async with self.session_factory() as session, session.begin():
            await ensure_task_agent_models(session, task_id)
            row = (
                await session.execute(
                    select(TaskAgentModel).where(
                        TaskAgentModel.task_id == task_id,
                        TaskAgentModel.agent_profile_id == profile_id,
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                raise LookupError("task model configuration not found")
            return row.model_id

    async def set_model_id(self, task_id: str, profile_id: str, model_id: str) -> TaskAgentModel:
        model_id = model_id.strip()
        if not model_id:
            raise ValueError("model_id is required")
        async with self.session_factory() as session:
            task = await session.get(Task, task_id)
            profile = await session.get(AgentProfile, profile_id)
            if task is None or profile is None:
                raise LookupError("task or profile not found")
            if not profile.is_active or not await _profile_belongs_to_task(
                session, task, profile_id
            ):
                raise PermissionError("profile is not an active task member")
            provider = profile.backend

        catalog = await self.list_provider_models(provider)
        if model_id not in {item.id for item in catalog.models}:
            raise ValueError(f"model_id is not in the current {provider} catalog: {model_id}")

        async with self.session_factory() as session, session.begin():
            await ensure_task_agent_models(session, task_id)
            row = (
                await session.execute(
                    select(TaskAgentModel).where(
                        TaskAgentModel.task_id == task_id,
                        TaskAgentModel.agent_profile_id == profile_id,
                    )
                )
            ).scalar_one()
            row.model_id = model_id
            row.updated_at = _utcnow()
            await session.flush()
            return row


async def _profile_belongs_to_task(session: AsyncSession, task: Task, profile_id: str) -> bool:
    if profile_id == COORDINATOR_PROFILE_ID:
        return True
    membership = await session.get(
        AgentGroupMembership,
        {"group_id": task.group_id, "agent_profile_id": profile_id},
    )
    return membership is not None


def _initial_model(profile: AgentProfile) -> str:
    try:
        configured = json.loads(profile.backend_config_json or "{}").get("model")
    except (TypeError, json.JSONDecodeError):
        configured = None
    return str(configured or os.getenv("EDITBOARD_DEFAULT_MODEL") or "default")


async def ensure_task_agent_models(session: AsyncSession, task_id: str) -> None:
    task = await session.get(Task, task_id)
    if task is None:
        raise LookupError("task not found")
    profiles = list(
        (
            await session.execute(
                select(AgentProfile)
                .outerjoin(
                    AgentGroupMembership,
                    AgentGroupMembership.agent_profile_id == AgentProfile.id,
                )
                .where(
                    AgentProfile.is_active.is_(True),
                    AgentProfile.id != "user",
                    (
                        (AgentProfile.id == COORDINATOR_PROFILE_ID)
                        | (AgentGroupMembership.group_id == task.group_id)
                    ),
                )
                .order_by(AgentProfile.id)
            )
        ).scalars()
    )
    seen: set[str] = set()
    for profile in profiles:
        if profile.id in seen:
            continue
        seen.add(profile.id)
        existing = (
            await session.execute(
                select(TaskAgentModel).where(
                    TaskAgentModel.task_id == task_id,
                    TaskAgentModel.agent_profile_id == profile.id,
                )
            )
        ).scalar_one_or_none()
        if existing is None:
            session.add(
                TaskAgentModel(
                    task_id=task_id,
                    agent_profile_id=profile.id,
                    provider=profile.backend,
                    model_id=_initial_model(profile),
                )
            )


async def list_task_agent_models(session: AsyncSession, task_id: str) -> list[TaskAgentModel]:
    return list(
        (
            await session.execute(
                select(TaskAgentModel)
                .where(TaskAgentModel.task_id == task_id)
                .order_by(TaskAgentModel.agent_profile_id)
            )
        ).scalars()
    )
