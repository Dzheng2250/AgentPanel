"""Claude Code backend —— 继承 BaseBackend。

只实现 Claude Agent SDK 特定的：
- `_bootstrap_query`：跑一次 query 拿 SDK 真 sid
- `_stream_query`：resume session + 发 prompt + 解析 SDK 消息

其它（start_session 拼 system_prompt / 持久化 / list_sessions / query / resume）
全部在 BaseBackend 里。
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator

from agent_panel.backends.base import (
    BackendEvent, BaseBackend, now_iso,
)

log = logging.getLogger(__name__)


class ClaudeCodeBackend(BaseBackend):
    """Claude Code SDK backend。"""

    name = "claude-code"

    # ---------- BaseBackend 要求实现的两个方法 ----------

    async def _bootstrap_query(
        self, *, cwd: str, system_prompt: str | dict,
    ) -> str | None:
        """跑一次 query（启动 session），返回 SDK 真实 sid。

        启动信息（时间/角色/workspace）已经在 system_prompt 里了，
        所以 user message 只发一个空格（让 SDK 走完一轮并生成 jsonl）。
        """
        from claude_agent_sdk import (
            ClaudeAgentOptions, ClaudeSDKClient, ResultMessage,
        )

        opts = ClaudeAgentOptions(
            cwd=cwd, model="MiniMax-M3", max_turns=1,
            system_prompt=system_prompt,  # type: ignore[arg-type]
        )
        client = ClaudeSDKClient(options=opts)
        sdk_sid: str | None = None
        try:
            await client.connect()
            # 启动信息已在 system_prompt → user message 留空（不污染 history）
            await client.query(" ")
            async for msg in client.receive_response():
                if isinstance(msg, ResultMessage):
                    sdk_sid = msg.session_id
                    break
        finally:
            try:
                await client.disconnect()
            except Exception:
                pass
        return sdk_sid

    async def _stream_query(
        self, *, sid: str, cwd: str, prompt: str,
    ) -> AsyncIterator[BackendEvent]:
        """resume session + 发 prompt，yield BackendEvent。

        resume 时 system_prompt 传 None —— 让 SDK 用 session 启动时
        锁定的 system_prompt（不要再重发）。
        """
        from claude_agent_sdk import (
            AssistantMessage, ClaudeAgentOptions, ClaudeSDKClient,
            ResultMessage, TextBlock, ToolUseBlock, ToolResultBlock,
        )

        opts = ClaudeAgentOptions(
            cwd=cwd, resume=sid, model="MiniMax-M3", max_turns=1,
            system_prompt=None,  # 沿用 session 自身锁定的
        )
        client = ClaudeSDKClient(options=opts)
        try:
            await client.connect()
            await client.query(prompt)
            async for msg in client.receive_response():
                if isinstance(msg, AssistantMessage):
                    for b in msg.content:
                        if isinstance(b, TextBlock):
                            yield BackendEvent(type="text", data=b.text, ts=now_iso())
                        elif isinstance(b, ToolUseBlock):
                            yield BackendEvent(
                                type="tool_use",
                                data={"id": b.id, "name": b.name, "input": b.input},
                                ts=now_iso(),
                            )
                        elif isinstance(b, ToolResultBlock):
                            yield BackendEvent(
                                type="tool_result",
                                data={
                                    "tool_use_id": b.tool_use_id,
                                    "content": b.content,
                                    "is_error": b.is_error,
                                },
                                ts=now_iso(),
                            )
                elif isinstance(msg, ResultMessage):
                    yield BackendEvent(
                        type="result",
                        data={
                            "subtype": msg.subtype,
                            "duration_ms": msg.duration_ms,
                            "is_error": msg.is_error,
                            "num_turns": msg.num_turns,
                            "session_id": msg.session_id or sid,
                            "total_cost_usd": msg.total_cost_usd,
                            "usage": msg.usage,
                            "result": msg.result,
                            "errors": msg.errors,
                        },
                        ts=now_iso(),
                    )
        finally:
            try:
                await client.disconnect()
            except Exception:
                pass
