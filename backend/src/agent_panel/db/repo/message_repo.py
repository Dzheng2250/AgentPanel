"""Message repository."""

from __future__ import annotations

from typing import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_panel.db.models import Attachment, Message


class MessageRepo:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def create(
        self,
        *,
        author_id: str,
        author_type: str,
        type: str,
        content: str,
        task_id: str | None = None,
        work_item_id: str | None = None,
        mentions: list[str] | None = None,
        attachments: list[dict] | None = None,
        parent_id: str | None = None,
        thread_root_id: str | None = None,
        interrupt: bool = False,
        pending_user_change: bool = False,
        commit_sha: str | None = None,
        decision_verdict: str | None = None,
        decision_severity: str | None = None,
    ) -> Message:
        import json
        msg = Message(
            task_id=task_id,
            work_item_id=work_item_id,
            author_id=author_id,
            author_type=author_type,
            type=type,
            content=content,
            mentions_json=json.dumps(mentions or []),
            attachments_json=json.dumps(attachments or []),
            parent_id=parent_id,
            thread_root_id=thread_root_id,
            interrupt=interrupt,
            pending_user_change=pending_user_change,
            commit_sha=commit_sha,
            decision_verdict=decision_verdict,
            decision_severity=decision_severity,
        )
        self.session.add(msg)
        await self.session.flush()
        return msg

    async def get(self, message_id: str) -> Message | None:
        return await self.session.get(Message, message_id)

    async def list_for_task(
        self, task_id: str, *, limit: int = 200,
    ) -> Sequence[Message]:
        stmt = (
            select(Message)
            .where(Message.task_id == task_id)
            .order_by(Message.created_at)
            .limit(limit)
        )
        result = await self.session.execute(stmt)
        return result.scalars().all()

    async def list_for_work_item(
        self, work_item_id: str, *, limit: int = 200,
    ) -> Sequence[Message]:
        stmt = (
            select(Message)
            .where(Message.work_item_id == work_item_id)
            .order_by(Message.created_at)
            .limit(limit)
        )
        result = await self.session.execute(stmt)
        return result.scalars().all()