"""Validation seam for submit_turn_result payloads."""

from __future__ import annotations

from pydantic import ValidationError

from agent_panel.control_plane.constants import COORDINATOR_PROFILE_ID, ControlPlaneErrorCode
from agent_panel.control_plane.domain import SessionResult


def invalid_tool_result(error: str) -> dict:
    return {"accepted": False, "error": error}


def validate_submission_payload(
    payload: dict,
    *,
    source_profile_id: str,
    route_message_id: str | None,
) -> SessionResult | dict:
    """Validate one model-submitted tool payload without advancing state.

    Coordinator correlation metadata is server-owned: the caller passes the
    authoritative route_message_id and this function stamps it into the
    structured proposal before Pydantic validation.
    """
    if source_profile_id == COORDINATOR_PROFILE_ID:
        proposal_payload = payload.get("routing_proposal") if isinstance(payload, dict) else None
        if not isinstance(proposal_payload, dict):
            return invalid_tool_result(
                ControlPlaneErrorCode.COORDINATOR_ROUTING_PROPOSAL_OBJECT_REQUIRED.value
            )
        payload = dict(payload)
        payload["routing_proposal"] = {
            **proposal_payload,
            "in_reply_to_message_id": route_message_id,
        }
    elif (
        isinstance(payload, dict)
        and "routing_proposal" in payload
        and payload.get("routing_proposal") is not None
    ):
        return invalid_tool_result(ControlPlaneErrorCode.WORKER_ROUTING_PROPOSAL_FORBIDDEN.value)

    try:
        return SessionResult.model_validate(payload)
    except ValidationError as exc:
        return invalid_tool_result(str(exc))


__all__ = ["invalid_tool_result", "validate_submission_payload"]
