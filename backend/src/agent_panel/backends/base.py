"""AgentBackend 抽象接口 + BaseBackend 父类 + registry。

每个 backend 实现把不同 agent SDK（Claude Code / Codex / OpenCode）
包装成统一的接口供上层使用。详见 docs/ARCHITECTURE.md §11.2。

设计：
- `BaseBackend` 负责所有 backend 共享的逻辑：
  - 拼 system_prompt（role 人设 + 启动上下文，通过 preset+append 注入）
  - bootstrap query → 拿 SDK 真 sid → 持久化到 DB
  - resume query → 把 SDK 事件流转换为统一 BackendEvent
  - query / resume / list_sessions 统一实现
- 子类只负责 backend-specific：
  - `_bootstrap_query(cwd, system_prompt) -> str`：跑一次 query 拿真 sid
  - `_stream_query(sid, cwd, prompt) -> AsyncIterator[BackendEvent]`：发 prompt + 解析事件
  - `interrupt()` / `shutdown()`：可选
"""

from __future__ import annotations

import logging
import uuid
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Protocol, runtime_checkable

from sqlalchemy import select

from agent_panel.db.models import AgentSession
from agent_panel.db.session import SessionLocal

log = logging.getLogger(__name__)


# ============================================================
# 数据结构
# ============================================================

@dataclass
class BackendOptions:
    """每次 query/stream 的参数。

    system_prompt:
      - str  -> 替换整个默认提示（不推荐，会丢 Claude Code 工具能力）
      - dict {"type":"preset","preset":"claude_code","append":"..."}
             -> 保留默认 + 追加（推荐，agent 系统标准用法）
      - ""   -> 不传 system_prompt 给 SDK
    """

    system_prompt: str | dict = ""
    tools: list[str] = field(default_factory=list)
    permission_mode: str = "default"
    max_turns: int | None = None
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class BackendEvent:
    """Backend 流式事件（统一抽象，屏蔽不同 SDK 差异）。"""

    type: str   # "text" | "thinking" | "tool_use" | "tool_result" | "result" | "error"
    data: Any = None
    ts: str = ""


@dataclass
class BackendResponse:
    """Backend 单次调用的完整响应。"""

    text: str = ""
    thinking: str | None = None
    tool_uses: list[dict[str, Any]] = field(default_factory=list)
    cost_usd: float = 0.0
    duration_ms: int = 0
    session_id: str = ""
    is_error: bool = False
    error: str | None = None


@dataclass
class SessionHandle:
    """一个 agent session 的运行时句柄（每个 backend 自己定义）。"""

    profile_id: str
    backend_name: str
    native_handle: Any = None    # backend 自己的对象（一般是 session_id 字符串）
    cwd: str = ""
    session_id: str = ""        # backend 返回的 session_id（resume 用）


@dataclass
class SessionInfo:
    """list_sessions 的返回。"""

    session_id: str
    cwd: str
    created_at: str
    last_active_at: str
    message_count: int = 0


# ============================================================
# 工具函数
# ============================================================

def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def build_bootstrap_system_prompt(
    *,
    user_sp: str | dict,
    role_name: str,
    role_id: str,
    profile_id: str,
    cwd: str,
    role_sp: str,
) -> str | dict:
    """把用户传的 system_prompt 加上「启动上下文」（时间/角色/workspace）。

    全部走 preset+append 模式，保留 backend SDK 自己的工具能力。

    Args:
        user_sp: 上层传的 system_prompt（可能是 str / dict preset+append / 空）
        role_name: 角色名（显示用）
        role_id: 角色 ID
        profile_id: agent profile ID
        cwd: 工作目录
        role_sp: 角色的 system_prompt（人设）

    Returns:
        str | dict：可直接传给 SDK
    """
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    bootstrap_append = (
        "\n\n---\n\n"
        "## Session 启动上下文（一次性，启动时已注入，不再重复）\n\n"
        f"- 当前时间（启动时）: **{now}**\n"
        f"- 你的角色名: **{role_name}**\n"
        f"- 你的角色 ID: `{role_id}`\n"
        f"- Agent profile ID: `{profile_id}`\n"
        f"- 工作目录: `{cwd}`\n\n"
        "你已就绪，等待任务。后续 user message 都是任务上下文，"
        "**不会再发**这份启动信息。\n"
    )

    if isinstance(user_sp, dict) and user_sp.get("type") == "preset":
        new_append = (user_sp.get("append") or "") + bootstrap_append
        return {"type": "preset", "preset": user_sp.get("preset", "claude_code"),
                "append": new_append}
    if isinstance(user_sp, str) and user_sp.strip():
        # str 替换模式（不推荐）→ 启动上下文追加到末尾
        return user_sp + bootstrap_append
    # 空 / None → 自己加 preset+append
    if role_sp:
        append = "## Role 人设（启动时已注入）\n\n" + role_sp + bootstrap_append
    else:
        append = bootstrap_append
    return {"type": "preset", "preset": "claude_code", "append": append}


# ============================================================
# Protocol（保持向后兼容）
# ============================================================

@runtime_checkable
class AgentBackend(Protocol):
    """所有 backend 必须实现的接口（Protocol 用于类型检查）。"""

    name: str

    async def start_session(
        self, *, profile_id: str, cwd: str, options: BackendOptions,
    ) -> SessionHandle: ...

    async def stream(
        self, *, session: SessionHandle, prompt: str, options: BackendOptions,
    ) -> AsyncIterator[BackendEvent]: ...

    async def query(
        self, *, session: SessionHandle, prompt: str, options: BackendOptions,
    ) -> BackendResponse: ...

    async def resume(
        self, *, session_id: str, cwd: str, prompt: str, options: BackendOptions,
    ) -> AsyncIterator[BackendEvent]: ...

    async def interrupt(self, session: SessionHandle) -> None: ...

    async def list_sessions(self, cwd: str) -> list[SessionInfo]: ...

    async def shutdown(self, session: SessionHandle) -> None: ...


# ============================================================
# BaseBackend 抽象父类
# ============================================================

class BaseBackend(ABC):
    """所有 backend 的基类。

    承担所有 backend 共享的逻辑：
    - start_session: 拼 system_prompt + 跑一次 bootstrap query 拿 sid + 持久化
    - stream: resume session 发 prompt
    - query / resume: 复用 stream
    - list_sessions: 查我们自己的 DB
    - persist_session: 写我们自己的 DB

    子类只需实现：
    - `_bootstrap_query(cwd, system_prompt) -> str | None`：
        跑一次 query，返回 SDK 真实 sid（如果 SDK 没法给 sid 就返回 None）
    - `_stream_query(sid, cwd, prompt) -> AsyncIterator[BackendEvent]`：
        resume session + 发 prompt，yield BackendEvent

    可选 override：
    - `interrupt()` / `shutdown()`
    """

    name: str = "base"

    # ---------- 子类必须实现 ----------

    @abstractmethod
    async def _bootstrap_query(
        self, *, cwd: str, system_prompt: str | dict,
    ) -> str | None:
        """跑一次 query（用于 session 启动），返回 SDK 真实 sid。

        失败 / SDK 没返回 sid → 返回 None，BaseBackend 会用 fallback uuid。
        """
        raise NotImplementedError

    @abstractmethod
    def _stream_query(
        self, *, sid: str, cwd: str, prompt: str,
    ) -> AsyncIterator[BackendEvent]:
        """resume session + 发 prompt，yield BackendEvent。"""
        raise NotImplementedError
        yield  # noqa: unreachable - for type checker

    # ---------- 公共：start_session ----------

    async def start_session(
        self, *,
        profile_id: str,
        cwd: str,
        options: BackendOptions,
        resume_session_id: str | None = None,
        role_name: str = "",
        role_sp: str = "",
    ) -> SessionHandle:
        """启动/续接 session（BaseBackend 统一实现）。

        Args:
            profile_id: agent profile id
            cwd: 工作目录
            options: BackendOptions
            resume_session_id: 已有 sid 就 resume；None 就 bootstrap 新 session
            role_name: 角色名（显示用）
            role_sp: 角色的 system_prompt（人设）
        """
        import os
        if not os.path.isdir(cwd):
            raise RuntimeError(f"cwd {cwd} not found")

        # 1) 决定 sid
        if resume_session_id:
            sid = resume_session_id
            log.info(f"[{self.name}:start] resume existing sid={sid[:8]}... for {profile_id} @ {cwd}")
        else:
            sid = str(uuid.uuid4())
            log.info(f"[{self.name}:start] bootstrap new sid={sid[:8]}... for {profile_id} @ {cwd}")

        # 2) 拼 system_prompt：role 人设 + 启动上下文（preset+append 注入）
        sp = build_bootstrap_system_prompt(
            user_sp=options.system_prompt,
            role_name=role_name or profile_id,
            role_id=role_name or profile_id,
            profile_id=profile_id,
            cwd=cwd,
            role_sp=role_sp,
        )

        # 3) bootstrap: 调子类跑一次 query 拿真 sid
        if not resume_session_id:
            try:
                sdk_sid = await self._bootstrap_query(cwd=cwd, system_prompt=sp)
                if sdk_sid:
                    if sdk_sid != sid:
                        log.info(
                            f"[{self.name}:start] SDK returned sid={sdk_sid[:8]}... "
                            f"(replaces generated {sid[:8]}...)"
                        )
                    sid = sdk_sid
            except Exception as e:
                log.exception(f"[{self.name}:start] bootstrap query failed: {e}")
                # 继续：用我们生成的 sid 持久化，DB 至少能记下这次尝试

        # 4) 持久化
        await self._persist_session(profile_id, cwd, sid)

        log.info(
            f"[{self.name}:start] {profile_id} session={sid[:8]}... @ {cwd} "
            f"({'resumed' if resume_session_id else 'bootstrapped'})"
        )
        return SessionHandle(
            profile_id=profile_id,
            backend_name=self.name,
            native_handle=sid,
            cwd=cwd,
            session_id=sid,
        )

    # ---------- 公共：stream / query / resume ----------

    async def stream(
        self, *, session: SessionHandle, prompt: str, options: BackendOptions,
    ) -> AsyncIterator[BackendEvent]:
        """resume session + 发 prompt（BaseBackend 统一包装）。"""
        sid = session.native_handle
        cwd = session.cwd
        if not sid:
            log.error(f"[{self.name}:stream] session has no native_handle")
            yield BackendEvent(
                type="result",
                data={"subtype": "error", "is_error": True,
                      "errors": ["session has no native_handle"]},
                ts=now_iso(),
            )
            return

        try:
            async for ev in self._stream_query(sid=sid, cwd=cwd, prompt=prompt):
                yield ev
        except Exception as e:
            log.exception(f"[{self.name}:stream] error: {e}")
            yield BackendEvent(
                type="result",
                data={"subtype": "error", "is_error": True, "errors": [str(e)]},
                ts=now_iso(),
            )

    async def query(
        self, *, session: SessionHandle, prompt: str, options: BackendOptions,
    ) -> BackendResponse:
        """单次 query（基于 stream 实现）。"""
        text_parts: list[str] = []
        cost = 0.0
        is_error = False
        sid = ""
        async for ev in self.stream(session=session, prompt=prompt, options=options):
            if ev.type == "text" and ev.data:
                text_parts.append(ev.data)
            elif ev.type == "result":
                d = ev.data or {}
                cost = d.get("total_cost_usd") or 0.0
                is_error = d.get("is_error") or False
                sid = d.get("session_id") or session.native_handle
        return BackendResponse(
            text="\n".join(text_parts),
            cost_usd=float(cost),
            duration_ms=0,
            session_id=sid,
            is_error=is_error,
        )

    async def resume(
        self, *, session_id: str, cwd: str, prompt: str, options: BackendOptions,
    ) -> AsyncIterator[BackendEvent]:
        """用 sid 续接（基于 stream 实现）。"""
        sess = SessionHandle(
            profile_id="", backend_name=self.name,
            native_handle=session_id, cwd=cwd, session_id=session_id,
        )
        async for ev in self.stream(session=sess, prompt=prompt, options=options):
            yield ev

    # ---------- 公共：list_sessions / persist / shutdown / interrupt ----------

    async def list_sessions(self, cwd: str) -> list[SessionInfo]:
        """查我们自己 DB 的 agent_sessions 表（不读 SDK 本地数据）。"""
        async with SessionLocal() as s:
            rows = (await s.execute(
                select(AgentSession).where(AgentSession.cwd == cwd)
            )).scalars().all()
        return [
            SessionInfo(
                session_id=r.session_id, cwd=r.cwd,
                created_at=str(r.created_at), last_active_at=str(r.created_at),
            )
            for r in rows
        ]

    async def _persist_session(
        self, profile_id: str, cwd: str, session_id: str,
    ) -> None:
        async with SessionLocal() as s:
            existing = (await s.execute(
                select(AgentSession).where(AgentSession.session_id == session_id)
            )).scalar_one_or_none()
            if not existing:
                s.add(AgentSession(
                    id=str(uuid.uuid4()),
                    agent_profile_id=profile_id,
                    session_id=session_id,
                    cwd=cwd,
                    is_active=True,
                    is_streaming=False,
                ))
                await s.commit()
                log.info(
                    f"[{self.name}:persist] new session row: {profile_id} / "
                    f"{session_id[:8]}... @ {cwd}"
                )
            else:
                log.debug(f"[{self.name}:persist] already in DB: {session_id[:8]}...")

    async def interrupt(self, session: SessionHandle) -> None:
        """默认 no-op。子类可 override。"""
        log.warning(
            f"[{self.name}:interrupt] not supported "
            f"(session={session.native_handle[:8] if session.native_handle else '?'}...)"
        )

    async def shutdown(self, session: SessionHandle) -> None:
        """默认 no-op。子类可 override。"""
        pass


# ============================================================
# Registry
# ============================================================

_REGISTRY: dict[str, type[BaseBackend]] = {}


def register_backend(name: str, cls: type[BaseBackend]) -> None:
    _REGISTRY[name] = cls


def get_backend(name: str) -> BaseBackend:
    if name not in _REGISTRY:
        raise KeyError(
            f"Backend '{name}' not registered. Available: {list(_REGISTRY)}"
        )
    return _REGISTRY[name]()


def available_backends() -> list[str]:
    return list(_REGISTRY)
