from __future__ import annotations

from agent_panel.control_plane.domain import DecisionState, SessionResult, decide_next


def state(source: str, **overrides) -> DecisionState:
    values = {
        "task_terminal": False,
        "source_profile_id": source,
        "coordinator_profile_id": "coordinator",
        "available_profiles": frozenset({"coordinator", "dougen", "penggen"}),
        "inbound_message_id": "message-1",
        "default_return_profile_id": "dougen",
    }
    values.update(overrides)
    return DecisionState(**values)


def test_worker_result_always_wakes_coordinator_even_with_routing_hint() -> None:
    result = SessionResult.model_validate(
        {
            "state": "completed",
            "final": True,
            "summary": "A punchline is ready",
            "outbound_message": "完整的捧哏回复",
            "routing_hint": {
                "preferred_recipient_id": "dougen",
                "reason": "reply to caller",
            },
        }
    )
    decision = decide_next(state("penggen"), result)
    assert decision.action == "wake_coordinator"
    assert decision.target_profile_id == "coordinator"
    assert decision.forwarded_content == "完整的捧哏回复"


def test_worker_input_required_also_wakes_coordinator() -> None:
    result = SessionResult(
        state="input_required",
        final=False,
        summary="Need a topic",
        outbound_message="请确认相声主题",
    )
    decision = decide_next(state("dougen"), result)
    assert decision.action == "wake_coordinator"
    assert decision.message_kind == "error"


def test_coordinator_forward_routes_one_group_member() -> None:
    result = SessionResult.model_validate(
        {
            "state": "completed",
            "final": True,
            "summary": "Route to penggen",
            "routing_proposal": {
                "action": "forward",
                "target_profile_id": "penggen",
                "objective": "Respond as the supporting performer",
                "forwarded_content": "接住逗哏的问题",
                "in_reply_to_message_id": "message-1",
                "reason": "penggen is the matching role",
            },
        }
    )
    decision = decide_next(state("coordinator"), result)
    assert decision.action == "wake_session"
    assert decision.target_profile_id == "penggen"
    assert decision.message_kind == "delegation"


def test_coordinator_reply_defaults_to_original_requester() -> None:
    result = SessionResult.model_validate(
        {
            "state": "completed",
            "final": True,
            "summary": "Return the answer",
            "routing_proposal": {
                "action": "reply",
                "objective": "Continue the dialogue",
                "forwarded_content": "捧哏的回复",
                "in_reply_to_message_id": "message-1",
                "reason": "return to caller",
            },
        }
    )
    decision = decide_next(state("coordinator"), result)
    assert decision.action == "wake_session"
    assert decision.target_profile_id == "dougen"
    assert decision.message_kind == "reply"


def test_coordinator_cannot_target_itself_or_unknown_profile() -> None:
    for target in ("coordinator", "missing"):
        result = SessionResult.model_validate(
            {
                "state": "completed",
                "final": True,
                "summary": "Invalid route",
                "routing_proposal": {
                    "action": "forward",
                    "target_profile_id": target,
                    "objective": "Continue",
                    "forwarded_content": "payload",
                    "in_reply_to_message_id": "message-1",
                    "reason": "test",
                },
            }
        )
        assert decide_next(state("coordinator"), result).action == "ask_user"


def test_result_final_is_derived_from_wake_state() -> None:
    completed = SessionResult(state="completed", final=False, summary="Done")
    legacy_progress = SessionResult(state="in_progress", final=False, summary="Routed")
    waiting = SessionResult(state="input_required", final=True, summary="Question")

    assert completed.final is True
    assert legacy_progress.state == "completed"
    assert legacy_progress.final is True
    assert waiting.final is False


def test_coordinator_complete_task_requires_quiescent_task() -> None:
    result = SessionResult.model_validate(
        {
            "state": "completed",
            "final": True,
            "summary": "Everything is complete",
            "routing_proposal": {
                "action": "complete_task",
                "in_reply_to_message_id": "message-1",
                "reason": "All objectives satisfied",
            },
        }
    )
    decision = decide_next(state("coordinator", has_open_requests=True), result)
    assert decision.action == "wait"
    assert decision.reason_code == "task_not_quiescent"


def test_coordinator_forward_recovers_missing_content_fields() -> None:
    result = SessionResult.model_validate(
        {
            "state": "completed",
            "summary": "Routing to new_dou as lead comedian.",
            "outbound_message": "The crosstalk performance has restarted.",
            "routing_proposal": {
                "action": "forward",
                "target_profile_id": "new_dou",
                "in_reply_to_message_id": "message-1",
                "reason": "The lead comedian opens the dialogue.",
            },
        }
    )

    assert result.routing_proposal is not None
    assert result.routing_proposal.objective == "Routing to new_dou as lead comedian."
    assert result.routing_proposal.forwarded_content == "The crosstalk performance has restarted."

# ---------------------------------------------------------------------------
# v1.4.4-a2a: Control Plane is strictly deterministic over structured fields.
# No natural-language parsing. Coordinator's null / empty / wrong-in_reply
# routing_proposal must always fall through to ask_user + invalid_coordinator
# — service.py:683 then drives repair-wake → pause + user_input_required.
# Earlier salvage heuristics (v1.4.2 last-mentioned, v1.4.3 self-loop guard)
# were attempts to be permissive on a structured protocol; they were wrong
# design and have been removed.
# ---------------------------------------------------------------------------


def test_coordinator_null_proposal_always_invalid_path() -> None:
    """Coordinator submits routing_proposal=null with text that names a real
    target — even so, decide_next MUST NOT route. CP is a deterministic
    dispatcher over structured fields; it does not parse text.
    """
    result = SessionResult.model_validate(
        {
            "state": "completed",
            "final": True,
            "summary": "Forward opener to dougen",
            "outbound_message": (
                "Forwarding the opener to dougen to lead the routine."
            ),
            "routing_proposal": None,
        }
    )

    decision = decide_next(state("coordinator"), result)

    assert decision.action == "ask_user"
    assert decision.reason_code == "invalid_coordinator_proposal"


def test_coordinator_empty_string_proposal_always_invalid_path() -> None:
    """``routing_proposal=""`` flows through _normalize_empty_payload to None
    inside submit_result; by the time decide_next runs, it's None. Outcome
    must be identical to a literal null: invalid path, no routing.
    """
    result = SessionResult.model_validate(
        {
            "state": "completed",
            "final": True,
            "summary": "Forward opener to dougen",
            "outbound_message": "Forwarding the opener to dougen.",
            "routing_proposal": None,
        }
    )

    decision = decide_next(state("coordinator"), result)
    assert decision.action == "ask_user"
    assert decision.reason_code == "invalid_coordinator_proposal"


def test_coordinator_in_reply_to_mismatch_always_invalid_path() -> None:
    """A structurally valid RoutingProposal whose in_reply_to_message_id
    doesn't match the inbound is also a routing integrity failure.
    """
    result = SessionResult.model_validate(
        {
            "state": "completed",
            "summary": "Forward to dougen",
            "routing_proposal": {
                "action": "forward",
                "target_profile_id": "dougen",
                "objective": "Lead the routine",
                "forwarded_content": "The opener",
                "in_reply_to_message_id": "wrong-inbound-id",
                "reason": "explicit",
            },
        }
    )

    decision = decide_next(state("coordinator"), result)

    assert decision.action == "ask_user"
    assert decision.reason_code == "invalid_coordinator_proposal"


def test_worker_null_proposal_still_wakes_coordinator() -> None:
    """Workers never submit proposals; their routing_proposal is always None.
    decide_next must continue to route the worker result back through the
    Coordinator for re-routing. No salvage is consulted.
    """
    result = SessionResult.model_validate(
        {
            "state": "completed",
            "final": True,
            "summary": "Worker is done",
            "outbound_message": "Opener delivered.",
            "routing_proposal": None,
        }
    )

    decision = decide_next(state("dougen"), result)
    assert decision.action == "wake_coordinator"
    assert decision.target_profile_id == "coordinator"


def test_structured_proposal_targets_correct_role_no_text_consultation() -> None:
    """A properly structured RoutingProposal routes to its declared target.
    CP never reads summary/outbound_message; only the structured target counts.
    """
    result = SessionResult.model_validate(
        {
            "state": "completed",
            "summary": "And by the way I could route this to dougen instead.",
            "outbound_message": "Forget dougen, send to penggen.",
            "routing_proposal": {
                "action": "forward",
                "target_profile_id": "penggen",
                "objective": "Take the follow-up",
                "forwarded_content": "Continue from opener",
                "in_reply_to_message_id": "message-1",
                "reason": "explicit",
            },
        }
    )

    decision = decide_next(state("coordinator"), result)
    assert decision.target_profile_id == "penggen"
    assert decision.message_kind == "delegation"
