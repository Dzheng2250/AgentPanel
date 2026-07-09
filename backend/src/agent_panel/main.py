"""FastAPI application and A2A control-plane wiring."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from agent_panel.agents import AgentManager
from agent_panel.api import (
    agents as agents_api,
)
from agent_panel.api import (
    control_plane as control_plane_api,
)
from agent_panel.api import (
    health as health_api,
)
from agent_panel.api import (
    logs as logs_api,
)
from agent_panel.api import (
    messages as messages_api,
)
from agent_panel.api import (
    tasks as tasks_api,
)
from agent_panel.api import (
    work_items as work_items_api,
)
from agent_panel.api import (
    ws as ws_api,
)
from agent_panel.backends import register_builtin_backends
from agent_panel.config import settings
from agent_panel.control_plane.dispatcher import Dispatcher
from agent_panel.control_plane.service import ControlPlaneService
from agent_panel.core.logging import setup_logging
from agent_panel.core.writer_lock import WriterLock
from agent_panel.core.ws_hub import ws_hub
from agent_panel.db.repo import WorkItemRepo
from agent_panel.db.session import SessionLocal, init_db
from agent_panel.orchestration.router import MessageRouter
from agent_panel.prompts.loader import PromptLoader
from agent_panel.prompts.seed import seed_all

setup_logging()
log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    log.info("starting agent-panel backend")
    await init_db()
    register_builtin_backends()
    seed_counts = await seed_all()
    log.info("seeded: %s", seed_counts)

    loader = PromptLoader(Path(__file__).parent / "prompts" / "templates")
    agent_mgr = AgentManager(loader)

    class _AsyncWorkItemRepo:
        async def set_writer(self, work_item_id, session_id, profile_id, role, ts):
            async with SessionLocal() as session:
                await WorkItemRepo(session).set_writer(
                    work_item_id, session_id, profile_id, role, ts
                )

        async def heartbeat(self, work_item_id, ts):
            async with SessionLocal() as session:
                await WorkItemRepo(session).heartbeat(work_item_id, ts)

        async def clear_writer(self, work_item_id):
            async with SessionLocal() as session:
                await WorkItemRepo(session).clear_writer(work_item_id)

    # Kept only for the current health response and read-only WorkItem compatibility.
    lock = WriterLock(
        repo=_AsyncWorkItemRepo(),
        ttl_seconds=settings.lock_ttl_seconds,
        watchdog_interval=settings.watchdog_interval_seconds,
    )
    await lock.start()

    control_plane = ControlPlaneService(SessionLocal)
    dispatcher = Dispatcher(SessionLocal, control_plane, event_sink=ws_hub.broadcast)
    # MessageRouter remains the message persistence/WS projection only. Passing no
    # AgentManager disables its legacy direct wake_with path.
    message_router = MessageRouter(agent_manager=None, event_sink=ws_hub.broadcast)

    tasks_api.set_control_plane(control_plane)
    messages_api.set_router(message_router, control_plane)
    control_plane_api.set_service(control_plane)
    control_plane_api.set_approval_service(dispatcher.approvals)
    health_api.set_deps(agent_mgr, lock)
    await dispatcher.start()

    app.state.control_plane = control_plane
    app.state.dispatcher = dispatcher
    log.info("agent-panel ready on http://%s:%s", settings.host, settings.port)
    try:
        yield
    finally:
        log.info("shutting down")
        await dispatcher.stop()
        await lock.stop()
        await agent_mgr.shutdown_all()


def create_app() -> FastAPI:
    app = FastAPI(title="Agent Panel API", version="0.2.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins
        + [
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "tauri://localhost",
            "http://tauri.localhost",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(tasks_api.router, prefix="/api/tasks", tags=["tasks"])
    app.include_router(work_items_api.router, prefix="/api/work-items", tags=["work-items"])
    app.include_router(messages_api.router, prefix="/api/messages", tags=["messages"])
    app.include_router(agents_api.router, prefix="/api/agents", tags=["agents"])
    app.include_router(control_plane_api.router, prefix="/api", tags=["control-plane"])
    app.include_router(health_api.router, prefix="/api", tags=["health"])
    app.include_router(logs_api.router, prefix="/api", tags=["logs"])
    app.include_router(ws_api.router, tags=["ws"])

    @app.get("/")
    async def root():
        return {
            "name": "Agent Panel",
            "version": "0.2.0",
            "docs": "/docs",
            "websocket": "/ws",
            "api_base": "/api",
        }

    return app


app = create_app()


def main() -> None:
    import uvicorn

    uvicorn.run(
        "agent_panel.main:app",
        host=settings.host,
        port=settings.port,
        log_level=settings.log_level.lower(),
    )


if __name__ == "__main__":
    main()
