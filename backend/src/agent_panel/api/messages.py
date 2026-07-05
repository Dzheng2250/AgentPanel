"""Messages API - 通用消息端点。"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from agent_panel.control_plane.service import ControlPlaneError, ControlPlaneService
from agent_panel.db.repo import MessageRepo
from agent_panel.db.session import SessionLocal
from agent_panel.orchestration.router import MessageRouter

router = APIRouter()


class MessageCreate(BaseModel):
    task_id: str | None = None
    work_item_id: str | None = None
    type: str = "text"
    content: str
    mentions: list[str] = Field(default_factory=list)
    attachments: list[dict[str, Any]] = Field(default_factory=list)
    parent_id: str | None = None
    thread_root_id: str | None = None
    interrupt: bool = False
    pending_user_change: bool = False
    commit_sha: str | None = None
    decision_verdict: str | None = None
    decision_severity: str | None = None


async def get_session() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as s:
        yield s


_router_instance: MessageRouter | None = None
_control_plane: ControlPlaneService | None = None


def set_router(r: MessageRouter, control_plane: ControlPlaneService) -> None:
    global _router_instance, _control_plane
    _router_instance = r
    _control_plane = control_plane


@router.post("", status_code=201)
async def create_message(body: MessageCreate, session: AsyncSession = Depends(get_session)):
    if _router_instance is None:
        raise HTTPException(503, "message router not initialized")
    if not body.task_id and not body.work_item_id:
        raise HTTPException(400, "either task_id or work_item_id required")

    msg = await _router_instance.dispatch(
        author_id="user",
        author_type="user",
        type=body.type,
        content=body.content,
        task_id=body.task_id,
        work_item_id=body.work_item_id,
        mentions=body.mentions,
        attachments=body.attachments,
        parent_id=body.parent_id,
        thread_root_id=body.thread_root_id,
        interrupt=body.interrupt,
        pending_user_change=body.pending_user_change,
        commit_sha=body.commit_sha,
        decision_verdict=body.decision_verdict,
        decision_severity=body.decision_severity,
    )
    if _control_plane is not None and body.task_id:
        try:
            await _control_plane.route_user_message(
                task_id=body.task_id,
                content=body.content,
                mentions=body.mentions,
                in_reply_to_id=body.parent_id,
            )
        except ControlPlaneError as exc:
            raise HTTPException(409, str(exc)) from exc

    return {
        "id": msg.id,
        "task_id": msg.task_id,
        "work_item_id": msg.work_item_id,
        "created_at": msg.created_at,
    }


@router.get("")
async def list_messages(
    task_id: str | None = None,
    work_item_id: str | None = None,
    limit: int = 200,
    session: AsyncSession = Depends(get_session),
):
    repo = MessageRepo(session)
    if work_item_id:
        msgs = await repo.list_for_work_item(work_item_id, limit=limit)
    elif task_id:
        msgs = await repo.list_for_task(task_id, limit=limit)
    else:
        raise HTTPException(400, "task_id or work_item_id required")

    return {
        "messages": [
            {
                "id": m.id,
                "task_id": m.task_id,
                "work_item_id": m.work_item_id,
                "author_id": m.author_id,
                "author_type": m.author_type,
                "type": m.type,
                "content": m.content,
                "mentions": json.loads(m.mentions_json or "[]"),
                "attachments": json.loads(m.attachments_json or "[]"),
                "parent_id": m.parent_id,
                "thread_root_id": m.thread_root_id,
                "interrupt": m.interrupt,
                "commit_sha": m.commit_sha,
                "decision_verdict": m.decision_verdict,
                "decision_severity": m.decision_severity,
                "created_at": m.created_at,
            }
            for m in msgs
        ]
    }
