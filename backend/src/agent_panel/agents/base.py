"""Agent 基类。

详见 docs/ARCHITECTURE.md §11.5 + PROMPT_FRAMEWORK.md §6。
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from agent_panel.backends import (
    AgentBackend,
    BackendEvent,
    BackendOptions,
    BackendResponse,
    SessionHandle,
    get_backend,
)
from agent_panel.db.models import AgentProfile
from agent_panel.prompts.loader import PromptLoader, SnapshotContext

log = logging.getLogger(__name__)


@dataclass
class AgentContext:
    """Agent 运行时的可变状态。"""

    profile: AgentProfile
    session: SessionHandle | None = None
    is_streaming: bool = False
    current_text: str = ""                      # 累积当前 wake 的文本
    task_id: str | None = None                  # 当前 wake 关联的 task
    work_item_id: str | None = None              # 当前 wake 关联的 WI
    current_work_item_id: str | None = None
    pending_messages: list[dict[str, Any]] = field(default_factory=list)
    last_active_at: str = field(default_factory=lambda: datetime.utcnow().isoformat() + "Z")
    # 启动 session 时注入一次的 system_prompt（preset+append dict 或 str）
    # wake_with() 不会重发这个；只发任务上下文
    system_prompt: str | dict = ""


class Agent:
    """所有 agent 角色的基类。"""

    def __init__(
        self,
        *,
        profile: AgentProfile,
        backend: AgentBackend,
        prompt_loader: PromptLoader,
        context_factory: Any | None = None,
    ):
        self.profile = profile
        self.backend = backend
        self.loader = prompt_loader
        self.ctx = AgentContext(profile=profile)
        self._write_event: Any = None   # 注入：用于广播 event 到 WS
        self._repo_getter: Any = None  # 注入：用于拿 DB session

    def attach_event_writer(self, writer: Any) -> None:
        """注入事件回调（WS 广播）。"""
        self._write_event = writer

    def attach_repo_getter(self, getter: Any) -> None:
        """注入 repo 工厂。"""
        self._repo_getter = getter

    async def start(self, *, cwd: str) -> None:
        """启动 backend session，并在 session 启动时注入 role 的 system_prompt。

        role 的 system_prompt 只在 session 创建时注入一次（用 preset+append
        保留 Claude Code 工具能力）。后续 wake_with() 只传任务上下文，不再
        重复拼 system_prompt 拼到 user message 里。

        Raises:
            ValueError: 如果 cwd 不存在（**绝不** fallback 到 daemon CWD，
                否则 session 会被静默写到错的目录，跟其他 role 的 session 撞）
        """
        from pathlib import Path
        cwd_path = Path(cwd)
        if not cwd_path.exists():
            raise ValueError(
                f"agent [{self.profile.id}] cwd does not exist: '{cwd}'. "
                f"Fix the task.workspace_path before retrying."
            )

        # role system_prompt 包装成 preset+append（保留 Claude Code 工具能力）
        role_sp = (self.profile.system_prompt or "").strip()
        system_prompt = (
            {"type": "preset", "preset": "claude_code", "append": role_sp}
            if role_sp
            else ""
        )
        # 缓存到 ctx，wake_with 不再重发
        self.ctx.system_prompt = system_prompt

        opts = BackendOptions(
            system_prompt=system_prompt,
            permission_mode="default",
        )
        # Look up existing session for this (profile, cwd)
        resume_sid = await self._find_existing_session(cwd)
        self.ctx.session = await self.backend.start_session(
            profile_id=self.profile.id,
            cwd=cwd,
            options=opts,
            resume_session_id=resume_sid,
            # 把 role 名 + 人设传进 backend → 由 backend 一次性注入到 SDK
            # system_prompt（保留 Claude Code 工具能力，session 启动时一次）
            role_name=self.profile.display_name or self.profile.id,
            role_sp=role_sp,
        )
        log.info(
            f"agent [{self.profile.id}] started, "
            f"session={self.ctx.session.session_id[:8]}... "
            f"({'resumed' if resume_sid else 'bootstrapped'})"
        )

    async def _find_existing_session(self, cwd: str) -> str | None:
        """查 DB 看 (profile_id, cwd) 是否有已 bootstrap 的 session。"""
        from agent_panel.db.models import AgentSession
        from agent_panel.db.session import SessionLocal
        from sqlalchemy import select

        async with SessionLocal() as s:
            stmt = (
                select(AgentSession)
                .where(
                    AgentSession.agent_profile_id == self.profile.id,
                    AgentSession.cwd == cwd,
                )
                .order_by(AgentSession.created_at.desc())
                .limit(1)
            )
            row = (await s.execute(stmt)).scalar_one_or_none()
            return row.session_id if row else None

    async def shutdown(self) -> None:
        """关闭 backend session。"""
        if self.ctx.session:
            await self.backend.shutdown(self.ctx.session)
            self.ctx.session = None
        log.info(f"agent [{self.profile.id}] shutdown")

    async def interrupt(self) -> None:
        if self.ctx.session and self.ctx.is_streaming:
            await self.backend.interrupt(self.ctx.session)

    async def wake_with(
        self,
        prompt_addition: str,
        snapshot: SnapshotContext,
        stage: str = "executing",
        trigger: str = "mentioned",
    ) -> None:
        """注入新 prompt 到 session。

        只发任务上下文（stage + snapshot + trigger + wake message），
        **不**重发 system_prompt —— 那个已在 session 启动时通过
        preset+append 注入到 SDK，重复发会污染消息历史。
        """
        if self.ctx.session is None:
            log.warning(f"agent [{self.profile.id}] wake_with: no session")
            return

        if self.ctx.is_streaming:
            await self.backend.interrupt(self.ctx.session)
            await asyncio.sleep(0.1)

        # 把 task / WI 关联存到 ctx，_emit 用来写消息
        self.ctx.task_id = snapshot.task_id or None
        self.ctx.work_item_id = snapshot.work_item_id or None
        self.ctx.current_text = ""

        full_prompt = await self.loader.build_context_only(
            stage=stage,
            snapshot=snapshot,
            trigger=trigger,
        )
        # 把 wake message 追加
        full_prompt += "\n\n---\n\n## 唤醒触发\n\n" + prompt_addition + "\n"

        # resume 链路上 system_prompt 沿用 session 启动时的，这里传 "" 让
        # backend 知道"不重设"（claude_code.py 的 _build_sdk_system_prompt
        # 会把 "" 转为 None，让 SDK 用 session 自身锁定的 system_prompt）
        opts = BackendOptions(
            system_prompt="",
            permission_mode="default",
        )

        self.ctx.is_streaming = True
        try:
            async for ev in self.backend.stream(
                session=self.ctx.session,
                prompt=full_prompt,
                options=opts,
            ):
                await self._emit(ev)
        finally:
            self.ctx.is_streaming = False
            self.ctx.last_active_at = datetime.utcnow().isoformat() + "Z"

    async def _emit(self, ev: BackendEvent) -> None:
        """处理 backend event：存 DB + 广播 WS。"""
        from datetime import datetime as _dt
        from agent_panel.db.session import SessionLocal
        from agent_panel.db.repo import MessageRepo

        ts = _dt.utcnow().isoformat() + "Z"

        # 1. 把 BackendEvent 转成 WS payload 格式
        if ev.type == "text":
            payload = {
                "type": "agent_stream",
                "agent_profile_id": self.profile.id,
                "delta_type": "text",
                "delta": ev.data or "",
                "ts": ts,
            }
            # 2. 累积完整文本
            self.ctx.current_text = (self.ctx.current_text or "") + (ev.data or "")

        elif ev.type == "thinking":
            payload = {
                "type": "agent_stream",
                "agent_profile_id": self.profile.id,
                "delta_type": "thinking",
                "delta": str(ev.data or "")[:500],
                "ts": ts,
            }

        elif ev.type == "tool_use":
            payload = {
                "type": "agent_stream",
                "agent_profile_id": self.profile.id,
                "delta_type": "tool_use",
                "delta": ev.data or {},
                "ts": ts,
            }

        elif ev.type == "result":
            d = ev.data or {}
            # 3. 关键：result 时把累积的 text 写进 messages 表
            full_text = self.ctx.current_text or ""
            self.ctx.current_text = ""
            if full_text.strip():
                try:
                    async with SessionLocal() as s:
                        # 找当前 task（ctx.task_id 由 wake_with 设置）
                        task_id = getattr(self.ctx, "task_id", None)
                        work_item_id = getattr(self.ctx, "work_item_id", None)
                        msg = await MessageRepo(s).create(
                            author_id=self.profile.id,
                            author_type="agent",
                            type="text",
                            content=full_text,
                            task_id=task_id,
                            work_item_id=work_item_id,
                        )
                        await s.commit()
                        log.info(f"agent [{self.profile.id}] stored response: {len(full_text)} chars")
                        # 4. 推 message_created 给 WS
                        if self._write_event and asyncio.iscoroutinefunction(self._write_event):
                            asyncio.create_task(self._write_event({
                                "type": "message_created",
                                "message": {
                                    "id": msg.id,
                                    "task_id": task_id,
                                    "work_item_id": work_item_id,
                                    "author_id": msg.author_id,
                                    "author_type": msg.author_type,
                                    "type": msg.type,
                                    "content": msg.content,
                                    "mentions": [],
                                    "attachments": [],
                                    "interrupt": False,
                                    "created_at": msg.created_at,
                                },
                            }))
                except Exception as e:
                    log.exception(f"failed to store agent response: {e}")
            # 5. 推 cost 更新
            payload = {
                "type": "cost_update",
                "agent_profile_id": self.profile.id,
                "session_id": getattr(self.ctx.session, "session_id", ""),
                "delta_usd": d.get("total_cost_usd") or 0,
                "total_usd": 0,  # v0.1 简化
                "ts": ts,
            }
        else:
            return  # 忽略其他类型

        # 6. 广播（除 message_created 已在上面异步发出）
        if self._write_event and ev.type != "result":
            try:
                if asyncio.iscoroutinefunction(self._write_event):
                    asyncio.create_task(self._write_event(payload))
                else:
                    self._write_event(payload)
            except Exception as e:
                log.warning(f"event emit failed: {e}")