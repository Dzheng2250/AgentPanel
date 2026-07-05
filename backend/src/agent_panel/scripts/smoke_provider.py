"""Reproducible live smoke test for an Agent Provider.

This command makes real provider calls and may incur cost. It deliberately
uses the provider directly, so it does not create rows in panel.db.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from agent_panel.backends import (
    ProviderError,
    RuntimeEvent,
    SessionCreateRequest,
    TurnRequest,
    get_provider,
    register_builtin_backends,
)

DEFAULT_TOKEN = "A2A-SMOKE-704"


@dataclass
class TurnResult:
    text: str
    terminal_type: str
    returned_session_id: str
    cost_usd: float
    duration_ms: int
    errors: list[str]


async def collect_turn(provider, session, prompt: str) -> TurnResult:
    text: list[str] = []
    terminal: RuntimeEvent | None = None
    async for event in provider.run_turn(
        session,
        TurnRequest(prompt=prompt, max_turns=1),
    ):
        if event.type == "text_delta":
            text.append(str(event.data or ""))
        elif event.type in {"completed", "failed"}:
            terminal = event

    if terminal is None:
        raise RuntimeError("provider returned no terminal event")
    data: dict[str, Any] = terminal.data or {}
    return TurnResult(
        text="".join(text).strip(),
        terminal_type=terminal.type,
        returned_session_id=str(data.get("session_id") or ""),
        cost_usd=float(data.get("total_cost_usd") or 0.0),
        duration_ms=int(data.get("duration_ms") or 0),
        errors=[str(item) for item in (data.get("errors") or [])],
    )


async def run_smoke(
    *,
    provider_name: str,
    cwd: Path,
    token: str,
    model: str | None = None,
) -> dict[str, Any]:
    started_at = datetime.now(UTC).isoformat()
    run_id = str(uuid4())
    register_builtin_backends()
    provider = get_provider(provider_name)
    if not await provider.health_check():
        raise ProviderError(
            "provider_unavailable",
            f"Provider '{provider_name}' failed its health check.",
        )

    provider_options = {"model": model} if model else {}
    session = await provider.create_session(
        SessionCreateRequest(
            profile_id="provider-smoke-test",
            cwd=str(cwd),
            task_id=f"smoke-{run_id}",
            system_instruction=(
                "You are running a provider integration smoke test. "
                "Do not use tools and do not modify files. Reply exactly as requested. "
                f"Smoke run ID: {run_id}. Started at: {started_at}."
            ),
            provider_options=provider_options,
        )
    )
    first = await collect_turn(
        provider,
        session,
        (
            f"Smoke run ID: {run_id}. Started at: {started_at}. "
            f"Remember the exact token {token} and reply only READY."
        ),
    )
    second = await collect_turn(
        provider,
        session,
        "Reply only with the exact token I asked you to remember in the previous turn.",
    )

    errors: list[str] = []
    if first.terminal_type != "completed":
        errors.append("first turn did not complete")
    if second.terminal_type != "completed":
        errors.append("second turn did not complete")
    if first.returned_session_id != session.external_id:
        errors.append("first turn returned a different session id")
    if second.returned_session_id != session.external_id:
        errors.append("second turn returned a different session id")
    if first.text != "READY":
        errors.append(f"first turn expected READY, got {first.text!r}")
    if second.text != token:
        errors.append(f"second turn expected {token!r}, got {second.text!r}")

    report = {
        "ok": not errors,
        "run_id": run_id,
        "started_at": started_at,
        "provider": provider_name,
        "cwd": str(cwd),
        "session_id": session.external_id,
        "token": token,
        "turn1": asdict(first),
        "turn2": asdict(second),
        "total_cost_usd": first.cost_usd + second.cost_usd,
        "errors": errors,
    }
    await provider.close_session(session)
    return report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run a real, two-turn Agent Provider smoke test.",
    )
    parser.add_argument("--provider", default="claude-code")
    parser.add_argument("--cwd", required=True, type=Path)
    parser.add_argument("--token", default=DEFAULT_TOKEN)
    parser.add_argument("--model")
    parser.add_argument(
        "--confirm-live",
        action="store_true",
        help="Confirm that real provider calls, local session data, and cost are allowed.",
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    if not args.confirm_live:
        raise SystemExit(
            "Refusing live calls without --confirm-live (calls may incur cost).",
        )
    cwd = args.cwd.expanduser().resolve()
    if not cwd.is_dir():
        raise SystemExit(f"--cwd is not a directory: {cwd}")

    try:
        report = asyncio.run(
            run_smoke(
                provider_name=args.provider,
                cwd=cwd,
                token=args.token,
                model=args.model,
            )
        )
    except ProviderError as exc:
        report = {
            "ok": False,
            "provider": args.provider,
            "cwd": str(cwd),
            "error_code": exc.code,
            "error": str(exc),
            "retryable": exc.retryable,
        }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
