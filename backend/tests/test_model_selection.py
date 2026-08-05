from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from agent_panel.backends import (
    ProviderCapabilities,
    ProviderModel,
    ProviderModelCatalog,
    SessionCreateRequest,
    TurnRequest,
)
from agent_panel.backends.claude_provider import ClaudeCodeProvider
from agent_panel.control_plane.models import TaskAgentModelService
from agent_panel.db.models import (
    AgentGroup,
    AgentGroupMembership,
    AgentProfile,
    Base,
    Task,
)


@pytest.mark.asyncio
async def test_claude_model_catalog_uses_only_models_and_caches(monkeypatch) -> None:
    connections = 0

    class Options:
        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)

    class Client:
        def __init__(self, options):
            self.options = options

        async def connect(self):
            nonlocal connections
            connections += 1

        async def disconnect(self):
            return None

        async def get_server_info(self):
            return {
                "models": [
                    {
                        "value": "default",
                        "displayName": "Default",
                        "description": "Local default",
                    },
                    {
                        "value": "sonnet",
                        "displayName": "Gateway Sonnet",
                        "supportsEffort": True,
                        "supportedEffortLevels": ["low", "high"],
                    },
                ],
                "account": {"tokenSource": "must-not-leak"},
                "commands": [{"name": "must-not-leak"}],
            }

    monkeypatch.setitem(
        sys.modules,
        "claude_agent_sdk",
        SimpleNamespace(ClaudeAgentOptions=Options, ClaudeSDKClient=Client),
    )
    provider = ClaudeCodeProvider()

    first = await provider.list_models()
    second = await provider.list_models()

    assert connections == 1
    assert first == second
    assert [item.id for item in first.models] == ["default", "sonnet"]
    assert first.models[1].capabilities["supported_effort_levels"] == ["low", "high"]
    assert not hasattr(first, "account")


@pytest.mark.asyncio
async def test_claude_switches_model_on_same_cached_session(monkeypatch) -> None:
    clients = []
    selected_models = []

    class Options:
        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)

    class AssistantMessage:
        content = []
        model = "gateway-opus"

    class ResultMessage:
        session_id = "sid"
        is_error = False
        errors = []
        subtype = "success"
        duration_ms = 1
        num_turns = 1
        total_cost_usd = 0
        usage = {}
        model_usage = {"gateway-opus": {}}
        result = "done"

    class TextBlock:
        pass

    class ToolUseBlock:
        pass

    class ToolResultBlock:
        pass

    class Client:
        def __init__(self, options):
            self.options = options
            clients.append(self)

        async def connect(self):
            return None

        async def disconnect(self):
            return None

        async def set_model(self, model):
            selected_models.append(model)

        async def query(self, prompt):
            return None

        async def receive_response(self):
            yield AssistantMessage()
            yield ResultMessage()

    monkeypatch.setitem(
        sys.modules,
        "claude_agent_sdk",
        SimpleNamespace(
            AssistantMessage=AssistantMessage,
            ClaudeAgentOptions=Options,
            ClaudeSDKClient=Client,
            PermissionResultAllow=lambda: None,
            PermissionResultDeny=lambda **kwargs: None,
            ResultMessage=ResultMessage,
            TextBlock=TextBlock,
            ToolUseBlock=ToolUseBlock,
            ToolResultBlock=ToolResultBlock,
        ),
    )
    provider = ClaudeCodeProvider()
    session = await provider.create_session(
        SessionCreateRequest(
            profile_id="writer",
            cwd="D:/workspace",
            task_id="task-1",
            model_id="sonnet",
        )
    )

    events = [
        event
        async for event in provider.run_turn(
            session,
            TurnRequest(prompt="continue", model_id="opus"),
        )
    ]

    assert len(clients) == 1
    assert selected_models == ["opus"]
    assert session.metadata["model_id"] == "sonnet"
    assert [event.type for event in events] == ["model_observed", "completed"]
    assert events[0].data == {"model_id": "gateway-opus"}


class FakeCatalogProvider:
    name = "claude-code"

    def capabilities(self):
        return ProviderCapabilities(model_catalog=True, model_selection=True)

    async def list_models(self, *, force_refresh=False):
        return ProviderModelCatalog(
            provider=self.name,
            models=(
                ProviderModel("default", "Default", is_default=True),
                ProviderModel("sonnet", "Sonnet"),
            ),
            fetched_at="2026-07-27T00:00:00Z",
        )


@pytest.mark.asyncio
async def test_task_agent_model_is_scoped_and_catalog_validated(monkeypatch) -> None:
    monkeypatch.delenv("EDITBOARD_DEFAULT_MODEL", raising=False)
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session, session.begin():
        session.add(AgentGroup(id="group-1", name="Group", scenario="test"))
        session.add_all(
            [
                AgentProfile(
                    id="coordinator",
                    display_name="Coordinator",
                    role="coordinator",
                    backend="claude-code",
                    git_user_name="Coordinator",
                    git_user_email="coordinator@example.test",
                ),
                AgentProfile(
                    id="writer",
                    display_name="Writer",
                    role="writer",
                    backend="claude-code",
                    git_user_name="Writer",
                    git_user_email="writer@example.test",
                ),
            ]
        )
        session.add(AgentGroupMembership(group_id="group-1", agent_profile_id="writer"))
        session.add(
            Task(
                id="task-1",
                title="Task",
                description="Test",
                workspace_path=".",
                group_id="group-1",
            )
        )

    service = TaskAgentModelService(factory)
    service._providers["claude-code"] = FakeCatalogProvider()  # type: ignore[assignment]
    rows = await service.ensure_task_models("task-1")
    assert {row.agent_profile_id for row in rows} == {"coordinator", "writer"}
    assert {row.model_id for row in rows} == {"default"}

    updated = await service.set_model_id("task-1", "writer", "sonnet")
    assert updated.model_id == "sonnet"
    assert await service.get_model_id("task-1", "writer") == "sonnet"
    with pytest.raises(ValueError, match="current claude-code catalog"):
        await service.set_model_id("task-1", "writer", "not-listed")
    await engine.dispose()
