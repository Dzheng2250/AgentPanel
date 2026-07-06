"""Prompt templates for the A2A control plane.

Single source of truth for the natural-language text shown to the LLM:
  - System-instruction suffix appended to every role prompt.
  - Repair prompts for coordinator (no submit) and worker (no submit).
  - Repair objective for coordinator's "submit was rejected for shape" path.
  - Coordinator and worker response contracts and role descriptions.
  - JSON example payloads used inside the repair prompts.
  - First-turn / repair / user-message routing objectives.
  - Routing-policy lines stored inside the coordinator/worker snapshot.

Keep these as plain string constants. The dispatcher / service files import
them and format with .format(**kwargs) where the call-site already has the
values to interpolate.
"""

from __future__ import annotations

# --- System-instruction suffix appended to every role's system_prompt -------

SYSTEM_INSTRUCTION_SUFFIX = (
    "You operate inside the EditBoard A2A Control Plane. The Control Plane "
    "is a strict dispatcher over structured fields and never parses your "
    "natural-language text. Concrete rules:\n\n"
    "- Ordinary (non-coordinator) roles return an outbound_message (non-empty) "
    "and may optionally provide a non-authoritative routing_hint. Every "
    "result goes back through the Coordinator.\n"
    "- The Coordinator returns exactly one routing_proposal — a structured "
    "object, not null and not an empty string. For action=forward, copy one "
    "profile_id verbatim from the deterministic route directory "
    "list. Do not include message ids, request ids, run ids, session ids, "
    "leases, or state versions; the Control Plane injects those fields.\n"
    "- No role ever wakes another session, calls query(), or otherwise "
    "bypasses the Control Plane. Before ending every wake request, call "
    "`submit_turn_result` exactly once."
)


# --- Tool description preamble (concatenated with role_description) ---------

TOOL_DESCRIPTION_PREAMBLE = (
    "Submit the only authoritative result for this wake request. "
    "Call exactly once when this turn is complete or requires input. "
    "state describes this wake request, not the whole task: use completed after "
    "producing an output or routing proposal. Do not use in_progress. final is "
    "deprecated and is derived automatically. "
)

COORDINATOR_ROLE_DESCRIPTION = (
    "Coordinator: must include a fully-populated RoutingProposal object; "
    "never null, never empty string, never a bare string."
)

WORKER_ROLE_DESCRIPTION = "Worker calls must include outbound_message and no routing_proposal."


# --- Coordinator repair prompt: Path B (no submit landed) -------------------

COORDINATOR_REPAIR_PROMPT_TEMPLATE = (
    "PROTOCOL REPAIR. Your prior submit_turn_result call was rejected. "
    "The Control Plane does not infer routes from natural language. "
    "Call submit_turn_result exactly ONCE with a structured routing_proposal object. "
    "For forward, target_profile_id must be copied verbatim from the registered "
    "allowed profile_id list: {allowed_targets}. "
    "Do not use empty strings, null, internal ids, message ids, request ids, "
    "state versions, XML, or JSON-encoded strings in object fields. The Control Plane injects all "
    "correlation metadata automatically.\n"
    "{examples_block}"
)

# --- Worker repair prompt: Path B (no submit landed) ------------------------

WORKER_REPAIR_PROMPT_TEMPLATE = (
    "PROTOCOL REPAIR. Your prior submit_turn_result call was rejected. "
    "Do not send a natural-language response and do not use empty strings, null, XML, "
    "or a JSON-encoded string for object fields. Call submit_turn_result exactly once "
    "using this JSON shape:\n{worker_example_json}"
)


# --- JSON example payloads inside the repair prompts ------------------------

COORDINATOR_REPAIR_FORWARD_EXAMPLE: dict = {
    "state": "completed",
    "summary": "Route this message to one registered active profile_id.",
    "routing_proposal": {
        "action": "forward",
        "target_profile_id": "{target_profile_id}",
        "objective": "One concrete objective for the target role.",
        "forwarded_content": "The complete content the target role must receive.",
        "reason": "Why this registered target should handle the message.",
    },
}

COORDINATOR_REPAIR_COMPLETE_TASK_EXAMPLE: dict = {
    "state": "completed",
    "summary": "Task concluded; no further dispatch needed this turn.",
    "routing_proposal": {
        "action": "complete_task",
        "reason": "There is no legal target to dispatch to next this turn.",
    },
}

WORKER_REPAIR_EXAMPLE: dict = {
    "state": "completed",
    "summary": "What was completed in this wake request.",
    "outbound_message": "The complete business response for the logical sender.",
}


# --- Coordinator repair objective: Path A (submit landed but shape bad) -----

COORDINATOR_REPAIR_OBJECTIVE_TEMPLATE = (
    "PROTOCOL REPAIR — prior submit_turn_result was rejected because the "
    "routing_proposal field was missing, null, an empty string, or otherwise "
    "not a structured object. The MCP server's 'accepted' response only "
    "confirms the call landed; the Control Plane validates the proposal "
    "AFTER the handler returns.\n\n"
    "You MUST call submit_turn_result exactly ONCE with a routing_proposal "
    "object. Pick the action that fits this turn:\n"
    "  - forward to a known active member (set target_profile_id + objective "
    "+ forwarded_content + reason)\n"
    "  - ask_user when you genuinely need more input (set forwarded_content + "
    "reason)\n"
    "  - complete_task when the task is done or there is no legal target to "
    "dispatch to next (set reason; forwarded_content "
    "optional)\n"
    "  - pause_task when the workflow should hold for external reasons\n\n"
    "Control Plane injects all correlation metadata automatically; do not include "
    "message ids, request ids, run ids, session ids, or state versions.\n\n"
    "Example — complete_task:\n```json\n{repair_example_complete_task_json}\n```\n\n"
    "Example — forward:\n```json\n{repair_example_forward_json}\n```"
)

# JSON example payloads for the Path A repair objective.
# (Differs from COORDINATOR_REPAIR_FORWARD_EXAMPLE: includes outbound_message
# so the model sees the full SessionResult shape, and uses a "<...>" placeholder
# for target_profile_id so the model writes its own value.)

COORDINATOR_REPAIR_OBJECTIVE_COMPLETE_TASK_EXAMPLE: dict = {
    "state": "completed",
    "summary": "Task distributed; awaiting performers' outputs.",
    "outbound_message": (
        "Routing concluded for this turn; further dispatch waits for the next user message."
    ),
    "routing_proposal": {
        "action": "complete_task",
        "reason": (
            "All active group members are accounted for in subsequent "
            "delegations; this turn has no remaining dispatch."
        ),
    },
}

COORDINATOR_REPAIR_OBJECTIVE_FORWARD_EXAMPLE: dict = {
    "state": "completed",
    "summary": "Hand the message to <target_profile_id> for this turn.",
    "routing_proposal": {
        "action": "forward",
        "target_profile_id": "<one of the active members>",
        "objective": "One concrete sentence: what this role should do.",
        "forwarded_content": "The complete content the target role will see.",
        "reason": "Why this target should handle the message.",
    },
}


# --- Wake-prompt (visible envelope) header ----------------------------------

WAKE_PROMPT_HEADER = (
    "# WakeRequest\n\n"
    "This is a plain-language work card generated from the Control Plane snapshot. "
    "Use the business message and, for the Coordinator only, the deterministic route "
    "directory below. Internal ids, message ids, request ids, session ids, state "
    "versions, and leases are intentionally hidden and injected by the Control Plane.\n\n"
)

WAKE_PROMPT_FOOTER = (
    "\nComplete only the stated objective. Use ordinary Claude Code tools as needed. "
    "Finish by calling `submit_turn_result`; a natural-language answer alone is invalid."
)

COORDINATOR_RESPONSE_CONTRACT = (
    "Submit one routing_proposal. The Control Plane injects correlation metadata."
)
WORKER_RESPONSE_CONTRACT = "Submit one outbound_message. Do not route directly."

COORDINATOR_ROUTING_OPTIONS_HELP = {
    "reply": "Use action=reply to return content to the current message's requester.",
    "ask_user": "Use action=ask_user only when a human decision is required.",
}


# --- Routing policy line stored inside the snapshot -------------------------

COORDINATOR_ROUTING_POLICY = "You are the only semantic router. Return one routing_proposal."
WORKER_ROUTING_POLICY = (
    "Respond only to this inbound request. Your result returns through coordinator."
)


# --- routing_proposal JSON-Schema description -------------------------------

ROUTING_PROPOSAL_SCHEMA_DESCRIPTION = (
    "Required. A structured RoutingProposal object. The Control Plane "
    "routes only from these explicit fields; it never parses summary, "
    "outbound_message, or natural language to infer a target.\n\n"
    "For action=forward, target_profile_id is schema-limited to the "
    "registered active task members in collaboration.members. objective "
    "and forwarded_content must be non-empty.\n"
    "For action=reply, the target is the inbound message's default requester; "
    "do not provide a guessed target.\\n"
    "For action=ask_user, forwarded_content must contain the exact question.\n"
    "For complete_task/pause_task, reason must explain the deterministic stop.\n\n"
    "Empty strings, null, bare strings, display names, and aliases are rejected."
)


# --- Top-level objectives handed to _create_run_and_request -----------------

FIRST_TURN_OBJECTIVE = "Analyze the task and choose the first single routing action."

RESOLVE_FAILURE_OBJECTIVE = "Resolve the control-plane failure or ask the user for help."

ROUTE_USER_MESSAGE_OBJECTIVE = "Route the user message. Treat mentions as suggestions only."


# --- Worker outbound_message schema description -----------------------------

WORKER_OUTBOUND_MESSAGE_DESCRIPTION = "Complete business content to return through coordinator."
