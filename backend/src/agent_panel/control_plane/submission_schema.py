"""JSON-Schema construction for the ``submit_turn_result`` runtime tool.

The dispatcher produces one of two role-specific tool schemas depending on
whether the bound session belongs to the coordinator or a worker. The
``SubmissionSchemaBuilder`` class encapsulates that branching so the
dispatcher does not have to inline 100 lines of dict construction.

Behavior contract — every change to this file MUST keep the output of
``build(profile_id, allowed_targets)`` byte-equivalent (modulo the
``final``-field removal that is also applied to the base schema) to the
schema the dispatcher used to build inline. The
``test_control_plane_fixes.py`` and ``test_control_plane_service.py``
test suites assert the public surface; do not relax them.
"""

from __future__ import annotations

from copy import deepcopy

from agent_panel.control_plane.constants import (
    COORDINATOR_PROFILE_ID,
    RoutingAction,
    RunState,
)
from agent_panel.control_plane.prompts import (
    ROUTING_PROPOSAL_SCHEMA_DESCRIPTION,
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


class SubmissionSchemaBuilder:
    """Builds the role-specific ``submit_turn_result`` JSON Schema.

    Wraps a base schema (``SessionResult.model_json_schema()``) and
    applies the coordinator / worker variants on top.
    """

    def __init__(self, base_schema: dict):
        self._base = base_schema

    def build(self, profile_id: str, allowed_targets: list[str]) -> dict:
        if profile_id == COORDINATOR_PROFILE_ID:
            return self.build_for_coordinator(allowed_targets)
        return self.build_for_worker()

    def build_for_coordinator(self, allowed_targets: list[str]) -> dict:
        """Schema for the coordinator's ``submit_turn_result`` tool.

        - Drops the deprecated ``final`` field.
        - Restricts the ``state`` enum to the five values an LLM may emit.
        - Removes ``in_reply_to_message_id`` from the ``RoutingProposal``
          schema entirely (the service stamps it from
          ``WakeRequest.route_message_id``).
        - Adds an ``allOf`` with action-conditional required fields.
        - Restricts ``target_profile_id`` to the active task members.
        """
        schema = deepcopy(self._base)
        properties = schema["properties"]
        properties.pop("final", None)
        properties["state"]["enum"] = list(_ALLOWED_STATE_VALUES)
        required = list(dict.fromkeys(schema.setdefault("required", [])))
        schema["required"] = required

        routing_def = schema["$defs"]["RoutingProposal"]
        routing_properties = routing_def["properties"]
        routing_def["allOf"] = [
            {
                "if": {"properties": {"action": {"const": RoutingAction.FORWARD.value}}},
                "then": {"required": ["target_profile_id", "objective", "forwarded_content"]},
            },
            {
                "if": {"properties": {"action": {"const": RoutingAction.REPLY.value}}},
                "then": {"required": ["objective", "forwarded_content"]},
            },
            {
                "if": {"properties": {"action": {"const": RoutingAction.ASK_USER.value}}},
                "then": {"required": ["forwarded_content"]},
            },
        ]
        routing_properties.pop("in_reply_to_message_id", None)
        routing_required = routing_def.setdefault("required", [])
        if "in_reply_to_message_id" in routing_required:
            routing_required.remove("in_reply_to_message_id")
        routing_properties["target_profile_id"] = {
            "anyOf": [
                {"type": "string", "enum": allowed_targets},
                {"type": "null"},
            ],
            "description": (
                "For action=forward, this MUST be one of the exact registered "
                f"profile_id values for this task: {allowed_targets}. Do not use "
                "display names, natural-language role names, or guessed aliases."
            ),
        }
        properties.pop("outbound_message", None)
        properties.pop("routing_hint", None)
        for hidden_field in ("outbound_message", "routing_hint"):
            if hidden_field in required:
                required.remove(hidden_field)
        properties["routing_proposal"] = {
            "description": ROUTING_PROPOSAL_SCHEMA_DESCRIPTION,
            "$ref": "#/$defs/RoutingProposal",
        }
        if "routing_proposal" not in required:
            required.append("routing_proposal")
        return schema

    def build_for_worker(self) -> dict:
        """Schema for a non-coordinator worker's ``submit_turn_result`` tool.

        - Requires ``outbound_message`` (non-empty).
        - Hides ``routing_proposal`` completely (only coordinators decide routing).
        - Drops the deprecated ``final`` field.
        """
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
