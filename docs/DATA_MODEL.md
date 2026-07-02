# 数据模型设计

> SQLite + SQLAlchemy 2.x async
>
> 所有时间戳用 UTC ISO8601 字符串存储

---

## 1. ER 图

```
┌──────────┐       ┌──────────────┐       ┌──────────┐
│  tasks   │1────∞│  work_items  │∞────1│  commits │
└──────────┘       └──────┬───────┘       └────┬─────┘
                          │∞                   │
                          │                    │
                          │∞                   │∞
                    ┌─────┴─────┐         ┌────┴──────┐
                    │ comments  │         │  files    │
                    └─────┬─────┘         │  (in JSON)│
                          │               └───────────┘
                          │
                          │ verdict
                          ▼
                  ┌────────────────┐
                  │  vote_tallies  │ ← 冗余表，加速查询
                  └────────────────┘

┌──────────────────┐       ┌──────────┐
│  agent_sessions  │       │  events  │ (append-only audit log)
└──────────────────┘       └──────────┘
        ↑                       ↑
        │ session_id             │
        └───────────────────────┘
```

---

## 2. SQL Schema（DDL）

```sql
-- ============ 任务 ============
CREATE TABLE tasks (
    id              TEXT PRIMARY KEY,              -- UUID
    title           TEXT NOT NULL,
    description     TEXT NOT NULL,
    workspace_path  TEXT NOT NULL,                  -- 绝对路径
    status          TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending','in_progress','done','aborted')),
    created_at      TEXT NOT NULL,                  -- ISO8601 UTC
    updated_at      TEXT NOT NULL,
    config_json     TEXT NOT NULL DEFAULT '{}',     -- 角色分配、quorum 配置
    total_cost_usd  REAL NOT NULL DEFAULT 0
);

CREATE INDEX idx_tasks_status ON tasks(status);
CREATE INDEX idx_tasks_workspace ON tasks(workspace_path);

-- ============ Work Item ============
CREATE TABLE work_items (
    id                       TEXT PRIMARY KEY,        -- UUID
    task_id                  TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    sequence                 INTEGER NOT NULL,        -- 在 task 内的顺序
    title                    TEXT NOT NULL,
    description              TEXT NOT NULL,
    status                   TEXT NOT NULL DEFAULT 'pending'
                             CHECK (status IN ('pending','writing','review','done','aborted','replan')),
    current_writer_role      TEXT,                    -- 'backend' / 'frontend' / ...
    current_writer_session_id TEXT,                   -- Claude session_id
    locked_at                TEXT,                    -- ISO8601
    lock_heartbeat_at        TEXT,
    planned_by_session_id    TEXT,                    -- planner session_id
    started_at               TEXT,
    finished_at              TEXT,
    UNIQUE(task_id, sequence)
);

CREATE INDEX idx_work_items_task ON work_items(task_id);
CREATE INDEX idx_work_items_status ON work_items(status);

-- ============ Commit（writer 的产出）============
CREATE TABLE commits (
    id              TEXT PRIMARY KEY,               -- UUID
    work_item_id    TEXT NOT NULL REFERENCES work_items(id) ON DELETE CASCADE,
    session_id      TEXT NOT NULL,                  -- writer 的 Claude session_id
    sequence        INTEGER NOT NULL,               -- 第 N 次 commit（可多次）
    what            TEXT NOT NULL,                  -- 做了什么
    why             TEXT NOT NULL,                  -- 为什么这么做
    how             TEXT NOT NULL,                  -- 怎么做的（关键决策）
    files_changed_json TEXT NOT NULL DEFAULT '[]',  -- JSON 数组：[{path, action, diff}]
    cost_usd        REAL NOT NULL DEFAULT 0,
    duration_ms     INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL,
    UNIQUE(work_item_id, sequence)
);

CREATE INDEX idx_commits_work_item ON commits(work_item_id);
CREATE INDEX idx_commits_session ON commits(session_id);

-- ============ Comment（reviewer 的意见）============
CREATE TABLE comments (
    id              TEXT PRIMARY KEY,               -- UUID
    work_item_id    TEXT NOT NULL REFERENCES work_items(id) ON DELETE CASCADE,
    commit_id       TEXT REFERENCES commits(id) ON DELETE CASCADE,
    session_id      TEXT NOT NULL,                  -- reviewer session_id
    author_role     TEXT NOT NULL,                  -- 'reviewer-security' / 'planner' / 'writer'
    verdict         TEXT NOT NULL
                    CHECK (verdict IN ('approve','request_changes','comment','block')),
    severity        TEXT NOT NULL DEFAULT 'normal'
                    CHECK (severity IN ('low','normal','high','block')),
    text            TEXT NOT NULL,
    addressed       INTEGER NOT NULL DEFAULT 0,    -- boolean: writer 是否已处理
    created_at      TEXT NOT NULL
);

CREATE INDEX idx_comments_work_item ON comments(work_item_id);
CREATE INDEX idx_comments_commit ON comments(commit_id);
CREATE INDEX idx_comments_session ON comments(session_id);

-- ============ Vote Tally（冗余汇总）============
CREATE TABLE vote_tallies (
    work_item_id    TEXT PRIMARY KEY REFERENCES work_items(id) ON DELETE CASCADE,
    approve_count   INTEGER NOT NULL DEFAULT 0,
    reject_count    INTEGER NOT NULL DEFAULT 0,
    block_count     INTEGER NOT NULL DEFAULT 0,
    comment_count   INTEGER NOT NULL DEFAULT 0,
    last_updated_at TEXT NOT NULL
);

-- ============ Agent Session（角色 + session 绑定）============
CREATE TABLE agent_sessions (
    id                  TEXT PRIMARY KEY,            -- UUID
    role                TEXT NOT NULL,              -- 'planner' / 'writer' / 'reviewer-security' / ...
    agent_name          TEXT NOT NULL,              -- 用户给 agent 取的名字
    session_id          TEXT NOT NULL UNIQUE,       -- Claude session_id
    cwd                 TEXT NOT NULL,
    system_prompt_hash  TEXT,                       -- 用于检测 prompt 改了
    is_active           INTEGER NOT NULL DEFAULT 1,
    last_active_at      TEXT NOT NULL,
    total_cost_usd      REAL NOT NULL DEFAULT 0,
    created_at          TEXT NOT NULL,
    metadata_json       TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX idx_agent_sessions_role ON agent_sessions(role);
CREATE INDEX idx_agent_sessions_active ON agent_sessions(is_active);

-- ============ Events（append-only 审计日志，可重放）============
CREATE TABLE events (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    ts              TEXT NOT NULL,
    type            TEXT NOT NULL,                  -- 'commit.created' / 'lock.acquired' / ...
    actor_session_id TEXT,                          -- 触发者
    task_id         TEXT,
    work_item_id    TEXT,
    payload_json    TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX idx_events_ts ON events(ts);
CREATE INDEX idx_events_type ON events(type);
CREATE INDEX idx_events_work_item ON events(work_item_id);

-- ============ Settings（全局配置）============
CREATE TABLE settings (
    key             TEXT PRIMARY KEY,
    value_json      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
```

---

## 3. SQLAlchemy 模型（Python 端）

```python
# db/models.py
from datetime import datetime
from typing import Literal
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean, CheckConstraint, Column, DateTime, Float, ForeignKey,
    Integer, String, Text, UniqueConstraint, Index,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def _utcnow() -> str:
    return datetime.utcnow().isoformat() + "Z"


def _uuid() -> str:
    return str(uuid4())


class Base(DeclarativeBase):
    pass


class Task(Base):
    __tablename__ = "tasks"

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_uuid)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    workspace_path: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[Literal["pending","in_progress","done","aborted"]] = \
        mapped_column(Text, nullable=False, default="pending")
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)
    updated_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)
    config_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    total_cost_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)

    work_items: Mapped[list["WorkItem"]] = relationship(
        back_populates="task", cascade="all, delete-orphan",
        order_by="WorkItem.sequence",
    )


class WorkItem(Base):
    __tablename__ = "work_items"
    __table_args__ = (
        UniqueConstraint("task_id", "sequence"),
        Index("idx_work_items_task", "task_id"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_uuid)
    task_id: Mapped[str] = mapped_column(
        Text, ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False,
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[Literal["pending","writing","review","done","aborted","replan"]] = \
        mapped_column(Text, nullable=False, default="pending")
    current_writer_role: Mapped[str | None] = mapped_column(Text, nullable=True)
    current_writer_session_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    locked_at: Mapped[str | None] = mapped_column(Text, nullable=True)
    lock_heartbeat_at: Mapped[str | None] = mapped_column(Text, nullable=True)
    planned_by_session_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[str | None] = mapped_column(Text, nullable=True)
    finished_at: Mapped[str | None] = mapped_column(Text, nullable=True)

    task: Mapped["Task"] = relationship(back_populates="work_items")
    commits: Mapped[list["Commit"]] = relationship(
        back_populates="work_item", cascade="all, delete-orphan",
        order_by="Commit.sequence",
    )
    comments: Mapped[list["Comment"]] = relationship(
        back_populates="work_item", cascade="all, delete-orphan",
        order_by="Comment.created_at",
    )
    vote_tally: Mapped["VoteTally | None"] = relationship(
        back_populates="work_item", uselist=False, cascade="all, delete-orphan",
    )


class Commit(Base):
    __tablename__ = "commits"
    __table_args__ = (UniqueConstraint("work_item_id", "sequence"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_uuid)
    work_item_id: Mapped[str] = mapped_column(
        Text, ForeignKey("work_items.id", ondelete="CASCADE"), nullable=False,
    )
    session_id: Mapped[str] = mapped_column(Text, nullable=False)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    what: Mapped[str] = mapped_column(Text, nullable=False)
    why: Mapped[str] = mapped_column(Text, nullable=False)
    how: Mapped[str] = mapped_column(Text, nullable=False)
    files_changed_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    cost_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)

    work_item: Mapped["WorkItem"] = relationship(back_populates="commits")
    comments: Mapped[list["Comment"]] = relationship(back_populates="commit")


class Comment(Base):
    __tablename__ = "comments"

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_uuid)
    work_item_id: Mapped[str] = mapped_column(
        Text, ForeignKey("work_items.id", ondelete="CASCADE"), nullable=False,
    )
    commit_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("commits.id", ondelete="CASCADE"), nullable=True,
    )
    session_id: Mapped[str] = mapped_column(Text, nullable=False)
    author_role: Mapped[str] = mapped_column(Text, nullable=False)
    verdict: Mapped[Literal["approve","request_changes","comment","block"]] = \
        mapped_column(Text, nullable=False)
    severity: Mapped[Literal["low","normal","high","block"]] = \
        mapped_column(Text, nullable=False, default="normal")
    text: Mapped[str] = mapped_column(Text, nullable=False)
    addressed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)

    work_item: Mapped["WorkItem"] = relationship(back_populates="comments")
    commit: Mapped["Commit | None] = relationship(back_populates="comments") if False else None
    # 注意：上面用 None 仅为示意；实际应 relationship(back_populates="comments")


class VoteTally(Base):
    __tablename__ = "vote_tallies"

    work_item_id: Mapped[str] = mapped_column(
        Text, ForeignKey("work_items.id", ondelete="CASCADE"), primary_key=True,
    )
    approve_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    reject_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    block_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    comment_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_updated_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)

    work_item: Mapped["WorkItem"] = relationship(back_populates="vote_tally")


class AgentSession(Base):
    __tablename__ = "agent_sessions"

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_uuid)
    role: Mapped[str] = mapped_column(Text, nullable=False)
    agent_name: Mapped[str] = mapped_column(Text, nullable=False)
    session_id: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    cwd: Mapped[str] = mapped_column(Text, nullable=False)
    system_prompt_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_active_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)
    total_cost_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)
    metadata_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")


class Event(Base):
    __tablename__ = "events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)
    type: Mapped[str] = mapped_column(Text, nullable=False)
    actor_session_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    task_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    work_item_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
```

---

## 4. 配置

### 4.1 SQLite 关键设置

```python
# db/session.py
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

engine = create_async_engine(
    "sqlite+aiosqlite:///./data/panel.db",
    echo=False,
    connect_args={
        "check_same_thread": False,
    },
)

# 启用 WAL + busy_timeout（必须在每次连接时执行）
@event.listens_for(engine.sync_engine, "connect")
def _sqlite_pragmas(dbapi_conn, _):
    cursor = dbapi_conn.cursor()
    cursor.execute("PRAGMA journal_mode = WAL")
    cursor.execute("PRAGMA synchronous = NORMAL")
    cursor.execute("PRAGMA busy_timeout = 5000")
    cursor.execute("PRAGMA foreign_keys = ON")
    cursor.execute("PRAGMA temp_store = MEMORY")
    cursor.close()

SessionLocal = async_sessionmaker(engine, expire_on_commit=False)
```

### 4.2 迁移（Alembic）

W2 阶段才上，先用 `Base.metadata.create_all()` 凑合。

---

## 5. 状态机

### 5.1 Task 状态

```
pending ──Planner 拆出 WI──> in_progress ──所有 WI done──> done
                                │
                                └──────aborted (Planner/用户手动终止)
```

### 5.2 WorkItem 状态

```
pending
  │
  ▼ Planner 拆解 + Writer 抢 lock
writing (current_writer_session_id != null)
  │
  ▼ Writer /commit
review (lock 释放)
  │
  ├──── quorum approve + no block ──> done
  ├──── 任意 block ──> writing (回到 writer)
  └──── request_changes (非 block) ──> writing (writer 据此修改)
```

### 5.3 Comment verdict

| verdict | severity | 效果 |
|---|---|---|
| `approve` | normal | +1 approve_count |
| `request_changes` | normal | +1 reject_count；触发 writer 重新 writing |
| `request_changes` | high | 同上，但优先级更高 |
| `block` | block | +1 block_count；**任意 block 立即否决** |
| `comment` | low/normal | 只发评论不投票 |

---

## 6. 关键查询

### 6.1 找当前 writer

```sql
SELECT * FROM work_items
WHERE status = 'writing'
ORDER BY locked_at DESC
LIMIT 1;
```

### 6.2 找待评审的 WI

```sql
SELECT wi.*, vt.*
FROM work_items wi
LEFT JOIN vote_tallies vt ON vt.work_item_id = wi.id
WHERE wi.status = 'review'
ORDER BY wi.started_at ASC;
```

### 6.3 reviewer 工作量

```sql
SELECT
    c.session_id,
    COUNT(*) AS reviews_done,
    SUM(CASE WHEN c.verdict = 'approve' THEN 1 ELSE 0 END) AS approves,
    SUM(CASE WHEN c.verdict = 'request_changes' THEN 1 ELSE 0 END) AS rejects
FROM comments c
WHERE c.author_role LIKE 'reviewer-%'
  AND c.created_at > datetime('now', '-7 days')
GROUP BY c.session_id
ORDER BY reviews_done DESC;
```

### 6.4 累计 cost

```sql
SELECT
    DATE(created_at) AS day,
    SUM(cost_usd) AS cost
FROM commits
GROUP BY DATE(created_at)
ORDER BY day DESC
LIMIT 30;
```

---

## 7. 容量估算

个人工具场景，1 年数据量估算：

| 表 | 行数 / 年 | 单行大小 | 总大小 |
|---|---|---|---|
| tasks | 50 | 1 KB | 50 KB |
| work_items | 500 | 1 KB | 500 KB |
| commits | 2000 | 5 KB（含 diff 摘要）| 10 MB |
| comments | 8000 | 1 KB | 8 MB |
| agent_sessions | 100 | 1 KB | 100 KB |
| events | 100,000 | 0.5 KB | 50 MB |
| **总计** | | | **~70 MB** |

SQLite 轻松承载。若超过 1 GB，启用 [session 折叠](https://docs.anthropic.com/zh-CN/agent-sdk/session-storage)。