"""Work item read API; legacy orchestration commands are retired."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from agent_panel.db.repo import WorkItemRepo
from agent_panel.db.session import SessionLocal

router = APIRouter()


async def get_session() -> AsyncSession:
    async with SessionLocal() as session:
        yield session


def set_loop_and_lock(loop, lock) -> None:
    """Deprecated compatibility hook; control-plane wiring no longer uses it."""


async def _retired() -> None:
    raise HTTPException(
        status_code=410,
        detail={
            "code": "LEGACY_ORCHESTRATION_RETIRED",
            "message": "Use AgentRun/WakeRequest and submit_turn_result.",
        },
    )


@router.post("/{work_item_id}/claim")
async def claim(work_item_id: str):
    await _retired()


@router.post("/{work_item_id}/heartbeat")
async def heartbeat(work_item_id: str):
    await _retired()


@router.post("/{work_item_id}/release")
async def release(work_item_id: str):
    await _retired()


@router.post("/{work_item_id}/commit")
async def commit(work_item_id: str):
    await _retired()


@router.post("/{work_item_id}/summary")
async def submit_summary(work_item_id: str):
    await _retired()


@router.post("/{work_item_id}/decision")
async def submit_decision(work_item_id: str):
    await _retired()


@router.get("/{work_item_id}")
async def get_work_item(work_item_id: str, session: AsyncSession = Depends(get_session)):
    item = await WorkItemRepo(session).get(work_item_id)
    if item is None:
        raise HTTPException(404, "work item not found")
    return {
        "id": item.id,
        "task_id": item.task_id,
        "sequence": item.sequence,
        "title": item.title,
        "description": item.description,
        "status": item.status,
        "current_writer_profile_id": item.current_writer_profile_id,
        "current_writer_role": item.current_writer_role,
        "locked_at": item.locked_at,
        "lock_heartbeat_at": item.lock_heartbeat_at,
        "started_at": item.started_at,
        "finished_at": item.finished_at,
        "approve_count": item.approve_count,
        "reject_count": item.reject_count,
        "block_count": item.block_count,
    }
