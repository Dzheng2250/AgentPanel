"""Claude Code SDK provider adapter."""

from __future__ import annotations

import contextlib
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime

from agent_panel.backends.types import (
    PermissionPolicy,
    ProviderCapabilities,
    ProviderError,
    ProviderSessionRef,
    RuntimeEvent,
    SessionCreateRequest,
    TurnRequest,
)


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _check_policy(policy: PermissionPolicy) -> None:
    if policy.mode != "provider_default":
        raise ProviderError("unsupported_capability", f"Unsupported permission mode: {policy.mode}")


class ClaudeCodeProvider:
    """Claude Code SDK 适配器。

    **关键优化**：缓存 `ClaudeSDKClient` 按 `external_id`。原本每次 wake 都
    `connect()` + `disconnect()`（每次都 spawn 一次 Claude CLI 子进程），现在
    同一个 session 跨 wake 复用 client；只在 `close_session` 时 disconnect。
    """

    name = "claude-code"

    def __init__(self) -> None:
        self._clients: dict[str, "ClaudeSDKClient"] = {}

    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            streaming=True,
            resume=True,
            cancel=False,
            tool_events=True,
            interactive_approval=False,
            usage_reporting=True,
        )

    async def health_check(self) -> bool:
        try:
            import claude_agent_sdk  # noqa: F401

            return True
        except ImportError:
            return False

    async def _get_or_create_client(
        self,
        *,
        cache_key: str,
        cwd: str,
        model: str,
        max_turns: int,
        system_prompt,
        resume_sid: str | None = None,
    ):
        """Reuse cached client if present; otherwise build + connect + cache.

        `cache_key` 让 `create_session` 可以先用占位 UUID（真 sid 要等首次
        `query(" ")` 拿到），`run_turn` 再用真 sid 命中缓存。
        """
        existing = self._clients.get(cache_key)
        if existing is not None:
            return existing

        from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKClient

        options_kwargs: dict = {
            "cwd": cwd,
            "model": model,
            "max_turns": max_turns,
            "system_prompt": system_prompt,
        }
        if resume_sid:
            options_kwargs["resume"] = resume_sid

        client = ClaudeSDKClient(options=ClaudeAgentOptions(**options_kwargs))
        await client.connect()
        self._clients[cache_key] = client
        return client

    def _rekey(self, old_key: str, new_key: str) -> None:
        """Re-key cached client (after first query reveals real session id)."""
        client = self._clients.pop(old_key, None)
        if client is not None:
            self._clients[new_key] = client

    async def create_session(self, request: SessionCreateRequest) -> ProviderSessionRef:
        _check_policy(request.permission_policy)
        from claude_agent_sdk import ResultMessage

        system_prompt = (
            {"type": "preset", "preset": "claude_code", "append": request.system_instruction}
            if request.system_instruction_mode == "append_default"
            else request.system_instruction
        )
        model = request.provider_options.get("model", "MiniMax-M3")
        # 占位 UUID —— Claude 真实 sid 要等首次 `query(" ")` 后才回
        placeholder_sid = str(uuid.uuid4())
        client = await self._get_or_create_client(
            cache_key=placeholder_sid,
            cwd=request.cwd,
            model=model,
            max_turns=1,
            system_prompt=system_prompt,
        )
        sid = None
        try:
            await client.query(" ")
            async for msg in client.receive_response():
                if isinstance(msg, ResultMessage):
                    if msg.is_error:
                        raise ProviderError(
                            "provider_error",
                            f"Claude bootstrap failed: {msg.errors}",
                            retryable=True,
                        )
                    sid = msg.session_id
                    break
        except ProviderError:
            self._clients.pop(placeholder_sid, None)
            raise
        except Exception as exc:
            self._clients.pop(placeholder_sid, None)
            raise ProviderError(
                "provider_unavailable", f"Claude bootstrap failed: {exc}", retryable=True
            ) from exc
        if not sid:
            self._clients.pop(placeholder_sid, None)
            raise ProviderError(
                "session_not_found", "Claude did not return a session id", retryable=True
            )
        # 把缓存条目从占位 key 重写到真 sid
        self._rekey(placeholder_sid, sid)
        return ProviderSessionRef(self.name, sid, request.profile_id, request.cwd, {"model": model})

    async def restore_session(self, session: ProviderSessionRef) -> ProviderSessionRef:
        if session.provider != self.name:
            raise ProviderError(
                "session_provider_mismatch", f"Cannot restore {session.provider} with {self.name}"
            )
        return session

    async def run_turn(
        self, session: ProviderSessionRef, request: TurnRequest
    ) -> AsyncIterator[RuntimeEvent]:
        _check_policy(request.permission_policy)
        from claude_agent_sdk import (
            AssistantMessage,
            ResultMessage,
            TextBlock,
            ToolResultBlock,
            ToolUseBlock,
        )

        model = request.provider_options.get(
            "model", session.metadata.get("model", "MiniMax-M3")
        )
        # 复用缓存的 client（同一 session 跨 wake 不再 connect/disconnect）
        client = await self._get_or_create_client(
            cache_key=session.external_id,
            cwd=session.cwd,
            model=model,
            max_turns=request.max_turns or 1,
            system_prompt=None,
            resume_sid=session.external_id,
        )
        try:
            await client.query(request.prompt)
            # 一个 turn 内一个 timestamp 即可（不再每个 block 都 _now_iso）
            ts = _now_iso()
            async for msg in client.receive_response():
                if isinstance(msg, AssistantMessage):
                    for block in msg.content:
                        if isinstance(block, TextBlock):
                            yield RuntimeEvent("text_delta", block.text, ts)
                        elif isinstance(block, ToolUseBlock):
                            yield RuntimeEvent(
                                "tool_started",
                                {"id": block.id, "name": block.name, "input": block.input},
                                ts,
                            )
                        elif isinstance(block, ToolResultBlock):
                            yield RuntimeEvent(
                                "tool_finished",
                                {
                                    "tool_use_id": block.tool_use_id,
                                    "content": block.content,
                                    "is_error": block.is_error,
                                },
                                ts,
                            )
                elif isinstance(msg, ResultMessage):
                    data = {
                        "subtype": msg.subtype,
                        "duration_ms": msg.duration_ms,
                        "is_error": msg.is_error,
                        "num_turns": msg.num_turns,
                        "session_id": msg.session_id or session.external_id,
                        "total_cost_usd": msg.total_cost_usd,
                        "usage": msg.usage,
                        "result": msg.result,
                        "errors": msg.errors,
                    }
                    if msg.usage:
                        yield RuntimeEvent("usage", msg.usage, ts)
                    yield RuntimeEvent(
                        "failed" if msg.is_error else "completed", data, ts
                    )
        except Exception as exc:
            yield RuntimeEvent(
                "failed",
                {"is_error": True, "errors": [str(exc)], "session_id": session.external_id},
                _now_iso(),
            )
        # 注意：不在 finally 里 disconnect —— 让 client 跨 wake 复用

    async def cancel_turn(self, session: ProviderSessionRef) -> None:
        raise ProviderError(
            "unsupported_capability", "Claude runtime cancellation is not supported"
        )

    async def close_session(self, session: ProviderSessionRef) -> None:
        """Disconnect and evict the cached client for this session."""
        client = self._clients.pop(session.external_id, None)
        if client is not None:
            with contextlib.suppress(Exception):
                await client.disconnect()
        return None

    async def list_sessions(
        self,
        *,
        task_id: str | None = None,
        profile_id: str | None = None,
    ) -> list[ProviderSessionRef]:
        """Provider-local view: empty by default — sessions are owned by the
        runtime layer (which queries our own DB). Subclasses with their own
        session store may override."""
        return []