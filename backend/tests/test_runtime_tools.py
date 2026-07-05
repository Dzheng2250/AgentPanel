from __future__ import annotations

import pytest

from agent_panel.backends.types import RuntimeTool, TurnExecutionContext


@pytest.mark.asyncio
async def test_runtime_tool_receives_trusted_execution_context() -> None:
    seen = {}

    async def handler(arguments, context):
        seen["arguments"] = arguments
        seen["context"] = context
        return {"accepted": True}

    tool = RuntimeTool(
        name="submit_turn_result",
        description="Submit",
        input_schema={"type": "object"},
        handler=handler,
    )
    context = TurnExecutionContext(
        task_id="task-1",
        agent_run_id="run-1",
        wake_request_id="wake-1",
        session_binding_id="binding-1",
        profile_id="writer",
        state_version=3,
    )

    result = await tool.handler({"summary": "done"}, context)

    assert result == {"accepted": True}
    assert seen["context"].wake_request_id == "wake-1"
    assert "task_id" not in seen["arguments"]
