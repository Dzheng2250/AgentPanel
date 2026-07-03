"""Agent session discovery - 扫 ~/.claude/projects 找 jsonl 文件。

SDK 调用的 claude.exe 是 headless 模式，session 不会注册到 Claude Code UI 的 /resume 列表。
但 jsonl 文件确实写在 ~/.claude/projects/<hash>/ 里。
这个模块让 panel 自己列出 + 读取这些 session。
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter

log = logging.getLogger(__name__)
router = APIRouter()


def _parse_cwd_hash(hashed_dir: str) -> str | None:
    """把 'd--Desktop-logo-github-workspace-calculator' 解码成原 cwd。

    Claude Code 用 'd--' + 路径段拼接 + '-' 分隔的形式编码 cwd。
    不是真正的 hash（虽然叫 hash）—— 实际是把路径 sep 替换 + drive letter 加 'd--' 前缀。
    我们这里不做反向解析（不必要），直接显示原样即可。
    """
    return hashed_dir.replace("--", "/").lstrip("/")


def _projects_dir() -> Path:
    """~/.claude/projects/"""
    return Path.home() / ".claude" / "projects"


@router.get("/sessions/projects")
async def list_project_dirs():
    """列出所有 Claude project 目录（按 cwd-hash 区分）。"""
    pdir = _projects_dir()
    if not pdir.exists():
        return {"count": 0, "projects": []}

    projects = []
    for d in sorted(pdir.iterdir()):
        if not d.is_dir():
            continue
        # 每个 .jsonl 文件是一个 session
        sessions = list(d.glob("*.jsonl"))
        if not sessions:
            continue
        projects.append({
            "hash": d.name,
            "cwd_guess": _parse_cwd_hash(d.name),
            "session_count": len(sessions),
            "total_size_kb": sum(f.stat().st_size for f in sessions) // 1024,
        })
    return {"count": len(projects), "projects": projects}


@router.get("/sessions/projects/{project_hash}/sessions")
async def list_sessions_in_project(project_hash: str):
    """列出某个 cwd-hash 下的所有 .jsonl session 文件。"""
    session_dir = _projects_dir() / project_hash
    if not session_dir.exists():
        return {"count": 0, "sessions": []}

    sessions = []
    for f in sorted(session_dir.glob("*.jsonl"), key=lambda x: -x.stat().st_mtime):
        stat = f.stat()
        # 解析 jsonl 的第一行（包含 cwd, session 元数据）
        first_line = ""
        try:
            with f.open("r", encoding="utf-8") as fp:
                first_line = fp.readline().strip()[:500]
        except Exception:
            pass

        sessions.append({
            "session_id": f.stem,
            "filename": f.name,
            "size_bytes": stat.st_size,
            "modified_at": datetime.fromtimestamp(stat.st_mtime).isoformat() + "Z",
            "first_line_preview": first_line,
        })
    return {
        "project_hash": project_hash,
        "cwd_guess": _parse_cwd_hash(project_hash),
        "count": len(sessions),
        "sessions": sessions,
    }


@router.get("/sessions/{project_hash}/{session_id}/messages")
async def read_session_messages(project_hash: str, session_id: str, limit: int = 100):
    """读一个 session 的所有 message 行（jsonl 格式）。"""
    session_file = _projects_dir() / project_hash / f"{session_id}.jsonl"
    if not session_file.exists():
        return {"error": "session not found", "messages": []}

    messages = []
    try:
        with session_file.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    messages.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
                if len(messages) >= limit:
                    break
    except Exception as e:
        return {"error": str(e), "messages": []}

    return {
        "project_hash": project_hash,
        "session_id": session_id,
        "count": len(messages),
        "messages": messages,
    }