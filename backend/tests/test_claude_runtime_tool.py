from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

from agent_panel.backends.claude_provider import ClaudeCodeProvider
from agent_panel.backends.types import (
    RuntimeTool,
    SessionCreateRequest,
    TurnExecutionContext,
    TurnRequest,
)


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


@pytest.mark.asyncio
async def test_claude_maps_runtime_tool_to_in_process_mcp(monkeypatch) -> None:
    calls = []

    class ResultMessage:
        def __init__(self):
            self.session_id = "sid"
            self.is_error = False
            self.errors = []
            self.subtype = "success"
            self.duration_ms = 1
            self.num_turns = 1
            self.total_cost_usd = 0
            self.usage = {}
            self.result = "done"

    class AssistantMessage:
        content = []

    class TextBlock:
        pass

    class ToolUseBlock:
        pass

    class ToolResultBlock:
        pass

    def tool(name, description, schema):
        def decorate(function):
            function.tool_name = name
            return function

        return decorate

    def create_sdk_mcp_server(name, version, tools):
        return {"name": name, "tools": tools}

    class Options:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    class Client:
        def __init__(self, options):
            self.options = options
            self.queries = 0

        async def connect(self):
            return None

        async def disconnect(self):
            return None

        async def query(self, prompt):
            self.queries += 1

        async def receive_response(self):
            if self.queries >= 1:
                server = self.options.kwargs["mcp_servers"]["editboard"]
                await server["tools"][0]({"state": "completed", "final": True, "summary": "done"})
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
        tool=tool,
        create_sdk_mcp_server=create_sdk_mcp_server,
    )
    monkeypatch.setitem(sys.modules, "claude_agent_sdk", sdk)

    async def handler(arguments, context):
        calls.append((arguments, context))
        return {"accepted": True, "response_id": "response-1"}

    runtime_tool = RuntimeTool(
        name="submit_turn_result",
        description="Submit",
        input_schema={"type": "object"},
        handler=handler,
    )
    provider = ClaudeCodeProvider()
    session = await provider.create_session(
        SessionCreateRequest(
            profile_id="writer",
            cwd=".",
            task_id="task-1",
            runtime_tools=(runtime_tool,),
        )
    )
    context = TurnExecutionContext(
        task_id="task-1",
        agent_run_id="run-1",
        wake_request_id="wake-1",
        session_binding_id="binding-1",
        profile_id="writer",
        state_version=1,
    )
    events = [
        event
        async for event in provider.run_turn(
            session,
            TurnRequest(
                prompt="work",
                runtime_tools=(runtime_tool,),
                execution_context=context,
            ),
        )
    ]

    assert calls[0][1] == context
    assert [event.type for event in events] == ["result_submitted", "completed"]
    assert events[0].data["accepted"] is True
