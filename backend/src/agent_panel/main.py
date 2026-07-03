"""FastAPI app + lifespan + wire 全部依赖。"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from agent_panel.agents import AgentManager
from agent_panel.api import (
    agents as agents_api,
    health as health_api,
    logs as logs_api,
    messages as messages_api,
    sessions as sessions_api,
    tasks as tasks_api,
    work_items as work_items_api,
    ws as ws_api,
)
from agent_panel.backends import register_builtin_backends
from agent_panel.config import settings
from agent_panel.core.logging import setup_logging
from agent_panel.core.ws_hub import ws_hub
from agent_panel.core.writer_lock import WriterLock
from agent_panel.db.repo import WorkItemRepo
from agent_panel.db.session import SessionLocal, init_db
from agent_panel.orchestration.loop import OrchestrationLoop
from agent_panel.orchestration.router import MessageRouter
from agent_panel.prompts.loader import PromptLoader
from agent_panel.prompts.seed import seed_all


setup_logging()
log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """启动 / 关闭钩子。"""
    log.info("starting agent-panel backend")

    # 1. 初始化 DB
    await init_db()

    # 2. 注册内置 backend
    register_builtin_backends()

    # 3. Seed 内置 profile + group（幂等）
    seed_counts = await seed_all()
    log.info(f"seeded: {seed_counts}")

    # 4. 构造 prompt loader + agent manager
    loader = PromptLoader(Path(__file__).parent / "prompts" / "templates")
    agent_mgr = AgentManager(loader)

    # 5. WriterLock
    def _repo():
        # 同步获取 session（仅用于 lock 的 repo 接口）
        # 实际上 WriterLock 内部用 async repo
        return None

    # 因为 WriterLock 需要 WorkItemRepo（async），构造一个 async factory
    class _AsyncWorkItemRepo:
        def __init__(self):
            pass

        async def set_writer(self, work_item_id, session_id, profile_id, role, ts):
            async with SessionLocal() as s:
                await WorkItemRepo(s).set_writer(work_item_id, session_id, profile_id, role, ts)

        async def heartbeat(self, work_item_id, ts):
            async with SessionLocal() as s:
                await WorkItemRepo(s).heartbeat(work_item_id, ts)

        async def clear_writer(self, work_item_id):
            async with SessionLocal() as s:
                await WorkItemRepo(s).clear_writer(work_item_id)

    lock = WriterLock(
        repo=_AsyncWorkItemRepo(),
        ttl_seconds=settings.lock_ttl_seconds,
        watchdog_interval=settings.watchdog_interval_seconds,
    )
    await lock.start()

    # 6. MessageRouter + OrchestrationLoop
    router_instance = MessageRouter(agent_manager=agent_mgr, event_sink=ws_hub.broadcast)
    loop = OrchestrationLoop(
        agent_manager=agent_mgr,
        writer_lock=lock,
        message_router=router_instance,
        quorum_required=settings.default_quorum,
    )

    # 7. 把 event_sink 注入 agent manager（这样 agent stream 时自动广播）
    agent_mgr.attach_event_writer(router_instance._safe_emit)

    # 8. Wire 路由依赖
    tasks_api.set_loop(loop)
    messages_api.set_router(router_instance)
    work_items_api.set_loop_and_lock(loop, lock)
    health_api.set_deps(agent_mgr, lock)

    # 9. 预启动 coordinator（异步 fire-and-forget，让它在用户 cwd 上 ready）
    async def _bootstrap_coord():
        try:
            coord = await agent_mgr.get_or_create_agent("coordinator")
            await coord.bootstrap(cwd=str(Path.cwd()))
        except Exception as e:
            log.warning(f"coordinator bootstrap failed: {e}")
    import asyncio
    asyncio.create_task(_bootstrap_coord())

    log.info(f"agent-panel ready on http://{settings.host}:{settings.port}")
    log.info(f"logs: {settings.log_dir}/panel-*.log (LOG_LEVEL={settings.log_level})")
    try:
        yield
    finally:
        log.info("shutting down")
        await lock.stop()
        await agent_mgr.shutdown_all()


def create_app() -> FastAPI:
    app = FastAPI(
        title="Agent Panel API",
        version="0.1.0",
        lifespan=lifespan,
    )

    # CORS（dev 默认允许 Vite + Tauri）
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins + ["http://localhost:5173", "http://127.0.0.1:5173",
                                             "tauri://localhost", "http://tauri.localhost"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # 路由
    app.include_router(tasks_api.router, prefix="/api/tasks", tags=["tasks"])
    app.include_router(work_items_api.router, prefix="/api/work-items", tags=["work-items"])
    app.include_router(messages_api.router, prefix="/api/messages", tags=["messages"])
    app.include_router(agents_api.router, prefix="/api/agents", tags=["agents"])
    app.include_router(health_api.router, prefix="/api", tags=["health"])
    app.include_router(logs_api.router, prefix="/api", tags=["logs"])
    app.include_router(sessions_api.router, prefix="/api", tags=["sessions"])
    app.include_router(ws_api.router, tags=["ws"])

    @app.get("/")
    async def root():
        return {
            "name": "Agent Panel",
            "version": "0.1.0",
            "docs": "/docs",
            "websocket": "/ws",
            "api_base": "/api",
        }

    return app


app = create_app()


def main() -> None:
    """uv run python -m agent_panel.main 入口"""
    import uvicorn
    uvicorn.run(
        "agent_panel.main:app",
        host=settings.host,
        port=settings.port,
        log_level=settings.log_level.lower(),
    )


if __name__ == "__main__":
    main()