"""AgentBackend 抽象接口 + registry。

每个 backend 实现把不同 agent SDK（Claude Code / Codex / OpenCode）
包装成统一的接口供上层使用。详见 docs/ARCHITECTURE.md §11.2。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable


# ============================================================
# 数据结构
# ============================================================

@dataclass
class BackendOptions:
    """每次 query/stream 的参数。

    system_prompt:
      - str  -> 替换整个默认提示（不推荐，会丢 Claude Code 工具能力）
      - dict {"type":"preset","preset":"claude_code","append": "..."}
             -> 保留默认 + 追加（推荐，agent 系统标准用法）
      - ""   -> 不传 system_prompt 给 SDK
    """

    system_prompt: str | dict = ""
    tools: list[str] = field(default_factory=list)
    permission_mode: str = "default"
    max_turns: int | None = None
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class BackendEvent:
    """Backend 流式事件（统一抽象，屏蔽不同 SDK 差异）。"""

    type: str   # "text" | "thinking" | "tool_use" | "tool_result" | "result" | "error"
    data: Any = None
    ts: str = ""


@dataclass
class BackendResponse:
    """Backend 单次调用的完整响应。"""

    text: str = ""
    thinking: str | None = None
    tool_uses: list[dict[str, Any]] = field(default_factory=list)
    cost_usd: float = 0.0
    duration_ms: int = 0
    session_id: str = ""
    is_error: bool = False
    error: str | None = None


@dataclass
class SessionHandle:
    """一个 agent session 的运行时句柄（每个 backend 自己定义）。"""

    profile_id: str
    backend_name: str
    native_handle: Any = None    # backend 自己的对象（ClaudeSDKClient 实例等）
    cwd: str = ""
    session_id: str = ""        # backend 返回的 session_id（resume 用）


@dataclass
class SessionInfo:
    """list_sessions 的返回。"""

    session_id: str
    cwd: str
    created_at: str
    last_active_at: str
    message_count: int = 0


# ============================================================
# Protocol
# ============================================================

@runtime_checkable
class AgentBackend(Protocol):
    """所有 backend 必须实现的接口。"""

    name: str

    async def start_session(
        self, *, profile_id: str, cwd: str, options: BackendOptions,
    ) -> SessionHandle: ...

    async def stream(
        self, *, session: SessionHandle, prompt: str, options: BackendOptions,
    ) -> AsyncIterator[BackendEvent]: ...

    async def query(
        self, *, session: SessionHandle, prompt: str, options: BackendOptions,
    ) -> BackendResponse: ...

    async def resume(
        self, *, session_id: str, cwd: str, prompt: str, options: BackendOptions,
    ) -> AsyncIterator[BackendEvent]: ...

    async def interrupt(self, session: SessionHandle) -> None: ...

    async def list_sessions(self, cwd: str) -> list[SessionInfo]: ...

    async def shutdown(self, session: SessionHandle) -> None: ...


# ============================================================
# Registry
# ============================================================

_REGISTRY: dict[str, type[AgentBackend]] = {}


def register_backend(name: str, cls: type[AgentBackend]) -> None:
    _REGISTRY[name] = cls


def get_backend(name: str) -> AgentBackend:
    if name not in _REGISTRY:
        raise KeyError(
            f"Backend '{name}' not registered. Available: {list(_REGISTRY.keys())}"
        )
    return _REGISTRY[name]()


def available_backends() -> list[str]:
    return list(_REGISTRY.keys())