"""Codex provider descriptor; implementation deferred."""
from agent_panel.backends.types import ProviderCapabilities


class CodexProvider:
    name = "codex"
    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities()
