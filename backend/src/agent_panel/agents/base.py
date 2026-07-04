"""Agent 基类。

详见 docs/ARCHITECTURE.md §11.5 + PROMPT_FRAMEWORK.md §6。
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from agent_panel.backends import (
    AgentRuntimeService,
    PermissionPolicy,
    ProviderError,
    ProviderSessionRef,
    RuntimeEvent,
    SessionCreateRequest,
    TurnRequest,
)
from agent_panel.db.models import AgentProfile
from agent_panel.prompts.loader import PromptLoader, SnapshotContext

log = logging.getLogger(__name__)


@dataclass
class AgentContext:
    """Agent 运行时的可变状态。"""

    profile: AgentProfile
    session: ProviderSessionRef | None = None
    is_streaming: bool = False
    current_text: str = ""  # 累积当前 wake 的文本
    task_id: str | None = None  # 当前 wake 关联的 task
    work_item_id: str | None = None  # 当前 wake 关联的 WI
    current_work_item_id: str | None = None
    pending_messages: list[dict[str, Any]] = field(default_factory=list)
    last_active_at: str = field(default_factory=lambda: datetime.utcnow().isoformat() + "Z")
    # 启动 session 时注入一次的 system_prompt（preset+append dict 或 str）
    # wake_with() 不会重发这个；只发任务上下文
    system_prompt: str = ""


class Agent:
    """所有 agent 角色的基类。"""

    def __init__(
        self,
        *,
        profile: AgentProfile,
        runtime: AgentRuntimeService,
        prompt_loader: PromptLoader,
        context_factory: Any | None = None,
    ):
        self.profile = profile
        self.runtime = runtime
        self.loader = prompt_loader
        self.ctx = AgentContext(profile=profile)
        self._write_event: Any = None  # 注入：用于广播 event 到 WS
        self._repo_getter: Any = None  # 注入：用于拿 DB session

    def attach_event_writer(self, writer: Any) -> None:
        """注入事件回调（WS 广播）。"""
        self._write_event = writer

    def attach_repo_getter(self, getter: Any) -> None:
        """注入 repo 工厂。"""
        self._repo_getter = getter

    async def start(self, *, cwd: str, task_id: str) -> None:
        """Open or restore this profile's provider session.

        Per docs/REQUIREMENTS.md §2.1: session key = (profile_id, task_id).
        task_id is REQUIRED — every session is owned by one task. Two tasks
        in the same cwd get two separate sessions.
        """
        import json
        from pathlib import Path

        if not task_id:
            raise ValueError(
                f"agent [{self.profile.id}] start() requires task_id "
                "(REQUIREMENTS §2.1: every session is task-bound)"
            )
        if not Path(cwd).is_dir():
            raise ValueError(
                f"agent [{self.profile.id}] cwd is not a directory: '{cwd}'. "
                "Fix the task.workspace_path before retrying."
            )
        role_sp = (self.profile.system_prompt or "").strip()
        bootstrap = (
            f"## Role 人设（启动时已注入）\n\n{role_sp}\n\n---\n\n"
            f"## Session 启动上下文\n\n- 角色: {self.profile.display_name or self.profile.id}\n"
            f"- Profile ID: `{self.profile.id}`\n- 工作目录: `{cwd}`\n"
        )
        self.ctx.system_prompt = bootstrap
        provider_options = json.loads(self.profile.backend_config_json or "{}")
        self.ctx.session, resumed = await self.runtime.open_session(
            SessionCreateRequest(
                profile_id=self.profile.id,
                cwd=cwd,
                task_id=task_id,
                system_instruction=bootstrap,
                permission_policy=PermissionPolicy(),
                provider_options=provider_options,
            )
        )
        log.info(
            f"agent [{self.profile.id}] started, session={self.ctx.session.external_id[:8]}... "
            f"({'resumed' if resumed else 'bootstrapped'}) "
            f"task={task_id or '(none)'}"
        )

    async def shutdown(self) -> None:
        """关闭 backend session。"""
        if self.ctx.session:
            await self.runtime.close_session(self.ctx.session)
            self.ctx.session = None
        log.info(f"agent [{self.profile.id}] shutdown")

    async def interrupt(self) -> None:
        if self.ctx.session and self.ctx.is_streaming:
            await self._cancel_if_supported()

    async def _cancel_if_supported(self) -> None:
        if not self.ctx.session:
            return
        try:
            await self.runtime.cancel_turn(self.ctx.session)
        except ProviderError as exc:
            if exc.code != "unsupported_capability":
                raise
            log.info("provider does not support turn cancellation; waiting for completion")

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
            await self._cancel_if_supported()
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

        self.ctx.is_streaming = True
        try:
            async for ev in self.runtime.run_turn(
                self.ctx.session,
                TurnRequest(prompt=full_prompt, permission_policy=PermissionPolicy()),
            ):
                await self._emit(ev)
        finally:
            self.ctx.is_streaming = False
            self.ctx.last_active_at = datetime.utcnow().isoformat() + "Z"

    async def _emit(self, ev: RuntimeEvent) -> None:
        """处理 backend event：存 DB + 广播 WS。"""
        from datetime import datetime as _dt

        from agent_panel.db.repo import MessageRepo
        from agent_panel.db.session import SessionLocal

        ts = _dt.utcnow().isoformat() + "Z"

        # 1. 把 RuntimeEvent 转成 WS payload 格式
        if ev.type == "text_delta":
            payload = {
                "type": "agent_stream",
                "agent_profile_id": self.profile.id,
                "delta_type": "text",
                "delta": ev.data or "",
                "ts": ts,
            }
            # 2. 累积完整文本
            self.ctx.current_text = (self.ctx.current_text or "") + (ev.data or "")

        elif ev.type == "thinking_delta":
            payload = {
                "type": "agent_stream",
                "agent_profile_id": self.profile.id,
                "delta_type": "thinking",
                "delta": str(ev.data or "")[:500],
                "ts": ts,
            }

        elif ev.type == "tool_started":
            payload = {
                "type": "agent_stream",
                "agent_profile_id": self.profile.id,
                "delta_type": "tool_use",
                "delta": ev.data or {},
                "ts": ts,
            }

        elif ev.type == "tool_finished":
            # Tool 调用结果/错误（前一次 tool_started 的回执）
            payload = {
                "type": "agent_stream",
                "agent_profile_id": self.profile.id,
                "delta_type": "tool_finished",
                "delta": ev.data or {},
                "ts": ts,
            }

        elif ev.type == "usage":
            # Token 用量 — 与 terminal 的 cost_update 不重复（这里是 per-delta）
            payload = {
                "type": "usage_update",
                "agent_profile_id": self.profile.id,
                "session_id": getattr(self.ctx.session, "session_id", ""),
                "usage": ev.data or {},
                "ts": ts,
            }

        elif ev.type in {"completed", "failed"}:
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
                        log.info(
                            f"agent [{self.profile.id}] stored response: {len(full_text)} chars"
                        )
                        # 4. 推 message_created 给 WS
                        if self._write_event and asyncio.iscoroutinefunction(self._write_event):
                            asyncio.create_task(
                                self._write_event(
                                    {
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
                                    }
                                )
                            )
                except Exception as e:
                    log.exception(f"failed to store agent response: {e}")
            # 5. 推 cost 更新 —— 用 ctx.session_id 兜底（事件 data 里的 session_id 是 SDK 视角，与 ctx 一致）
            payload = {
                "type": "cost_update",
                "agent_profile_id": self.profile.id,
                "session_id": (
                    getattr(self.ctx.session, "session_id", "")
                    or d.get("session_id", "")
                ),
                "delta_usd": d.get("total_cost_usd") or 0,
                "total_usd": 0,  # v0.1 简化
                "ts": ts,
            }
        else:
            return  # 忽略未声明类型（approval_requested 等）

        # 6. 广播 —— terminal 事件也要广播（之前 guard 写错导致 cost_update 永不发出）
        if self._write_event:
            try:
                if asyncio.iscoroutinefunction(self._write_event):
                    asyncio.create_task(self._write_event(payload))
                else:
                    self._write_event(payload)
            except Exception as e:
                log.warning(f"event emit failed: {e}")
