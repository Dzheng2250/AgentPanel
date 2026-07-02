"""SQLAlchemy 2.x async 模型。

完全对齐 docs/DATA_MODEL.md §3。
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    Integer,
    PrimaryKeyConstraint,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def _utcnow() -> str:
    return datetime.utcnow().isoformat() + "Z"


def _uuid() -> str:
    return str(uuid4())


class Base(DeclarativeBase):
    pass


# ============================================================
# 任务与工作项
# ============================================================

class Task(Base):
    __tablename__ = "tasks"

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_uuid)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    workspace_path: Mapped[str] = mapped_column(Text, nullable=False)
    group_id: Mapped[str] = mapped_column(
        Text, ForeignKey("agent_groups.id"), nullable=False,
    )
    status: Mapped[str] = mapped_column(Text, nullable=False, default="pending")
    created_by: Mapped[str] = mapped_column(Text, nullable=False, default="user")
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
    __table_args__ = (UniqueConstraint("task_id", "sequence"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_uuid)
    task_id: Mapped[str] = mapped_column(
        Text, ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False,
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)

    status: Mapped[str] = mapped_column(Text, nullable=False, default="pending")

    # Writer Lock 字段
    current_writer_session_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    current_writer_profile_id: Mapped[str | None] = mapped_column(Text, nullable=True)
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


# ============================================================
# 消息与附件
# ============================================================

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
    author_type: Mapped[str] = mapped_column(Text, nullable=False)

    type: Mapped[str] = mapped_column(Text, nullable=False)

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
    pending_user_change: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False,
    )

    commit_sha: Mapped[str | None] = mapped_column(Text, nullable=True)
    decision_verdict: Mapped[str | None] = mapped_column(Text, nullable=True)
    decision_severity: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)

    work_item: Mapped["WorkItem | None"] = relationship(back_populates="messages")
    attachments: Mapped[list["Attachment"]] = relationship(
        back_populates="message", cascade="all, delete-orphan",
    )

    __table_args__ = (
        CheckConstraint(
            "task_id IS NOT NULL OR work_item_id IS NOT NULL",
            name="ck_message_has_parent",
        ),
    )


class Attachment(Base):
    __tablename__ = "attachments"

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_uuid)
    message_id: Mapped[str] = mapped_column(
        Text, ForeignKey("messages.id", ondelete="CASCADE"), nullable=False,
    )
    title: Mapped[str] = mapped_column(Text, nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    size_hint: Mapped[int | None] = mapped_column(Integer, nullable=True)
    meta_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)

    message: Mapped["Message"] = relationship(back_populates="attachments")


# ============================================================
# Agent 三层（profiles + groups + memberships）
# ============================================================

class AgentProfile(Base):
    __tablename__ = "agent_profiles"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[str] = mapped_column(Text, nullable=False)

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
    role_in_group: Mapped[str] = mapped_column(Text, nullable=False, default="member")
    added_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)

    group: Mapped["AgentGroup"] = relationship(back_populates="memberships")


# ============================================================
# Agent Session（运行时实例）
# ============================================================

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


# ============================================================
# Git Commits
# ============================================================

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


# ============================================================
# Decisions（reviewer 投票，不可变）
# ============================================================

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
    verdict: Mapped[str] = mapped_column(Text, nullable=False)
    severity: Mapped[str] = mapped_column(Text, nullable=False, default="normal")
    text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)


# ============================================================
# Events / Settings / Prompt Versions
# ============================================================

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