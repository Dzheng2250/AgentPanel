"""Provider-independent session runtime and persistence."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator

from sqlalchemy import select

from agent_panel.backends.provider import AgentProvider
from agent_panel.backends.types import (
    ProviderSessionRef,
    RuntimeEvent,
    RuntimeResponse,
    SessionCreateRequest,
    TurnRequest,
)
from agent_panel.db.models import AgentSession
from agent_panel.db.session import SessionLocal


class AgentRuntimeService:
    """Owns session lookup/persistence; delegates SDK work to one provider."""

    def __init__(self, provider: AgentProvider):
        self.provider = provider

    async def open_session(
        self,
        request: SessionCreateRequest,
    ) -> tuple[ProviderSessionRef, bool]:
        """Open (or resume) the (profile, task) session.

        Lookup rule (docs/REQUIREMENTS.md §2):
        - If task_id given: match on (profile_id, task_id) AND is_active=True.
          Tasks own their own sessions; a new task in the same cwd = fresh session.
        - If task_id absent (system-level, legacy call): fall back to (profile_id, cwd).

        Task delete only flips `is_active=False`; the underlying Claude jsonl
        is never touched (out of scope — that's Claude Code CLI's domain).
        """
        async with SessionLocal() as session:
            stmt = select(AgentSession).where(
                AgentSession.agent_profile_id == request.profile_id,
                AgentSession.is_active.is_(True),
            )
            if request.task_id:
                stmt = stmt.where(AgentSession.task_id == request.task_id)
            else:
                # Legacy fallback for system-level callers (no task scope)
                stmt = stmt.where(AgentSession.cwd == request.cwd)
            stmt = stmt.order_by(AgentSession.created_at.desc()).limit(1)
            row = (await session.execute(stmt)).scalar_one_or_none()

        if row is not None:
            metadata = json.loads(row.metadata_json or "{}")
            ref = ProviderSessionRef(
                provider=self.provider.name,
                external_id=row.session_id,
                profile_id=request.profile_id,
                cwd=row.cwd,
                metadata=metadata,
            )
            return await self.provider.restore_session(ref), True

        ref = await self.provider.create_session(request)
        await self._persist_session(ref, task_id=request.task_id)
        return ref, False

    async def restore_external_session(
        self,
        *,
        external_id: str,
        profile_id: str,
        cwd: str,
    ) -> ProviderSessionRef:
        ref = ProviderSessionRef(
            provider=self.provider.name,
            external_id=external_id,
            profile_id=profile_id,
            cwd=cwd,
        )
        return await self.provider.restore_session(ref)

    def run_turn(
        self,
        session: ProviderSessionRef,
        request: TurnRequest,
    ) -> AsyncIterator[RuntimeEvent]:
        return self.provider.run_turn(session, request)

    async def run_turn_complete(
        self,
        session: ProviderSessionRef,
        request: TurnRequest,
    ) -> RuntimeResponse:
        text: list[str] = []
        response = RuntimeResponse(session_id=session.external_id)
        async for event in self.run_turn(session, request):
            if event.type == "text_delta" and event.data:
                text.append(str(event.data))
            elif event.type in {"completed", "failed"}:
                data = event.data or {}
                response.cost_usd = float(data.get("total_cost_usd") or 0.0)
                response.duration_ms = int(data.get("duration_ms") or 0)
                response.is_error = event.type == "failed"
                errors = data.get("errors") or []
                response.error = "; ".join(map(str, errors)) or None
        response.text = "".join(text)
        return response

    async def cancel_turn(self, session: ProviderSessionRef) -> None:
        await self.provider.cancel_turn(session)

    async def close_session(self, session: ProviderSessionRef) -> None:
        await self.provider.close_session(session)

    async def _persist_session(self, ref: ProviderSessionRef, *, task_id: str | None = None) -> None:
        metadata = {"provider": ref.provider, **ref.metadata}
        async with SessionLocal() as session:
            existing = (
                await session.execute(
                    select(AgentSession).where(AgentSession.session_id == ref.external_id)
                )
            ).scalar_one_or_none()
            if existing is None:
                session.add(
                    AgentSession(
                        id=str(uuid.uuid4()),
                        agent_profile_id=ref.profile_id,
                        session_id=ref.external_id,
                        cwd=ref.cwd,
                        task_id=task_id,
                        is_active=True,
                        is_streaming=False,
                        metadata_json=json.dumps(metadata),
                    )
                )
                await session.commit()
            elif task_id and existing.task_id != task_id:
                # Existing row from a previous task; rebind to the new task.
                # (Typically won't happen since open_session filters by task_id,
                # but guards against race / legacy data.)
                existing.task_id = task_id
                existing.is_active = True
                await session.commit()
