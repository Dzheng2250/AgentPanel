"""Claude Code SDK provider adapter."""

from __future__ import annotations

import contextlib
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
    name = "claude-code"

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

    async def create_session(self, request: SessionCreateRequest) -> ProviderSessionRef:
        _check_policy(request.permission_policy)
        from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKClient, ResultMessage

        system_prompt = (
            {"type": "preset", "preset": "claude_code", "append": request.system_instruction}
            if request.system_instruction_mode == "append_default"
            else request.system_instruction
        )
        model = request.provider_options.get("model", "MiniMax-M3")
        client = ClaudeSDKClient(
            options=ClaudeAgentOptions(
                cwd=request.cwd, model=model, max_turns=1, system_prompt=system_prompt  # type: ignore[arg-type]
            )
        )
        sid = None
        try:
            await client.connect()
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
            raise
        except Exception as exc:
            raise ProviderError(
                "provider_unavailable", f"Claude bootstrap failed: {exc}", retryable=True
            ) from exc
        finally:
            with contextlib.suppress(Exception):
                await client.disconnect()
        if not sid:
            raise ProviderError(
                "session_not_found", "Claude did not return a session id", retryable=True
            )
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
            ClaudeAgentOptions,
            ClaudeSDKClient,
            ResultMessage,
            TextBlock,
            ToolResultBlock,
            ToolUseBlock,
        )

        model = request.provider_options.get("model", session.metadata.get("model", "MiniMax-M3"))
        client = ClaudeSDKClient(
            options=ClaudeAgentOptions(
                cwd=session.cwd,
                resume=session.external_id,
                model=model,
                max_turns=request.max_turns or 1,
                system_prompt=None,
            )
        )
        try:
            await client.connect()
            await client.query(request.prompt)
            async for msg in client.receive_response():
                if isinstance(msg, AssistantMessage):
                    for block in msg.content:
                        if isinstance(block, TextBlock):
                            yield RuntimeEvent("text_delta", block.text, _now_iso())
                        elif isinstance(block, ToolUseBlock):
                            yield RuntimeEvent(
                                "tool_started",
                                {"id": block.id, "name": block.name, "input": block.input},
                                _now_iso(),
                            )
                        elif isinstance(block, ToolResultBlock):
                            yield RuntimeEvent(
                                "tool_finished",
                                {
                                    "tool_use_id": block.tool_use_id,
                                    "content": block.content,
                                    "is_error": block.is_error,
                                },
                                _now_iso(),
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
                        yield RuntimeEvent("usage", msg.usage, _now_iso())
                    yield RuntimeEvent("failed" if msg.is_error else "completed", data, _now_iso())
        except Exception as exc:
            yield RuntimeEvent(
                "failed",
                {"is_error": True, "errors": [str(exc)], "session_id": session.external_id},
                _now_iso(),
            )
        finally:
            with contextlib.suppress(Exception):
                await client.disconnect()

    async def cancel_turn(self, session: ProviderSessionRef) -> None:
        raise ProviderError(
            "unsupported_capability", "Claude runtime cancellation is not supported"
        )

    async def close_session(self, session: ProviderSessionRef) -> None:
        return None
