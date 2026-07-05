"""Provider-independent session runtime and persistence."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator

from sqlalchemy import select

from agent_panel.backends.provider import AgentProvider
from agent_panel.backends.types import (
    ProviderError,
    ProviderSessionRef,
    RuntimeEvent,
    RuntimeResponse,
    SessionCreateRequest,
    TurnRequest,
)
from agent_panel.db.models import AgentSession
from agent_panel.db.repo import AgentRepo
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

        Per docs/REQUIREMENTS.md §2.1: lookup = (profile_id, task_id, is_active=TRUE).
        Task delete only flips `is_active=False`; the underlying Claude jsonl
        is never touched (out of scope — that's Claude Code CLI's domain).
        """
        async with SessionLocal() as session:
            row = (
                await session.execute(
                    select(AgentSession)
                    .where(
                        AgentSession.agent_profile_id == request.profile_id,
                        AgentSession.task_id == request.task_id,
                        AgentSession.is_active.is_(True),
                    )
                    .order_by(AgentSession.created_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()

            if row is not None:
                metadata = json.loads(row.metadata_json or "{}")
                ref = ProviderSessionRef(
                    provider=self.provider.name,
                    external_id=row.session_id,
                    profile_id=request.profile_id,
                    cwd=row.cwd,
                    metadata=metadata,
                )
                # restore_session may itself hit the provider (cache warmup);
                # do it inside the same session context so any error short-circuits cleanly.
                return await self.provider.restore_session(ref), True

            # Bootstrap path: provider creates the live session, then we persist
            # the row in the same DB transaction. If the commit fails we must
            # roll back the provider session to avoid an orphaned Claude session.
            ref = await self.provider.create_session(request)
            try:
                await AgentRepo(session).upsert_session(
                    agent_profile_id=request.profile_id,
                    session_id=ref.external_id,
                    cwd=ref.cwd,
                    task_id=request.task_id,
                    metadata={"provider": ref.provider, **ref.metadata},
                )
                await session.commit()
            except Exception:
                # DB write failed after SDK has minted a session — try to close it
                # so we don't leak a live Claude process with no AgentSession row.
                log = __import__("logging").getLogger(__name__)
                log.exception(
                    f"persist session {ref.external_id[:8]}... failed; closing provider session"
                )
                with __import__("contextlib").suppress(Exception):
                    await self.provider.close_session(ref)
                raise
            return ref, False

    async def rename_session(self, session: ProviderSessionRef, title: str) -> ProviderSessionRef:
        if not self.provider.capabilities().session_titles:
            raise ProviderError(
                "unsupported_capability",
                f"Provider '{self.provider.name}' does not support session titles",
            )
        renamed = await self.provider.rename_session(session, title)
        async with SessionLocal() as db, db.begin():
            row = (
                await db.execute(
                    select(AgentSession).where(AgentSession.session_id == session.external_id)
                )
            ).scalar_one_or_none()
            if row is not None:
                metadata = json.loads(row.metadata_json or "{}")
                metadata["session_title"] = title.strip()
                row.metadata_json = json.dumps(metadata, ensure_ascii=False)
        return renamed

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

    async def list_sessions(self, *, task_id: str | None = None, profile_id: str | None = None):
        """列出活跃 sessions（供 UI / 调试使用）。

        - 不读 ~/.claude/ 任何文件（避免触碰 SDK 本地状态）
        - 仅读我们自己的 agent_sessions 表
        - 默认过滤 is_active=True
        """
        async with SessionLocal() as session:
            stmt = select(AgentSession).where(AgentSession.is_active.is_(True))
            if task_id:
                stmt = stmt.where(AgentSession.task_id == task_id)
            if profile_id:
                stmt = stmt.where(AgentSession.agent_profile_id == profile_id)
            stmt = stmt.order_by(AgentSession.created_at.desc())
            rows = (await session.execute(stmt)).scalars().all()
        return [
            ProviderSessionRef(
                provider=(
                    json.loads(r.metadata_json or "{}").get("provider") or self.provider.name
                ),
                external_id=r.session_id,
                profile_id=r.agent_profile_id,
                cwd=r.cwd,
                metadata=json.loads(r.metadata_json or "{}"),
            )
            for r in rows
        ]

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
