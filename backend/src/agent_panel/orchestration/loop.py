"""Orchestration loop - per-WI 状态机。

详见 docs/ARCHITECTURE.md §9。
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Any

from agent_panel.agents import AgentManager
from agent_panel.core.writer_lock import WriterLock
from agent_panel.db.models import WorkItem
from agent_panel.db.repo import (
    AgentRepo,
    EventRepo,
    GroupRepo,
    MessageRepo,
    TaskRepo,
    WorkItemRepo,
)
from agent_panel.db.repo.event_repo import DecisionRepo
from agent_panel.db.session import SessionLocal
from agent_panel.orchestration.quorum import evaluate_quorum
from agent_panel.orchestration.router import MessageRouter

log = logging.getLogger(__name__)


class OrchestrationLoop:
    """协调状态机：commit → review → quorum → next。"""

    def __init__(
        self,
        *,
        agent_manager: AgentManager,
        writer_lock: WriterLock,
        message_router: MessageRouter,
        quorum_required: int = 2,
    ):
        self.agents = agent_manager
        self.lock = writer_lock
        self.router = message_router
        self.quorum_required = quorum_required

    async def start_new_task(self, task_id: str) -> None:
        """新任务：为该 task 的所有 role 启动 CLI session（cwd=task.workspace_path）。

        关键设计：
        - 每个 (role, task) 在 Claude UI 里有独立 session（jsonl 在
          ~/.claude/projects/<workspace-hash>/<sid>.jsonl）
        - task 创建时主动 bootstrap 该 group 的所有 role；新 task → 新 session，
          即使与已删 task 同 cwd 也会重新 CLI bootstrap
        - 走 agent.start(cwd=task.workspace_path, task_id=task.id)：
          按 (profile, task) 查 DB，有就 resume，没有就 CLI bootstrap 一个新的
        - 删除 task 只在 DB 把 agent_sessions.is_active 置 False，
          Claude 的 jsonl 文件原封不动留在 ~/.claude —— 那是 Claude Code 的事
        """
        async with SessionLocal() as s:
            task = await TaskRepo(s).get(task_id)
            if task is None:
                return
            gr = GroupRepo(s)
            members = await gr.get_members(task.group_id)
            member_ids = {m.agent_profile_id for m, _ in members}
            agent_profiles = [p for _, p in members if p.role != "user"]

        # 1. 给所有非 user role 启动 session（cwd=task.workspace_path）
        started = []
        for profile in agent_profiles:
            try:
                agent = await self.agents.get_or_create_agent(profile.id)
                # 如果 agent 已有 session 且绑定的 task_id == 当前 task，跳过 — 让 _wake_agent 处理
                # （key 是 (profile, task)，不是 (profile, cwd)）
                existing_task_id = getattr(agent.ctx, "task_id", None)
                if (
                    agent.ctx.session
                    and agent.ctx.session.cwd == task.workspace_path
                    and existing_task_id == task_id
                ):
                    started.append(profile.id)
                    continue
                # 切到新 task 的 session；可能复用旧（如果同 task）也可能新建
                await agent.start(cwd=task.workspace_path, task_id=task_id)
                agent.ctx.task_id = task_id  # 标记当前 session 是给哪个 task 用的
                started.append(profile.id)
                log.info(
                    f"start_new_task: {profile.id} session="
                    f"{agent.ctx.session.external_id[:8]}... @ {task.workspace_path} task={task_id[:8]}"
                )
            except Exception as e:
                log.warning(f"start_new_task: failed to start {profile.id}: {e}")
                # 把失败也写到 events 表（用户能在 UI / API 看到）
                try:
                    async with SessionLocal() as s:
                        await EventRepo(s).append(
                            "agent.start_failed",
                            actor_id=profile.id,
                            task_id=task_id,
                            payload={
                                "profile_id": profile.id,
                                "cwd": task.workspace_path,
                                "error": str(e),
                                "error_type": type(e).__name__,
                            },
                        )
                        await s.commit()
                    log.info(f"start_new_task: recorded start_failed event for {profile.id}")
                except Exception as ee:
                    log.exception(f"failed to record start_failed event: {ee}")

        # 2. 只有 coordinator 在 group 内时，才发 aligning（不强制掺一脚）
        if "coordinator" not in member_ids:
            log.info(
                f"start_new_task: coordinator not in group[{task.group_id}] members, "
                f"skipping aligning bootstrap"
            )
            return

        coord = self.agents.get("coordinator")
        if coord is None:
            log.warning("coordinator not loaded, skipping aligning bootstrap")
            return

        # Per docs/REQUIREMENTS.md §2：coordinator session 也按 task-bound。
        # 如果 cache 里的 coord 还没 session（多数情况：第一次 wake），
        # 按 task 启动一个新 session（lookup (coordinator, task_id)）。
        if coord.ctx.session is None:
            try:
                await coord.start(cwd=task.workspace_path, task_id=task_id)
                coord.ctx.task_id = task_id
                log.info(
                    f"start_new_task: coordinator session={coord.ctx.session.external_id[:8]}... "
                    f"@ {task.workspace_path} task={task_id[:8]}"
                )
            except Exception as e:
                log.warning(f"start_new_task: failed to start coordinator: {e}")
                # 没 session 就别 wake 了——下条用户消息由 router lazy-start

        from agent_panel.prompts.loader import SnapshotContext
        snap = SnapshotContext(
            task_id=task_id,
            task_title=task.title,
            task_description=task.description,
            workspace_path=task.workspace_path,
        )
        prompt = (
            f"新任务已创建：\n\n"
            f"**标题**: {task.title}\n"
            f"**描述**: {task.description}\n\n"
            f"请主动追问：成功标准？约束？边界？谁来主导？"
        )
        await coord.wake_with(prompt_addition=prompt, snapshot=snap, stage="aligning", trigger="mentioned")

    async def trigger_planning(self, task_id: str, alignment_summary: str) -> None:
        """aligning 共识后，architect 拆 WI。"""
        async with SessionLocal() as s:
            task = await TaskRepo(s).get(task_id)
            if task is None:
                return
            gr = GroupRepo(s)
            members = await gr.get_members(task.group_id)
            available = [p.id for _, p in members if p.role == "writer"]

        architect = self.agents.get("architect")
        if architect is None:
            log.warning("architect not loaded")
            return
        await architect.plan(
            task_id=task_id,
            task_title=task.title,
            task_description=task.description,
            alignment_summary=alignment_summary,
            workspace=task.workspace_path,
            available_writers=available,
        )

    async def handle_commit(
        self,
        *,
        work_item_id: str,
        what: str,
        why: str,
        how: str,
        files_changed: list[dict],
        commit_sha: str | None,
        session_id: str,
        cost_usd: float,
        duration_ms: int,
    ) -> None:
        """writer commit 后：发 commit_ref message + 触发所有 reviewer。"""
        async with SessionLocal() as s:
            wi = await WorkItemRepo(s).get(work_item_id)
            if wi is None:
                return
            task = await TaskRepo(s).get(wi.task_id)
            if task is None:
                return

            # 1. 存 commit message
            attachments = [
                {"title": f"commit: {commit_sha or '(no git commit)'}",
                 "url": commit_sha or "",
                 "kind": "commit"}
            ]
            await self.router.dispatch(
                author_id=session_id,
                author_type="agent",
                type="commit_ref",
                content=f"**WI-{wi.sequence}: {wi.title}**\n\n**What**: {what}\n**Why**: {why}\n**How**: {how}",
                task_id=task.id,
                work_item_id=work_item_id,
                attachments=attachments,
                commit_sha=commit_sha,
            )

            # 2. 更新 WI 状态 + 重置 votes
            await WorkItemRepo(s).update_status(work_item_id, "reviewing")
            await WorkItemRepo(s).reset_votes(work_item_id)
            await EventRepo(s).append("commit.created", task_id=task.id, work_item_id=work_item_id,
                                      payload={"sha": commit_sha, "cost_usd": cost_usd})

            # 3. 释放 lock
            await self.lock.force_release(reason="committed")
            await s.commit()

        # 4. 找 reviewer（在 task 所在组的 reviewer-role 成员）
        async with SessionLocal() as s:
            gr = GroupRepo(s)
            members = await gr.get_members(task.group_id)
            reviewer_profiles = [p for _, p in members if p.role == "reviewer"]

        # 5. 触发每个 reviewer
        for profile in reviewer_profiles:
            reviewer = await self.agents.get_or_create_agent(profile.id)
            await reviewer.review_commit(
                commit={"what": what, "why": why, "how": how, "sha": commit_sha},
                work_item_id=work_item_id,
                work_item_title=wi.title,
                work_item_description=wi.description,
                writer_session_id=session_id,
                workspace=task.workspace_path,
                task_id=task.id,
                task_title=task.title,
            )

    async def handle_decision(
        self,
        *,
        work_item_id: str,
        reviewer_profile_id: str,
        reviewer_session_id: str,
        verdict: str,
        severity: str = "normal",
        text: str = "",
        commit_sha: str | None = None,
    ) -> None:
        """reviewer 投完一票后：存 decision + 检查 quorum。"""
        async with SessionLocal() as s:
            await DecisionRepo(s).create(
                work_item_id=work_item_id,
                reviewer_profile_id=reviewer_profile_id,
                reviewer_session_id=reviewer_session_id,
                verdict=verdict,
                severity=severity,
                text=text,
                commit_sha=commit_sha,
            )

            # 更新 vote tally
            wi_repo = WorkItemRepo(s)
            if verdict == "approve":
                await wi_repo.increment_vote(work_item_id, approve=1)
            elif verdict == "request_changes":
                await wi_repo.increment_vote(work_item_id, reject=1)
            elif verdict == "block":
                await wi_repo.increment_vote(work_item_id, block=1)
            await s.commit()

            # 取最新 tally
            wi = await wi_repo.get(work_item_id)

        if wi is None:
            return

        result = evaluate_quorum(
            approve=wi.approve_count,
            reject=wi.reject_count,
            block=wi.block_count,
            required=self.quorum_required,
        )

        async with SessionLocal() as s:
            wi_repo = WorkItemRepo(s)
            if result.reached:
                await wi_repo.update_status(work_item_id, "summarizing")
                await EventRepo(s).append("quorum.reached",
                                          work_item_id=work_item_id,
                                          payload={"approve": result.approve,
                                                   "reject": result.reject})
            elif result.next_status == "writing":
                # 找到 writer 让他修改
                await wi_repo.update_status(work_item_id, "executing")
                # 重新抢 lock + 唤醒 writer
                await self._wake_writer_for_revision(work_item_id, text)
            await s.commit()

    async def _wake_writer_for_revision(self, work_item_id: str, review_text: str) -> None:
        """找当前 WI 的 writer profile，让 TA 根据反馈修改。

        Per docs/REQUIREMENTS.md §3.2：本轮 wake 的 prompt 只用本轮的 review_text，
        不再额外从 messages 表拉「最近 N 条」作为 history —— 那是 SDK/JSONL 的事。
        """
        async with SessionLocal() as s:
            wi = await WorkItemRepo(s).get(work_item_id)
            if wi is None or wi.current_writer_profile_id is None:
                return
            writer = await self.agents.get_or_create_agent(wi.current_writer_profile_id)
            task = await TaskRepo(s).get(wi.task_id)
            if task is None:
                return

        await writer.revise_from_review(
            review_text=review_text,
            workspace=task.workspace_path,
            task_id=task.id,
            task_title=task.title,
            work_item_id=work_item_id,
            work_item_title=wi.title,
            work_item_description=wi.description,
        )

    async def handle_summary(self, work_item_id: str, summary: str, session_id: str) -> None:
        """writer 写完 summary，WI done。"""
        async with SessionLocal() as s:
            wi = await WorkItemRepo(s).get(work_item_id)
            if wi is None:
                return
            task = await TaskRepo(s).get(wi.task_id)

            # 发 summary message
            await self.router.dispatch(
                author_id=session_id,
                author_type="agent",
                type="summary",
                content=summary,
                task_id=wi.task_id,
                work_item_id=work_item_id,
            )
            # 标记 done
            await WorkItemRepo(s).update_status(work_item_id, "done")
            from agent_panel.db.models import _utcnow
            wi = await WorkItemRepo(s).get(work_item_id)
            wi.finished_at = _utcnow()
            await s.commit()

            # 下一个 WI 自动开始
            next_wi = await WorkItemRepo(s).list_for_task(wi.task_id)
            pending = [w for w in next_wi if w.status in ("pending", "planned")]
            if pending:
                next_wi = min(pending, key=lambda w: w.sequence)
                await WorkItemRepo(s).update_status(next_wi.id, "planned")
                await EventRepo(s).append("wi.next", work_item_id=next_wi.id,
                                          payload={"sequence": next_wi.sequence})
            else:
                # 所有 WI done，task done
                await TaskRepo(s).update_status(wi.task_id, "done")