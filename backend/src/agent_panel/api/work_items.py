"""WorkItems API + claim/commit/decision endpoints。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Header
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from agent_panel.core.writer_lock import LockHeldError, WriterLock
from agent_panel.db.repo import WorkItemRepo
from agent_panel.db.session import SessionLocal
from agent_panel.orchestration.loop import OrchestrationLoop

router = APIRouter()


async def get_session() -> AsyncSession:
    async with SessionLocal() as s:
        yield s


_loop: OrchestrationLoop | None = None
_lock: WriterLock | None = None


def set_loop_and_lock(loop: OrchestrationLoop, lock: WriterLock) -> None:
    global _loop, _lock
    _loop = loop
    _lock = lock


# ---------- 抢锁 / 心跳 ----------

class ClaimBody(BaseModel):
    agent_profile_id: str
    session_id: str


@router.post("/{work_item_id}/claim", status_code=200)
async def claim(
    work_item_id: str,
    body: ClaimBody,
    session: AsyncSession = Depends(get_session),
):
    if _lock is None:
        raise HTTPException(503, "writer lock not initialized")
    wi = await WorkItemRepo(session).get(work_item_id)
    if wi is None:
        raise HTTPException(404, "work item not found")

    try:
        tok = await _lock.acquire(
            session_id=body.session_id,
            work_item_id=work_item_id,
            profile_id=body.agent_profile_id,
            role="writer",
        )
    except LockHeldError as e:
        raise HTTPException(409, {
            "code": "WRITER_LOCK_HELD",
            "message": "writer 正在写其他 work item",
            "current_holder": e.current_holder.holder_session_id if e.current_holder else None,
        })

    await WorkItemRepo(session).update_status(work_item_id, "executing")
    await session.commit()
    return {
        "lock_acquired": True,
        "lock_token": tok.holder_session_id,
        "holder_profile_id": body.agent_profile_id,
    }


@router.post("/{work_item_id}/heartbeat", status_code=204)
async def heartbeat(work_item_id: str):
    if _lock is None:
        raise HTTPException(503, "lock not initialized")
    tok = _lock.current_holder()
    if tok is None:
        raise HTTPException(410, "no lock held")
    await _lock.heartbeat(tok)


@router.post("/{work_item_id}/release", status_code=204)
async def release(work_item_id: str):
    if _lock is None:
        raise HTTPException(503, "lock not initialized")
    tok = _lock.current_holder()
    if tok is None:
        return
    await _lock.release(tok, reason="manual")


# ---------- Commit ----------

class CommitBody(BaseModel):
    what: str
    why: str
    how: str
    files_changed: list[dict[str, Any]] = []
    commit_sha: str | None = None
    cost_usd: float = 0.0
    duration_ms: int = 0


@router.post("/{work_item_id}/commit", status_code=201)
async def commit(
    work_item_id: str,
    body: CommitBody,
    x_lock_token: str | None = Header(default=None),
    session: AsyncSession = Depends(get_session),
):
    if _lock is None or _loop is None:
        raise HTTPException(503, "not initialized")

    tok = _lock.current_holder()
    if tok is None or tok.work_item_id != work_item_id:
        raise HTTPException(409, "no lock for this work item")
    if x_lock_token and x_lock_token != tok.holder_session_id:
        raise HTTPException(403, "lock token mismatch")

    session_id = tok.holder_session_id
    await _loop.handle_commit(
        work_item_id=work_item_id,
        what=body.what,
        why=body.why,
        how=body.how,
        files_changed=body.files_changed,
        commit_sha=body.commit_sha,
        session_id=session_id,
        cost_usd=body.cost_usd,
        duration_ms=body.duration_ms,
    )
    return {"ok": True, "work_item_status": "reviewing"}


# ---------- Summary ----------

class SummaryBody(BaseModel):
    summary: str


@router.post("/{work_item_id}/summary", status_code=201)
async def submit_summary(
    work_item_id: str,
    body: SummaryBody,
    session: AsyncSession = Depends(get_session),
):
    if _lock is None or _loop is None:
        raise HTTPException(503, "not initialized")
    tok = _lock.current_holder()
    if tok is None:
        raise HTTPException(409, "no lock held")
    await _loop.handle_summary(work_item_id, body.summary, tok.holder_session_id)
    return {"ok": True, "work_item_status": "done"}


# ---------- Decision (reviewer 投票) ----------

class DecisionBody(BaseModel):
    reviewer_profile_id: str
    reviewer_session_id: str
    verdict: str
    severity: str = "normal"
    text: str = ""
    commit_sha: str | None = None


@router.post("/{work_item_id}/decision", status_code=201)
async def submit_decision(
    work_item_id: str,
    body: DecisionBody,
    session: AsyncSession = Depends(get_session),
):
    if _loop is None:
        raise HTTPException(503, "not initialized")
    await _loop.handle_decision(
        work_item_id=work_item_id,
        reviewer_profile_id=body.reviewer_profile_id,
        reviewer_session_id=body.reviewer_session_id,
        verdict=body.verdict,
        severity=body.severity,
        text=body.text,
        commit_sha=body.commit_sha,
    )
    return {"ok": True}


@router.get("/{work_item_id}")
async def get_work_item(work_item_id: str, session: AsyncSession = Depends(get_session)):
    wi = await WorkItemRepo(session).get(work_item_id)
    if wi is None:
        raise HTTPException(404, "work item not found")
    return {
        "id": wi.id,
        "task_id": wi.task_id,
        "sequence": wi.sequence,
        "title": wi.title,
        "description": wi.description,
        "status": wi.status,
        "current_writer_profile_id": wi.current_writer_profile_id,
        "current_writer_role": wi.current_writer_role,
        "locked_at": wi.locked_at,
        "lock_heartbeat_at": wi.lock_heartbeat_at,
        "started_at": wi.started_at,
        "finished_at": wi.finished_at,
        "approve_count": wi.approve_count,
        "reject_count": wi.reject_count,
        "block_count": wi.block_count,
    }