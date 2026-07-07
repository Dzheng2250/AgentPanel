"""JSON-Schema construction for the ``submit_turn_result`` runtime tool.

The schema handed to Claude Code is intentionally simple and flat. The MCP
exposure path is less tolerant of advanced JSON Schema constructs than our
server-side validator, so this module avoids ``$defs``, ``$ref``, ``anyOf``,
``allOf``, and conditional ``if/then`` rules. Deterministic business validation
continues to happen in ``submission_validator.py`` and the domain models.
"""

from __future__ import annotations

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


def _base_properties() -> dict:
    return {
        "state": {
            "type": "string",
            "enum": list(_ALLOWED_STATE_VALUES),
            "description": (
                "Status of this wake request, not the whole task. Use completed after "
                "producing the requested output or routing decision. Do not use in_progress."
            ),
        },
        "summary": {
            "type": "string",
            "minLength": 1,
            "description": "Brief summary of what this wake request produced.",
        },
        "status_reason": {
            "type": "string",
            "description": "Optional reason when state is not completed.",
        },
        "artifacts": {
            "type": "array",
            "description": "Optional artifact records produced by this turn.",
            "items": {
                "type": "object",
                "additionalProperties": True,
            },
        },
    }


class SubmissionSchemaBuilder:
    """Builds the role-specific ``submit_turn_result`` JSON Schema."""

    def __init__(self, base_schema: dict | None = None):
        # ``base_schema`` is accepted for backwards-compatible construction, but
        # deliberately not copied into the model-facing MCP schema. Pydantic's
        # exported schema contains advanced constructs that can prevent Claude
        # Code from exposing the runtime MCP tool at all.
        self._base = base_schema or {}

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
        properties = _base_properties()
        properties.update(
            {
                "routing_action": {
                    "type": "string",
                    "enum": _ROUTING_ACTION_VALUES,
                    "description": COORDINATOR_ROUTING_ACTION_DESCRIPTION,
                },
                "target_profile_id": {
                    "type": "string",
                    "enum": list(allowed_targets),
                    "description": (
                        "Only for routing_action=forward. Copy exactly one profile_id "
                        f"from the registered profile_id list for this task: {allowed_targets}. "
                        "Omit this field for reply, ask_user, complete_task, or pause_task."
                    ),
                },
                "objective": {
                    "type": "string",
                    "minLength": 1,
                    "description": "Required for forward/reply. One concrete objective for the recipient.",
                },
                "forwarded_content": {
                    "type": "string",
                    "minLength": 1,
                    "description": "Required for forward/reply/ask_user. Complete content to deliver.",
                },
                "reason": {
                    "type": "string",
                    "minLength": 1,
                    "description": "Required. Brief deterministic reason for this routing decision.",
                },
            }
        )
        return {
            "type": "object",
            "additionalProperties": False,
            "properties": properties,
            "required": ["state", "summary", "routing_action", "reason"],
        }

    def build_for_worker(self) -> dict:
        """Schema for a non-coordinator worker's ``submit_turn_result`` tool."""
        properties = _base_properties()
        properties["outbound_message"] = {
            "type": "string",
            "minLength": 1,
            "description": WORKER_OUTBOUND_MESSAGE_DESCRIPTION,
        }
        return {
            "type": "object",
            "additionalProperties": False,
            "properties": properties,
            "required": ["state", "summary", "outbound_message"],
        }


__all__ = ["SubmissionSchemaBuilder"]
