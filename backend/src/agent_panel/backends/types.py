"""Provider-neutral runtime contracts."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal

PermissionMode = Literal[
    "provider_default", "read_only", "workspace_write", "supervised", "trusted"
]
SystemInstructionMode = Literal["append_default", "replace"]
RuntimeEventType = Literal[
    "text_delta",
    "thinking_delta",
    "tool_started",
    "tool_finished",
    "usage",
    "approval_requested",
    "model_observed",
    "result_submitted",
    "completed",
    "failed",
]


@dataclass(frozen=True)
class ProviderCapabilities:
    streaming: bool = True
    resume: bool = True
    cancel: bool = False
    tool_events: bool = False
    interactive_approval: bool = False
    usage_reporting: bool = False
    runtime_tools: bool = False
    session_titles: bool = False
    model_catalog: bool = False
    model_selection: bool = False
    in_session_model_switch: bool = False


@dataclass(frozen=True)
class ProviderModel:
    id: str
    display_name: str
    description: str = ""
    is_default: bool = False
    capabilities: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ProviderModelCatalog:
    provider: str
    models: tuple[ProviderModel, ...]
    fetched_at: str
    stale: bool = False


@dataclass(frozen=True)
class PermissionPolicy:
    mode: PermissionMode = "provider_default"
    allow_tools: tuple[str, ...] = ()
    deny_tools: tuple[str, ...] = ()
    provider_overrides: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SessionCreateRequest:
    profile_id: str
    cwd: str
    task_id: str
    session_title: str | None = None
    system_instruction: str = ""
    system_instruction_mode: SystemInstructionMode = "append_default"
    permission_policy: PermissionPolicy = field(default_factory=PermissionPolicy)
    model_id: str | None = None
    provider_options: dict[str, Any] = field(default_factory=dict)
    runtime_tools: tuple[RuntimeTool, ...] = ()


@dataclass(frozen=True)
class ProviderSessionRef:
    provider: str
    external_id: str
    profile_id: str
    cwd: str
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def session_id(self) -> str:
        """Compatibility property for UI/event payloads."""
        return self.external_id


@dataclass(frozen=True)
class TurnExecutionContext:
    """Trusted control-plane identity for one provider turn."""

    task_id: str
    agent_run_id: str
    wake_request_id: str
    session_binding_id: str
    profile_id: str
    state_version: int


RuntimeToolHandler = Callable[[dict[str, Any], TurnExecutionContext], Awaitable[dict[str, Any]]]


@dataclass(frozen=True)
class RuntimeTool:
    """Provider-neutral tool definition executed by the host application."""

    name: str
    description: str
    input_schema: dict[str, Any]
    handler: RuntimeToolHandler


@dataclass(frozen=True)
class TurnRequest:
    prompt: str
    permission_policy: PermissionPolicy = field(default_factory=PermissionPolicy)
    model_id: str | None = None
    max_turns: int | None = None
    provider_options: dict[str, Any] = field(default_factory=dict)
    runtime_tools: tuple[RuntimeTool, ...] = ()
    execution_context: TurnExecutionContext | None = None


@dataclass(frozen=True)
class RuntimeEvent:
    type: RuntimeEventType
    data: Any = None
    ts: str = ""


@dataclass
class RuntimeResponse:
    text: str = ""
    cost_usd: float = 0.0
    duration_ms: int = 0
    session_id: str = ""
    is_error: bool = False
    error: str | None = None


class ProviderError(RuntimeError):
    """Normalized provider failure exposed to the runtime layer."""

    def __init__(self, code: str, message: str, *, retryable: bool = False):
        super().__init__(message)
        self.code = code
        self.retryable = retryable
