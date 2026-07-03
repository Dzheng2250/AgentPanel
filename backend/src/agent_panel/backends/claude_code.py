"""Claude Code backend - pure SDK.

Each (role, workspace) has one long-lived session:
1. First use: SDK creates a new session, captures its session_id
2. Subsequent wake: SDK with `resume=<session_id>` continues the same session
3. session_id is persisted in our own DB (agent_sessions table)

Design notes:
- 全部走 SDK，不再 spawn CLI（CLI -p 创建的 session 在 v2.1.90+ 不进
  /resume 列表；SDK query 同样不进去，但好处是 SDK 是后端唯一接口）
- system_prompt 推荐用 preset+append dict（保留 Claude Code 工具能力）
- role 的人设在 start_session 时注入一次（preserved on the session），
  wake_with() 只传任务上下文，不再重发 system_prompt
"""

from __future__ import annotations

import logging
import os
import uuid
from collections.abc import AsyncIterator
from datetime import datetime

from sqlalchemy import select

from agent_panel.backends.base import (
    AgentBackend, BackendEvent, BackendOptions, BackendResponse,
    SessionHandle, SessionInfo,
)
from agent_panel.db.models import AgentSession
from agent_panel.db.session import SessionLocal

log = logging.getLogger(__name__)


def _now_iso() -> str:
    return datetime.utcnow().isoformat() + "Z"


def _build_sdk_system_prompt(value: str | dict) -> str | dict:
    """把 BackendOptions.system_prompt 适配成 SDK 接受的形式。

    - str: 原样传（替换默认）
    - dict: 原样传（preset+append，推荐）
    - "": 传 None（让 SDK 用默认）
    """
    if not value:
        return None  # type: ignore[return-value]
    return value


class ClaudeCodeBackend:
    """One long-lived session per (role, workspace), all via SDK."""

    name = "claude-code"

    async def start_session(
        self, *, profile_id, cwd, options, resume_session_id=None,
    ):
        from claude_agent_sdk import (
            AssistantMessage, ClaudeAgentOptions, ClaudeSDKClient,
            ResultMessage, TextBlock,
        )

        if not os.path.isdir(cwd):
            raise RuntimeError(f"cwd {cwd} not found")

        sid = resume_session_id or str(uuid.uuid4())
        sp = _build_sdk_system_prompt(options.system_prompt)

        # 第一次启动：必须真的 query 一次让 SDK 落地 jsonl + 拿到 session_id
        # resume 模式（已有 sid）就跳过这一步
        if not resume_session_id:
            opts = ClaudeAgentOptions(
                cwd=cwd, model="MiniMax-M3", max_turns=1,
                system_prompt=sp,  # type: ignore[arg-type]
            )
            client = ClaudeSDKClient(options=opts)
            try:
                await client.connect()
                await client.query("(session started)")
                async for msg in client.receive_response():
                    if isinstance(msg, ResultMessage):
                        sid = msg.session_id or sid
                        break
                    _ = msg  # noqa: F841 (consume stream)
            finally:
                try:
                    await client.disconnect()
                except Exception:
                    pass

        await self._persist_session(profile_id, cwd, sid)
        log.info(
            f"[start] {profile_id} session={sid[:8]}... at {cwd} (resumed={bool(resume_session_id)})"
        )
        return SessionHandle(
            profile_id=profile_id,
            backend_name=self.name,
            native_handle=sid,
            cwd=cwd,
        )

    async def _persist_session(self, profile_id, cwd, session_id):
        async with SessionLocal() as s:
            existing = (await s.execute(
                select(AgentSession).where(AgentSession.session_id == session_id)
            )).scalar_one_or_none()
            if not existing:
                s.add(AgentSession(
                    id=str(uuid.uuid4()),
                    agent_profile_id=profile_id,
                    session_id=session_id,
                    cwd=cwd,
                    is_active=True,
                    is_streaming=False,
                ))
                await s.commit()

    async def stream(self, *, session, prompt, options):
        from claude_agent_sdk import (
            AssistantMessage, ClaudeAgentOptions, ClaudeSDKClient,
            ResultMessage, TextBlock, ToolUseBlock, ToolResultBlock,
        )
        sid = session.native_handle
        cwd = session.cwd
        sp = _build_sdk_system_prompt(options.system_prompt)
        opts = ClaudeAgentOptions(
            cwd=cwd, resume=sid, model="MiniMax-M3", max_turns=1,
            system_prompt=sp,  # type: ignore[arg-type]
        )
        client = ClaudeSDKClient(options=opts)
        try:
            await client.connect()
            await client.query(prompt)
            async for msg in client.receive_response():
                if isinstance(msg, AssistantMessage):
                    for b in msg.content:
                        if isinstance(b, TextBlock):
                            yield BackendEvent(type="text", data=b.text, ts=_now_iso())
                        elif isinstance(b, ToolUseBlock):
                            yield BackendEvent(
                                type="tool_use",
                                data={"id": b.id, "name": b.name, "input": b.input},
                                ts=_now_iso(),
                            )
                        elif isinstance(b, ToolResultBlock):
                            yield BackendEvent(
                                type="tool_result",
                                data={
                                    "tool_use_id": b.tool_use_id,
                                    "content": b.content,
                                    "is_error": b.is_error,
                                },
                                ts=_now_iso(),
                            )
                elif isinstance(msg, ResultMessage):
                    yield BackendEvent(
                        type="result",
                        data={
                            "subtype": msg.subtype,
                            "duration_ms": msg.duration_ms,
                            "is_error": msg.is_error,
                            "num_turns": msg.num_turns,
                            "session_id": msg.session_id,
                            "total_cost_usd": msg.total_cost_usd,
                            "usage": msg.usage,
                            "result": msg.result,
                            "errors": msg.errors,
                        },
                        ts=_now_iso(),
                    )
        except Exception as e:
            log.exception(f"[stream] error: {e}")
            yield BackendEvent(
                type="result",
                data={"subtype": "error", "is_error": True, "errors": [str(e)]},
                ts=_now_iso(),
            )
        finally:
            try:
                await client.disconnect()
            except Exception:
                pass

    async def query(self, *, session, prompt, options):
        text_parts = []
        cost = 0.0
        is_error = False
        sid = ""
        async for ev in self.stream(session=session, prompt=prompt, options=options):
            if ev.type == "text" and ev.data:
                text_parts.append(ev.data)
            elif ev.type == "result":
                d = ev.data or {}
                cost = d.get("total_cost_usd") or 0.0
                is_error = d.get("is_error") or False
                sid = d.get("session_id") or session.native_handle
        return BackendResponse(
            text="\n".join(text_parts),
            cost_usd=float(cost),
            duration_ms=0,
            session_id=sid,
            is_error=is_error,
        )

    async def resume(self, *, session_id, cwd, prompt, options):
        sess = SessionHandle(
            profile_id="", backend_name=self.name,
            native_handle=session_id, cwd=cwd,
        )
        async for ev in self.stream(session=sess, prompt=prompt, options=options):
            yield ev

    async def interrupt(self, session):
        log.warning(
            f"[interrupt] not supported (session={session.native_handle[:8]}...)"
        )

    async def list_sessions(self, cwd):
        """List sessions by querying our own DB. Do not read Claude's private data."""
        async with SessionLocal() as s:
            rows = (await s.execute(
                select(AgentSession).where(AgentSession.cwd == cwd)
            )).scalars().all()
        return [
            SessionInfo(session_id=r.session_id, cwd=r.cwd, file_size=None)
            for r in rows
        ]

    async def shutdown(self, session):
        pass
