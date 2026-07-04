"""Provider-neutral runtime contracts."""

from __future__ import annotations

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
    system_instruction: str = ""
    system_instruction_mode: SystemInstructionMode = "append_default"
    permission_policy: PermissionPolicy = field(default_factory=PermissionPolicy)
    provider_options: dict[str, Any] = field(default_factory=dict)
    # Task that owns this session. Per docs/REQUIREMENTS.md §2.1: session key
    # is (profile_id, task_id); task delete just flips our `is_active` flag and
    # never touches Claude's jsonl files. An empty/None value falls back to
    # legacy (profile_id, cwd) lookup for system-level (no-task) callers.
    task_id: str | None = None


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
class TurnRequest:
    prompt: str
    permission_policy: PermissionPolicy = field(default_factory=PermissionPolicy)
    max_turns: int | None = None
    provider_options: dict[str, Any] = field(default_factory=dict)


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
