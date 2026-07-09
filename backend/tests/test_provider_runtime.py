from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

from agent_panel.backends import (
    AgentRuntimeService,
    PermissionPolicy,
    ProviderCapabilities,
    ProviderError,
    ProviderSessionRef,
    RuntimeEvent,
    RuntimeTool,
    SessionCreateRequest,
    TurnExecutionContext,
    TurnRequest,
    available_backends,
    get_provider,
    register_builtin_backends,
)
from agent_panel.backends.claude_provider import ClaudeCodeProvider


class PermissionResultAllow:
    def __init__(self, behavior="allow", updated_input=None, updated_permissions=None):
        self.behavior = behavior
        self.updated_input = updated_input
        self.updated_permissions = updated_permissions


class PermissionResultDeny:
    def __init__(self, behavior="deny", message="", interrupt=False):
        self.behavior = behavior
        self.message = message
        self.interrupt = interrupt


class FakeProvider:
    name = "fake"

    def __init__(self):
        self.created = 0
        self.restored = 0

    def capabilities(self):
        return ProviderCapabilities()

    async def health_check(self):
        return True

    async def create_session(self, request):
        self.created += 1
        return ProviderSessionRef("fake", "sid-new", request.profile_id, request.cwd)

    async def restore_session(self, session):
        self.restored += 1
        return session

    async def run_turn(self, session, request):
        yield RuntimeEvent("text_delta", "hello")
        yield RuntimeEvent("completed", {"total_cost_usd": 0.2, "duration_ms": 10})

    async def cancel_turn(self, session):
        return None

    async def close_session(self, session):
        return None


class ScalarResult:
    def __init__(self, value):
        self.value = value

    def scalar_one_or_none(self):
        return self.value


class FakeDbSession:
    def __init__(self, existing=None):
        self.existing = existing
        self.added = []
        self.commits = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    async def execute(self, statement):
        return ScalarResult(self.existing)

    def add(self, row):
        self.added.append(row)

    async def commit(self):
        self.commits += 1

    async def flush(self):
        return None


@pytest.mark.asyncio
async def test_runtime_creates_persists_and_aggregates(monkeypatch):
    provider = FakeProvider()
    runtime = AgentRuntimeService(provider)
    sessions = [FakeDbSession(), FakeDbSession()]
    monkeypatch.setattr(
        "agent_panel.backends.runtime.SessionLocal",
        lambda: sessions.pop(0),
    )

    ref, resumed = await runtime.open_session(
        SessionCreateRequest(profile_id="writer", cwd="D:/workspace", task_id="T-1"),
    )
    response = await runtime.run_turn_complete(ref, TurnRequest(prompt="work"))

    assert resumed is False
    assert provider.created == 1
    assert response.text == "hello"
    assert response.cost_usd == 0.2


@pytest.mark.asyncio
async def test_runtime_restores_existing_session(monkeypatch):
    provider = FakeProvider()
    runtime = AgentRuntimeService(provider)
    # Row must carry task_id so the (profile_id, task_id, is_active=TRUE)
    # lookup finds it. Tests the v0.4.x task-bound semantics.
    row = SimpleNamespace(
        session_id="sid-old",
        metadata_json="{}",
        cwd="D:/workspace",
        task_id="T-1",
    )
    monkeypatch.setattr(
        "agent_panel.backends.runtime.SessionLocal",
        lambda: FakeDbSession(existing=row),
    )

    ref, resumed = await runtime.open_session(
        SessionCreateRequest(profile_id="writer", cwd="D:/workspace", task_id="T-1"),
    )

    assert resumed is True
    assert ref.external_id == "sid-old"
    assert provider.restored == 1
    assert provider.created == 0


def test_registry_only_advertises_implemented_provider():
    register_builtin_backends()
    assert available_backends() == ["claude-code"]
    assert get_provider("claude-code").name == "claude-code"
    with pytest.raises(ProviderError, match="not implemented"):
        get_provider("codex")


@pytest.mark.asyncio
async def test_claude_provider_bootstrap_resume_and_events(monkeypatch):
    seen_options = []
    rename_attempts = []

    class Options:
        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)
            seen_options.append(kwargs)

    class ResultMessage:
        def __init__(self, session_id="claude-sid", is_error=False):
            self.session_id = session_id
            self.is_error = is_error
            self.errors = []
            self.subtype = "success"
            self.duration_ms = 12
            self.num_turns = 1
            self.total_cost_usd = 0.1
            self.usage = {"output_tokens": 3}
            self.result = "done"

    class TextBlock:
        def __init__(self, text):
            self.text = text

    class ToolUseBlock:
        pass

    class ToolResultBlock:
        pass

    class AssistantMessage:
        def __init__(self, content):
            self.content = content

    class Client:
        def __init__(self, options):
            self.options = options

        async def connect(self):
            return None

        async def disconnect(self):
            return None

        async def query(self, prompt):
            self.prompt = prompt

        async def receive_response(self):
            # v0.4.x: same client reused across bootstrap + run_turn, so
            # always yield both an assistant message and a ResultMessage.
            yield AssistantMessage([TextBlock("answer")])
            yield ResultMessage()

    def rename_session(session_id, title, directory=None):
        rename_attempts.append((session_id, title, directory))
        if len(rename_attempts) == 1:
            raise FileNotFoundError(session_id)

    sdk = SimpleNamespace(
        AssistantMessage=AssistantMessage,
        ClaudeAgentOptions=Options,
        ClaudeSDKClient=Client,
        PermissionResultAllow=PermissionResultAllow,
        PermissionResultDeny=PermissionResultDeny,
        ResultMessage=ResultMessage,
        rename_session=rename_session,
        TextBlock=TextBlock,
        ToolUseBlock=ToolUseBlock,
        ToolResultBlock=ToolResultBlock,
    )
    monkeypatch.setitem(sys.modules, "claude_agent_sdk", sdk)

    provider = ClaudeCodeProvider()
    ref = await provider.create_session(
        SessionCreateRequest(
            profile_id="writer",
            cwd="D:/workspace",
            task_id="T-1",
            session_title="EditBoard [writer:writer] task:T-1",
            system_instruction="role",
        )
    )
    events = [event async for event in provider.run_turn(ref, TurnRequest(prompt="next"))]

    assert seen_options[0]["session_id"] == ref.external_id
    assert ref.external_id != "claude-sid"
    assert provider.capabilities().session_titles is True
    assert ref.metadata["session_title"] == "EditBoard [writer:writer] task:T-1"
    assert rename_attempts == [
        (ref.external_id, "EditBoard [writer:writer] task:T-1", "D:/workspace"),
        (ref.external_id, "EditBoard [writer:writer] task:T-1", "D:/workspace"),
    ]
    # Session construction injects preset+append without consuming a model turn.
    assert seen_options[0]["system_prompt"]["preset"] == "claude_code"
    # v0.4.x fix: ClaudeSDKClient is cached per session, so run_turn reuses
    # the bootstrap client instead of constructing Options again. Only one
    # Options() call total per session lifecycle.
    assert len(seen_options) == 1, (
        f"expected cached client reuse (1 Options), got {len(seen_options)}"
    )
    assert [event.type for event in events] == [
        "text_delta",
        "usage",
        "completed",
    ]


@pytest.mark.asyncio
async def test_claude_provider_exposes_runtime_tools_as_mcp_without_restricting_native_tools(
    monkeypatch,
):
    seen_options = []

    class Options:
        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)
            seen_options.append(kwargs)

    class Client:
        def __init__(self, options):
            self.options = options

        async def connect(self):
            return None

        async def disconnect(self):
            return None

    def sdk_tool(name, description, input_schema):
        def decorate(fn):
            return SimpleNamespace(
                name=name,
                description=description,
                input_schema=input_schema,
                fn=fn,
            )

        return decorate

    def create_sdk_mcp_server(name, version, tools):
        return {"name": name, "version": version, "tools": tools}

    sdk = SimpleNamespace(
        ClaudeAgentOptions=Options,
        ClaudeSDKClient=Client,
        PermissionResultAllow=PermissionResultAllow,
        PermissionResultDeny=PermissionResultDeny,
        create_sdk_mcp_server=create_sdk_mcp_server,
        tool=sdk_tool,
    )
    monkeypatch.setitem(sys.modules, "claude_agent_sdk", sdk)

    async def handler(args, context):
        return {"accepted": True}

    runtime_tool = RuntimeTool(
        name="submit_turn_result",
        description="Submit one authoritative result.",
        input_schema={"type": "object"},
        handler=handler,
    )

    provider = ClaudeCodeProvider()
    await provider.create_session(
        SessionCreateRequest(
            profile_id="coordinator",
            cwd="D:/workspace",
            task_id="T-1",
            system_instruction="role",
            runtime_tools=(runtime_tool,),
        )
    )

    assert "tools" not in seen_options[0]
    assert "allowed_tools" not in seen_options[0]
    assert "disallowed_tools" not in seen_options[0]
    assert "editboard" in seen_options[0]["mcp_servers"]


@pytest.mark.asyncio
async def test_claude_provider_rebuilds_cached_client_when_runtime_tools_change(monkeypatch):
    seen_options = []
    disconnected = 0

    class Options:
        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)
            seen_options.append(kwargs)

    class ResultMessage:
        session_id = "sid"
        is_error = False
        errors = []
        subtype = "success"
        duration_ms = 1
        num_turns = 1
        total_cost_usd = 0
        usage = {}
        result = "done"

    class AssistantMessage:
        content = []

    class TextBlock:
        pass

    class ToolUseBlock:
        pass

    class ToolResultBlock:
        pass

    class Client:
        def __init__(self, options):
            self.options = options

        async def connect(self):
            return None

        async def disconnect(self):
            nonlocal disconnected
            disconnected += 1

        async def query(self, prompt):
            return None

        async def receive_response(self):
            yield ResultMessage()

    def sdk_tool(name, description, input_schema):
        def decorate(fn):
            return SimpleNamespace(name=name, fn=fn)

        return decorate

    def create_sdk_mcp_server(name, version, tools):
        return {"name": name, "version": version, "tools": tools}

    sdk = SimpleNamespace(
        AssistantMessage=AssistantMessage,
        ClaudeAgentOptions=Options,
        ClaudeSDKClient=Client,
        PermissionResultAllow=PermissionResultAllow,
        PermissionResultDeny=PermissionResultDeny,
        ResultMessage=ResultMessage,
        TextBlock=TextBlock,
        ToolUseBlock=ToolUseBlock,
        ToolResultBlock=ToolResultBlock,
        create_sdk_mcp_server=create_sdk_mcp_server,
        tool=sdk_tool,
    )
    monkeypatch.setitem(sys.modules, "claude_agent_sdk", sdk)

    async def handler(args, context):
        return {"accepted": True}

    runtime_tool = RuntimeTool(
        name="submit_turn_result",
        description="Submit one authoritative result.",
        input_schema={"type": "object"},
        handler=handler,
    )
    context = TurnExecutionContext(
        task_id="T-1",
        agent_run_id="run-1",
        wake_request_id="wake-1",
        session_binding_id="binding-1",
        profile_id="coordinator",
        state_version=1,
    )

    provider = ClaudeCodeProvider()
    ref = await provider.create_session(
        SessionCreateRequest(profile_id="coordinator", cwd="D:/workspace", task_id="T-1")
    )
    events = [
        event
        async for event in provider.run_turn(
            ref,
            TurnRequest(
                prompt="must submit",
                runtime_tools=(runtime_tool,),
                execution_context=context,
            ),
        )
    ]

    runtime_tool_with_new_schema = RuntimeTool(
        name="submit_turn_result",
        description="Submit one authoritative result.",
        input_schema={"type": "object", "properties": {"state": {"type": "string"}}},
        handler=handler,
    )
    events_after_schema_change = [
        event
        async for event in provider.run_turn(
            ref,
            TurnRequest(
                prompt="must submit after schema change",
                runtime_tools=(runtime_tool_with_new_schema,),
                execution_context=context,
            ),
        )
    ]
    assert len(seen_options) == 3
    assert disconnected == 2
    assert "tools" not in seen_options[0]
    assert seen_options[1]["resume"] == ref.external_id
    assert "tools" not in seen_options[1]
    assert "allowed_tools" not in seen_options[1]
    assert "disallowed_tools" not in seen_options[1]
    assert "editboard" in seen_options[1]["mcp_servers"]
    assert seen_options[2]["resume"] == ref.external_id
    assert "allowed_tools" not in seen_options[2]
    assert "tools" not in seen_options[2]
    assert "disallowed_tools" not in seen_options[2]
    assert [event.type for event in events] == ["completed"]
    assert [event.type for event in events_after_schema_change] == ["completed"]


@pytest.mark.asyncio
async def test_claude_rejects_unmapped_permission_policy():
    provider = ClaudeCodeProvider()
    with pytest.raises(ProviderError, match="Unsupported permission"):
        await provider.create_session(
            SessionCreateRequest(
                profile_id="writer",
                cwd=".",
                task_id="T-1",
                permission_policy=PermissionPolicy(mode="read_only"),
            )
        )


@pytest.mark.asyncio
async def test_claude_provider_passes_permission_mode_and_approval_callback(monkeypatch):
    seen_options = []
    approval_payloads = []
    approval_results = []

    class Options:
        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)
            seen_options.append(kwargs)

    class ResultMessage:
        session_id = "sid"
        is_error = False
        errors = []
        subtype = "success"
        duration_ms = 1
        num_turns = 1
        total_cost_usd = 0
        usage = {}
        result = "done"

    class AssistantMessage:
        content = []

    class TextBlock:
        pass

    class ToolUseBlock:
        pass

    class ToolResultBlock:
        pass

    class Client:
        def __init__(self, options):
            self.options = options

        async def connect(self):
            return None

        async def disconnect(self):
            return None

        async def set_permission_mode(self, mode):
            self.options.permission_mode = mode

        async def query(self, prompt):
            result = await self.options.can_use_tool(
                "Bash",
                {"command": "pytest -q"},
                SimpleNamespace(tool_use_id="tool-1", title="Run tests"),
            )
            approval_results.append(result)

        async def receive_response(self):
            yield ResultMessage()

    sdk = SimpleNamespace(
        AssistantMessage=AssistantMessage,
        ClaudeAgentOptions=Options,
        ClaudeSDKClient=Client,
        PermissionResultAllow=PermissionResultAllow,
        PermissionResultDeny=PermissionResultDeny,
        ResultMessage=ResultMessage,
        TextBlock=TextBlock,
        ToolUseBlock=ToolUseBlock,
        ToolResultBlock=ToolResultBlock,
        create_sdk_mcp_server=lambda name, version, tools: {"name": name, "tools": tools},
        tool=lambda name, description, input_schema: lambda fn: SimpleNamespace(name=name, fn=fn),
    )
    monkeypatch.setitem(sys.modules, "claude_agent_sdk", sdk)

    async def approve(payload):
        approval_payloads.append(payload)
        return {"decision": "allow", "reason": "test approved"}

    context = TurnExecutionContext(
        task_id="T-1",
        agent_run_id="run-1",
        wake_request_id="wake-1",
        session_binding_id="binding-1",
        profile_id="coordinator",
        state_version=1,
    )
    runtime_tool = RuntimeTool(
        name="submit_turn_result",
        description="Submit result",
        input_schema={"type": "object"},
        handler=lambda args, ctx: None,
    )
    policy = PermissionPolicy(
        provider_overrides={
            "claude_code_permission_mode": "plan",
            "tool_approval_handler": approve,
        }
    )

    provider = ClaudeCodeProvider()
    ref = await provider.create_session(
        SessionCreateRequest(
            profile_id="coordinator",
            cwd="D:/workspace",
            task_id="T-1",
            permission_policy=policy,
        )
    )
    events = [
        event
        async for event in provider.run_turn(
            ref,
            TurnRequest(
                prompt="run tests",
                permission_policy=policy,
                runtime_tools=(runtime_tool,),
                execution_context=context,
            ),
        )
    ]

    assert seen_options[0]["permission_mode"] == "plan"
    assert "allowed_tools" not in seen_options[0]
    assert "tools" not in seen_options[0]
    assert callable(seen_options[0]["can_use_tool"])
    assert approval_payloads[0]["tool_name"] == "Bash"
    assert approval_payloads[0]["execution_context"]["wake_request_id"] == "wake-1"
    assert approval_results[0].behavior == "allow"
    assert [event.type for event in events] == ["completed"]
