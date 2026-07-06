"""Validation seam for submit_turn_result payloads."""

from __future__ import annotations

from pydantic import ValidationError

from agent_panel.control_plane.constants import COORDINATOR_PROFILE_ID, ControlPlaneErrorCode
from agent_panel.control_plane.domain import SessionResult


def invalid_tool_result(error: str) -> dict:
    return {"accepted": False, "error": error}


def _coordinator_flat_proposal(payload: dict, route_message_id: str | None) -> dict | None:
    action = payload.get("routing_action")
    if not action:
        return None
    proposal = {
        "action": action,
        "target_profile_id": payload.get("target_profile_id"),
        "objective": payload.get("objective"),
        "forwarded_content": payload.get("forwarded_content"),
        "reason": payload.get("reason") or payload.get("status_reason") or payload.get("summary"),
        "in_reply_to_message_id": route_message_id,
    }
    return {key: value for key, value in proposal.items() if value is not None}


def validate_submission_payload(
    payload: dict,
    *,
    source_profile_id: str,
    route_message_id: str | None,
) -> SessionResult | dict:
    """Validate one model-submitted tool payload without advancing state.

    Coordinator correlation metadata is server-owned: the caller passes the
    authoritative route_message_id and this function stamps it into the
    structured proposal before Pydantic validation. The model-facing
    Coordinator schema is flat; the internal ``RoutingProposal`` object is
    assembled here for domain logic.
    """
    if source_profile_id == COORDINATOR_PROFILE_ID:
        if not isinstance(payload, dict):
            return invalid_tool_result(
                ControlPlaneErrorCode.COORDINATOR_ROUTING_PROPOSAL_OBJECT_REQUIRED.value
            )
        payload = dict(payload)
        for hidden_field in ("routing_hint", "outbound_message"):
            payload.pop(hidden_field, None)

        flat_proposal = _coordinator_flat_proposal(payload, route_message_id)
        proposal_payload = payload.get("routing_proposal")
        if flat_proposal is not None:
            payload["routing_proposal"] = flat_proposal
        elif isinstance(proposal_payload, dict):
            payload["routing_proposal"] = {
                **proposal_payload,
                "in_reply_to_message_id": route_message_id,
            }
        else:
            return invalid_tool_result(
                ControlPlaneErrorCode.COORDINATOR_ROUTING_PROPOSAL_OBJECT_REQUIRED.value
            )
    elif isinstance(payload, dict):
        if "routing_hint" in payload:
            payload = dict(payload)
            payload.pop("routing_hint", None)
        if "routing_proposal" in payload:
            proposal_payload = payload.get("routing_proposal")
            if proposal_payload in (None, ""):
                payload = dict(payload)
                payload.pop("routing_proposal", None)
            else:
                return invalid_tool_result(
                    ControlPlaneErrorCode.WORKER_ROUTING_PROPOSAL_FORBIDDEN.value
                )

    try:
        return SessionResult.model_validate(payload)
    except ValidationError as exc:
        return invalid_tool_result(str(exc))


__all__ = ["invalid_tool_result", "validate_submission_payload"]
