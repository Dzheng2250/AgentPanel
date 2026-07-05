from __future__ import annotations

from pathlib import Path

import pytest

from agent_panel.backends import ProviderCapabilities, ProviderSessionRef, RuntimeEvent
from agent_panel.scripts.smoke_provider import DEFAULT_TOKEN, run_smoke


class FakeLiveProvider:
    name = "fake-live"

    def __init__(self):
        self.turn = 0
        self.closed = False

    def capabilities(self):
        return ProviderCapabilities()

    async def health_check(self):
        return True

    async def create_session(self, request):
        return ProviderSessionRef(
            provider=self.name,
            external_id="session-1",
            profile_id=request.profile_id,
            cwd=request.cwd,
        )

    async def run_turn(self, session, request):
        self.turn += 1
        yield RuntimeEvent(
            "text_delta",
            "READY" if self.turn == 1 else DEFAULT_TOKEN,
        )
        yield RuntimeEvent(
            "completed",
            {
                "session_id": session.external_id,
                "total_cost_usd": 0.01,
                "duration_ms": 5,
            },
        )

    async def close_session(self, session):
        self.closed = True


@pytest.mark.asyncio
async def test_live_smoke_contract_without_real_provider(monkeypatch, tmp_path: Path):
    provider = FakeLiveProvider()
    monkeypatch.setattr(
        "agent_panel.scripts.smoke_provider.register_builtin_backends",
        lambda: None,
    )
    monkeypatch.setattr(
        "agent_panel.scripts.smoke_provider.get_provider",
        lambda name: provider,
    )

    report = await run_smoke(
        provider_name="fake-live",
        cwd=tmp_path,
        token=DEFAULT_TOKEN,
    )

    assert report["ok"] is True
    assert report["session_id"] == "session-1"
    assert report["total_cost_usd"] == pytest.approx(0.02)
    assert provider.closed is True
