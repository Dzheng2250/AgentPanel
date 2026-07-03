"""MessageRouter - 消息路由 + @mention 唤醒。

详见 docs/PROMPT_FRAMEWORK.md §9。
"""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any, Callable, Awaitable

from agent_panel.db.models import Message
from agent_panel.db.repo import EventRepo, MessageRepo
from agent_panel.db.session import SessionLocal

log = logging.getLogger(__name__)


EventSink = Callable[[dict[str, Any]], Awaitable[None]]


class MessageRouter:
    """所有消息的统一入口：DB → WS → @mention 唤醒。"""

    def __init__(self, *, agent_manager=None, event_sink: EventSink | None = None):
        self.agents = agent_manager
        self.event_sink = event_sink

    async def dispatch(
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
        async with SessionLocal() as s:
            msg_repo = MessageRepo(s)
            ev_repo = EventRepo(s)

            # 1. 存 DB
            msg = await msg_repo.create(
                author_id=author_id,
                author_type=author_type,
                type=type,
                content=content,
                task_id=task_id,
                work_item_id=work_item_id,
                mentions=mentions or [],
                attachments=attachments or [],
                parent_id=parent_id,
                thread_root_id=thread_root_id,
                interrupt=interrupt,
                pending_user_change=pending_user_change,
                commit_sha=commit_sha,
                decision_verdict=decision_verdict,
                decision_severity=decision_severity,
            )

            # 2. 广播（async fire-and-forget）
            if self.event_sink:
                payload = {
                    "type": "message_created",
                    "message": self._serialize(msg),
                }
                asyncio.create_task(self._safe_emit(payload))

            # 3. @mention 唤醒
            if mentions:
                for agent_id in mentions:
                    if self.agents:
                        # 用 get_or_create 而不是 get —— architect/writer/reviewer
                        # 没有在启动时预加载，第一次被 @ 时按需创建
                        agent = await self.agents.get_or_create_agent(agent_id)
                        asyncio.create_task(self._wake_agent(agent, msg))

            # 4. coordinator 默认订阅
            if self.agents and "coordinator" not in (mentions or []):
                coord = await self.agents.get_or_create_agent("coordinator")
                asyncio.create_task(self._wake_agent(coord, msg, gentle=True))

            # 5. 用户插话 → 标记 pending change
            if author_id == "user" and type == "instruction" and work_item_id:
                msg.pending_user_change = True

            # 6. audit
            await ev_repo.append(
                "message.created",
                actor_id=author_id,
                task_id=task_id,
                work_item_id=work_item_id,
                payload={"type": type, "content_preview": content[:100]},
            )

            await s.commit()
            return msg

    async def _wake_agent(self, agent, msg: Message, gentle: bool = False) -> None:
        """唤醒 agent 处理新消息。"""
        try:
            # 1. 如果 agent 还没启动（首次被 @），先启动 backend session
            if agent.ctx.session is None:
                # 从 task 取 workspace
                from agent_panel.db.repo import TaskRepo
                from agent_panel.db.session import SessionLocal
                cwd = str(Path.cwd())
                if msg.task_id:
                    async with SessionLocal() as s:
                        t = await TaskRepo(s).get(msg.task_id)
                        if t:
                            cwd = t.workspace_path
                log.info(f"starting agent [{agent.profile.id}] at cwd={cwd}")
                await agent.start(cwd=cwd)

            # 2. 把消息原文塞进 agent 的 wake prompt
            from agent_panel.prompts.loader import SnapshotContext

            # 查 task 拿真实 workspace / title
            from agent_panel.db.repo import TaskRepo
            from agent_panel.db.session import SessionLocal
            task_title = "(see task)"
            task_desc = "(see task)"
            workspace = str(Path.cwd())
            if msg.task_id:
                async with SessionLocal() as s:
                    t = await TaskRepo(s).get(msg.task_id)
                    if t:
                        task_title = t.title
                        task_desc = t.description
                        workspace = t.workspace_path

            snap = SnapshotContext(
                task_id=msg.task_id or "",
                task_title=task_title,
                task_description=task_desc,
                workspace_path=workspace,
                work_item_id=msg.work_item_id or "",
                work_item_title="(see WI)",
                work_item_description="(see WI)",
                work_item_status="(any)",
                trigger_reason="mentioned" if not gentle else "subscribed",
                trigger_message={
                    "id": msg.id,
                    "author_id": msg.author_id,
                    "type": msg.type,
                    "content": msg.content,
                    "created_at": msg.created_at,
                },
            )
            extra = f"[{msg.author_id} / {msg.type}] {msg.content[:500]}"
            await agent.wake_with(
                prompt_addition=extra,
                snapshot=snap,
                stage="executing",
                trigger="mentioned",
            )
        except Exception as e:
            log.exception(f"wake_agent failed: {e}")

    async def _safe_emit(self, payload: dict) -> None:
        try:
            if self.event_sink:
                await self.event_sink(payload)
        except Exception as e:
            log.warning(f"event_sink failed: {e}")

    def _serialize(self, msg: Message) -> dict[str, Any]:
        return {
            "id": msg.id,
            "task_id": msg.task_id,
            "work_item_id": msg.work_item_id,
            "author_id": msg.author_id,
            "author_type": msg.author_type,
            "type": msg.type,
            "content": msg.content,
            "mentions": json.loads(msg.mentions_json or "[]"),
            "attachments": json.loads(msg.attachments_json or "[]"),
            "parent_id": msg.parent_id,
            "thread_root_id": msg.thread_root_id,
            "interrupt": msg.interrupt,
            "pending_user_change": msg.pending_user_change,
            "commit_sha": msg.commit_sha,
            "decision_verdict": msg.decision_verdict,
            "decision_severity": msg.decision_severity,
            "created_at": msg.created_at,
        }