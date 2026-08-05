"""Provider-neutral agent runtime."""

from agent_panel.backends.claude_provider import ClaudeCodeProvider
from agent_panel.backends.codex import CodexProvider
from agent_panel.backends.opencode import OpenCodeProvider
from agent_panel.backends.provider import (
    AgentProvider,
    ProviderDescriptor,
    available_providers,
    get_provider,
    register_provider,
    registered_providers,
)
from agent_panel.backends.runtime import AgentRuntimeService
from agent_panel.backends.types import (
    PermissionPolicy,
    ProviderCapabilities,
    ProviderError,
    ProviderModel,
    ProviderModelCatalog,
    ProviderSessionRef,
    RuntimeEvent,
    RuntimeResponse,
    RuntimeTool,
    SessionCreateRequest,
    TurnExecutionContext,
    TurnRequest,
)


def register_builtin_backends() -> None:
    register_provider("claude-code", ClaudeCodeProvider)
    register_provider("codex", CodexProvider, implemented=False)
    register_provider("opencode", OpenCodeProvider, implemented=False)


def available_backends() -> list[str]:
    return available_providers()


__all__ = [
    "AgentProvider",
    "AgentRuntimeService",
    "PermissionPolicy",
    "ProviderCapabilities",
    "ProviderDescriptor",
    "ProviderError",
    "ProviderModel",
    "ProviderModelCatalog",
    "ProviderSessionRef",
    "RuntimeEvent",
    "RuntimeResponse",
    "RuntimeTool",
    "SessionCreateRequest",
    "TurnExecutionContext",
    "TurnRequest",
    "available_backends",
    "available_providers",
    "get_provider",
    "register_builtin_backends",
    "register_provider",
    "registered_providers",
]
