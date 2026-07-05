"""SQLAlchemy async engine + session factory + WAL 配置。

详见 docs/DATA_MODEL.md §4。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import event
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from agent_panel.config import settings

# 引擎：单例
engine = create_async_engine(
    f"sqlite+aiosqlite:///{settings.db_path}",
    echo=False,
    connect_args={"check_same_thread": False},
)


@event.listens_for(engine.sync_engine, "connect")
def _sqlite_pragmas(dbapi_conn, _connection_record):
    """每次新连接设置 WAL + busy_timeout + foreign_keys。"""
    cursor = dbapi_conn.cursor()
    cursor.execute("PRAGMA journal_mode = WAL")
    cursor.execute("PRAGMA synchronous = NORMAL")
    cursor.execute("PRAGMA busy_timeout = 5000")
    cursor.execute("PRAGMA foreign_keys = ON")
    cursor.execute("PRAGMA temp_store = MEMORY")
    cursor.close()


# Session factory
SessionLocal = async_sessionmaker(engine, expire_on_commit=False)


async def init_db() -> None:
    """创建所有表。幂等。"""
    import agent_panel.db.control_plane_models  # noqa: F401
    from agent_panel.db.models import Base  # avoid cycle

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        # Lightweight compatibility for pre-v2 local SQLite databases.
        run_columns = {
            row[1] for row in (await conn.exec_driver_sql("PRAGMA table_info(agent_runs)")).all()
        }
        if "inbound_message_id" not in run_columns:
            await conn.exec_driver_sql("ALTER TABLE agent_runs ADD COLUMN inbound_message_id TEXT")
            await conn.exec_driver_sql(
                "CREATE INDEX IF NOT EXISTS ix_agent_runs_inbound_message_id "
                "ON agent_runs (inbound_message_id)"
            )
        request_columns = {
            row[1] for row in (await conn.exec_driver_sql("PRAGMA table_info(wake_requests)")).all()
        }
        if "route_message_id" not in request_columns:
            await conn.exec_driver_sql("ALTER TABLE wake_requests ADD COLUMN route_message_id TEXT")
            await conn.exec_driver_sql(
                "CREATE INDEX IF NOT EXISTS ix_wake_requests_route_message_id "
                "ON wake_requests (route_message_id)"
            )


@asynccontextmanager
async def session_scope() -> AsyncIterator[AsyncSession]:
    """事务化的 session 上下文（自动 commit / rollback）。"""
    async with SessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency 用的 session 生成器。"""
    async with SessionLocal() as session:
        yield session
