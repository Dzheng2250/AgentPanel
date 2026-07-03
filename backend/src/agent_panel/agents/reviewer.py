"""Reviewer agent - 评审 writer 的 commit。"""

from __future__ import annotations

import logging

from agent_panel.agents.base import Agent
from agent_panel.db.models import AgentProfile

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
        from agent_panel.backends import BackendOptions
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
            extra={"commit_what": commit.get("what", ""),
                   "commit_why": commit.get("why", ""),
                   "commit_how": commit.get("how", "")},
        )

        # 关键：reviewer 用 resume= 加载 writer session（看历史）
        # 通过 backend.resume 而不是 start_session
        # system_prompt="" 让 backend 沿用 session 自身锁定的（启动时已注入）
        opts = BackendOptions(
            system_prompt="",
            permission_mode="default",
            max_turns=2,
            # resume 通过 extra 传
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

        self.ctx.is_streaming = True
        try:
            async for ev in self.backend.resume(
                session_id=writer_session_id,
                cwd=workspace,
                prompt=prompt,
                options=opts,
            ):
                await self._emit(ev)
        finally:
            self.ctx.is_streaming = False