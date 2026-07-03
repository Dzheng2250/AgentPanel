"""Health / settings API."""

from __future__ import annotations

import logging
import subprocess

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from agent_panel.agents import AgentManager
from agent_panel.backends import available_backends
from agent_panel.config import settings
from agent_panel.core.writer_lock import WriterLock
from agent_panel.db.repo import AgentRepo, TaskRepo
from agent_panel.db.session import SessionLocal

log = logging.getLogger(__name__)
router = APIRouter()


_agent_mgr: AgentManager | None = None
_lock: WriterLock | None = None


def set_deps(agent_mgr: AgentManager, lock: WriterLock) -> None:
    global _agent_mgr, _lock
    _agent_mgr = agent_mgr
    _lock = lock


def _count_claude_processes() -> int:
    try:
        out = subprocess.check_output(
            'tasklist /FI "IMAGENAME eq claude.exe"',
            shell=True, text=True,
        )
        return max(0, out.count("claude.exe") - 2)  # 减去 IDE + 表头
    except Exception:
        return -1


async def get_session() -> AsyncSession:
    async with SessionLocal() as s:
        yield s


@router.get("/health")
async def health(session: AsyncSession = Depends(get_session)):
    tasks = await TaskRepo(session).list(limit=1)
    total_cost = sum(t.total_cost_usd or 0 for t in tasks)
    active_agents = len(_agent_mgr.all()) if _agent_mgr else 0
    return {
        "status": "ok",
        "version": "0.1.0",
        "writer_lock_held": _lock.is_held() if _lock else False,
        "active_agents": active_agents,
        "available_backends": available_backends(),
        "claude_exe_count": _count_claude_processes(),
        "total_cost_usd": total_cost,
    }


@router.get("/settings")
async def get_settings():
    return {
        "quorum": settings.default_quorum,
        "reviewer_timeout_minutes": settings.default_reviewer_timeout_minutes,
        "auto_approve_on_timeout": settings.default_auto_approve_on_timeout,
        "daily_cost_budget_usd": settings.daily_cost_budget_usd,
        "lock_ttl_seconds": settings.lock_ttl_seconds,
        "heartbeat_interval_seconds": settings.heartbeat_interval_seconds,
    }