"""SQLAlchemy models for the A2A control plane."""

from __future__ import annotations

from sqlalchemy import Boolean, Float, ForeignKey, Integer, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from agent_panel.db.models import Base, _utcnow, _uuid


class TaskWorkflow(Base):
    __tablename__ = "task_workflows"

    task_id: Mapped[str] = mapped_column(
        Text, ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True
    )
    status: Mapped[str] = mapped_column(Text, nullable=False, default="active")
    phase: Mapped[str] = mapped_column(Text, nullable=False, default="coordinating")
    state_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    last_progress_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)
    updated_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)


class AgentDescriptor(Base):
    __tablename__ = "agent_descriptors"

    agent_profile_id: Mapped[str] = mapped_column(
        Text, ForeignKey("agent_profiles.id", ondelete="CASCADE"), primary_key=True
    )
    descriptor_version: Mapped[str] = mapped_column(Text, nullable=False, default="1.0")
    capabilities_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)
    updated_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)


class AgentRun(Base):
    __tablename__ = "agent_runs"

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_uuid)
    task_id: Mapped[str] = mapped_column(
        Text, ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    work_item_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("work_items.id", ondelete="SET NULL"), nullable=True
    )
    agent_profile_id: Mapped[str] = mapped_column(
        Text, ForeignKey("agent_profiles.id"), nullable=False
    )
    state: Mapped[str] = mapped_column(Text, nullable=False, default="submitted")
    objective: Mapped[str] = mapped_column(Text, nullable=False)
    reference_agent_run_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    inbound_message_id: Mapped[str | None] = mapped_column(Text, nullable=True, index=True)
    state_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[str | None] = mapped_column(Text, nullable=True)
    finished_at: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)
    updated_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)


class AgentRunMessage(Base):
    __tablename__ = "agent_run_messages"

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_uuid)
    agent_run_id: Mapped[str] = mapped_column(
        Text, ForeignKey("agent_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role: Mapped[str] = mapped_column(Text, nullable=False)
    purpose: Mapped[str] = mapped_column(Text, nullable=False)
    content_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)


class SessionBinding(Base):
    __tablename__ = "session_bindings"
    __table_args__ = (UniqueConstraint("task_id", "agent_profile_id"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_uuid)
    task_id: Mapped[str] = mapped_column(
        Text, ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    agent_profile_id: Mapped[str] = mapped_column(
        Text, ForeignKey("agent_profiles.id"), nullable=False
    )
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    external_session_id: Mapped[str | None] = mapped_column(Text, nullable=True, unique=True)
    cwd: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="initializing")
    current_request_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_active_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)
    failure_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_cost_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    metadata_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)
    updated_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)


class DispatchDecision(Base):
    __tablename__ = "dispatch_decisions"

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_uuid)
    task_id: Mapped[str] = mapped_column(
        Text, ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    based_on_event_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    based_on_state_version: Mapped[int] = mapped_column(Integer, nullable=False)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    target_profile_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    objective: Mapped[str | None] = mapped_column(Text, nullable=True)
    reason_code: Mapped[str] = mapped_column(Text, nullable=False)
    proposal_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)


class ContextSnapshot(Base):
    __tablename__ = "context_snapshots"

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_uuid)
    task_id: Mapped[str] = mapped_column(
        Text, ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    agent_run_id: Mapped[str] = mapped_column(
        Text, ForeignKey("agent_runs.id", ondelete="CASCADE"), nullable=False
    )
    state_version: Mapped[int] = mapped_column(Integer, nullable=False)
    content_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)


class WakeRequest(Base):
    __tablename__ = "wake_requests"

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_uuid)
    agent_run_id: Mapped[str] = mapped_column(
        Text, ForeignKey("agent_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    task_id: Mapped[str] = mapped_column(
        Text, ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    target_session_binding_id: Mapped[str] = mapped_column(
        Text, ForeignKey("session_bindings.id", ondelete="CASCADE"), nullable=False
    )
    dispatch_decision_id: Mapped[str] = mapped_column(
        Text, ForeignKey("dispatch_decisions.id"), nullable=False
    )
    context_snapshot_id: Mapped[str] = mapped_column(
        Text, ForeignKey("context_snapshots.id"), nullable=False
    )
    route_message_id: Mapped[str | None] = mapped_column(Text, nullable=True, index=True)

    status: Mapped[str] = mapped_column(Text, nullable=False, default="pending", index=True)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=50)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=2)
    repair_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    dedupe_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    available_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)
    deadline_at: Mapped[str] = mapped_column(Text, nullable=False)
    lease_owner: Mapped[str | None] = mapped_column(Text, nullable=True)
    lease_until: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_error_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)
    updated_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)


class SessionOutput(Base):
    __tablename__ = "session_outputs"
    __table_args__ = (UniqueConstraint("wake_request_id"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_uuid)
    response_id: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    task_id: Mapped[str] = mapped_column(
        Text, ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False
    )
    agent_run_id: Mapped[str] = mapped_column(
        Text, ForeignKey("agent_runs.id", ondelete="CASCADE"), nullable=False
    )
    session_binding_id: Mapped[str] = mapped_column(
        Text, ForeignKey("session_bindings.id", ondelete="CASCADE"), nullable=False
    )
    wake_request_id: Mapped[str] = mapped_column(
        Text, ForeignKey("wake_requests.id", ondelete="CASCADE"), nullable=False
    )
    raw_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    envelope_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    contract_version: Mapped[str] = mapped_column(Text, nullable=False, default="1.0")
    protocol_status: Mapped[str] = mapped_column(Text, nullable=False)
    validation_errors_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    cost_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    requested_model_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    actual_model_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)


class A2AMessage(Base):
    __tablename__ = "a2a_messages"

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_uuid)
    task_id: Mapped[str] = mapped_column(
        Text, ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    conversation_id: Mapped[str] = mapped_column(Text, nullable=False, index=True)
    author_id: Mapped[str] = mapped_column(Text, nullable=False)
    logical_from_id: Mapped[str] = mapped_column(Text, nullable=False)
    logical_to_id: Mapped[str] = mapped_column(Text, nullable=False)
    routed_by_id: Mapped[str] = mapped_column(Text, nullable=False, default="coordinator")
    source_run_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_output_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    in_reply_to_id: Mapped[str | None] = mapped_column(Text, nullable=True, index=True)
    return_to_profile_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    context_refs_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    status: Mapped[str] = mapped_column(Text, nullable=False, default="created")
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)


class Artifact(Base):
    __tablename__ = "artifacts"

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_uuid)
    task_id: Mapped[str] = mapped_column(
        Text, ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False
    )
    agent_run_id: Mapped[str] = mapped_column(
        Text, ForeignKey("agent_runs.id", ondelete="CASCADE"), nullable=False
    )
    session_output_id: Mapped[str] = mapped_column(
        Text, ForeignKey("session_outputs.id", ondelete="CASCADE"), nullable=False
    )
    artifact_type: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    data_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)


class TaskAgentPermission(Base):
    __tablename__ = "task_agent_permissions"
    __table_args__ = (UniqueConstraint("task_id", "agent_profile_id"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_uuid)
    task_id: Mapped[str] = mapped_column(
        Text, ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    agent_profile_id: Mapped[str] = mapped_column(
        Text, ForeignKey("agent_profiles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    permission_mode: Mapped[str] = mapped_column(Text, nullable=False, default="default")
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)
    updated_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)


class TaskAgentModel(Base):
    __tablename__ = "task_agent_models"
    __table_args__ = (UniqueConstraint("task_id", "agent_profile_id"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_uuid)
    task_id: Mapped[str] = mapped_column(
        Text, ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    agent_profile_id: Mapped[str] = mapped_column(
        Text, ForeignKey("agent_profiles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    model_id: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)
    updated_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)


class ToolApprovalRequest(Base):
    __tablename__ = "tool_approval_requests"
    __table_args__ = (UniqueConstraint("wake_request_id", "tool_use_id"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_uuid)
    task_id: Mapped[str] = mapped_column(
        Text, ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    wake_request_id: Mapped[str] = mapped_column(
        Text, ForeignKey("wake_requests.id", ondelete="CASCADE"), nullable=False, index=True
    )
    agent_run_id: Mapped[str] = mapped_column(
        Text, ForeignKey("agent_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    session_binding_id: Mapped[str] = mapped_column(
        Text, ForeignKey("session_bindings.id", ondelete="CASCADE"), nullable=False
    )
    profile_id: Mapped[str] = mapped_column(Text, ForeignKey("agent_profiles.id"), nullable=False)
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    tool_name: Mapped[str] = mapped_column(Text, nullable=False)
    tool_input_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    tool_use_id: Mapped[str] = mapped_column(Text, nullable=False)
    permission_context_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    status: Mapped[str] = mapped_column(Text, nullable=False, default="pending", index=True)
    decision_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)
    decided_at: Mapped[str | None] = mapped_column(Text, nullable=True)


class WorkflowEvent(Base):
    __tablename__ = "workflow_events"

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_uuid)
    task_id: Mapped[str] = mapped_column(
        Text, ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    event_type: Mapped[str] = mapped_column(Text, nullable=False)
    actor_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    state_version: Mapped[int] = mapped_column(Integer, nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    processed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=_utcnow)
