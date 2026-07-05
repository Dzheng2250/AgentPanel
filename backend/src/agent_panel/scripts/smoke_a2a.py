"""Reproducible live Claude smoke for coordinator-centered A2A routing."""

from __future__ import annotations

import argparse
import asyncio
import json
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from agent_panel.backends import get_provider, register_builtin_backends
from agent_panel.control_plane.dispatcher import Dispatcher
from agent_panel.control_plane.service import ControlPlaneService
from agent_panel.db.control_plane_models import (
    A2AMessage,
    DispatchDecision,
    SessionOutput,
    TaskWorkflow,
    WakeRequest,
)
from agent_panel.db.models import AgentGroup, AgentGroupMembership, AgentProfile, Base, Task

COORDINATOR_PROMPT = """You are the only semantic router for this task. Always call
submit_turn_result. For each inbound message submit exactly one routing_proposal. Route the initial
user request to dougen. Route dougen's setup to penggen. Reply with penggen's response to dougen.
After dougen produces the final combined exchange, complete_task. Preserve Chinese dialogue content.
"""
DOUGEN_PROMPT = """你是相声逗哏。首次收到用户任务时，用 outbound_message 给捧哏抛出一句话。
收到捧哏回复后，用 outbound_message 输出完整的一问一答，并提示任务可以完成。始终调用
submit_turn_result，不提交 routing_proposal。"""
PENGGEN_PROMPT = """你是相声捧哏。收到逗哏的话后，用 outbound_message 给出一句简短捧哏回应。
始终调用 submit_turn_result，不提交 routing_proposal。"""


async def run_live(*, cwd: str, max_steps: int) -> dict:
    run_id = str(uuid4())
    started_at = datetime.now(UTC).isoformat()
    with tempfile.TemporaryDirectory(prefix="editboard-a2a-smoke-") as temp_dir:
        db_path = Path(temp_dir) / "smoke.db"
        engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}")
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        task_id = f"a2a-smoke-{run_id}"
        async with factory() as session, session.begin():
            session.add(AgentGroup(id="xiangsheng", name="相声组", scenario="smoke"))
            for profile_id, name, role, prompt in (
                ("coordinator", "协调者", "facilitator", COORDINATOR_PROMPT),
                ("dougen", "逗哏", "custom", DOUGEN_PROMPT),
                ("penggen", "捧哏", "custom", PENGGEN_PROMPT),
            ):
                session.add(
                    AgentProfile(
                        id=profile_id,
                        display_name=name,
                        role=role,
                        backend="claude-code",
                        git_user_name=name,
                        git_user_email=f"{profile_id}@example.test",
                        system_prompt=prompt,
                    )
                )
            session.add(AgentGroupMembership(group_id="xiangsheng", agent_profile_id="dougen"))
            session.add(AgentGroupMembership(group_id="xiangsheng", agent_profile_id="penggen"))
            session.add(
                Task(
                    id=task_id,
                    title=f"相声路由 smoke {started_at}",
                    description="由逗哏和捧哏完成恰好一轮一问一答，然后结束任务。",
                    workspace_path=str(Path(cwd).resolve()),
                    group_id="xiangsheng",
                )
            )
        service = ControlPlaneService(factory)
        dispatcher = Dispatcher(factory, service, poll_interval=0.05)
        register_builtin_backends()
        provider = get_provider("claude-code")
        dispatcher._providers["claude-code"] = provider
        await service.bootstrap_task(task_id)
        steps = 0
        try:
            while steps < max_steps:
                request_id = await dispatcher.lease_next()
                if request_id is None:
                    break
                await dispatcher.execute(request_id)
                steps += 1
                async with factory() as session:
                    workflow = await session.get(TaskWorkflow, task_id)
                    if workflow and workflow.status in {"completed", "paused", "failed"}:
                        break
            async with factory() as session:
                workflow = await session.get(TaskWorkflow, task_id)
                messages = (
                    (
                        await session.execute(
                            select(A2AMessage)
                            .where(A2AMessage.task_id == task_id)
                            .order_by(A2AMessage.created_at)
                        )
                    )
                    .scalars()
                    .all()
                )
                requests = (
                    (
                        await session.execute(
                            select(WakeRequest).where(WakeRequest.task_id == task_id)
                        )
                    )
                    .scalars()
                    .all()
                )
                outputs = (
                    (
                        await session.execute(
                            select(SessionOutput).where(SessionOutput.task_id == task_id)
                        )
                    )
                    .scalars()
                    .all()
                )
            async with factory() as session:
                decisions = (
                    (
                        await session.execute(
                            select(DispatchDecision)
                            .where(DispatchDecision.task_id == task_id)
                            .order_by(DispatchDecision.created_at)
                        )
                    )
                    .scalars()
                    .all()
                )
            routes = [
                {
                    "kind": item.kind,
                    "from": item.logical_from_id,
                    "to": item.logical_to_id,
                    "content": item.content,
                }
                for item in messages
            ]
            expected = [("user", "dougen"), ("dougen", "penggen"), ("penggen", "dougen")]
            actual = [
                (item.logical_from_id, item.logical_to_id)
                for item in messages
                if item.kind in {"delegation", "reply"}
            ]
            return {
                "ok": bool(workflow and workflow.status == "completed" and actual[:3] == expected),
                "run_id": run_id,
                "started_at": started_at,
                "task_id": task_id,
                "database": str(db_path),
                "database_is_temporary": True,
                "workflow_status": workflow.status if workflow else "missing",
                "steps": steps,
                "request_statuses": [item.status for item in requests],
                "total_cost_usd": sum(item.cost_usd for item in outputs),
                "results": [json.loads(item.envelope_json or "{}") for item in outputs],
                "decisions": [
                    {"action": item.action, "reason_code": item.reason_code} for item in decisions
                ],
                "routes": routes,
            }
        finally:
            close_all = getattr(provider, "close_all", None)
            if close_all is not None:
                await close_all()
            await engine.dispose()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cwd", required=True, help="Workspace exposed to Claude sessions")
    parser.add_argument("--max-steps", type=int, default=10)
    parser.add_argument(
        "--confirm-live",
        action="store_true",
        help="Required acknowledgement that this invokes Claude and incurs cost",
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    if not args.confirm_live:
        raise SystemExit("Refusing live provider calls without --confirm-live")
    report = asyncio.run(run_live(cwd=args.cwd, max_steps=args.max_steps))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
