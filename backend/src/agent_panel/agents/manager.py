"""AgentManager - 所有 agent 实例的生命周期管理。"""

from __future__ import annotations

import logging

from agent_panel.agents.architect import ArchitectAgent
from agent_panel.agents.base import Agent
from agent_panel.agents.coordinator import CoordinatorAgent
from agent_panel.agents.reviewer import ReviewerAgent
from agent_panel.agents.writer import WriterAgent
from agent_panel.backends import AgentRuntimeService, available_backends, get_provider
from agent_panel.db.models import AgentProfile
from agent_panel.db.repo import AgentRepo
from agent_panel.db.session import SessionLocal
from agent_panel.prompts.loader import PromptLoader

log = logging.getLogger(__name__)


class AgentManager:
    """维护 profile_id -> Agent 实例的映射。"""

    def __init__(self, prompt_loader: PromptLoader, default_backend: str = "claude-code"):
        self.loader = prompt_loader
        self.default_backend = default_backend
        self._agents: dict[str, Agent] = {}
        self._runtimes: dict[str, AgentRuntimeService] = {}
        self._event_writer = None
        self._repo_getter = None

    def attach_event_writer(self, writer) -> None:
        self._event_writer = writer

    def attach_repo_getter(self, getter) -> None:
        self._repo_getter = getter

    def available_backends(self) -> list[str]:
        return available_backends()

    async def get_or_create_agent(self, profile_id: str) -> Agent:
        if profile_id in self._agents:
            return self._agents[profile_id]

        profile = await self._load_profile(profile_id)
        if profile is None:
            raise KeyError(f"profile not found: {profile_id}")

        backend_name = profile.backend if profile.backend != "null" else self.default_backend
        if backend_name not in self._runtimes:
            self._runtimes[backend_name] = AgentRuntimeService(get_provider(backend_name))

        runtime = self._runtimes[backend_name]
        agent = self._make_agent(profile, runtime)
        if self._event_writer:
            agent.attach_event_writer(self._event_writer)
        if self._repo_getter:
            agent.attach_repo_getter(self._repo_getter)
        self._agents[profile_id] = agent
        return agent

    def _make_agent(self, profile: AgentProfile, runtime: AgentRuntimeService) -> Agent:
        if profile.id == "coordinator":
            return CoordinatorAgent(profile=profile, runtime=runtime, prompt_loader=self.loader)
        if profile.role == "writer":
            return WriterAgent(profile=profile, runtime=runtime, prompt_loader=self.loader)
        if profile.role == "reviewer":
            return ReviewerAgent(profile=profile, runtime=runtime, prompt_loader=self.loader)
        if profile.role in ("planner", "facilitator"):
            return ArchitectAgent(profile=profile, runtime=runtime, prompt_loader=self.loader)
        # default / custom
        return Agent(profile=profile, runtime=runtime, prompt_loader=self.loader)

    async def _load_profile(self, profile_id: str) -> AgentProfile | None:
        async with SessionLocal() as s:
            return await AgentRepo(s).get_profile(profile_id)

    def get(self, profile_id: str) -> Agent | None:
        return self._agents.get(profile_id)

    def all(self) -> list[Agent]:
        return list(self._agents.values())

    async def shutdown_all(self) -> None:
        log.info(f"shutting down {len(self._agents)} agents")
        for agent in self._agents.values():
            try:
                await agent.shutdown()
            except Exception as e:
                log.warning(f"agent {agent.profile.id} shutdown error: {e}")
        self._agents.clear()
        self._runtimes.clear()
