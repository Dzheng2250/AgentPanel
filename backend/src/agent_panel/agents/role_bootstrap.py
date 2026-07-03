"""Role session bootstrap: spawn Claude CLI once so daemon registers session.

PRINCIPLE:
- Claude Code daemon (~/.claude/daemon/) watches Claude CLI subprocesses
- After CLI starts and creates jsonl, daemon writes
  ~/.claude/sessions/<pid>.json index entry with kind=interactive
- UI then shows the session

FLOW per (role, workspace):
1. Generate UUID
2. spawn `claude --session-id <uuid> --print --bare ... < "hi"` and let it exit
3. daemon writes index entry (~5s)
4. Store session_id in agent_sessions table
5. Later SDK calls use `resume=<uuid>` to continue the same session
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import subprocess
import uuid
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_panel.db.models import AgentSession
from agent_panel.db.session import SessionLocal

log = logging.getLogger(__name__)

DAEMON_INDEX_TIMEOUT = 8


async def ensure_role_session(
    *,
    profile_id: str,
    cwd: str,
    system_prompt: str,
    model: str = "MiniMax-M3",
) -> str | None:
    """Ensure (profile_id, cwd) session exists; return session_id or None."""
    async with SessionLocal() as s:
        existing = await _find_existing(s, profile_id, cwd)
        if existing:
            log.info(
                f"[bootstrap] reuse session {existing.session_id[:8]}... "
                f"for {profile_id}@{cwd}"
            )
            return existing.session_id

    new_sid = str(uuid.uuid4())
    log.info(
        f"[bootstrap] creating CLI session {new_sid[:8]}... "
        f"for {profile_id}@{cwd}"
    )

    cli = _find_claude_cli()
    if not cli:
        log.warning("[bootstrap] claude CLI not found, skipping")
        return None

    cwd_path = Path(cwd)
    if not cwd_path.exists():
        log.warning(f"[bootstrap] cwd '{cwd}' does not exist, skipping")
        return None

    try:
        proc = subprocess.run(
            [
                cli,
                "--session-id", new_sid,
                "--model", model,
                "--bare",
                "--system-prompt", system_prompt,
                "--add-dir", cwd,
                "--print",
                "你好",
            ],
            cwd=str(cwd_path),
            capture_output=True,
            text=True,
            timeout=60,
        )
        if proc.returncode != 0:
            log.warning(
                f"[bootstrap] CLI failed rc={proc.returncode}: {proc.stderr[:200]}"
            )
    except subprocess.TimeoutExpired:
        log.warning("[bootstrap] CLI timeout after 60s")
        return None
    except Exception as e:
        log.warning(f"[bootstrap] CLI spawn failed: {e}")
        return None

    registered = await _wait_for_daemon_registration(new_sid, DAEMON_INDEX_TIMEOUT)
    if not registered:
        log.warning(
            f"[bootstrap] daemon did not register session {new_sid[:8]}... "
            f"within {DAEMON_INDEX_TIMEOUT}s; UI may not show it"
        )

    async with SessionLocal() as s:
        sess_row = AgentSession(
            id=str(uuid.uuid4()),
            agent_profile_id=profile_id,
            session_id=new_sid,
            cwd=cwd,
            task_id=None,
            is_active=True,
            is_streaming=False,
            total_cost_usd=0.0,
        )
        s.add(sess_row)
        await s.commit()
        log.info(
            f"[bootstrap] stored session_id={new_sid[:8]}... "
            f"for {profile_id}@{cwd} (ui_visible={registered})"
        )
    return new_sid


async def _find_existing(
    s: AsyncSession, profile_id: str, cwd: str
) -> AgentSession | None:
    stmt = (
        select(AgentSession)
        .where(
            AgentSession.agent_profile_id == profile_id,
            AgentSession.cwd == cwd,
        )
        .order_by(AgentSession.created_at.desc())
        .limit(1)
    )
    r = await s.execute(stmt)
    return r.scalar_one_or_none()


def _find_claude_cli() -> str | None:
    found = shutil.which("claude")
    if found:
        return found
    winget = (
        Path.home()
        / "AppData/Local/Microsoft/WinGet/Packages/Anthropic.ClaudeCode_Microsoft.Winget.Source_8wekyb3d8bbwe/claude.exe"
    )
    if winget.exists():
        return str(winget)
    claude_bin = Path.home() / ".claude/bin/claude"
    if claude_bin.exists():
        return str(claude_bin)
    return None


async def _wait_for_daemon_registration(
    session_id: str, timeout: int = 8
) -> bool:
    """Wait until ~/.claude/sessions/<pid>.json contains session_id."""
    sessions_dir = Path.home() / ".claude" / "sessions"
    if not sessions_dir.exists():
        return False
    deadline = asyncio.get_event_loop().time() + timeout
    while asyncio.get_event_loop().time() < deadline:
        try:
            for f in sessions_dir.glob("*.json"):
                try:
                    if session_id in f.read_text(encoding="utf-8"):
                        return True
                except Exception:
                    continue
        except Exception:
            pass
        await asyncio.sleep(0.5)
    return False


async def bootstrap_workspace_roles(
    *, workspace: str, group_id: str
) -> dict[str, str]:
    """Bootstrap sessions for all roles in a group for given workspace."""
    from agent_panel.db.repo.group_repo import GroupRepo

    results: dict[str, str] = {}
    async with SessionLocal() as s:
        members = await GroupRepo(s).get_members(group_id)
        profiles = [p for _, p in members]

    for p in profiles:
        if p.role == "user":
            continue
        sid = await ensure_role_session(
            profile_id=p.id,
            cwd=workspace,
            system_prompt=p.system_prompt,
        )
        if sid:
            results[p.id] = sid

    return results
