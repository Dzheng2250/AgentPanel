"""WebSocket Hub - 管理所有连接的 WS client。"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from fastapi import WebSocket

log = logging.getLogger(__name__)


class WebSocketHub:
    """单实例；管理所有活跃 WS 连接 + 广播事件。"""

    def __init__(self):
        self.active: set[WebSocket] = set()
        self._lock = asyncio.Lock()

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        async with self._lock:
            self.active.add(ws)
        log.info(f"ws connected, total={len(self.active)}")

    async def disconnect(self, ws: WebSocket) -> None:
        async with self._lock:
            self.active.discard(ws)
        log.info(f"ws disconnected, total={len(self.active)}")

    async def broadcast(self, msg: dict[str, Any]) -> None:
        if not self.active:
            return
        dead: list[WebSocket] = []
        text = json.dumps(msg, ensure_ascii=False, default=str)
        for ws in list(self.active):
            try:
                await ws.send_text(text)
            except Exception as e:
                log.debug(f"ws send failed: {e}")
                dead.append(ws)
        if dead:
            async with self._lock:
                for ws in dead:
                    self.active.discard(ws)


# 全局单例
ws_hub = WebSocketHub()


async def broadcast_event(payload: dict[str, Any]) -> None:
    """DB/orchestration 层的轻量事件广播：永不向上抛异常。

    用于 repo 状态写入后通知前端（如 work_item_status / task_status）。
    无活跃连接时为空操作；广播失败不得破坏调用方的 DB 事务。
    """
    try:
        await ws_hub.broadcast(payload)
    except Exception:
        log.debug("event broadcast failed", exc_info=True)
