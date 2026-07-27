"""Task repository."""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_panel.core.ws_hub import broadcast_event
from agent_panel.db.models import Task


class TaskRepo:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def create(
        self,
        *,
        title: str,
        description: str,
        workspace_path: str,
        group_id: str,
        created_by: str = "user",
        config_json: str = "{}",
    ) -> Task:
        task = Task(
            title=title,
            description=description,
            workspace_path=workspace_path,
            group_id=group_id,
            created_by=created_by,
            config_json=config_json,
        )
        self.session.add(task)
        await self.session.flush()
        return task

    async def get(self, task_id: str) -> Task | None:
        return await self.session.get(Task, task_id)

    async def list(
        self,
        *,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Sequence[Task]:
        stmt = select(Task).order_by(Task.created_at.desc()).limit(limit).offset(offset)
        if status:
            stmt = stmt.where(Task.status == status)
        result = await self.session.execute(stmt)
        return result.scalars().all()

    async def update_status(self, task_id: str, status: str) -> None:
        task = await self.session.get(Task, task_id)
        if task:
            task.status = status
            from agent_panel.db.models import _utcnow
            task.updated_at = _utcnow()
            await self.session.flush()
            await broadcast_event(
                {"type": "task_status", "task_id": task_id, "status": status}
            )

    async def add_cost(self, task_id: str, cost_usd: float) -> None:
        task = await self.session.get(Task, task_id)
        if task:
            task.total_cost_usd = (task.total_cost_usd or 0.0) + cost_usd
            await self.session.flush()

    async def with_work_items(self, task_id: str) -> Task | None:
        from sqlalchemy.orm import selectinload

        stmt = (
            select(Task)
            .where(Task.id == task_id)
            .options(selectinload(Task.work_items))
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()
