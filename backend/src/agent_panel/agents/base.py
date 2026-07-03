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
    current_work_item_id: str | None = None
    pending_messages: list[dict[str, Any]] = field(default_factory=list)
    last_active_at: str = field(default_factory=lambda: datetime.utcnow().isoformat() + "Z")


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
        """启动 backend session。"""
        from pathlib import Path
        cwd_path = Path(cwd)
        if not cwd_path.exists():
            fallback = str(Path.cwd())
            log.warning(
                f"agent [{self.profile.id}] cwd '{cwd}' 不存在，回退到 {fallback}"
            )
            cwd = fallback
        opts = BackendOptions(
            system_prompt=self.profile.system_prompt,
            permission_mode="default",
        )
        self.ctx.session = await self.backend.start_session(
            profile_id=self.profile.id,
            cwd=cwd,
            options=opts,
        )
        log.info(f"agent [{self.profile.id}] started, session={self.ctx.session.session_id[:8]}...")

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
        """注入新 prompt 到 session。"""
        if self.ctx.session is None:
            log.warning(f"agent [{self.profile.id}] wake_with: no session")
            return

        if self.ctx.is_streaming:
            await self.backend.interrupt(self.ctx.session)
            await asyncio.sleep(0.1)

        full_prompt = await self.loader.build(
            profile_id=self.profile.id,
            stage=stage,
            snapshot=snapshot,
            trigger=trigger,
        )
        # 把 wake message 追加
        full_prompt += f"\n\n---\n\n## 唤醒触发\n\n{prompt_addition}\n"

        opts = BackendOptions(
            system_prompt=self.profile.system_prompt,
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
        """发送事件给 WS / 存 DB。"""
        if self._write_event is None:
            return
        try:
            if asyncio.iscoroutinefunction(self._write_event):
                await self._write_event(ev)
            else:
                self._write_event(ev)
        except Exception as e:
            log.warning(f"event emit failed: {e}")