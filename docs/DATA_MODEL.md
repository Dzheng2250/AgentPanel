# 数据模型设计

> SQLite + SQLAlchemy 2.x async
>
> 所有时间戳用 UTC ISO8601 字符串存储
>
> **本文档已对齐 [`PROMPT_FRAMEWORK.md`](./PROMPT_FRAMEWORK.md)** 和 [`ARCHITECTURE.md`](./ARCHITECTURE.md)

---

## 1. ER 图

```
┌────────────┐       ┌─────────────┐       ┌──────────┐
│   tasks    │1────∞│ work_items  │1────∞│ messages │
└────────────┘       └─────────────┘       └────┬─────┘
                                                 │*
                                                 │
                            ┌────────────────────┼─────────────────────┐
                            │                    │                     │
                       ┌────▼─────┐         ┌────▼────┐          ┌─────▼─────┐
                       │  events  │         │ mentions│          │attachments│
                       │ (audit)  │         │   M2M   │          │   1:N     │
                       └────┬─────┘         └────┬────┘          └─────┬─────┘
                            │                   │                     │
                            └──────────┬────────┴─────────────────────┘
                                       │
                              (author / mentions / refs)

┌──────────────────┐    ┌──────────────────┐    ┌────────────────────┐
│ agent_profiles   │    │  agent_groups    │    │agent_group_member- │
│ (12 + custom)    │1───∞│ (e.g.software-   │1───∞│       ships        │
│                  │    │  dev)            │    │   (M2M)            │
└──────────────────┘    └──────────────────┘    └────────────────────┘
        │                                               
        │ 1                                              
        ▼ *                                              
┌──────────────────┐                                    
│ git_commits      │  (per session, per workspace)       
└──────────────────┘                                    
```

---

## 2. SQL Schema（DDL）

### 2.1 任务与工作项

```sql
-- 任务
CREATE TABLE tasks (
    id              TEXT PRIMARY KEY,              -- UUID
    title           TEXT NOT NULL,
    description     TEXT NOT NULL,
    workspace_path  TEXT NOT NULL,                  -- 绝对路径
    group_id        TEXT NOT NULL REFERENCES agent_groups(id),
    status          TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending','in_progress','done','aborted')),
    created_by      TEXT NOT NULL,                  -- 'user' | agent_id
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    config_json     TEXT NOT NULL DEFAULT '{}',     -- quorum / 角色偏好 / cost 上限
    total_cost_usd  REAL NOT NULL DEFAULT 0
);

CREATE INDEX idx_tasks_status ON tasks(status);
CREATE INDEX idx_tasks_workspace ON tasks(workspace_path);
CREATE INDEX idx_tasks_group ON tasks(group_id);


-- 工作项
CREATE TABLE work_items (
    id                       TEXT PRIMARY KEY,
    task_id                  TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    sequence                 INTEGER NOT NULL,
    title                    TEXT NOT NULL,
    description              TEXT NOT NULL,

    -- 当前阶段状态
    status                   TEXT NOT NULL DEFAULT 'pending'
                             CHECK (status IN (
                                 'pending','aligning','planned','executing',
                                 'reviewing','summarizing','done','aborted','replan'
                             )),

    -- Writer Lock 字段（运行时由 WriterLock 写）
    current_writer_session_id TEXT,                   -- 持有 lock 的 session_id
    current_writer_role       TEXT,                   -- 'writer' / 'backend-impl' 等
    locked_at                 TEXT,
    lock_heartbeat_at         TEXT,

    -- Planner 信息
    planned_by_session_id     TEXT,                   -- architect session_id
    planned_at                TEXT,

    -- 时间线
    started_at                TEXT,                   -- 进入 executing 的时间
    finished_at               TEXT,

    -- 投票汇总（冗余）
    approve_count             INTEGER NOT NULL DEFAULT 0,
    reject_count              INTEGER NOT NULL DEFAULT 0,
    block_count               INTEGER NOT NULL DEFAULT 0,

    UNIQUE(task_id, sequence)
);

CREATE INDEX idx_work_items_task ON work_items(task_id);
CREATE INDEX idx_work_items_status ON work_items(status);
CREATE INDEX idx_work_items_writer ON work_items(current_writer_session_id);
```

### 2.2 消息（核心表）

```sql
CREATE TABLE messages (
    id              TEXT PRIMARY KEY,
    task_id         TEXT REFERENCES tasks(id) ON DELETE CASCADE,
    work_item_id    TEXT REFERENCES work_items(id) ON DELETE CASCADE,

    -- 作者
    author_id       TEXT NOT NULL,                  -- 'user' 或 agent_profile_id
    author_type     TEXT NOT NULL CHECK (author_type IN ('user','agent','system')),

    -- 类型（决定语义和 UI 渲染）
    type            TEXT NOT NULL CHECK (type IN (
        'text','instruction','clarification','approval',
        'alignment','plan','summary','commit_ref','decision','system'
    )),

    -- 内容
    content         TEXT NOT NULL,                  -- Markdown

    -- @mention
    mentions_json   TEXT NOT NULL DEFAULT '[]',     -- JSON array of agent_id

    -- 附件
    attachments_json TEXT NOT NULL DEFAULT '[]',    -- JSON array of {title,url,kind,size_hint}

    -- 回复链
    parent_id       TEXT REFERENCES messages(id) ON DELETE SET NULL,
    thread_root_id  TEXT REFERENCES messages(id) ON DELETE SET NULL,

    -- 用户插话控制
    interrupt       INTEGER NOT NULL DEFAULT 0,     -- boolean: 是否立即打断 agent

    -- 用户插话标记（writer 下次 commit 前必须 review）
    pending_user_change INTEGER NOT NULL DEFAULT 0,

    -- 后端产出关联
    commit_sha      TEXT,                           -- 当 type=commit_ref 时
    decision_verdict TEXT,                          -- 当 type=decision 时: approve/request_changes/block
    decision_severity TEXT,                         -- low/normal/high/block

    -- 时间
    created_at      TEXT NOT NULL,

    -- 至少 task_id 或 work_item_id 有一个
    CHECK (task_id IS NOT NULL OR work_item_id IS NOT NULL)
);

CREATE INDEX idx_messages_task ON messages(task_id, created_at);
CREATE INDEX idx_messages_wi ON messages(work_item_id, created_at);
CREATE INDEX idx_messages_author ON messages(author_id, created_at);
CREATE INDEX idx_messages_thread ON messages(thread_root_id);
CREATE INDEX idx_messages_type ON messages(type);
```

### 2.3 附件表（也可走 JSON；这里列规范化版）

```sql
-- 如果用规范化表（推荐，便于查询）
CREATE TABLE attachments (
    id              TEXT PRIMARY KEY,
    message_id      TEXT NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    title           TEXT NOT NULL,
    url             TEXT NOT NULL,                  -- 本地路径或 http(s) URL
    kind            TEXT NOT NULL CHECK (kind IN ('doc','diff','commit','external','image')),
    size_hint       INTEGER,
    meta_json       TEXT NOT NULL DEFAULT '{}',     -- 额外元数据
    created_at      TEXT NOT NULL
);

CREATE INDEX idx_attachments_message ON attachments(message_id);
```

### 2.4 Agent 三层（profiles + groups + memberships）

```sql
-- Agent Profile（所有 agent 的注册表）
CREATE TABLE agent_profiles (
    id                  TEXT PRIMARY KEY,           -- 'backend-impl' / 'custom-data-scientist'
    display_name        TEXT NOT NULL,
    role                TEXT NOT NULL CHECK (role IN (
                            'user','facilitator','planner','writer','reviewer','custom'
                        )),

    -- Backend
    backend             TEXT NOT NULL DEFAULT 'claude-code',
                        -- 'claude-code' | 'codex' | 'opencode' | 'null' (for user)
    backend_config_json TEXT NOT NULL DEFAULT '{}',

    -- 能力标签
    capabilities_json   TEXT NOT NULL DEFAULT '[]',  -- ['python', 'react', ...]

    -- Git identity
    git_user_name       TEXT NOT NULL,
    git_user_email      TEXT NOT NULL,

    -- System prompt（custom 角色由用户在 UI 填，预定义从 .md 文件 seed）
    system_prompt       TEXT NOT NULL DEFAULT '',

    -- 元数据
    is_builtin          INTEGER NOT NULL DEFAULT 0,
    is_active           INTEGER NOT NULL DEFAULT 1,
    avatar_emoji        TEXT,                        -- 显示用 emoji
    color               TEXT,                        -- 显示用主题色
    description         TEXT,

    created_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL
);

CREATE INDEX idx_agent_profiles_role ON agent_profiles(role);
CREATE INDEX idx_agent_profiles_builtin ON agent_profiles(is_builtin);


-- Agent Group（业务场景分组）
CREATE TABLE agent_groups (
    id              TEXT PRIMARY KEY,               -- 'software-dev'
    name            TEXT NOT NULL,                  -- '软件开发组'
    description     TEXT NOT NULL DEFAULT '',
    scenario        TEXT NOT NULL,                  -- 'software-development' / 'research' / ...
    icon            TEXT,                            -- emoji
    is_builtin      INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);


-- 组 ↔ agent 多对多
CREATE TABLE agent_group_memberships (
    group_id            TEXT NOT NULL REFERENCES agent_groups(id) ON DELETE CASCADE,
    agent_profile_id    TEXT NOT NULL REFERENCES agent_profiles(id) ON DELETE CASCADE,
    role_in_group       TEXT NOT NULL DEFAULT 'member'
                        CHECK (role_in_group IN ('lead','member','specialist')),
    added_at            TEXT NOT NULL,
    PRIMARY KEY (group_id, agent_profile_id)
);

CREATE INDEX idx_memberships_group ON agent_group_memberships(group_id);
CREATE INDEX idx_memberships_agent ON agent_group_memberships(agent_profile_id);
```

### 2.5 Agent Session（运行时实例）

```sql
-- 每个 agent 在某个 workspace 下的活动 session
CREATE TABLE agent_sessions (
    id                  TEXT PRIMARY KEY,            -- UUID
    agent_profile_id    TEXT NOT NULL REFERENCES agent_profiles(id),
    session_id          TEXT NOT NULL UNIQUE,       -- backend 的 session id（claude sid）
    cwd                 TEXT NOT NULL,
    task_id             TEXT REFERENCES tasks(id) ON DELETE SET NULL,
    is_active           INTEGER NOT NULL DEFAULT 1,
    is_streaming        INTEGER NOT NULL DEFAULT 0,  -- 当前是否在输出
    last_active_at      TEXT NOT NULL,
    total_cost_usd      REAL NOT NULL DEFAULT 0,
    total_input_tokens  INTEGER NOT NULL DEFAULT 0,
    total_output_tokens INTEGER NOT NULL DEFAULT 0,
    created_at          TEXT NOT NULL,
    metadata_json       TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX idx_agent_sessions_profile ON agent_sessions(agent_profile_id);
CREATE INDEX idx_agent_sessions_task ON agent_sessions(task_id);
CREATE INDEX idx_agent_sessions_active ON agent_sessions(is_active);
```

### 2.6 Git Commits（追踪每个 agent 的提交）

```sql
CREATE TABLE git_commits (
    sha                TEXT PRIMARY KEY,            -- git commit sha
    workspace_path     TEXT NOT NULL,
    agent_profile_id   TEXT NOT NULL REFERENCES agent_profiles(id),
    agent_session_id   TEXT NOT NULL,
    work_item_id       TEXT REFERENCES work_items(id) ON DELETE SET NULL,

    author_name        TEXT NOT NULL,               -- 'Backend Engineer (writer)'
    author_email       TEXT NOT NULL,               -- 'claude@anthropic.com'

    message            TEXT NOT NULL,
    files_changed_json TEXT NOT NULL DEFAULT '[]',  -- [{path, additions, deletions}]
    committed_at       TEXT NOT NULL,

    metadata_json      TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX idx_git_commits_wi ON git_commits(work_item_id);
CREATE INDEX idx_git_commits_session ON git_commits(agent_session_id);
CREATE INDEX idx_git_commits_agent ON git_commits(agent_profile_id);
CREATE INDEX idx_git_commits_workspace ON git_commits(workspace_path, committed_at);
```

### 2.7 投票决策（reviewer 投票记录）

```sql
-- 每次 reviewer 投的票（不可变）
CREATE TABLE decisions (
    id              TEXT PRIMARY KEY,
    work_item_id    TEXT NOT NULL REFERENCES work_items(id) ON DELETE CASCADE,
    commit_sha      TEXT,                           -- 关联的 commit（可空）
    message_id      TEXT REFERENCES messages(id),   -- 对应的 decision message

    reviewer_profile_id TEXT NOT NULL REFERENCES agent_profiles(id),
    reviewer_session_id TEXT NOT NULL,

    verdict         TEXT NOT NULL CHECK (verdict IN ('approve','request_changes','comment','block')),
    severity        TEXT NOT NULL DEFAULT 'normal' CHECK (severity IN ('low','normal','high','block')),
    text            TEXT NOT NULL DEFAULT '',

    created_at      TEXT NOT NULL
);

CREATE INDEX idx_decisions_wi ON decisions(work_item_id);
CREATE INDEX idx_decisions_reviewer ON decisions(reviewer_profile_id);
```

### 2.8 事件日志（append-only，可重放）

```sql
CREATE TABLE events (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    ts              TEXT NOT NULL,
    type            TEXT NOT NULL,                  -- 'message.created' / 'lock.acquired' / ...
    actor_id        TEXT,                           -- 'user' 或 agent_profile_id
    task_id         TEXT,
    work_item_id    TEXT,
    payload_json    TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX idx_events_ts ON events(ts);
CREATE INDEX idx_events_type ON events(type);
CREATE INDEX idx_events_task ON events(task_id);
CREATE INDEX idx_events_wi ON events(work_item_id);
```

### 2.9 Prompt 版本（模板 hash 追踪）

```sql
CREATE TABLE prompt_versions (
    template_path    TEXT PRIMARY KEY,
    content_hash     TEXT NOT NULL,                  -- SHA256
    content          TEXT NOT NULL,
    loaded_at        TEXT NOT NULL,
    version          INTEGER NOT NULL DEFAULT 1      -- 自增，每次内容 hash 变 +1
);
```

### 2.10 全局 Settings

```sql
CREATE TABLE settings (
    key             TEXT PRIMARY KEY,
    value_json      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
```

---

## 3. SQLAlchemy 模型（Python 端直接抄）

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


# ============ 任务与工作项 ============

class Task(Base):
    __tablename__ = "tasks"

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_uuid)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    workspace_path: Mapped[str] = mapped_column(Text, nullable=False)
    group_id: Mapped[str] = mapped_column(
        Text, ForeignKey("agent_groups.id"), nullable=False,
    )
    status: Mapped[Literal["pending","in_progress","done","aborted"]] = \
        mapped_column(Text, nullable=False, default="pending")
    created_by: Mapped[str] = mapped_column(Text, nullable=False, default="user")
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)
    updated_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)
    config_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    total_cost_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)

    work_items: Mapped[list["WorkItem"]] = relationship(
        back_populates="task", cascade="all, delete-orphan", order_by="WorkItem.sequence",
    )


class WorkItem(Base):
    __tablename__ = "work_items"
    __table_args__ = (UniqueConstraint("task_id", "sequence"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_uuid)
    task_id: Mapped[str] = mapped_column(
        Text, ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False,
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)

    status: Mapped[Literal["pending","aligning","planned","executing",
                          "reviewing","summarizing","done","aborted","replan"]] = \
        mapped_column(Text, nullable=False, default="pending")

    current_writer_session_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    current_writer_role: Mapped[str | None] = mapped_column(Text, nullable=True)
    locked_at: Mapped[str | None] = mapped_column(Text, nullable=True)
    lock_heartbeat_at: Mapped[str | None] = mapped_column(Text, nullable=True)

    planned_by_session_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    planned_at: Mapped[str | None] = mapped_column(Text, nullable=True)

    started_at: Mapped[str | None] = mapped_column(Text, nullable=True)
    finished_at: Mapped[str | None] = mapped_column(Text, nullable=True)

    approve_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    reject_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    block_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    task: Mapped["Task"] = relationship(back_populates="work_items")
    messages: Mapped[list["Message"]] = relationship(
        back_populates="work_item", cascade="all, delete-orphan",
        order_by="Message.created_at",
    )


# ============ 消息 ============

class Message(Base):
    __tablename__ = "messages"

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_uuid)
    task_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("tasks.id", ondelete="CASCADE"), nullable=True,
    )
    work_item_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("work_items.id", ondelete="CASCADE"), nullable=True,
    )

    author_id: Mapped[str] = mapped_column(Text, nullable=False)
    author_type: Mapped[Literal["user","agent","system"]] = \
        mapped_column(Text, nullable=False)

    type: Mapped[Literal["text","instruction","clarification","approval",
                         "alignment","plan","summary","commit_ref",
                         "decision","system"]] = \
        mapped_column(Text, nullable=False)

    content: Mapped[str] = mapped_column(Text, nullable=False)

    mentions_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    attachments_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")

    parent_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("messages.id", ondelete="SET NULL"), nullable=True,
    )
    thread_root_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("messages.id", ondelete="SET NULL"), nullable=True,
    )

    interrupt: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    pending_user_change: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    commit_sha: Mapped[str | None] = mapped_column(Text, nullable=True)
    decision_verdict: Mapped[str | None] = mapped_column(Text, nullable=True)
    decision_severity: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)

    work_item: Mapped["WorkItem | None"] = relationship(back_populates="messages")
    attachments: Mapped[list["Attachment"]] = relationship(
        back_populates="message", cascade="all, delete-orphan",
    )


class Attachment(Base):
    __tablename__ = "attachments"

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_uuid)
    message_id: Mapped[str] = mapped_column(
        Text, ForeignKey("messages.id", ondelete="CASCADE"), nullable=False,
    )
    title: Mapped[str] = mapped_column(Text, nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[Literal["doc","diff","commit","external","image"]] = \
        mapped_column(Text, nullable=False)
    size_hint: Mapped[int | None] = mapped_column(Integer, nullable=True)
    meta_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)

    message: Mapped["Message"] = relationship(back_populates="attachments")


# ============ Agent 三层 ============

class AgentProfile(Base):
    __tablename__ = "agent_profiles"

    id: Mapped[str] = mapped_column(Text, primary_key=True)               # 'backend-impl' / 'custom-xxx'
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[Literal["user","facilitator","planner","writer","reviewer","custom"]] = \
        mapped_column(Text, nullable=False)

    backend: Mapped[str] = mapped_column(Text, nullable=False, default="claude-code")
    backend_config_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")

    capabilities_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")

    git_user_name: Mapped[str] = mapped_column(Text, nullable=False)
    git_user_email: Mapped[str] = mapped_column(Text, nullable=False)

    system_prompt: Mapped[str] = mapped_column(Text, nullable=False, default="")

    is_builtin: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    avatar_emoji: Mapped[str | None] = mapped_column(Text, nullable=True)
    color: Mapped[str | None] = mapped_column(Text, nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)
    updated_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)


class AgentGroup(Base):
    __tablename__ = "agent_groups"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    scenario: Mapped[str] = mapped_column(Text, nullable=False)
    icon: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_builtin: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)
    updated_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)

    memberships: Mapped[list["AgentGroupMembership"]] = relationship(
        back_populates="group", cascade="all, delete-orphan",
    )


class AgentGroupMembership(Base):
    __tablename__ = "agent_group_memberships"
    __table_args__ = (PrimaryKeyConstraint("group_id", "agent_profile_id"),)

    group_id: Mapped[str] = mapped_column(
        Text, ForeignKey("agent_groups.id", ondelete="CASCADE"), nullable=False,
    )
    agent_profile_id: Mapped[str] = mapped_column(
        Text, ForeignKey("agent_profiles.id", ondelete="CASCADE"), nullable=False,
    )
    role_in_group: Mapped[Literal["lead","member","specialist"]] = \
        mapped_column(Text, nullable=False, default="member")
    added_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)

    group: Mapped["AgentGroup"] = relationship(back_populates="memberships")
    agent_profile: Mapped["AgentProfile"] = relationship()


# ============ Session 与 Runtime ============

class AgentSession(Base):
    __tablename__ = "agent_sessions"

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_uuid)
    agent_profile_id: Mapped[str] = mapped_column(
        Text, ForeignKey("agent_profiles.id"), nullable=False,
    )
    session_id: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    cwd: Mapped[str] = mapped_column(Text, nullable=False)
    task_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True,
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_streaming: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    last_active_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)
    total_cost_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    total_input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)
    metadata_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")


# ============ Git ============

class GitCommit(Base):
    __tablename__ = "git_commits"

    sha: Mapped[str] = mapped_column(Text, primary_key=True)
    workspace_path: Mapped[str] = mapped_column(Text, nullable=False)
    agent_profile_id: Mapped[str] = mapped_column(
        Text, ForeignKey("agent_profiles.id"), nullable=False,
    )
    agent_session_id: Mapped[str] = mapped_column(Text, nullable=False)
    work_item_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("work_items.id", ondelete="SET NULL"), nullable=True,
    )
    author_name: Mapped[str] = mapped_column(Text, nullable=False)
    author_email: Mapped[str] = mapped_column(Text, nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    files_changed_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    committed_at: Mapped[str] = mapped_column(Text, nullable=False)
    metadata_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")


# ============ 决策 ============

class Decision(Base):
    __tablename__ = "decisions"

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_uuid)
    work_item_id: Mapped[str] = mapped_column(
        Text, ForeignKey("work_items.id", ondelete="CASCADE"), nullable=False,
    )
    commit_sha: Mapped[str | None] = mapped_column(Text, nullable=True)
    message_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("messages.id"), nullable=True,
    )
    reviewer_profile_id: Mapped[str] = mapped_column(
        Text, ForeignKey("agent_profiles.id"), nullable=False,
    )
    reviewer_session_id: Mapped[str] = mapped_column(Text, nullable=False)
    verdict: Mapped[Literal["approve","request_changes","comment","block"]] = \
        mapped_column(Text, nullable=False)
    severity: Mapped[Literal["low","normal","high","block"]] = \
        mapped_column(Text, nullable=False, default="normal")
    text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)


# ============ 事件 / 设置 / Prompt 版本 ============

class Event(Base):
    __tablename__ = "events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)
    type: Mapped[str] = mapped_column(Text, nullable=False)
    actor_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    task_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    work_item_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")


class Setting(Base):
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    value_json: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)


class PromptVersion(Base):
    __tablename__ = "prompt_versions"

    template_path: Mapped[str] = mapped_column(Text, primary_key=True)
    content_hash: Mapped[str] = mapped_column(Text, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    loaded_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
```

---

## 4. SQLite 关键配置

```python
# db/session.py
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from sqlalchemy import event

engine = create_async_engine(
    "sqlite+aiosqlite:///./backend/data/panel.db",
    echo=False,
    connect_args={"check_same_thread": False},
)

@event.listens_for(engine.sync_engine, "connect")
def _sqlite_pragmas(dbapi_conn, _):
    cursor = dbapi_conn.cursor()
    cursor.execute("PRAGMA journal_mode = WAL")           # 读不阻塞写
    cursor.execute("PRAGMA synchronous = NORMAL")        # 不强制 fsync
    cursor.execute("PRAGMA busy_timeout = 5000")         # 写等 5s
    cursor.execute("PRAGMA foreign_keys = ON")
    cursor.execute("PRAGMA temp_store = MEMORY")
    cursor.close()

SessionLocal = async_sessionmaker(engine, expire_on_commit=False)
```

---

## 5. 启动 seed

应用首次启动时：
1. 创建所有表（`Base.metadata.create_all`）
2. 如果 `agent_profiles` 表为空 → seed 12 个预定义角色（从 `prompts/templates/roles/*.md`）
3. 如果 `agent_groups` 表为空 → seed `software-dev` 组
4. 启动 coordinator session（永远在线）

---

## 6. 状态机

### 6.1 WorkItem 阶段状态机（对齐 ARCHITECTURE.md）

```
pending
  ↓ coordinator 开启 aligning（仅 task 第一个 WI；后续可跳）
aligning            ← user + coordinator + agents 群聊
  ↓ 共识达成
planned             ← architect 拆出具体 WI
  ↓ writer 抢锁
executing           ← writer 持有 lock
  ↓ writer commit + 释放锁
reviewing           ← reviewer 投票 + 评论
  ↓ quorum 通过
summarizing         ← writer 写阶段总结（强制）
  ↓ summary 完成
done

异常：
  → aborted（用户/coordinator）
  → replan  （architect 需重新拆）
```

### 6.2 Vote Tally 维护

`work_items.approve_count / reject_count / block_count` 在 `decisions` 表插入时由 trigger 或应用层同步更新。

---

## 7. 关键查询

### 7.1 某 task 的全部消息（按时间排序）

```sql
SELECT m.*, a.avatar_emoji, a.color, a.display_name AS author_display
FROM messages m
LEFT JOIN agent_profiles a ON m.author_type = 'agent' AND a.id = m.author_id
WHERE m.task_id = ?
ORDER BY m.created_at ASC;
```

### 7.2 当前 writer

```sql
SELECT * FROM work_items
WHERE current_writer_session_id IS NOT NULL
ORDER BY locked_at DESC LIMIT 1;
```

### 7.3 某 WI 的投票汇总

```sql
SELECT
    COUNT(*) FILTER (WHERE verdict='approve') AS approves,
    COUNT(*) FILTER (WHERE verdict='request_changes') AS rejects,
    COUNT(*) FILTER (WHERE verdict='block') AS blocks
FROM decisions
WHERE work_item_id = ?;
```

### 7.4 Agent workload（最近 7 天）

```sql
SELECT
    a.id, a.display_name,
    COUNT(m.id) AS messages_sent,
    COALESCE(SUM(s.total_cost_usd), 0) AS cost
FROM agent_profiles a
LEFT JOIN messages m ON m.author_id = a.id AND m.created_at > datetime('now','-7 days')
LEFT JOIN agent_sessions s ON s.agent_profile_id = a.id
GROUP BY a.id
ORDER BY messages_sent DESC;
```

### 7.5 累计 cost 按天

```sql
SELECT DATE(created_at) AS day, SUM(total_cost_usd) AS cost
FROM agent_sessions
GROUP BY DATE(created_at)
ORDER BY day DESC LIMIT 30;
```

---

## 8. 容量估算

个人工具，1 年数据量：

| 表 | 行数 / 年 | 单行 | 总 |
|---|---|---|---|
| tasks | 100 | 1 KB | 100 KB |
| work_items | 1000 | 1 KB | 1 MB |
| messages | 50000 | 0.5 KB | 25 MB |
| decisions | 10000 | 0.3 KB | 3 MB |
| events | 100000 | 0.3 KB | 30 MB |
| git_commits | 5000 | 1 KB | 5 MB |
| **总计** | | | **~65 MB** |

SQLite 轻松承载。超过 1 GB 启用 session 折叠 + events 分区归档。