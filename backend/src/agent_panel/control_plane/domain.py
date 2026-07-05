"""Provider-independent A2A result and deterministic routing contracts."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

RunState = Literal[
    "completed",
    "input_required",
    "auth_required",
    "failed",
    "rejected",
    "in_progress",
]
RoutingAction = Literal["forward", "reply", "ask_user", "complete_task", "pause_task"]
DecisionAction = Literal[
    "wake_session",
    "wake_coordinator",
    "ask_user",
    "wait",
    "pause_task",
    "complete_task",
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
        if self.action == "forward" and not self.target_profile_id:
            raise ValueError("forward requires target_profile_id")
        if self.action in {"forward", "reply"} and (
            not self.objective or not self.forwarded_content
        ):
            raise ValueError(f"{self.action} requires objective and forwarded_content")
        if self.action == "ask_user" and not self.forwarded_content:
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

    @model_validator(mode="before")
    @classmethod
    def complete_routing_proposal(cls, value: Any) -> Any:
        """Fill recoverable coordinator omissions before strict validation.

        Models occasionally provide a valid forward target but omit the two content fields.
        Both have deterministic equivalents in the enclosing result, so rejecting the whole
        turn only creates a protocol loop without adding information.
        """
        if not isinstance(value, dict):
            return value
        proposal = value.get("routing_proposal")
        if not isinstance(proposal, dict) or proposal.get("action") not in {"forward", "reply"}:
            return value
        normalized = dict(value)
        normalized_proposal = dict(proposal)
        summary = normalized.get("summary")
        outbound = normalized.get("outbound_message")
        if not normalized_proposal.get("objective") and summary:
            normalized_proposal["objective"] = summary
        if not normalized_proposal.get("forwarded_content"):
            normalized_proposal["forwarded_content"] = outbound or summary
        normalized["routing_proposal"] = normalized_proposal
        return normalized

    @model_validator(mode="after")
    def validate_final_semantics(self) -> SessionResult:
        if self.state == "in_progress":
            self.state = "completed"
        self.final = self.state in {"completed", "failed", "rejected"}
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
    was_salvaged: bool = Field(
        default=False,
        description=(
            "True when decide_next synthesized a routing_proposal from the "
            "Coordinator's natural-language intent because the structured "
            "proposal was missing. Audit logging should record this."
        ),
    )


def _salvage_routing_proposal_from_text(
    result: SessionResult,
    state: DecisionState,
) -> RoutingProposal | None:
    """Best-effort fallback when Coordinator failed to construct a structured
    RoutingProposal but the natural-language fields name an available group
    member.

    The design says ``routing_proposal`` is required and must be a structured
    object — but the model in practice writes its routing intent into
    ``summary`` / ``outbound_message`` (e.g. ``summary="forward opener to new_dou (Yue Yunpeng)"``)
    while leaving ``routing_proposal=null``. Strict fallback would pause the
    workflow; this salvager reads the explicit profile-id mention out of the
    text and turns it into a ``forward`` proposal so the right worker is woken
    without re-prompting Coordinator.

    Returns ``None`` if no usable profile_id is mentioned. Always sets
    ``reason`` so the audit trail records the salvage.
    """
    if result.routing_proposal is not None:
        return None
    text = " ".join(
        piece for piece in (result.summary, result.outbound_message) if piece
    ).strip()
    if not text:
        return None
    text_lower = text.lower()
    for profile_id in sorted(state.available_profiles):
        if profile_id in (state.coordinator_profile_id, "user"):
            continue
        if profile_id.lower() in text_lower:
            return RoutingProposal(
                action="forward",
                target_profile_id=profile_id,
                objective=result.summary or "Per coordinator's natural-language intent.",
                forwarded_content=result.outbound_message or result.summary or text,
                in_reply_to_message_id=state.inbound_message_id,
                reason=(
                    "Coordinator's structured proposal was missing; routing "
                    "synthesized from a natural-language mention of this "
                    "profile in summary/outbound_message."
                ),
            )
    return None


def decide_next(state: DecisionState, result: SessionResult) -> Decision:
    """Pure hub-and-spoke routing: workers always return to the coordinator."""
    if state.task_terminal:
        return Decision(action="wait", reason_code="task_terminal")

    if state.source_profile_id != state.coordinator_profile_id:
        return Decision(
            action="wake_coordinator",
            reason_code="worker_result_requires_routing",
            target_profile_id=state.coordinator_profile_id,
            objective=f"Route result from {state.source_profile_id}: {result.summary}",
            forwarded_content=result.outbound_message or result.summary,
            message_kind="result" if result.state == "completed" else "error",
        )

    proposal = result.routing_proposal
    salvaged_flag = False
    if proposal is None or proposal.in_reply_to_message_id != state.inbound_message_id:
        salvaged = _salvage_routing_proposal_from_text(result, state)
        if salvaged is None:
            return Decision(action="ask_user", reason_code="invalid_coordinator_proposal")
        proposal = salvaged
        salvaged_flag = True
    if proposal.action == "complete_task":
        if state.has_open_requests or state.has_input_required_runs:
            return Decision(action="wait", reason_code="task_not_quiescent")
        return Decision(
            action="complete_task",
            reason_code="coordinator_proposal",
            was_salvaged=salvaged_flag,
        )
    if proposal.action == "ask_user":
        return Decision(
            action="ask_user",
            reason_code="coordinator_proposal",
            target_profile_id="user",
            objective=proposal.objective,
            forwarded_content=proposal.forwarded_content,
            message_kind="input_request",
            was_salvaged=salvaged_flag,
        )
    if proposal.action == "pause_task":
        return Decision(
            action="pause_task",
            reason_code="coordinator_proposal",
            was_salvaged=salvaged_flag,
        )

    target_id = (
        proposal.target_profile_id
        if proposal.action == "forward"
        else state.default_return_profile_id
    )
    if target_id == "user":
        return Decision(
            action="ask_user",
            reason_code="coordinator_reply_to_user",
            target_profile_id="user",
            objective=proposal.objective,
            forwarded_content=proposal.forwarded_content,
            message_kind="reply",
            was_salvaged=salvaged_flag,
        )
    if (
        not target_id
        or target_id == state.coordinator_profile_id
        or target_id not in state.available_profiles
    ):
        return Decision(
            action="ask_user",
            reason_code="invalid_coordinator_target",
            was_salvaged=salvaged_flag,
        )
    return Decision(
        action="wake_session",
        reason_code="coordinator_proposal",
        target_profile_id=target_id,
        objective=proposal.objective,
        forwarded_content=proposal.forwarded_content,
        message_kind="delegation" if proposal.action == "forward" else "reply",
        was_salvaged=salvaged_flag,
    )
