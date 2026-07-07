"""Live smoke test for the EditBoard runtime MCP tool in Claude Code.

This command makes real Claude Code SDK calls and may incur cost. It uses the
provider directly and does not write backend/data/panel.db. Claude may still
create/update its own local transcript files for the supplied --cwd.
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
    SessionCreateRequest,
    TurnExecutionContext,
    TurnRequest,
    get_provider,
    register_builtin_backends,
)
from agent_panel.control_plane.runtime_tools import build_submission_tool
from agent_panel.db.control_plane_models import ContextSnapshot


@dataclass
class SmokeReport:
    ok: bool
    run_id: str
    started_at: str
    provider: str
    cwd: str
    session_id: str
    tool_started: list[str]
    result_submissions: list[dict[str, Any]]
    text: str
    terminal_type: str | None
    terminal: dict[str, Any] | None
    errors: list[str]


def _snapshot(run_id: str) -> ContextSnapshot:
    return ContextSnapshot(
        task_id=f"mcp-smoke-{run_id}",
        agent_run_id=f"run-{run_id}",
        state_version=1,
        content_json=json.dumps(
            {
                "task": {
                    "title": "EditBoard MCP smoke test",
                    "description": "Verify submit_turn_result is visible and callable.",
                },
                "message": {
                    "kind": "user_request",
                    "from": "user",
                    "to": "coordinator",
                    "content": "Smoke test only. Submit complete_task.",
                },
                "collaboration": {
                    "members": [
                        {"profile_id": "coordinator", "display_name": "协调者"},
                        {"profile_id": "writer", "display_name": "写手"},
                    ]
                },
            },
            ensure_ascii=False,
        ),
    )


async def run_smoke(*, cwd: Path, provider_name: str, model: str | None) -> SmokeReport:
    started_at = datetime.now(UTC).isoformat()
    run_id = str(uuid4())
    submissions: list[dict[str, Any]] = []

    async def handler(args: dict[str, Any], context: TurnExecutionContext) -> dict[str, Any]:
        record = {
            "accepted": True,
            "args": args,
            "context": asdict(context),
            "run_id": run_id,
            "started_at": started_at,
        }
        submissions.append(record)
        return record

    register_builtin_backends()
    provider = get_provider(provider_name)
    if not await provider.health_check():
        raise ProviderError(
            "provider_unavailable",
            f"Provider '{provider_name}' failed its health check.",
        )

    snapshot = _snapshot(run_id)
    runtime_tool = build_submission_tool("coordinator", snapshot, handler)
    provider_options = {"model": model} if model else {}
    session = await provider.create_session(
        SessionCreateRequest(
            profile_id="coordinator",
            cwd=str(cwd),
            task_id=f"mcp-smoke-{run_id}",
            session_title=f"EditBoard MCP smoke {run_id[:8]}",
            system_instruction=(
                "You are running an EditBoard MCP visibility smoke test. "
                "You must call mcp__editboard__submit_turn_result exactly once. "
                "Do not use Agent or other tools for this test."
            ),
            provider_options=provider_options,
            runtime_tools=(runtime_tool,),
        )
    )

    context = TurnExecutionContext(
        task_id=f"mcp-smoke-{run_id}",
        agent_run_id=f"run-{run_id}",
        wake_request_id=f"wake-{run_id}",
        session_binding_id=f"binding-{run_id}",
        profile_id="coordinator",
        state_version=1,
    )
    prompt = (
        f"Smoke run ID: {run_id}. Started at: {started_at}.\n"
        "Verify the EditBoard runtime tool by calling "
        "mcp__editboard__submit_turn_result exactly once with these fields:\n"
        "state=completed, summary='MCP smoke tool is callable', "
        "routing_action=complete_task, reason='The smoke test only verifies tool visibility'.\n"
        "After the tool call, briefly state whether the tool call succeeded."
    )

    text_parts: list[str] = []
    tool_started: list[str] = []
    result_submissions: list[dict[str, Any]] = []
    terminal_type: str | None = None
    terminal: dict[str, Any] | None = None

    async for event in provider.run_turn(
        session,
        TurnRequest(
            prompt=prompt,
            max_turns=3,
            provider_options=provider_options,
            runtime_tools=(runtime_tool,),
            execution_context=context,
        ),
    ):
        if event.type == "text_delta":
            text_parts.append(str(event.data or ""))
        elif event.type == "tool_started":
            data = event.data or {}
            tool_started.append(str(data.get("name") or ""))
        elif event.type == "result_submitted":
            result_submissions.append(dict(event.data or {}))
        elif event.type in {"completed", "failed"}:
            terminal_type = event.type
            terminal = dict(event.data or {})

    await provider.close_session(session)

    errors: list[str] = []
    expected_tool = "mcp__editboard__submit_turn_result"
    if expected_tool not in tool_started:
        errors.append(f"expected tool_started for {expected_tool}, got {tool_started}")
    if not result_submissions:
        errors.append("provider emitted no result_submitted event")
    if not submissions:
        errors.append("runtime tool handler was not invoked")
    if terminal_type != "completed":
        errors.append(f"turn did not complete successfully: {terminal_type}")

    return SmokeReport(
        ok=not errors,
        run_id=run_id,
        started_at=started_at,
        provider=provider_name,
        cwd=str(cwd),
        session_id=session.external_id,
        tool_started=tool_started,
        result_submissions=result_submissions,
        text="".join(text_parts).strip(),
        terminal_type=terminal_type,
        terminal=terminal,
        errors=errors,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", default="claude-code")
    parser.add_argument("--cwd", required=True, type=Path)
    parser.add_argument("--model")
    parser.add_argument(
        "--confirm-live",
        action="store_true",
        help="Confirm real Claude Code calls, local transcript writes, and possible cost.",
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    if not args.confirm_live:
        raise SystemExit("Refusing live Claude calls without --confirm-live")
    cwd = args.cwd.expanduser().resolve()
    if not cwd.is_dir():
        raise SystemExit(f"--cwd is not a directory: {cwd}")
    try:
        report = asyncio.run(run_smoke(cwd=cwd, provider_name=args.provider, model=args.model))
        payload = asdict(report)
    except ProviderError as exc:
        payload = {
            "ok": False,
            "provider": args.provider,
            "cwd": str(cwd),
            "error_code": exc.code,
            "error": str(exc),
            "retryable": exc.retryable,
        }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if payload.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
