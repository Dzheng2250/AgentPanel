"""Claude Code backend - wraps claude-agent-sdk。"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from datetime import datetime
from pathlib import Path
from typing import Any

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    ResultMessage,
    SystemMessage,
    TextBlock,
    ThinkingBlock,
    ToolResultBlock,
    ToolUseBlock,
)

from agent_panel.backends.base import (
    AgentBackend,
    BackendEvent,
    BackendOptions,
    BackendResponse,
    SessionHandle,
    SessionInfo,
)

log = logging.getLogger(__name__)


def _now_iso() -> str:
    return datetime.utcnow().isoformat() + "Z"


def _convert_msg(msg: Any) -> list[BackendEvent]:
    """把 Claude SDK message 转换成 BackendEvent 列表。"""
    events: list[BackendEvent] = []

    if isinstance(msg, SystemMessage):
        # 初始化 / thinking_tokens / 等
        if msg.subtype == "thinking_tokens":
            events.append(BackendEvent(type="thinking", data=msg.data))
        return events

    if isinstance(msg, AssistantMessage):
        for block in msg.content:
            if isinstance(block, TextBlock):
                events.append(BackendEvent(type="text", data=block.text, ts=_now_iso()))
            elif isinstance(block, ThinkingBlock):
                events.append(BackendEvent(type="thinking", data=block.thinking))
            elif isinstance(block, ToolUseBlock):
                events.append(BackendEvent(type="tool_use", data={
                    "id": block.id, "name": block.name, "input": block.input,
                }))
            elif isinstance(block, ToolResultBlock):
                events.append(BackendEvent(type="tool_result", data={
                    "tool_use_id": block.tool_use_id,
                    "content": block.content,
                    "is_error": block.is_error,
                }))
        return events

    if isinstance(msg, ResultMessage):
        events.append(BackendEvent(type="result", data={
            "subtype": msg.subtype,
            "duration_ms": msg.duration_ms,
            "duration_api_ms": msg.duration_api_ms,
            "is_error": msg.is_error,
            "num_turns": msg.num_turns,
            "session_id": msg.session_id,
            "total_cost_usd": msg.total_cost_usd,
            "usage": msg.usage,
            "result": msg.result,
            "errors": msg.errors,
        }))
        return events

    return events


class ClaudeCodeBackend:
    """包装 claude-agent-sdk 的 backend 实现。"""

    name = "claude-code"

    async def start_session(
        self, *, profile_id: str, cwd: str, options: BackendOptions,
    ) -> SessionHandle:
        """建一个新 session（ClaudeSDKClient 实例）。"""
        claude_opts = ClaudeAgentOptions(
            cwd=cwd,
            system_prompt=options.system_prompt or "",
            tools=options.tools if options.tools else None,
            permission_mode=options.permission_mode,
            max_turns=options.max_turns,
            **options.extra,
        )
        client = ClaudeSDKClient(options=claude_opts)
        await client.connect()
        return SessionHandle(
            profile_id=profile_id,
            backend_name=self.name,
            native_handle=client,
            cwd=cwd,
        )

    async def stream(
        self, *, session: SessionHandle, prompt: str, options: BackendOptions,
    ) -> AsyncIterator[BackendEvent]:
        """流式 query。"""
        client: ClaudeSDKClient = session.native_handle
        await client.query(prompt)
        async for msg in client.receive_response():
            for ev in _convert_msg(msg):
                yield ev

    async def query(
        self, *, session: SessionHandle, prompt: str, options: BackendOptions,
    ) -> BackendResponse:
        """一次性 query（聚合 stream 结果）。"""
        text_parts: list[str] = []
        thinking_parts: list[str] = []
        cost = 0.0
        duration = 0
        session_id = ""
        is_error = False
        error = None

        async for ev in self.stream(session=session, prompt=prompt, options=options):
            if ev.type == "text" and ev.data:
                text_parts.append(ev.data)
            elif ev.type == "thinking" and ev.data:
                thinking_parts.append(str(ev.data))
            elif ev.type == "result":
                d = ev.data or {}
                cost = d.get("total_cost_usd") or 0.0
                duration = d.get("duration_ms") or 0
                session_id = d.get("session_id") or ""
                is_error = d.get("is_error") or False
                if d.get("errors"):
                    error = "; ".join(d["errors"])

        return BackendResponse(
            text="\n".join(text_parts),
            thinking="\n".join(thinking_parts) if thinking_parts else None,
            cost_usd=float(cost),
            duration_ms=int(duration),
            session_id=session_id,
            is_error=is_error,
            error=error,
        )

    async def resume(
        self, *, session_id: str, cwd: str, prompt: str, options: BackendOptions,
    ) -> AsyncIterator[BackendEvent]:
        """resume 已有 session（旁观历史 + 新 prompt）。"""
        # 用 SDK 的 query + ClaudeAgentOptions(resume=...)
        claude_opts = ClaudeAgentOptions(
            cwd=cwd,
            resume=session_id,
            system_prompt=options.system_prompt or "",
            tools=options.tools if options.tools else None,
            permission_mode=options.permission_mode,
            max_turns=options.max_turns,
            **options.extra,
        )
        client = ClaudeSDKClient(options=claude_opts)
        await client.connect()
        try:
            await client.query(prompt)
            async for msg in client.receive_response():
                for ev in _convert_msg(msg):
                    yield ev
        finally:
            await client.disconnect()

    async def interrupt(self, session: SessionHandle) -> None:
        client: ClaudeSDKClient = session.native_handle
        try:
            await client.interrupt()
        except Exception as e:
            log.warning(f"interrupt failed: {e}")

    async def list_sessions(self, cwd: str) -> list[SessionInfo]:
        # 扫描 ~/.claude/projects/<hash>/ 找 .jsonl 文件
        from agent_panel.backends.base import SessionInfo

        # project-key hash = cwd 的归一化形式
        # 实际 Claude Code 内部 hash 算法略复杂，这里简单按目录名匹配
        projects_dir = Path.home() / ".claude" / "projects"
        if not projects_dir.exists():
            return []

        # 把 cwd 简化成盘符 + 路径分隔符替换成 -
        norm = cwd.replace("\\", "-").replace("/", "-").replace(":", "")
        candidates = list(projects_dir.glob(f"*{norm}*"))

        results: list[SessionInfo] = []
        for proj_dir in candidates:
            if not proj_dir.is_dir():
                continue
            for jsonl in proj_dir.glob("*.jsonl"):
                try:
                    stat = jsonl.stat()
                    results.append(SessionInfo(
                        session_id=jsonl.stem,
                        cwd=cwd,
                        created_at=datetime.fromtimestamp(stat.st_ctime).isoformat() + "Z",
                        last_active_at=datetime.fromtimestamp(stat.st_mtime).isoformat() + "Z",
                    ))
                except Exception:
                    continue
        return results

    async def shutdown(self, session: SessionHandle) -> None:
        client: ClaudeSDKClient = session.native_handle
        try:
            await client.disconnect()
        except Exception as e:
            log.warning(f"shutdown failed: {e}")
        finally:
            session.native_handle = None