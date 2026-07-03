"""WriterLock：互斥锁 + 心跳 + watchdog。

详见 docs/ARCHITECTURE.md §7。
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

log = logging.getLogger(__name__)


@dataclass
class LockToken:
    holder_session_id: str
    work_item_id: str
    holder_profile_id: str
    holder_role: str
    acquired_at: datetime

    def __hash__(self) -> int:
        return hash((self.holder_session_id, self.work_item_id))


class LockHeldError(RuntimeError):
    def __init__(self, current_holder: LockToken | None):
        self.current_holder = current_holder
        super().__init__(
            f"Writer lock held by session={current_holder.holder_session_id[:8] if current_holder else '?'}..."
            f" work_item={current_holder.work_item_id[:8] if current_holder else '?'}..."
        )


class WriterLock:
    """单实例；任意时刻最多一个 agent 持有。"""

    def __init__(self, *, repo: Any, ttl_seconds: int = 300,
                 watchdog_interval: int = 60):
        self._lock = asyncio.Lock()
        self._token: LockToken | None = None
        self._repo = repo
        self._ttl = timedelta(seconds=ttl_seconds)
        self._watchdog_task: asyncio.Task | None = None

    async def start(self) -> None:
        if self._watchdog_task is None:
            self._watchdog_task = asyncio.create_task(self._watchdog_loop())

    async def stop(self) -> None:
        if self._watchdog_task is not None:
            self._watchdog_task.cancel()
            try:
                await self._watchdog_task
            except asyncio.CancelledError:
                pass
            self._watchdog_task = None

    def is_held(self) -> bool:
        return self._token is not None

    def current_holder(self) -> LockToken | None:
        return self._token

    async def acquire(
        self,
        *,
        session_id: str,
        work_item_id: str,
        profile_id: str,
        role: str,
        timeout: float = 5.0,
    ) -> LockToken:
        try:
            await asyncio.wait_for(self._lock.acquire(), timeout=timeout)
        except asyncio.TimeoutError:
            raise LockHeldError(self._token) from None

        try:
            await self._repo.clear_writer(work_item_id)
            now = datetime.utcnow()
            token = LockToken(
                holder_session_id=session_id,
                work_item_id=work_item_id,
                holder_profile_id=profile_id,
                holder_role=role,
                acquired_at=now,
            )
            await self._repo.set_writer(
                work_item_id, session_id, profile_id, role, now.isoformat() + "Z",
            )
            self._token = token
            log.info(f"writer_lock acquired: {session_id[:8]}... -> {work_item_id[:8]}...")
            return token
        except Exception:
            self._lock.release()
            raise

    async def heartbeat(self, token: LockToken, ttl_seconds: int | None = None) -> None:
        if self._token is None or token.holder_session_id != self._token.holder_session_id:
            log.warning("heartbeat rejected: token mismatch")
            return
        now = datetime.utcnow()
        # 检查是否过期
        max_age = timedelta(seconds=ttl_seconds) if ttl_seconds else self._ttl
        if (now - self._token.acquired_at) > max_age:
            log.warning("heartbeat: lock expired, force releasing")
            await self.release(token, reason="expired")
            return
        self._token = LockToken(
            holder_session_id=token.holder_session_id,
            work_item_id=token.work_item_id,
            holder_profile_id=token.holder_profile_id,
            holder_role=token.holder_role,
            acquired_at=now,
        )
        await self._repo.heartbeat(self._token.work_item_id, now.isoformat() + "Z")

    async def release(self, token: LockToken, reason: str = "committed") -> None:
        if self._token is None:
            return
        if token.holder_session_id != self._token.holder_session_id:
            log.warning(f"release rejected: token mismatch (got {token.holder_session_id[:8]}...)")
            return
        try:
            await self._repo.clear_writer(token.work_item_id)
        except Exception as e:
            log.warning(f"clear_writer failed: {e}")
        log.info(f"writer_lock released: {token.holder_session_id[:8]}... reason={reason}")
        self._token = None
        try:
            self._lock.release()
        except RuntimeError:
            pass  # already released

    async def force_release(self, reason: str = "forced") -> None:
        """watchdog 用，强制释放不管 token。"""
        if self._token is None:
            return
        await self.release(self._token, reason=reason)

    async def _watchdog_loop(self) -> None:
        while True:
            try:
                await asyncio.sleep(60)
                await self._check_stale()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.exception(f"watchdog error: {e}")

    async def _check_stale(self) -> None:
        if self._token is None:
            return
        age = datetime.utcnow() - self._token.acquired_at
        if age > self._ttl:
            log.warning(
                f"writer_lock stale ({age.total_seconds():.0f}s > {self._ttl.total_seconds():.0f}s),"
                f" forcing release of WI={self._token.work_item_id[:8]}..."
            )
            await self.force_release(reason="stale_timeout")