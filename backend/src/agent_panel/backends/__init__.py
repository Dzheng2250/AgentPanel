"""AgentBackend 抽象层。"""

from __future__ import annotations

from .base import (
    AgentBackend,
    BackendEvent,
    BackendOptions,
    BackendResponse,
    SessionHandle,
    SessionInfo,
    available_backends,
    get_backend,
    register_backend,
)
from .claude_code import ClaudeCodeBackend
from .codex import CodexBackend
from .opencode import OpenCodeBackend

__all__ = [
    "AgentBackend",
    "BackendEvent",
    "BackendOptions",
    "BackendResponse",
    "SessionHandle",
    "SessionInfo",
    "available_backends",
    "get_backend",
    "register_backend",
    "ClaudeCodeBackend",
    "CodexBackend",
    "OpenCodeBackend",
]


def register_builtin_backends() -> None:
    """注册所有内置 backend。"""
    register_backend("claude-code", ClaudeCodeBackend)
    register_backend("codex", CodexBackend)
    register_backend("opencode", OpenCodeBackend)