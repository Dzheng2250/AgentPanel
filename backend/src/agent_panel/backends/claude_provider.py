"""Claude Code SDK provider adapter."""

from __future__ import annotations

import contextlib
import json
import logging
import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

from agent_panel.backends.types import (
    PermissionPolicy,
    ProviderCapabilities,
    ProviderError,
    ProviderSessionRef,
    RuntimeEvent,
    RuntimeTool,
    SessionCreateRequest,
    TurnRequest,
)

log = logging.getLogger(__name__)

# Default Claude model when neither provider_options["model"] nor session metadata
# carries one. Override at runtime via the EDITBOARD_DEFAULT_MODEL env var.
DEFAULT_MODEL = os.getenv("EDITBOARD_DEFAULT_MODEL", "MiniMax-M3")
VALID_CLAUDE_PERMISSION_MODES = {
    "default",
    "acceptEdits",
    "plan",
    "auto",
    "dontAsk",
    "bypassPermissions",
}
PROTOCOL_TOOL_NAMES = {"submit_turn_result", "mcp__editboard__submit_turn_result"}


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _check_policy(policy: PermissionPolicy) -> None:
    if policy.mode != "provider_default":
        raise ProviderError("unsupported_capability", f"Unsupported permission mode: {policy.mode}")
    mode = _policy_permission_mode(policy)
    if mode is not None and mode not in VALID_CLAUDE_PERMISSION_MODES:
        raise ProviderError("unsupported_capability", f"Unsupported Claude permission mode: {mode}")


def _policy_permission_mode(policy: PermissionPolicy) -> str | None:
    value = policy.provider_overrides.get("claude_code_permission_mode")
    return str(value) if value else None


def _execution_context_payload(request: TurnRequest) -> dict[str, Any]:
    context = request.execution_context
    if context is None:
        return {}
    return {
        "task_id": context.task_id,
        "agent_run_id": context.agent_run_id,
        "wake_request_id": context.wake_request_id,
        "session_binding_id": context.session_binding_id,
        "profile_id": context.profile_id,
        "state_version": context.state_version,
    }


def _permission_context_payload(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    data = getattr(value, "__dict__", None)
    if isinstance(data, dict):
        return {k: v for k, v in data.items() if _json_safe(v)}
    return {"repr": repr(value)}


def _json_safe(value: Any) -> bool:
    try:
        json.dumps(value, ensure_ascii=False)
        return True
    except TypeError:
        return False


def _runtime_tool_signature(runtime_tools: tuple[RuntimeTool, ...]) -> tuple[str, ...]:
    """Return a stable SDK-client cache signature for runtime MCP tools."""
    return tuple(
        json.dumps(
            {
                "name": item.name,
                "description": item.description,
                "input_schema": item.input_schema,
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        for item in runtime_tools
    )


class ClaudeCodeProvider:
    """Claude Agent SDK adapter with cached clients and in-process MCP tools."""

    name = "claude-code"

    def __init__(self) -> None:
        self._clients: dict[str, Any] = {}
        self._tool_scopes: dict[str, dict[str, Any]] = {}
        self._client_tool_names: dict[str, tuple[str, ...]] = {}
        self._client_permission_modes: dict[str, str | None] = {}
        self._pending_titles: dict[str, tuple[str, str]] = {}
        self._titled_sessions: set[str] = set()

    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            streaming=True,
            resume=True,
            cancel=False,
            tool_events=True,
            interactive_approval=True,
            usage_reporting=True,
            runtime_tools=True,
            session_titles=True,
        )

    async def health_check(self) -> bool:
        try:
            import claude_agent_sdk  # noqa: F401

            return True
        except ImportError:
            return False

    def _build_sdk_tools(self, runtime_tools: tuple[RuntimeTool, ...], scope: dict[str, Any]):
        if not runtime_tools:
            return {}
        from claude_agent_sdk import create_sdk_mcp_server, tool

        wrapped = []
        for runtime_tool in runtime_tools:

            async def invoke(args, *, _name=runtime_tool.name):
                context = scope.get("context")
                current = scope.get("tools", {}).get(_name)
                if context is None or current is None:
                    result = {"accepted": False, "error": "no_active_wake_request"}
                else:
                    try:
                        result = await current.handler(args, context)
                    except Exception as exc:
                        result = {"accepted": False, "error": str(exc)}
                scope.setdefault("submissions", []).append(result)
                return {
                    "content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}],
                    "is_error": not bool(result.get("accepted")),
                }

            wrapped.append(
                tool(runtime_tool.name, runtime_tool.description, runtime_tool.input_schema)(invoke)
            )
        server = create_sdk_mcp_server(name="editboard", version="1.0.0", tools=wrapped)
        return {"editboard": server}

    async def _get_or_create_client(
        self,
        *,
        cache_key: str,
        cwd: str,
        model: str,
        max_turns: int,
        system_prompt,
        resume_sid: str | None = None,
        new_session_id: str | None = None,
        runtime_tools: tuple[RuntimeTool, ...] = (),
        permission_policy: PermissionPolicy | None = None,
    ):
        policy = permission_policy or PermissionPolicy()
        _check_policy(policy)
        permission_mode = _policy_permission_mode(policy)
        tool_names = _runtime_tool_signature(runtime_tools)
        existing = self._clients.get(cache_key)
        if existing is not None:
            if self._client_tool_names.get(cache_key, ()) == tool_names:
                if self._client_permission_modes.get(cache_key) != permission_mode:
                    set_mode = getattr(existing, "set_permission_mode", None)
                    if set_mode is None:
                        with contextlib.suppress(Exception):
                            await existing.disconnect()
                        self._clients.pop(cache_key, None)
                        self._tool_scopes.pop(cache_key, None)
                        self._client_tool_names.pop(cache_key, None)
                        self._client_permission_modes.pop(cache_key, None)
                    else:
                        await set_mode(permission_mode)
                        self._client_permission_modes[cache_key] = permission_mode
                        return existing
                else:
                    return existing
            with contextlib.suppress(Exception):
                await existing.disconnect()
            self._clients.pop(cache_key, None)
            self._tool_scopes.pop(cache_key, None)
            self._client_tool_names.pop(cache_key, None)
            self._client_permission_modes.pop(cache_key, None)

        from claude_agent_sdk import (
            ClaudeAgentOptions,
            ClaudeSDKClient,
            PermissionResultAllow,
            PermissionResultDeny,
        )

        scope: dict[str, Any] = {
            "context": None,
            "tools": {item.name: item for item in runtime_tools},
            "submissions": [],
            "approval_handler": None,
            "execution_context": {},
        }

        async def can_use_tool(tool_name, tool_input, permission_context):
            if tool_name in PROTOCOL_TOOL_NAMES or str(tool_name).endswith("__submit_turn_result"):
                return PermissionResultAllow()
            handler = scope.get("approval_handler")
            if handler is None:
                return PermissionResultDeny(
                    message="Agent Panel approval handler is not available for this turn."
                )
            decision = await handler(
                {
                    "provider": self.name,
                    "tool_name": tool_name,
                    "tool_input": tool_input or {},
                    "tool_use_id": getattr(permission_context, "tool_use_id", None)
                    or str(uuid.uuid4()),
                    "permission_context": _permission_context_payload(permission_context),
                    "execution_context": scope.get("execution_context") or {},
                }
            )
            if (decision or {}).get("decision") == "allow":
                return PermissionResultAllow()
            return PermissionResultDeny(message=(decision or {}).get("reason") or "Tool use denied")

        mcp_servers = self._build_sdk_tools(runtime_tools, scope)
        options_kwargs: dict[str, Any] = {
            "cwd": cwd,
            "model": model,
            "max_turns": max_turns,
            "system_prompt": system_prompt,
        }
        if mcp_servers:
            options_kwargs["mcp_servers"] = mcp_servers
        if permission_mode:
            options_kwargs["permission_mode"] = permission_mode
        options_kwargs["can_use_tool"] = can_use_tool
        if resume_sid:
            options_kwargs["resume"] = resume_sid
        elif new_session_id:
            options_kwargs["session_id"] = new_session_id
        client = ClaudeSDKClient(options=ClaudeAgentOptions(**options_kwargs))
        await client.connect()
        self._clients[cache_key] = client
        self._tool_scopes[cache_key] = scope
        self._client_tool_names[cache_key] = tool_names
        self._client_permission_modes[cache_key] = permission_mode
        return client

    def _rekey(self, old_key: str, new_key: str) -> None:
        client = self._clients.pop(old_key, None)
        scope = self._tool_scopes.pop(old_key, None)
        tool_names = self._client_tool_names.pop(old_key, None)
        permission_mode = self._client_permission_modes.pop(old_key, None)
        if client is not None:
            self._clients[new_key] = client
        if scope is not None:
            self._tool_scopes[new_key] = scope
        if tool_names is not None:
            self._client_tool_names[new_key] = tool_names
        if permission_mode is not None:
            self._client_permission_modes[new_key] = permission_mode

    def _try_rename_session(self, session_id: str, title: str, cwd: str) -> bool:
        """Write a Claude transcript title; defer when the transcript does not exist yet."""
        try:
            from claude_agent_sdk import rename_session

            rename_session(session_id, title, directory=cwd)
            self._pending_titles.pop(session_id, None)
            self._titled_sessions.add(session_id)
            return True
        except FileNotFoundError as exc:
            self._pending_titles[session_id] = (title, cwd)
            log.debug("Claude session title deferred for %s: %s", session_id, exc)
            return False
        except Exception as exc:
            raise ProviderError(
                "session_title_failed", f"Could not rename Claude session {session_id}: {exc}"
            ) from exc

    async def create_session(self, request: SessionCreateRequest) -> ProviderSessionRef:
        """Prepare a new SDK session without consuming a bootstrap model turn.

        ClaudeAgentOptions.session_id lets the host choose the UUID up front. The
        first real WakeRequest creates the provider history. This avoids treating
        max-turn termination from an artificial blank prompt as session failure.
        """
        _check_policy(request.permission_policy)
        system_prompt = (
            {"type": "preset", "preset": "claude_code", "append": request.system_instruction}
            if request.system_instruction_mode == "append_default"
            else request.system_instruction
        )
        model = request.provider_options.get("model", DEFAULT_MODEL)
        session_id = str(uuid.uuid4())
        await self._get_or_create_client(
            cache_key=session_id,
            cwd=request.cwd,
            model=model,
            max_turns=int(request.provider_options.get("max_turns", 50)),
            system_prompt=system_prompt,
            new_session_id=session_id,
            runtime_tools=request.runtime_tools,
            permission_policy=request.permission_policy,
        )
        if request.session_title:
            self._try_rename_session(session_id, request.session_title, request.cwd)
        metadata = {"model": model}
        if request.session_title:
            metadata["session_title"] = request.session_title
        return ProviderSessionRef(
            self.name,
            session_id,
            request.profile_id,
            request.cwd,
            metadata,
        )

    async def rename_session(self, session: ProviderSessionRef, title: str) -> ProviderSessionRef:
        if session.provider != self.name:
            raise ProviderError(
                "session_provider_mismatch", f"Cannot rename {session.provider} with {self.name}"
            )
        if not self._try_rename_session(session.external_id, title, session.cwd):
            raise ProviderError(
                "session_not_found",
                f"Claude transcript is not available yet for session {session.external_id}",
                retryable=True,
            )
        return ProviderSessionRef(
            provider=session.provider,
            external_id=session.external_id,
            profile_id=session.profile_id,
            cwd=session.cwd,
            metadata={**session.metadata, "session_title": title.strip()},
        )

    async def restore_session(self, session: ProviderSessionRef) -> ProviderSessionRef:
        if session.provider != self.name:
            raise ProviderError(
                "session_provider_mismatch", f"Cannot restore {session.provider} with {self.name}"
            )
        title = session.metadata.get("session_title")
        if title and session.external_id not in self._titled_sessions:
            self._try_rename_session(session.external_id, str(title), session.cwd)
        return session

    async def run_turn(
        self, session: ProviderSessionRef, request: TurnRequest
    ) -> AsyncIterator[RuntimeEvent]:
        _check_policy(request.permission_policy)
        if request.runtime_tools and request.execution_context is None:
            raise ProviderError("invalid_request", "runtime tools require execution_context")
        from claude_agent_sdk import (
            AssistantMessage,
            ResultMessage,
            TextBlock,
            ToolResultBlock,
            ToolUseBlock,
        )

        model = request.provider_options.get("model", session.metadata.get("model", DEFAULT_MODEL))
        client = await self._get_or_create_client(
            cache_key=session.external_id,
            cwd=session.cwd,
            model=model,
            max_turns=request.max_turns or 50,
            system_prompt=None,
            resume_sid=session.external_id,
            runtime_tools=request.runtime_tools,
            permission_policy=request.permission_policy,
        )
        scope = self._tool_scopes[session.external_id]
        scope["context"] = request.execution_context
        scope["tools"] = {item.name: item for item in request.runtime_tools}
        scope["submissions"] = []
        scope["approval_handler"] = request.permission_policy.provider_overrides.get(
            "tool_approval_handler"
        )
        scope["execution_context"] = _execution_context_payload(request)
        emitted_submissions = 0
        try:
            await client.query(request.prompt)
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
                    while emitted_submissions < len(scope["submissions"]):
                        submission = scope["submissions"][emitted_submissions]
                        emitted_submissions += 1
                        yield RuntimeEvent("result_submitted", submission, ts)
                elif isinstance(msg, ResultMessage):
                    pending_title = self._pending_titles.get(session.external_id)
                    if pending_title is not None:
                        try:
                            self._try_rename_session(session.external_id, *pending_title)
                        except ProviderError:
                            log.warning("Failed to apply Claude session title", exc_info=True)
                    while emitted_submissions < len(scope["submissions"]):
                        submission = scope["submissions"][emitted_submissions]
                        emitted_submissions += 1
                        yield RuntimeEvent("result_submitted", submission, ts)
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
                    yield RuntimeEvent("failed" if msg.is_error else "completed", data, ts)
        except Exception as exc:
            yield RuntimeEvent(
                "failed",
                {"is_error": True, "errors": [str(exc)], "session_id": session.external_id},
                _now_iso(),
            )
        finally:
            scope["context"] = None
            scope["tools"] = {}
            scope["approval_handler"] = None
            scope["execution_context"] = {}

    async def cancel_turn(self, session: ProviderSessionRef) -> None:
        raise ProviderError(
            "unsupported_capability", "Claude runtime cancellation is not supported"
        )

    async def close_session(self, session: ProviderSessionRef) -> None:
        client = self._clients.pop(session.external_id, None)
        self._tool_scopes.pop(session.external_id, None)
        self._client_tool_names.pop(session.external_id, None)
        self._client_permission_modes.pop(session.external_id, None)
        self._pending_titles.pop(session.external_id, None)
        self._titled_sessions.discard(session.external_id)
        if client is not None:
            with contextlib.suppress(Exception):
                await client.disconnect()

    async def close_all(self) -> None:
        for key, client in list(self._clients.items()):
            with contextlib.suppress(Exception):
                await client.disconnect()
            self._clients.pop(key, None)
            self._tool_scopes.pop(key, None)
            self._client_tool_names.pop(key, None)
            self._client_permission_modes.pop(key, None)
            self._pending_titles.pop(key, None)
            self._titled_sessions.discard(key)

    async def list_sessions(
        self, *, task_id: str | None = None, profile_id: str | None = None
    ) -> list[ProviderSessionRef]:
        return []
