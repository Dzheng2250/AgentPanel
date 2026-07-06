"""Provider-independent A2A result and deterministic routing contracts."""

from __future__ import annotations

from pydantic import BaseModel, Field, model_validator

from agent_panel.control_plane.constants import (
    USER_PROFILE_ID,
    DecisionAction,
    ReasonCode,
    RoutingAction,
    RunState,
)

# Re-export the enums under their historic names so existing call sites
# (``from agent_panel.control_plane.domain import RoutingAction``) keep working.
__all__ = [
    "ArtifactInput",
    "Decision",
    "DecisionAction",
    "DecisionState",
    "RoutingAction",
    "RoutingHint",
    "RoutingProposal",
    "RunState",
    "SessionResult",
    "decide_next",
]


class ArtifactInput(BaseModel):
    artifact_type: str
    name: str
    description: str = ""
    data: dict = Field(default_factory=dict)


class RoutingHint(BaseModel):
    preferred_recipient_id: str | None = None
    reason: str | None = None


class RoutingProposal(BaseModel):
    action: RoutingAction
    target_profile_id: str | None = None
    objective: str | None = Field(
        default=None, description="Required for forward/reply; worker goal for this turn."
    )
    forwarded_content: str | None = Field(
        default=None, description="Required for forward/reply; exact content sent to the target."
    )
    in_reply_to_message_id: str
    reason: str

    @model_validator(mode="after")
    def validate_action_fields(self) -> RoutingProposal:
        if self.action == RoutingAction.FORWARD and not self.target_profile_id:
            raise ValueError("forward requires target_profile_id")
        if self.action in {RoutingAction.FORWARD, RoutingAction.REPLY} and (
            not self.objective or not self.forwarded_content
        ):
            raise ValueError(f"{self.action.value} requires objective and forwarded_content")
        if self.action == RoutingAction.ASK_USER and not self.forwarded_content:
            raise ValueError("ask_user requires forwarded_content")
        return self


class SessionResult(BaseModel):
    state: RunState = Field(
        description=(
            "Status of this wake request, not the whole task. Use completed after producing "
            "the requested output or routing proposal. in_progress is accepted as a legacy "
            "alias for completed."
        )
    )
    final: bool | None = Field(
        default=None,
        description="Deprecated compatibility field; the control plane derives it from state.",
    )
    summary: str = Field(min_length=1)
    status_reason: str | None = None
    artifacts: list[ArtifactInput] = Field(default_factory=list)
    outbound_message: str | None = None
    routing_hint: RoutingHint | None = None
    routing_proposal: RoutingProposal | None = None

    @model_validator(mode="after")
    def validate_final_semantics(self) -> SessionResult:
        if self.state == RunState.IN_PROGRESS:
            self.state = RunState.COMPLETED
        self.final = self.state in {RunState.COMPLETED, RunState.FAILED, RunState.REJECTED}
        return self


class DecisionState(BaseModel):
    task_terminal: bool
    source_profile_id: str
    coordinator_profile_id: str
    available_profiles: frozenset[str]
    inbound_message_id: str
    default_return_profile_id: str | None = None
    has_open_requests: bool = False
    has_input_required_runs: bool = False


class Decision(BaseModel):
    action: DecisionAction
    reason_code: str
    target_profile_id: str | None = None
    objective: str | None = Field(
        default=None, description="Required for forward/reply; worker goal for this turn."
    )
    forwarded_content: str | None = Field(
        default=None, description="Required for forward/reply; exact content sent to the target."
    )
    message_kind: str | None = None


def decide_next(state: DecisionState, result: SessionResult) -> Decision:
    """Pure hub-and-spoke routing: workers always return to the coordinator.

    v1.4.4-a2a: removed prior _salvage_routing_proposal_from_text heuristic.
    CP must not parse natural-language text to derive routing — the control
    plane is strictly a deterministic dispatcher over structured fields.
    Coordinator's job is to submit a structured RoutingProposal; if it
    fails to (null / empty / wrong in_reply_to), the only path back to
    routing is service.py:683's repair-wake → pause + user_input_required.
    """
    if state.task_terminal:
        return Decision(action=DecisionAction.WAIT, reason_code=ReasonCode.TASK_TERMINAL.value)

    if state.source_profile_id != state.coordinator_profile_id:
        return Decision(
            action=DecisionAction.WAKE_COORDINATOR,
            reason_code=ReasonCode.WORKER_RESULT_REQUIRES_ROUTING.value,
            target_profile_id=state.coordinator_profile_id,
            objective=f"Route result from {state.source_profile_id}: {result.summary}",
            forwarded_content=result.outbound_message or result.summary,
            message_kind="result" if result.state == RunState.COMPLETED else "error",
        )

    proposal = result.routing_proposal
    if proposal is None or proposal.in_reply_to_message_id != state.inbound_message_id:
        return Decision(
            action=DecisionAction.ASK_USER,
            reason_code=ReasonCode.INVALID_COORDINATOR_PROPOSAL.value,
        )
    if proposal.action == RoutingAction.COMPLETE_TASK:
        if state.has_open_requests or state.has_input_required_runs:
            return Decision(
                action=DecisionAction.WAIT, reason_code=ReasonCode.TASK_NOT_QUIESCENT.value
            )
        return Decision(
            action=DecisionAction.COMPLETE_TASK, reason_code=ReasonCode.COORDINATOR_PROPOSAL.value
        )
    if proposal.action == RoutingAction.ASK_USER:
        return Decision(
            action=DecisionAction.ASK_USER,
            reason_code=ReasonCode.COORDINATOR_PROPOSAL.value,
            target_profile_id=USER_PROFILE_ID,
            objective=proposal.objective,
            forwarded_content=proposal.forwarded_content,
            message_kind="input_request",
        )
    if proposal.action == RoutingAction.PAUSE_TASK:
        return Decision(
            action=DecisionAction.PAUSE_TASK, reason_code=ReasonCode.COORDINATOR_PROPOSAL.value
        )

    target_id = (
        proposal.target_profile_id
        if proposal.action == RoutingAction.FORWARD
        else state.default_return_profile_id
    )
    if target_id == USER_PROFILE_ID:
        return Decision(
            action=DecisionAction.ASK_USER,
            reason_code=ReasonCode.COORDINATOR_REPLY_TO_USER.value,
            target_profile_id=USER_PROFILE_ID,
            objective=proposal.objective,
            forwarded_content=proposal.forwarded_content,
            message_kind="reply",
        )
    if (
        not target_id
        or target_id == state.coordinator_profile_id
        or target_id not in state.available_profiles
    ):
        return Decision(
            action=DecisionAction.ASK_USER, reason_code=ReasonCode.INVALID_COORDINATOR_TARGET.value
        )
    return Decision(
        action=DecisionAction.WAKE_SESSION,
        reason_code=ReasonCode.COORDINATOR_PROPOSAL.value,
        target_profile_id=target_id,
        objective=proposal.objective,
        forwarded_content=proposal.forwarded_content,
        message_kind="delegation" if proposal.action == RoutingAction.FORWARD else "reply",
    )
