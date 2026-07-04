"""OpenCode provider descriptor; implementation deferred."""
from agent_panel.backends.types import ProviderCapabilities


class OpenCodeProvider:
    name = "opencode"
    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities()
