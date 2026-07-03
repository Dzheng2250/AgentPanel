"""WebSocket 路由。"""

from __future__ import annotations

import json
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from agent_panel.core.ws_hub import ws_hub

log = logging.getLogger(__name__)
router = APIRouter()


@router.websocket("/ws")
async def ws_endpoint(websocket: WebSocket) -> None:
    await ws_hub.connect(websocket)
    try:
        while True:
            text = await websocket.receive_text()
            try:
                msg = json.loads(text)
            except json.JSONDecodeError:
                await websocket.send_json({"type": "error", "message": "invalid json"})
                continue

            # 简单协议：ping / pong
            if msg.get("type") == "ping":
                await websocket.send_json({"type": "pong", "ts": msg.get("ts", "")})
            elif msg.get("type") in ("subscribe", "unsubscribe", "subscribe_all", "interrupt"):
                # 暂时不细分订阅；前端连上就收所有事件
                await websocket.send_json({"type": "ack", "received": msg.get("type")})
            else:
                await websocket.send_json({"type": "error", "message": f"unknown type: {msg.get('type')}"})
    except WebSocketDisconnect:
        pass
    except Exception as e:
        log.exception(f"ws error: {e}")
    finally:
        await ws_hub.disconnect(websocket)