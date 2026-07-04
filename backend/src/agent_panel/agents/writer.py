"""Writer agent - 持有 writer lock 做实际写工作。"""

from __future__ import annotations

import logging

from agent_panel.agents.base import Agent
from agent_panel.db.models import AgentProfile

log = logging.getLogger(__name__)


class WriterAgent(Agent):
    """Writer 角色：抢锁、写代码、commit、释放。"""

    async def start_wi(self, *, work_item_id: str, work_item_title: str,
                        work_item_description: str, workspace: str,
                        task_id: str, task_title: str, task_description: str) -> None:
        """开始一个 work item。"""
        from agent_panel.prompts.loader import SnapshotContext
        self.ctx.current_work_item_id = work_item_id
        snap = SnapshotContext(
            task_id=task_id,
            task_title=task_title,
            task_description=task_description,
            workspace_path=workspace,
            work_item_id=work_item_id,
            work_item_title=work_item_title,
            work_item_description=work_item_description,
            work_item_status="executing",
            trigger_reason="new_wi",
        )
        prompt = (
            f"开始 WI: {work_item_title}\n\n"
            f"**描述**: {work_item_description}\n\n"
            f"请：\n"
            f"1. 探查工作目录（Read / Glob / Grep）\n"
            f"2. 设计方案\n"
            f"3. 实现（Write / Edit）\n"
            f"4. **频繁 git commit**（每完成一个小逻辑）\n"
            f"5. 完成时调用 /api/work_items/{work_item_id}/commit 提交\n\n"
            f"记住：你持有 writer lock，独占写权限。"
        )
        await self.wake_with(
            prompt_addition=prompt,
            snapshot=snap,
            stage="executing",
            trigger="mentioned",
        )

    async def revise_from_review(self, *, review_text: str, workspace: str,
                                  task_id: str, task_title: str,
                                  work_item_id: str, work_item_title: str,
                                  work_item_description: str) -> None:
        """reviewer 拒绝后，根据本轮 review_text 修改。

        Per docs/REQUIREMENTS.md §3.2：
        - SnapshotContext.recent_messages **不填** —— 跨 wake 记忆是 SDK/JSONL 的事
        - 本轮 prompt_addition 只用本轮的 review_text（orchestrator 把上一轮的 verdict
          text 透传过来，不再额外从 messages 表拉历史）
        """
        from agent_panel.prompts.loader import SnapshotContext
        snap = SnapshotContext(
            task_id=task_id,
            task_title=task_title,
            task_description="(see work item)",
            workspace_path=workspace,
            work_item_id=work_item_id,
            work_item_title=work_item_title,
            work_item_description=work_item_description,
            work_item_status="executing",
            trigger_reason="review_rejected",
        )
        prompt = (
            f"reviewer 给了反馈，需要修改：\n\n{review_text}\n\n"
            f"请分析反馈，修改代码，重新 commit。"
        )
        await self.wake_with(
            prompt_addition=prompt,
            snapshot=snap,
            stage="executing",
            trigger="mentioned",
        )