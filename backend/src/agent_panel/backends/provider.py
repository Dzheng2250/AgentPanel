"""Agent provider protocol and static provider registry."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any, Protocol, cast, runtime_checkable

from agent_panel.backends.types import (
    ProviderCapabilities,
    ProviderError,
    ProviderModelCatalog,
    ProviderSessionRef,
    RuntimeEvent,
    SessionCreateRequest,
    TurnRequest,
)


@runtime_checkable
class AgentProvider(Protocol):
    name: str

    def capabilities(self) -> ProviderCapabilities: ...

    async def health_check(self) -> bool: ...

    async def list_models(self, *, force_refresh: bool = False) -> ProviderModelCatalog: ...

    async def create_session(self, request: SessionCreateRequest) -> ProviderSessionRef: ...

    async def restore_session(self, session: ProviderSessionRef) -> ProviderSessionRef: ...

    async def rename_session(
        self, session: ProviderSessionRef, title: str
    ) -> ProviderSessionRef: ...

    def run_turn(
        self,
        session: ProviderSessionRef,
        request: TurnRequest,
    ) -> AsyncIterator[RuntimeEvent]: ...

    async def cancel_turn(self, session: ProviderSessionRef) -> None: ...

    async def close_session(self, session: ProviderSessionRef) -> None: ...

    async def list_sessions(
        self,
        *,
        task_id: str | None = None,
        profile_id: str | None = None,
    ) -> list[ProviderSessionRef]: ...


@dataclass(frozen=True)
class ProviderDescriptor:
    name: str
    factory: Callable[[], Any]
    implemented: bool = True


_REGISTRY: dict[str, ProviderDescriptor] = {}


def register_provider(
    name: str,
    factory: Callable[[], Any],
    *,
    implemented: bool = True,
) -> None:
    _REGISTRY[name] = ProviderDescriptor(
        name=name,
        factory=factory,
        implemented=implemented,
    )


def get_provider(name: str) -> AgentProvider:
    descriptor = _REGISTRY.get(name)
    if descriptor is None:
        raise ProviderError(
            "provider_unknown",
            f"Provider '{name}' is not registered. Registered: {sorted(_REGISTRY)}",
        )
    if not descriptor.implemented:
        raise ProviderError(
            "provider_unavailable",
            f"Provider '{name}' is known but not implemented.",
        )
    return cast(AgentProvider, descriptor.factory())


def available_providers() -> list[str]:
    return [name for name, item in _REGISTRY.items() if item.implemented]


def registered_providers() -> list[ProviderDescriptor]:
    return list(_REGISTRY.values())
