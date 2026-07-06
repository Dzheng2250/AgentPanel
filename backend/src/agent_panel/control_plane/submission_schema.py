"""JSON-Schema construction for the ``submit_turn_result`` runtime tool.

The dispatcher produces one of two role-specific tool schemas depending on
whether the bound session belongs to the coordinator or a worker. The
``SubmissionSchemaBuilder`` class encapsulates that branching so the
dispatcher does not have to inline 100 lines of dict construction.
"""

from __future__ import annotations

from copy import deepcopy

from agent_panel.control_plane.constants import (
    COORDINATOR_PROFILE_ID,
    RoutingAction,
    RunState,
)
from agent_panel.control_plane.prompts import (
    COORDINATOR_ROUTING_ACTION_DESCRIPTION,
    WORKER_OUTBOUND_MESSAGE_DESCRIPTION,
)

#: The states an LLM is allowed to declare for its own wake request.
#: ``in_progress`` is a legacy alias handled by SessionResult validation
#: and is intentionally omitted so the LLM never tries to use it.
_ALLOWED_STATE_VALUES: list[str] = [
    RunState.COMPLETED.value,
    RunState.INPUT_REQUIRED.value,
    RunState.AUTH_REQUIRED.value,
    RunState.FAILED.value,
    RunState.REJECTED.value,
]

_ROUTING_ACTION_VALUES: list[str] = [item.value for item in RoutingAction]


class SubmissionSchemaBuilder:
    """Builds the role-specific ``submit_turn_result`` JSON Schema."""

    def __init__(self, base_schema: dict):
        self._base = base_schema

    def build(self, profile_id: str, allowed_targets: list[str]) -> dict:
        if profile_id == COORDINATOR_PROFILE_ID:
            return self.build_for_coordinator(allowed_targets)
        return self.build_for_worker()

    def build_for_coordinator(self, allowed_targets: list[str]) -> dict:
        """Schema for the coordinator's ``submit_turn_result`` tool.

        Coordinator inputs are intentionally flat. The LLM never sees or fills
        the internal nested ``routing_proposal`` object; the service builds it
        deterministically from these top-level fields and injects correlation
        metadata.
        """
        schema = deepcopy(self._base)
        properties = schema["properties"]
        properties.pop("final", None)
        properties.pop("outbound_message", None)
        properties.pop("routing_hint", None)
        properties.pop("routing_proposal", None)
        properties["state"]["enum"] = list(_ALLOWED_STATE_VALUES)
        required = list(dict.fromkeys(schema.setdefault("required", [])))
        for hidden_field in ("outbound_message", "routing_hint", "routing_proposal"):
            if hidden_field in required:
                required.remove(hidden_field)

        properties["routing_action"] = {
            "type": "string",
            "enum": _ROUTING_ACTION_VALUES,
            "description": COORDINATOR_ROUTING_ACTION_DESCRIPTION,
        }
        properties["target_profile_id"] = {
            "anyOf": [
                {"type": "string", "enum": allowed_targets},
                {"type": "null"},
            ],
            "description": (
                "Only for routing_action=forward. Must be copied exactly from "
                f"the registered profile_id list for this task: {allowed_targets}."
            ),
        }
        properties["objective"] = {
            "type": "string",
            "minLength": 1,
            "description": "Required for forward/reply. One concrete objective for the recipient.",
        }
        properties["forwarded_content"] = {
            "type": "string",
            "minLength": 1,
            "description": "Required for forward/reply/ask_user. Complete content to deliver.",
        }
        properties["reason"] = {
            "type": "string",
            "minLength": 1,
            "description": "Required. Brief deterministic reason for this routing decision.",
        }
        for field in ("routing_action", "reason"):
            if field not in required:
                required.append(field)
        schema["required"] = required
        schema["allOf"] = [
            {
                "if": {"properties": {"routing_action": {"const": RoutingAction.FORWARD.value}}},
                "then": {"required": ["target_profile_id", "objective", "forwarded_content"]},
            },
            {
                "if": {"properties": {"routing_action": {"const": RoutingAction.REPLY.value}}},
                "then": {"required": ["objective", "forwarded_content"]},
            },
            {
                "if": {"properties": {"routing_action": {"const": RoutingAction.ASK_USER.value}}},
                "then": {"required": ["forwarded_content"]},
            },
        ]
        return schema

    def build_for_worker(self) -> dict:
        """Schema for a non-coordinator worker's ``submit_turn_result`` tool."""
        schema = deepcopy(self._base)
        properties = schema["properties"]
        properties.pop("final", None)
        properties["state"]["enum"] = list(_ALLOWED_STATE_VALUES)
        required = list(dict.fromkeys(schema.setdefault("required", [])))
        schema["required"] = required

        properties["outbound_message"] = {
            "type": "string",
            "minLength": 1,
            "description": WORKER_OUTBOUND_MESSAGE_DESCRIPTION,
        }
        for hidden_field in ("routing_proposal", "routing_hint"):
            properties.pop(hidden_field, None)
            if hidden_field in required:
                required.remove(hidden_field)
        if "outbound_message" not in required:
            required.append("outbound_message")
        return schema


__all__ = ["SubmissionSchemaBuilder"]
