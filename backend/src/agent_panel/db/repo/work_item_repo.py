"""WorkItem repository."""

from __future__ import annotations

from typing import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_panel.db.models import WorkItem


class WorkItemRepo:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def create(
        self,
        *,
        task_id: str,
        sequence: int,
        title: str,
        description: str,
        planned_by_session_id: str | None = None,
    ) -> WorkItem:
        wi = WorkItem(
            task_id=task_id,
            sequence=sequence,
            title=title,
            description=description,
            planned_by_session_id=planned_by_session_id,
        )
        self.session.add(wi)
        await self.session.flush()
        return wi

    async def get(self, work_item_id: str) -> WorkItem | None:
        return await self.session.get(WorkItem, work_item_id)

    async def list_for_task(self, task_id: str) -> Sequence[WorkItem]:
        stmt = (
            select(WorkItem)
            .where(WorkItem.task_id == task_id)
            .order_by(WorkItem.sequence)
        )
        result = await self.session.execute(stmt)
        return result.scalars().all()

    async def update_status(self, work_item_id: str, status: str) -> None:
        wi = await self.session.get(WorkItem, work_item_id)
        if wi:
            wi.status = status
            await self.session.flush()

    async def set_writer(
        self,
        work_item_id: str,
        session_id: str,
        profile_id: str,
        role: str,
        locked_at: str,
    ) -> None:
        wi = await self.session.get(WorkItem, work_item_id)
        if wi:
            wi.current_writer_session_id = session_id
            wi.current_writer_profile_id = profile_id
            wi.current_writer_role = role
            wi.locked_at = locked_at
            wi.lock_heartbeat_at = locked_at
            await self.session.flush()

    async def heartbeat(self, work_item_id: str, ts: str) -> None:
        wi = await self.session.get(WorkItem, work_item_id)
        if wi:
            wi.lock_heartbeat_at = ts
            await self.session.flush()

    async def clear_writer(self, work_item_id: str) -> None:
        wi = await self.session.get(WorkItem, work_item_id)
        if wi:
            wi.current_writer_session_id = None
            wi.current_writer_profile_id = None
            wi.current_writer_role = None
            wi.locked_at = None
            wi.lock_heartbeat_at = None
            await self.session.flush()

    async def get_current_writer(self) -> WorkItem | None:
        stmt = (
            select(WorkItem)
            .where(WorkItem.current_writer_session_id.is_not(None))
            .order_by(WorkItem.locked_at.desc())
            .limit(1)
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def increment_vote(
        self, work_item_id: str, *, approve: int = 0, reject: int = 0, block: int = 0,
    ) -> None:
        wi = await self.session.get(WorkItem, work_item_id)
        if wi:
            wi.approve_count += approve
            wi.reject_count += reject
            wi.block_count += block
            await self.session.flush()

    async def reset_votes(self, work_item_id: str) -> None:
        wi = await self.session.get(WorkItem, work_item_id)
        if wi:
            wi.approve_count = 0
            wi.reject_count = 0
            wi.block_count = 0
            await self.session.flush()