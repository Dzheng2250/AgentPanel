"""Reviewer agent - 评审 writer 的 commit。"""

from __future__ import annotations

import logging

from agent_panel.agents.base import Agent

log = logging.getLogger(__name__)


class ReviewerAgent(Agent):
    """Reviewer 角色：reviewer 用 resume= 加载 writer session 输出 verdict。"""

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

        # Temporary compatibility: review in the writer's provider session.
        writer_session = await self.runtime.restore_external_session(
            external_id=writer_session_id,
            profile_id="writer-session",
            cwd=workspace,
        )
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
