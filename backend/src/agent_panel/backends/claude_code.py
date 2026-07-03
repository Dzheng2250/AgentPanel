"""Claude Code backend - CLI bootstrap + SDK resume pattern.

Each (role, workspace) has one long-lived session:
1. First use: spawn `claude --session-id <uuid> --print hi` to create it
2. Subsequent wake: SDK with `resume=<uuid>` continues the same session
3. User can /resume this session in Claude Code UI to view full history

Verified working. See docs/PITFALLS.md A2.
"""

from __future__ import annotations

import asyncio
import logging
import re
import shutil
import subprocess
import uuid
from collections.abc import AsyncIterator
from datetime import datetime
from pathlib import Path

from sqlalchemy import select

from agent_panel.backends.base import (
    AgentBackend, BackendEvent, BackendOptions, BackendResponse,
    SessionHandle, SessionInfo,
)
from agent_panel.db.models import AgentSession
from agent_panel.db.session import SessionLocal

log = logging.getLogger(__name__)


def _find_claude_cli() -> str:
    found = shutil.which("claude")
    if found:
        return found
    candidates = [
        Path.home() / "AppData/Local/Microsoft/WinGet/Packages/Anthropic.ClaudeCode_Microsoft.Winget.Source_8wekyb3d8bbwe/claude.exe",
        Path.home() / ".claude/bin/claude",
        Path("/usr/local/bin/claude"),
    ]
    for c in candidates:
        if c.exists():
            return str(c)
    raise RuntimeError("claude CLI not found")


def _project_dir(cwd: str) -> Path:
    sanitized = re.sub(r"[^a-zA-Z0-9_-]", "-", cwd)
    return Path.home() / ".claude" / "projects" / sanitized


def _now_iso() -> str:
    return datetime.utcnow().isoformat() + "Z"


class ClaudeCodeBackend:
    """One long-lived session per (role, workspace)."""

    name = "claude-code"

    async def start_session(
        self, *, profile_id, cwd, options, resume_session_id=None,
    ):
        if not resume_session_id:
            resume_session_id = await self._bootstrap_session(
                profile_id, cwd, options,
            )
            if not resume_session_id:
                raise RuntimeError(
                    f"failed to bootstrap session for {profile_id}@{cwd}"
                )
        await self._persist_session(profile_id, cwd, resume_session_id)
        return SessionHandle(
            profile_id=profile_id,
            backend_name=self.name,
            native_handle=resume_session_id,
            cwd=cwd,
        )

    async def _bootstrap_session(self, profile_id, cwd, options):
        cli = _find_claude_cli()
        new_sid = str(uuid.uuid4())
        if not Path(cwd).exists():
            log.warning(f"[bootstrap] cwd {cwd} not found, skip {profile_id}")
            return None
        try:
            proc = subprocess.run(
                [cli, "--session-id", new_sid, "--bare",
                 "--system-prompt", options.system_prompt or "",
                 "--add-dir", cwd, "--print", "hi"],
                cwd=cwd, capture_output=True, timeout=60,
            )
        except Exception as e:
            log.exception(f"[bootstrap] spawn failed for {profile_id}: {e}")
            return None
        if proc.returncode != 0:
            err = proc.stderr.decode("utf-8", errors="replace") if proc.stderr else ""
            log.warning(f"[bootstrap] CLI rc={proc.returncode}: {err[:200]}")
            return None
        out = proc.stdout.decode("utf-8", errors="replace").strip()
        log.info(
            f"[bootstrap] {profile_id} session={new_sid[:8]}... at {cwd} ({out[:60]!r})"
        )
        return new_sid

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
        opts = ClaudeAgentOptions(
            cwd=cwd, resume=sid, model="MiniMax-M3", max_turns=1,
            system_prompt=options.system_prompt or "",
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
        pd = _project_dir(cwd)
        if not pd.exists():
            return []
        return [
            SessionInfo(session_id=f.stem, cwd=cwd, file_size=f.stat().st_size)
            for f in pd.glob("*.jsonl")
        ]

    async def shutdown(self, session):
        pass
