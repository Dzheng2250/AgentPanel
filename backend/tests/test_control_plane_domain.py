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


def _state_with_xiangsheng(source: str, inbound_logical_from_id: str = "user", **overrides):
    """Helper for xiangsheng-team-style groups (coordinator + new_dou + new_peng)."""
    return state(
        source,
        available_profiles=frozenset({"coordinator", "new_dou", "new_peng"}),
        default_return_profile_id="new_dou",
        inbound_logical_from_id=inbound_logical_from_id,
        **overrides,
    )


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


def test_coordinator_null_proposal_salvages_target_from_text() -> None:
    """v1.4.2-a2a: when the Coordinator submits routing_proposal=null but
    the natural-language fields name an available group member, decide_next
    salvages a forward proposal from the text. The corresponding Decision
    carries was_salvaged=True so the control plane can audit-log the event.

    This is the user's reported failure mode: Coordinator says
    'forward opener to dougen' in summary, leaves routing_proposal=null,
    and the system used to silently route to ask_user (pause) instead.
    """
    result = SessionResult.model_validate(
        {
            "state": "completed",
            "final": True,
            "summary": "Restart crosstalk: forward opener to dougen",
            "outbound_message": (
                "Restarting the performance; forwarding the opener to dougen "
                "to lead the routine."
            ),
            "routing_proposal": None,
        }
    )

    decision = decide_next(state("coordinator"), result)

    assert decision.action == "wake_session"
    assert decision.target_profile_id == "dougen"
    assert decision.message_kind == "delegation"
    assert decision.was_salvaged is True
    assert decision.reason_code == "coordinator_proposal"


def test_coordinator_null_proposal_no_salvage_when_text_has_no_profile_id() -> None:
    """When summary/outbound_message does not mention an available profile_id,
    salvage returns None and the original invalid_coordinator_proposal path
    is taken (pause + user_input_required).
    """
    result = SessionResult.model_validate(
        {
            "state": "completed",
            "final": True,
            "summary": "I cannot decide which group member to dispatch to.",
            "outbound_message": "Need user to clarify the target.",
            "routing_proposal": None,
        }
    )

    decision = decide_next(state("coordinator"), result)

    assert decision.action == "ask_user"
    assert decision.reason_code == "invalid_coordinator_proposal"
    assert decision.was_salvaged is False


def test_worker_null_proposal_does_not_trigger_salvage() -> None:
    """Salvage is coordinator-only. Worker results legitimately carry
    routing_proposal=null (workers are not allowed to propose). decide_next
    must continue to wake Coordinator.
    """
    result = SessionResult.model_validate(
        {
            "state": "completed",
            "final": True,
            "summary": "Worker is done; no proposal to add.",
            "outbound_message": "The opener is delivered and is ready.",
            "routing_proposal": None,
        }
    )

    decision = decide_next(state("dougen"), result)

    assert decision.action == "wake_coordinator"
    assert decision.was_salvaged is False


def test_structured_proposal_takes_precedence_over_salvage() -> None:
    """If Coordinator does submit a proper RoutingProposal, salvage is
    not consulted and was_salvaged=False.
    """
    result = SessionResult.model_validate(
        {
            "state": "completed",
            "summary": "Explicitly routing to penggen.",
            "outbound_message": "And by the way dougen is also mentioned in text.",
            "routing_proposal": {
                "action": "forward",
                "target_profile_id": "penggen",
                "objective": "Take the follow-up turn",
                "forwarded_content": "Continue from opener",
                "in_reply_to_message_id": "message-1",
                "reason": "Explicit routing",
            },
        }
    )

    decision = decide_next(state("coordinator"), result)

    assert decision.target_profile_id == "penggen"
    assert decision.was_salvaged is False


# ---------------------------------------------------------------------------
# v1.4.3-a2a: salvage picks LAST-mentioned profile and refuses self-loops.
# Earlier alphabetical-first picking created 'new_dou → new_dou' delegations
# when text mentioned both the inbound source (new_dou) and the desired
# target (new_peng). User specifically called this out as unreasonable.
# ---------------------------------------------------------------------------


def test_salvage_picks_last_mentioned_when_text_names_two_profiles() -> None:
    """The 'from X ... to Y' coord phrasing puts the target as the last
    mention. Salvage must respect that, not alphabetical-first.
    """
    result = SessionResult.model_validate(
        {
            "state": "completed",
            "final": True,
            "summary": (
                "Forward opener from new_dou (Yue Yunpeng) to new_peng "
                "(Sun Yue) as peng-gen"
            ),
            "outbound_message": (
                "Dou-gen (Yue Yunpeng) has opened with the 脱马褂 routine "
                "and handed off to the peng-gen (Sun Yue) for the 翻包袱 "
                "follow-up."
            ),
            "routing_proposal": None,
        }
    )

    decision = decide_next(
        _state_with_xiangsheng("coordinator", inbound_logical_from_id="user"),
        result,
    )

    assert decision.action == "wake_session"
    assert decision.target_profile_id == "new_peng"
    assert decision.was_salvaged is True


def test_salvage_refuses_self_loop_target_equals_inbound_logical_from() -> None:
    """When the last-mentioned profile_id equals the inbound's logical
    sender, dispatching a new wake_for(target) would create a self-loop
    (e.g. new_dou→new_dou delegation). Salvage must refuse; the original
    invalid path runs (pause + user_input_required after prior_invalid>=1).
    """
    # The alphabetical-first salvage bug fired when text mentioned only the
    # source (new_dou), because 'new_dou' < 'new_peng' alphabetically and
    # v1.4.2 picked the first match without checking against inbound source.
    only_source_in_text = SessionResult.model_validate(
        {
            "state": "completed",
            "final": True,
            "summary": (
                "new_dou should keep going and deliver the next 包袱"
            ),
            "outbound_message": (
                "new_dou has already opened with the 脱马褂 routine — "
                "have new_dou continue."
            ),
            "routing_proposal": None,
        }
    )

    # inbound from new_dou + only new_dou in text → self-loop → refuse
    decision = decide_next(
        _state_with_xiangsheng("coordinator", inbound_logical_from_id="new_dou"),
        only_source_in_text,
    )
    assert decision.action == "ask_user"
    assert decision.reason_code == "invalid_coordinator_proposal"
    assert decision.was_salvaged is False

    # Sanity: from 'user' (not new_dou), the same text DOES salvage to new_dou
    decision_user = decide_next(
        _state_with_xiangsheng("coordinator", inbound_logical_from_id="user"),
        only_source_in_text,
    )
    assert decision_user.target_profile_id == "new_dou"
    assert decision_user.was_salvaged is True


def test_salvage_distinguishes_substring_matches_word_boundary() -> None:
    """Word boundary regex ensures 'peng-gen' in text doesn't accidentally
    match 'peng' if such an id existed, and 'new_dou' in 'new_double' style
    text doesn't false-positive. Smoke check on the canonical case.
    """
    result = SessionResult.model_validate(
        {
            "state": "completed",
            "final": True,
            "summary": "new_peng should take the follow-up",
            "outbound_message": "Hand it to new_peng now.",
            "routing_proposal": None,
        }
    )

    decision = decide_next(
        _state_with_xiangsheng("coordinator", inbound_logical_from_id="user"),
        result,
    )

    assert decision.target_profile_id == "new_peng"
    assert decision.was_salvaged is True


def test_salvage_alphabetical_first_picked_wrong_target_regression() -> None:
    """Direct regression for the user's reported bug:

    Coordinator text: 'Forward opener from new_dou ... to new_peng as peng-gen'
    inbound.logical_from_id == 'new_dou' (the prior worker's result)
    Required: salvage MUST pick new_peng (last mention, distinct from source),
              not new_dou (alphabetical-first).
    """
    result = SessionResult.model_validate(
        {
            "state": "completed",
            "final": True,
            "summary": (
                "Forward opener from new_dou (Yue Yunpeng) to new_peng "
                "(Sun Yue) as peng-gen"
            ),
            "outbound_message": (
                "Dou-gen has opened; new_peng should now take the 翻包袱."
            ),
            "routing_proposal": None,
        }
    )

    decision = decide_next(
        _state_with_xiangsheng("coordinator", inbound_logical_from_id="new_dou"),
        result,
    )

    assert decision.target_profile_id == "new_peng", (
        f"salvage must pick new_peng (last mention), got {decision.target_profile_id!r}"
    )


