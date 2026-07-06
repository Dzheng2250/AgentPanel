"""Runtime tool construction for A2A provider turns."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable

from agent_panel.backends import RuntimeTool, TurnExecutionContext
from agent_panel.control_plane.constants import COORDINATOR_PROFILE_ID, USER_PROFILE_ID
from agent_panel.control_plane.domain import SessionResult
from agent_panel.control_plane.prompts import (
    COORDINATOR_ROLE_DESCRIPTION,
    TOOL_DESCRIPTION_PREAMBLE,
    WORKER_ROLE_DESCRIPTION,
)
from agent_panel.control_plane.submission_schema import SubmissionSchemaBuilder
from agent_panel.db.control_plane_models import ContextSnapshot

SubmitHandler = Callable[[dict, TurnExecutionContext], Awaitable[dict]]

_SUBMISSION_SCHEMA_BUILDER = SubmissionSchemaBuilder(SessionResult.model_json_schema())


def routing_schema_constraints(snapshot: ContextSnapshot | None) -> list[str]:
    """Return exact profile_id values a coordinator may forward to for this wake."""
    if snapshot is None:
        return []
    try:
        envelope = json.loads(snapshot.content_json)
    except json.JSONDecodeError:
        return []
    members = envelope.get("collaboration", {}).get("members", [])
    return sorted(
        {
            str(member.get("profile_id"))
            for member in members
            if member.get("profile_id") not in {None, "", COORDINATOR_PROFILE_ID, USER_PROFILE_ID}
        }
    )


def build_submission_tool(
    profile_id: str,
    snapshot: ContextSnapshot | None,
    submit_handler: SubmitHandler,
) -> RuntimeTool:
    """Build the role-specific submit_turn_result tool for one provider turn."""
    allowed_targets = (
        routing_schema_constraints(snapshot) if profile_id == COORDINATOR_PROFILE_ID else []
    )
    schema = _SUBMISSION_SCHEMA_BUILDER.build(profile_id, allowed_targets)
    role_description = (
        COORDINATOR_ROLE_DESCRIPTION
        if profile_id == COORDINATOR_PROFILE_ID
        else WORKER_ROLE_DESCRIPTION
    )
    return RuntimeTool(
        name="submit_turn_result",
        description=TOOL_DESCRIPTION_PREAMBLE + role_description,
        input_schema=schema,
        handler=submit_handler,
    )


__all__ = ["build_submission_tool", "routing_schema_constraints"]
