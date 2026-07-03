"""Logs API - 读后端日志。"""

from __future__ import annotations

from fastapi import APIRouter, Query

from agent_panel.core.logging import list_log_files, read_recent_logs

router = APIRouter()


@router.get("/logs")
async def get_logs(
    max_lines: int = Query(default=200, ge=1, le=5000),
    level: str | None = Query(default=None, description="过滤 level: INFO / WARNING / ERROR"),
):
    """返回最近的日志行（按时间倒序）。"""
    entries = read_recent_logs(max_lines=max_lines)
    if level:
        entries = [e for e in entries if e.get("level", "").upper() == level.upper()]
    return {"count": len(entries), "entries": entries}


@router.get("/logs/files")
async def get_log_files():
    """列出所有日志文件（含大小 / 修改时间）。"""
    return {"files": list_log_files()}