"""Codex backend - stub（未来实现）。"""

from __future__ import annotations

from collections.abc import AsyncIterator

from agent_panel.backends.base import (
    AgentBackend,
    BackendEvent,
    BackendOptions,
    BackendResponse,
    SessionHandle,
    SessionInfo,
)


class CodexBackend:
    """OpenAI Codex CLI backend。暂未实现。"""

    name = "codex"

    async def start_session(
        self, *, profile_id: str, cwd: str, options: BackendOptions,
    ) -> SessionHandle:
        raise NotImplementedError(
            "CodexBackend not yet implemented. "
            "Install OpenAI Codex CLI and implement in this module."
        )

    async def stream(
        self, *, session: SessionHandle, prompt: str, options: BackendOptions,
    ) -> AsyncIterator[BackendEvent]:
        raise NotImplementedError
        yield  # noqa: unreachable - for type checker

    async def query(
        self, *, session: SessionHandle, prompt: str, options: BackendOptions,
    ) -> BackendResponse:
        raise NotImplementedError

    async def resume(
        self, *, session_id: str, cwd: str, prompt: str, options: BackendOptions,
    ) -> AsyncIterator[BackendEvent]:
        raise NotImplementedError
        yield  # noqa: unreachable

    async def interrupt(self, session: SessionHandle) -> None:
        raise NotImplementedError

    async def list_sessions(self, cwd: str) -> list[SessionInfo]:
        return []

    async def shutdown(self, session: SessionHandle) -> None:
        raise NotImplementedError