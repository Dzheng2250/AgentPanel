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
from agent_panel.db.repo import EventRepo, GroupRepo, MessageRepo, TaskRepo
from agent_panel.db.session import SessionLocal

log = logging.getLogger(__name__)


EventSink = Callable[[dict[str, Any]], Awaitable[None]]


class MessageRouter:
    """所有消息的统一入口：DB → WS → @mention 唤醒。

    Routing 规则（group-scoped）：
    - 如果消息属于某个 task，**只有该 task 的 group 成员**才会被唤醒
    - @mention 列表里的非成员会被忽略（log warning）
    - 「auto-wake」（无 @mention 时的默认订阅者）：
        1. 若 coordinator 在该 group 内 → coordinator
           **但若任何 agent 正在 streaming，则 coordinator 仅「收集」不唤醒**：
           消息仍落 DB + WS 广播，但 coordinator 不会被 wake_with() 打断正在跑的 agent。
        2. 否则若 group 只有 1 个非 user 成员 → 它（如 minimal-test: assistant）
        3. 否则不自动 wake（要求显式 @mention）
    - 没有 task_id 的消息（system 类）按老逻辑：唤醒所有 @mention + coordinator
    - 用户或 agent 显式 @coordinator → 始终真正 wake（不受 busy gate 影响）
    """

    def __init__(self, *, agent_manager=None, event_sink: EventSink | None = None):
        self.agents = agent_manager
        self.event_sink = event_sink

    async def _resolve_group_members(self, task_id: str) -> list[str] | None:
        """返回 task 的 group 成员 agent_profile_id 列表（保持顺序）。

        - 返回 None 表示找不到 task（走 fallback 逻辑）
        - 返回 [] 表示 group 没有任何成员
        """
        async with SessionLocal() as s:
            t = await TaskRepo(s).get(task_id)
            if t is None:
                return None
            members = await GroupRepo(s).get_members(t.group_id)
            return [p.id for _, p in members]

    def _pick_auto_wake(
        self, group_members: list[str], already_in: set[str],
    ) -> str | None:
        """从 group_members 中挑一个 auto-wake 的 agent（silent subscriber）。

        规则：
        1. 若 coordinator 在 group 内 → coordinator
           **但若任何 agent 当前还在 streaming，则跳过**
           （避免反复 wake_with → interrupt 打断正在跑的 agent；
            消息仍落 DB + WS 广播，coordinator 仅是「收集」）
        2. 否则若 group 恰好只有 1 个非 user 成员 → 它
        3. 否则 None
        """
        if "coordinator" in group_members and "coordinator" not in already_in:
            if self._any_agent_busy():
                log.info(
                    "skip coordinator auto-wake: another agent is still streaming; "
                    "message recorded for later review"
                )
            else:
                return "coordinator"
        non_user = [m for m in group_members if m != "user"]
        if len(non_user) == 1 and non_user[0] not in already_in:
            return non_user[0]
        return None

    def _any_agent_busy(self) -> bool:
        """检查是否有任何 agent 当前还在 wake_with 的 stream 中（is_streaming=True）。

        - True → coordinator auto-wake 应被跳过（只收集，不唤醒）
        - False → coordinator 可被自动 wake
        - agent_manager 不在 / 没有 agent → False（不影响系统行为）
        """
        if not self.agents:
            return False
        try:
            for a in self.agents.all():
                ctx = getattr(a, "ctx", None)
                if ctx and getattr(ctx, "is_streaming", False):
                    return True
        except Exception as e:
            log.warning(f"_any_agent_busy check failed: {e}")
        return False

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

            # 3. 解析该 task 的 group members（若 task 已知）
            group_members = await self._resolve_group_members(task_id) if task_id else None

            # 4. 计算要唤醒的 agent 集合（去重、保序）
            wake_set: list[str] = []
            seen: set[str] = set()

            def _add(aid: str) -> None:
                if aid not in seen:
                    wake_set.append(aid)
                    seen.add(aid)

            if group_members is not None:
                # 有 task：group-scoped 唤醒
                member_set = set(group_members)
                # 4a. @mention：仅 group 内的才会被唤醒
                if mentions:
                    for agent_id in mentions:
                        if agent_id in member_set:
                            _add(agent_id)
                        else:
                            log.info(
                                f"skip mention {agent_id} - not in task[{task_id}] "
                                f"group members {sorted(member_set)}"
                            )
                # 4b. auto-wake（仅在没有 @mention 时尝试，但仍避免重复唤醒）
                auto = self._pick_auto_wake(group_members, seen)
                if auto:
                    _add(auto)
            else:
                # 无 task：fallback 到老行为（唤醒所有 @mention + coordinator）
                if mentions:
                    for agent_id in mentions:
                        _add(agent_id)
                _add("coordinator")

            # 5. 真正唤醒
            if self.agents:
                for agent_id in wake_set:
                    try:
                        agent = await self.agents.get_or_create_agent(agent_id)
                    except Exception as e:
                        log.warning(f"get_or_create_agent({agent_id}) failed: {e}")
                        continue
                    # gentle=True 标记这是「订阅」而非「被点名」
                    gentle = agent_id not in (mentions or [])
                    asyncio.create_task(self._wake_agent(agent, msg, gentle=gentle))

            # 6. 用户插话 → 标记 pending change
            if author_id == "user" and type == "instruction" and work_item_id:
                msg.pending_user_change = True

            # 7. audit
            await ev_repo.append(
                "message.created",
                actor_id=author_id,
                task_id=task_id,
                work_item_id=work_item_id,
                payload={
                    "type": type,
                    "content_preview": content[:100],
                    "wake_set": wake_set,
                },
            )

            await s.commit()
            return msg

    async def _wake_agent(self, agent, msg: Message, gentle: bool = False) -> None:
        """唤醒 agent 处理新消息。"""
        try:
            # 1. 如果 agent 还没启动（首次被 @），先启动 backend session
            if agent.ctx.session is None:
                # 从 task 取 workspace（**不** fallback 到 daemon CWD——
                # 否则 session 会写到错的目录，跟其他 role 撞）
                cwd: str | None = None
                if msg.task_id:
                    from agent_panel.db.repo import TaskRepo
                    from agent_panel.db.session import SessionLocal
                    async with SessionLocal() as s:
                        t = await TaskRepo(s).get(msg.task_id)
                        if t:
                            cwd = t.workspace_path
                if not cwd:
                    log.error(
                        f"agent [{agent.profile.id}] cannot start: "
                        f"msg.task_id={msg.task_id} not found or has no workspace"
                    )
                    return
                log.info(
                    f"starting agent [{agent.profile.id}] at cwd={cwd} "
                    f"task={msg.task_id[:8] if msg.task_id else '(none)'}"
                )
                # task_id 决定 session 范围：每 task 一个新 session
                await agent.start(cwd=cwd, task_id=msg.task_id)
                agent.ctx.task_id = msg.task_id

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
            "commit_sha": msg.commit_sha,
            "decision_verdict": msg.decision_verdict,
            "decision_severity": msg.decision_severity,
            "created_at": msg.created_at,
        }
