"""Shared constants, enums, and state sets for the A2A control plane.

Single source of truth for:
  - Reserved profile_id literals (coordinator, user, control-plane).
  - Routing/decision action enums (replaces bare ``Literal`` aliases).
  - RunState and workflow/binding state enums.
  - Reason codes returned in ``Decision.reason_code``.
  - Error codes raised by ``ControlPlaneError`` and ``_invalid_tool_result``.
  - Workflow event type strings emitted on ``WorkflowEvent``.
  - Status-state sets used for membership tests.
"""

from __future__ import annotations

from enum import StrEnum

# --- Reserved profile_id literals ---------------------------------------------

COORDINATOR_PROFILE_ID = "coordinator"
USER_PROFILE_ID = "user"
CONTROL_PLANE_PROFILE_ID = "control-plane"


# --- Routing / decision actions -----------------------------------------------


class RoutingAction(StrEnum):
    """Actions a coordinator can put inside a ``RoutingProposal``."""

    FORWARD = "forward"
    REPLY = "reply"
    ASK_USER = "ask_user"
    COMPLETE_TASK = "complete_task"
    PAUSE_TASK = "pause_task"


class DecisionAction(StrEnum):
    """Actions returned by ``decide_next``."""

    WAKE_SESSION = "wake_session"
    WAKE_COORDINATOR = "wake_coordinator"
    ASK_USER = "ask_user"
    WAIT = "wait"
    PAUSE_TASK = "pause_task"
    COMPLETE_TASK = "complete_task"


# --- Run / workflow / binding states -----------------------------------------


class RunState(StrEnum):
    """Terminal / non-terminal states for an ``AgentRun``."""

    COMPLETED = "completed"
    INPUT_REQUIRED = "input_required"
    AUTH_REQUIRED = "auth_required"
    FAILED = "failed"
    REJECTED = "rejected"
    IN_PROGRESS = "in_progress"  # legacy alias → COMPLETED at the seam
    WORKING = "working"


class WakeRequestState(StrEnum):
    PENDING = "pending"
    LEASED = "leased"
    RUNNING = "running"
    RETRY_PENDING = "retry_pending"
    FAILED = "failed"
    DEAD_LETTER = "dead_letter"
    COMPLETED = "completed"
    CANCELED = "canceled"
    APPROVAL_REQUIRED = "approval_required"


class BindingState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SLEEPING = "sleeping"
    INACTIVE = "inactive"


class WorkflowState(StrEnum):
    ACTIVE = "active"
    ROUTING = "routing"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELED = "canceled"


class TaskState(StrEnum):
    IN_PROGRESS = "in_progress"
    DONE = "done"
    FAILED = "failed"
    CANCELED = "canceled"
    ABORTED = "aborted"


# --- Reason codes returned in Decision.reason_code ---------------------------


class ReasonCode(StrEnum):
    TASK_TERMINAL = "task_terminal"
    WORKER_RESULT_REQUIRES_ROUTING = "worker_result_requires_routing"
    INVALID_COORDINATOR_PROPOSAL = "invalid_coordinator_proposal"
    INVALID_COORDINATOR_TARGET = "invalid_coordinator_target"
    TASK_NOT_QUIESCENT = "task_not_quiescent"
    COORDINATOR_PROPOSAL = "coordinator_proposal"
    COORDINATOR_REPLY_TO_USER = "coordinator_reply_to_user"
    PROPOSAL_REPAIR = "proposal_repair"
    USER_MESSAGE = "user_message"
    USER_MENTION = "user_mention"
    TASK_CREATED = "task_created"


# --- Error codes --------------------------------------------------------------


class ControlPlaneErrorCode(StrEnum):
    TASK_NOT_FOUND = "task_not_found"
    COORDINATOR_UNAVAILABLE = "coordinator_unavailable"
    WAKE_REQUEST_NOT_FOUND = "wake_request_not_found"
    WAKE_REQUEST_NOT_RUNNING = "wake_request_not_running"
    WORKER_CANNOT_SUBMIT_ROUTING_PROPOSAL = "worker_cannot_submit_routing_proposal"
    WORKER_ROUTING_PROPOSAL_FORBIDDEN = "worker_routing_proposal_forbidden"
    WORKER_OUTBOUND_MESSAGE_REQUIRED = "worker_outbound_message_required"
    CONTROL_PLANE_STATE_MISSING = "control_plane_state_missing"
    TASK_NOT_INITIALIZED = "task_not_initialized"
    AGENT_RUN_NOT_FOUND = "agent_run_not_found"
    AGENT_RUN_NOT_WAITING_FOR_INPUT = "agent_run_not_waiting_for_input"
    COORDINATOR_ROUTING_PROPOSAL_OBJECT_REQUIRED = "coordinator_routing_proposal_object_required"


# --- Tool validation codes (returned in _invalid_tool_result) ----------------


class ToolValidationErrorCode(StrEnum):
    COORDINATOR_ROUTING_PROPOSAL_OBJECT_REQUIRED = "coordinator_routing_proposal_object_required"
    WORKER_ROUTING_PROPOSAL_FORBIDDEN = "worker_routing_proposal_forbidden"
    WAKE_REQUEST_NOT_RUNNING = "wake_request_not_running"


class ToolApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    DENIED = "denied"
    EXPIRED = "expired"
    CANCELED = "canceled"


class ClaudePermissionMode(StrEnum):
    DEFAULT = "default"
    ACCEPT_EDITS = "acceptEdits"
    PLAN = "plan"
    AUTO = "auto"
    DONT_ASK = "dontAsk"
    BYPASS_PERMISSIONS = "bypassPermissions"


# --- Workflow event types -----------------------------------------------------


class WorkflowEventType(StrEnum):
    WAKE_REQUEST_CREATED = "wake_request.created"
    SESSION_COMPLETED = "session.completed"
    SESSION_INPUT_REQUIRED = "session.input_required"
    SESSION_AUTH_REQUIRED = "session.auth_required"
    SESSION_FAILED = "session.failed"
    SESSION_REJECTED = "session.rejected"
    SESSION_IN_PROGRESS = "session.in_progress"
    PROTOCOL_INVALID = "protocol.invalid"
    USER_INPUT_REQUIRED = "user_input_required"
    WORKFLOW_STALLED = "workflow.stalled"
    WORKFLOW_RESUMED = "workflow.resumed"


# --- A2A message kinds --------------------------------------------------------


class A2AMessageKind(StrEnum):
    USER_REQUEST = "user_request"
    RESULT = "result"
    ERROR = "error"
    INPUT_REQUEST = "input_request"
    DELEGATION = "delegation"
    REPLY = "reply"


# --- Chat message types -------------------------------------------------------


class ChatMessageType(StrEnum):
    SUMMARY = "summary"
    TEXT = "text"
    CLARIFICATION = "clarification"
    INSTRUCTION = "instruction"


# --- Status sets (membership tests) ------------------------------------------

# Terminal task states — used to short-circuit routing decisions.
TERMINAL_TASK_STATES: frozenset[str] = frozenset(
    {
        TaskState.DONE.value,
        TaskState.FAILED.value,
        TaskState.CANCELED.value,
        TaskState.ABORTED.value,
        "completed",
    }
)

# Open wake-request states — eligible for lease_next().
OPEN_REQUEST_STATES: frozenset[str] = frozenset(
    {
        WakeRequestState.PENDING.value,
        WakeRequestState.LEASED.value,
        WakeRequestState.RUNNING.value,
        WakeRequestState.RETRY_PENDING.value,
    }
)

# Run states that mean the model is blocked waiting for user input.
INPUT_REQUIRED_RUN_STATES: frozenset[str] = frozenset(
    {RunState.INPUT_REQUIRED.value, RunState.AUTH_REQUIRED.value}
)

# Workflow states considered "terminal" for routing decisions.
WORKFLOW_TERMINAL_STATES: frozenset[str] = frozenset(
    {
        WorkflowState.COMPLETED.value,
        WorkflowState.CANCELED.value,
        WorkflowState.PAUSED.value,
        WorkflowState.FAILED.value,
    }
)

# Wake-request states that mean the request has failed terminally.
WAKE_REQUEST_FAILED_STATES: frozenset[str] = frozenset(
    {WakeRequestState.FAILED.value, WakeRequestState.DEAD_LETTER.value}
)

# States used by Dispatcher lease_next() guard.
BINDING_BUSY_STATES: frozenset[str] = frozenset({BindingState.RUNNING.value})

# Status string used in _release_if_canceled().
ABORTED_TASK_STATE = TaskState.ABORTED.value


# --- SQL LIKE pattern for "all invalid_coordinator_* reason codes" ----------

INVALID_COORDINATOR_REASON_LIKE = f"{ReasonCode.INVALID_COORDINATOR_PROPOSAL.value}%"
