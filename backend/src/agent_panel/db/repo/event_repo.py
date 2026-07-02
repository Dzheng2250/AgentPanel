"""Event (audit) + Decision repository."""

from __future__ import annotations

import json
from typing import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_panel.db.models import Decision, Event


class EventRepo:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def append(
        self,
        type: str,
        *,
        actor_id: str | None = None,
        task_id: str | None = None,
        work_item_id: str | None = None,
        payload: dict | None = None,
    ) -> Event:
        ev = Event(
            type=type,
            actor_id=actor_id,
            task_id=task_id,
            work_item_id=work_item_id,
            payload_json=json.dumps(payload or {}),
        )
        self.session.add(ev)
        await self.session.flush()
        return ev

    async def list_for_task(self, task_id: str, *, limit: int = 500) -> Sequence[Event]:
        stmt = (
            select(Event)
            .where(Event.task_id == task_id)
            .order_by(Event.ts)
            .limit(limit)
        )
        result = await self.session.execute(stmt)
        return result.scalars().all()


class DecisionRepo:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def create(
        self,
        *,
        work_item_id: str,
        reviewer_profile_id: str,
        reviewer_session_id: str,
        verdict: str,
        text: str = "",
        commit_sha: str | None = None,
        message_id: str | None = None,
        severity: str = "normal",
    ) -> Decision:
        d = Decision(
            work_item_id=work_item_id,
            reviewer_profile_id=reviewer_profile_id,
            reviewer_session_id=reviewer_session_id,
            verdict=verdict,
            severity=severity,
            text=text,
            commit_sha=commit_sha,
            message_id=message_id,
        )
        self.session.add(d)
        await self.session.flush()
        return d

    async def list_for_work_item(self, work_item_id: str) -> Sequence[Decision]:
        stmt = (
            select(Decision)
            .where(Decision.work_item_id == work_item_id)
            .order_by(Decision.created_at)
        )
        result = await self.session.execute(stmt)
        return result.scalars().all()