"""Coordinator agent - 永远在线的 facilitator。"""

from __future__ import annotations

import logging

from agent_panel.agents.base import Agent
from agent_panel.db.models import AgentProfile

log = logging.getLogger(__name__)


class CoordinatorAgent(Agent):
    """协调者。启动后一直在线，处理 aligning 阶段 + 阶段切换 + idle 检测。"""

    async def bootstrap(self, *, cwd: str, task_id: str) -> None:
        """启动 coordinator session。

        Per REQUIREMENTS §2.1: coordinator session is also task-bound (v0.3.3+).
        task_id is REQUIRED — even system-level coordinators belong to a task.
        """
        await self.start(cwd=cwd, task_id=task_id)
        self.ctx.task_id = task_id
        log.info(f"coordinator bootstrapped at {cwd} task={task_id[:8]}...")

    async def start_aligning_phase(self, *, task_id: str, task_title: str,
                                    task_description: str) -> None:
        """任务创建后，发起对齐阶段的开场问询。"""
        from agent_panel.prompts.loader import SnapshotContext
        snap = SnapshotContext(
            task_id=task_id,
            task_title=task_title,
            task_description=task_description,
            workspace_path="(any)",
            trigger_reason="new_task",
        )
        opening_prompt = (
            f"新任务刚创建：\n\n"
            f"**标题**: {task_title}\n"
            f"**描述**: {task_description}\n\n"
            f"作为协调者，请主动发问：\n"
            f"1. 这个任务具体的成功标准是什么？\n"
            f"2. 有哪些约束（技术栈、时间、性能）？\n"
            f"3. 哪些边界（明确不做的事）？\n"
            f"4. 用户希望哪个 agent 主导？\n\n"
            f"问完后等用户回应。"
        )
        await self.wake_with(
            prompt_addition=opening_prompt,
            snapshot=snap,
            stage="aligning",
            trigger="mentioned",
        )