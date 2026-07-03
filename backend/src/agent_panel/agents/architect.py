"""Architect agent - 拆解任务为 work items。"""

from __future__ import annotations

import logging

from agent_panel.agents.base import Agent

log = logging.getLogger(__name__)


class ArchitectAgent(Agent):
    """Architect 角色：aligning 共识后，拆出 work items。"""

    async def plan(
        self,
        *,
        task_id: str,
        task_title: str,
        task_description: str,
        alignment_summary: str,
        workspace: str,
        available_writers: list[str],
    ) -> None:
        from agent_panel.prompts.loader import SnapshotContext
        snap = SnapshotContext(
            task_id=task_id,
            task_title=task_title,
            task_description=task_description,
            workspace_path=workspace,
            trigger_reason="aligning_done",
            extra={
                "alignment_summary": alignment_summary,
                "available_writers": ", ".join(available_writers),
            },
        )
        prompt = (
            f"任务对齐完成。请拆解为 work items。\n\n"
            f"**对齐共识**:\n{alignment_summary}\n\n"
            f"**可用 writer**: {', '.join(available_writers)}\n\n"
            f"输出 plan message（详见 outputs/plan.md 模板）。"
        )
        await self.wake_with(
            prompt_addition=prompt,
            snapshot=snap,
            stage="planned",
            trigger="mentioned",
        )