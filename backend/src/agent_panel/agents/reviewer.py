"""Reviewer agent - 评审 writer 的 commit。"""

from __future__ import annotations

import logging

from agent_panel.agents.base import Agent

log = logging.getLogger(__name__)


class ReviewerAgent(Agent):
    """Reviewer 角色：reviewer 用 resume= 加载 writer session 输出 verdict。

    **重要**：reviewer 不持有 session —— 借 writer 的 session 用。借来的 session
    必须不让 reviewer 关掉，否则 writer 后续 turn 就废了。
    因此 override `shutdown()` / `interrupt()` 为 no-op。
    """

    async def shutdown(self) -> None:
        """No-op: 不关闭借来的 writer session（runtime 拥有它）。"""
        return

    async def interrupt(self) -> None:
        """No-op: 不打断 writer 的 stream。"""
        return

    async def review_commit(
        self,
        *,
        commit: dict,
        work_item_id: str,
        work_item_title: str,
        work_item_description: str,
        writer_session_id: str,
        workspace: str,
        task_id: str,
        task_title: str,
    ) -> None:
        """评审一个 commit。"""
        from agent_panel.backends import PermissionPolicy, TurnRequest
        from agent_panel.prompts.loader import SnapshotContext

        snap = SnapshotContext(
            task_id=task_id,
            task_title=task_title,
            task_description="(see work item)",
            workspace_path=workspace,
            work_item_id=work_item_id,
            work_item_title=work_item_title,
            work_item_description=work_item_description,
            work_item_status="reviewing",
            trigger_reason="new_commit",
            extra={
                "commit_what": commit.get("what", ""),
                "commit_why": commit.get("why", ""),
                "commit_how": commit.get("how", ""),
            },
        )

        prompt = await self.loader.build_context_only(
            stage="reviewing",
            snapshot=snap,
            trigger="new_commit",
        )
        prompt += (
            f"\n\n---\n\n## 新 commit 详情\n\n"
            f"**What**: {commit.get('what', '')}\n"
            f"**Why**: {commit.get('why', '')}\n"
            f"**How**: {commit.get('how', '')}\n"
            f"**SHA**: {commit.get('sha', '(no git commit)')}\n"
        )

        # 借 writer session —— profile_id 默认 ""（不冒充任何 profile 当 owner）
        writer_session = await self.runtime.restore_external_session(
            external_id=writer_session_id,
            profile_id="",
            cwd=workspace,
        )
        # 让 _emit 能拿到非空 session_id（cost_update 不再丢失）
        self.ctx.session = writer_session
        self.ctx.task_id = task_id
        self.ctx.work_item_id = work_item_id
        self.ctx.current_text = ""
        self.ctx.is_streaming = True
        try:
            async for ev in self.runtime.run_turn(
                writer_session,
                TurnRequest(prompt=prompt, permission_policy=PermissionPolicy(), max_turns=2),
            ):
                await self._emit(ev)
        finally:
            self.ctx.is_streaming = False
            # 借来的 session 归还给 runtime / writer；reviewer 不持有
            self.ctx.session = None