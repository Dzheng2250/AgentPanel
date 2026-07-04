"""Tasks API。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from agent_panel.db.repo import TaskRepo, WorkItemRepo
from agent_panel.db.session import SessionLocal, session_scope
from agent_panel.orchestration.loop import OrchestrationLoop

router = APIRouter()


class TaskCreate(BaseModel):
    title: str
    description: str
    workspace_path: str
    group_id: str = "software-dev"
    config: dict[str, Any] = Field(default_factory=dict)


class TaskOut(BaseModel):
    id: str
    title: str
    description: str
    workspace_path: str
    group_id: str
    status: str
    created_by: str
    created_at: str
    updated_at: str
    total_cost_usd: float
    config: dict[str, Any]

    @classmethod
    def from_orm(cls, t) -> "TaskOut":
        import json

        return cls(
            id=t.id,
            title=t.title,
            description=t.description,
            workspace_path=t.workspace_path,
            group_id=t.group_id,
            status=t.status,
            created_by=t.created_by,
            created_at=t.created_at,
            updated_at=t.updated_at,
            total_cost_usd=t.total_cost_usd,
            config=json.loads(t.config_json or "{}"),
        )


async def get_session() -> AsyncSession:
    async with SessionLocal() as s:
        yield s


# 这些会被 main.py 注入
_loop: OrchestrationLoop | None = None


def set_loop(loop: OrchestrationLoop) -> None:
    global _loop
    _loop = loop


@router.post("", response_model=TaskOut, status_code=201)
async def create_task(body: TaskCreate, session: AsyncSession = Depends(get_session)):
    import json
    from pathlib import Path
    from fastapi import HTTPException

    # 校验 workspace_path 必须存在 —— 否则 agent session 会写到错的目录
    # 或 daemon fallback 到 CWD，跟其他 role 撞 session
    if not Path(body.workspace_path).is_dir():
        raise HTTPException(
            status_code=400,
            detail=f"workspace_path does not exist or is not a directory: "
                   f"{body.workspace_path!r}",
        )

    repo = TaskRepo(session)
    task = await repo.create(
        title=body.title,
        description=body.description,
        workspace_path=body.workspace_path,
        group_id=body.group_id,
        config_json=json.dumps(body.config),
    )
    await session.commit()

    # 触发 coordinator 启动 aligning（fire-and-forget，不阻塞 API 返回）
    if _loop:
        import asyncio
        asyncio.create_task(_loop.start_new_task(task.id))

    return TaskOut.from_orm(task)


@router.get("", response_model=list[TaskOut])
async def list_tasks(
    status: str | None = None,
    limit: int = 50,
    session: AsyncSession = Depends(get_session),
):
    repo = TaskRepo(session)
    tasks = await repo.list(status=status, limit=limit)
    return [TaskOut.from_orm(t) for t in tasks]


@router.get("/{task_id}", response_model=TaskOut)
async def get_task(task_id: str, session: AsyncSession = Depends(get_session)):
    repo = TaskRepo(session)
    task = await repo.get(task_id)
    if task is None:
        raise HTTPException(404, "task not found")
    return TaskOut.from_orm(task)


@router.get("/{task_id}/full")
async def get_task_full(task_id: str, session: AsyncSession = Depends(get_session)):
    """包含 work_items + 最近消息的完整 view。"""
    import json

    task_repo = TaskRepo(session)
    wi_repo = WorkItemRepo(session)

    task = await task_repo.with_work_items(task_id)
    if task is None:
        raise HTTPException(404, "task not found")

    msg_repo_instance = None
    from agent_panel.db.repo import MessageRepo
    msg_repo_instance = MessageRepo(session)
    msgs = await msg_repo_instance.list_for_task(task_id, limit=200)

    return {
        "task": TaskOut.from_orm(task).model_dump(),
        "work_items": [
            {
                "id": wi.id,
                "sequence": wi.sequence,
                "title": wi.title,
                "description": wi.description,
                "status": wi.status,
                "current_writer_profile_id": wi.current_writer_profile_id,
                "current_writer_role": wi.current_writer_role,
                "locked_at": wi.locked_at,
                "started_at": wi.started_at,
                "finished_at": wi.finished_at,
                "approve_count": wi.approve_count,
                "reject_count": wi.reject_count,
                "block_count": wi.block_count,
            }
            for wi in task.work_items
        ],
        "messages": [
            {
                "id": m.id,
                "author_id": m.author_id,
                "author_type": m.author_type,
                "type": m.type,
                "content": m.content,
                "mentions": json.loads(m.mentions_json or "[]"),
                "created_at": m.created_at,
            }
            for m in msgs
        ],
    }


@router.post("/{task_id}/abort", status_code=204)
async def abort_task(task_id: str, session: AsyncSession = Depends(get_session)):
    repo = TaskRepo(session)
    task = await repo.get(task_id)
    if task is None:
        raise HTTPException(404, "task not found")
    await repo.update_status(task_id, "aborted")
    await session.commit()


@router.delete("/{task_id}", status_code=204)
async def delete_task(task_id: str, session: AsyncSession = Depends(get_session)):
    from sqlalchemy import delete, update

    from agent_panel.db.models import AgentSession, Task, _utcnow

    # 1. Archive this task's agent sessions BEFORE deleting the Task row.
    #    Why archive first: AgentSession.task_id is FK with ondelete=SET NULL —
    #    once Task is gone, we lose the (task_id, is_active) link. By flipping
    #    is_active=False first, the row is preserved (with task_id still set)
    #    as audit history, and open_session() will skip it via the
    #    `is_active IS TRUE` filter.
    #    We **never** touch Claude's jsonl files (out of scope — that's
    #    Claude Code CLI's domain). See docs/REQUIREMENTS.md §1.2.
    now = _utcnow()
    await session.execute(
        update(AgentSession)
        .where(
            AgentSession.task_id == task_id,
            AgentSession.is_active.is_(True),
        )
        .values(is_active=False, last_active_at=now)
    )

    # 2. Delete the Task row. Cascade clears messages / work_items / etc.
    await session.execute(delete(Task).where(Task.id == task_id))
    await session.commit()