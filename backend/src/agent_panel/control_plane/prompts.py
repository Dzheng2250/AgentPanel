"""Prompt templates for the A2A control plane."""

from __future__ import annotations

# --- System-instruction suffix appended to every role's system_prompt -------

SYSTEM_INSTRUCTION_SUFFIX = (
    "You operate inside the EditBoard A2A Control Plane. The Control Plane "
    "is a strict dispatcher over structured tool fields and never parses your "
    "natural-language text to infer routing. Concrete rules:\n\n"
    "- Ordinary (non-coordinator) roles return only outbound_message (non-empty). "
    "Every result goes back through the Coordinator.\n"
    "- The Coordinator returns one flat routing decision through `mcp__editboard__submit_turn_result`: "
    "routing_action plus the fields required by that action. Do not create or fill "
    "a nested routing_proposal object; the Control Plane builds the internal object "
    "and injects correlation metadata. For routing_action=forward, copy one "
    "profile_id verbatim from the deterministic route directory.\n"
    "- Do not include message ids, request ids, run ids, session ids, leases, or "
    "state versions; the Control Plane injects those fields.\n"
    "- No role ever wakes another session, calls query(), or otherwise bypasses "
    "the Control Plane. Before ending every wake request, call `mcp__editboard__submit_turn_result` "
    "exactly once."
)


# --- Tool description preamble (concatenated with role_description) ---------

TOOL_DESCRIPTION_PREAMBLE = (
    "Submit the only authoritative result for this wake request. "
    "Call exactly once when this turn is complete or requires input. "
    "state describes this wake request, not the whole task: use completed after "
    "producing an output or routing decision. Do not use in_progress. final is "
    "deprecated and is derived automatically. "
)

COORDINATOR_ROLE_DESCRIPTION = (
    "Coordinator calls use flat routing fields: routing_action, target_profile_id, "
    "objective, forwarded_content, and reason. Do not send routing_proposal."
)

WORKER_ROLE_DESCRIPTION = "Worker calls must include outbound_message and no routing fields."


# --- Coordinator repair prompt: Path B (no submit landed) -------------------

COORDINATOR_REPAIR_PROMPT_TEMPLATE = (
    "PROTOCOL REPAIR. Your prior mcp__editboard__submit_turn_result call was rejected. "
    "The Control Plane does not infer routes from natural language. "
    "Call mcp__editboard__submit_turn_result exactly ONCE using the flat Coordinator fields. "
    "For forward, target_profile_id must be copied verbatim from the registered "
    "allowed profile_id list: {allowed_targets}. Do not send routing_proposal. "
    "Claude Code native tools do not create A2A routes; only mcp__editboard__submit_turn_result "
    "can submit a Control Plane route. "
    "Do not use empty strings, null, internal ids, message ids, request ids, "
    "state versions, XML, or JSON-encoded strings. The Control Plane injects all "
    "correlation metadata automatically.\n"
    "{examples_block}"
)

# --- Worker repair prompt: Path B (no submit landed) ------------------------

WORKER_REPAIR_PROMPT_TEMPLATE = (
    "PROTOCOL REPAIR. Your prior mcp__editboard__submit_turn_result call was rejected. "
    "Do not send a natural-language response and do not use empty strings, null, XML, "
    "or a JSON-encoded string for object fields. Call mcp__editboard__submit_turn_result exactly once "
    "using this JSON shape:\n{worker_example_json}"
)


# --- JSON example payloads inside the repair prompts ------------------------

COORDINATOR_REPAIR_FORWARD_EXAMPLE: dict = {
    "state": "completed",
    "summary": "Route this message to one registered active profile_id.",
    "routing_action": "forward",
    "target_profile_id": "{target_profile_id}",
    "objective": "One concrete objective for the target role.",
    "forwarded_content": "The complete content the target role must receive.",
    "reason": "Why this registered target should handle the message.",
}

COORDINATOR_REPAIR_COMPLETE_TASK_EXAMPLE: dict = {
    "state": "completed",
    "summary": "Task concluded; no further dispatch needed this turn.",
    "routing_action": "complete_task",
    "reason": "There is no legal target to dispatch to next this turn.",
}

WORKER_REPAIR_EXAMPLE: dict = {
    "state": "completed",
    "summary": "What was completed in this wake request.",
    "outbound_message": "The complete business response for the logical sender.",
}


# --- Coordinator repair objective: Path A (submit landed but shape bad) -----

COORDINATOR_REPAIR_OBJECTIVE_TEMPLATE = (
    "PROTOCOL REPAIR — prior mcp__editboard__submit_turn_result was rejected because the "
    "Coordinator routing fields were missing or malformed. The Control Plane "
    "does not infer routes from natural language.\n\n"
    "You MUST call mcp__editboard__submit_turn_result exactly ONCE using flat fields. Pick the "
    "routing_action that fits this turn:\n"
    "  - forward to a known active member: set routing_action, target_profile_id, "
    "objective, forwarded_content, reason\n"
    "  - reply to the default requester: set routing_action, objective, "
    "forwarded_content, reason\n"
    "  - ask_user when you genuinely need more input: set routing_action, "
    "forwarded_content, reason\n"
    "  - complete_task when the task is done or there is no legal target: set "
    "routing_action, reason\n"
    "  - pause_task when the workflow should hold: set routing_action, reason\n\n"
    "Do not send routing_proposal. Do not include message ids, request ids, run ids, "
    "session ids, or state versions.\n\n"
    "Example — complete_task:\n```json\n{repair_example_complete_task_json}\n```\n\n"
    "Example — forward:\n```json\n{repair_example_forward_json}\n```"
)

COORDINATOR_REPAIR_OBJECTIVE_COMPLETE_TASK_EXAMPLE: dict = {
    "state": "completed",
    "summary": "Task distributed; awaiting performers' outputs.",
    "routing_action": "complete_task",
    "reason": "This turn has no remaining legal dispatch.",
}

COORDINATOR_REPAIR_OBJECTIVE_FORWARD_EXAMPLE: dict = {
    "state": "completed",
    "summary": "Hand the message to <target_profile_id> for this turn.",
    "routing_action": "forward",
    "target_profile_id": "<one of the active members>",
    "objective": "One concrete sentence: what this role should do.",
    "forwarded_content": "The complete content the target role will see.",
    "reason": "Why this target should handle the message.",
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
    "\nComplete only the stated objective. Claude Code native tools may be used as "
    "needed, but their outputs do not create A2A routes. A2A routing must be "
    "submitted to the Control Plane with `mcp__editboard__submit_turn_result`; a natural-language "
    "answer alone is invalid."
)

COORDINATOR_RESPONSE_CONTRACT = (
    "Submit flat routing fields. Required for all Coordinator calls: routing_action and "
    "reason. For forward also set target_profile_id, objective, and forwarded_content. "
    "Do not send routing_proposal."
)
WORKER_RESPONSE_CONTRACT = "Submit one outbound_message. Do not route directly."

COORDINATOR_ROUTING_OPTIONS_HELP = {
    "reply": "Use routing_action=reply to return content to the current message's requester.",
    "ask_user": "Use routing_action=ask_user only when a human decision is required.",
}


# --- Routing policy line stored inside the snapshot -------------------------

COORDINATOR_ROUTING_POLICY = "You are the only semantic router. Return flat routing fields."
WORKER_ROUTING_POLICY = (
    "Respond only to this inbound request. Your result returns through coordinator."
)


# --- Coordinator flat routing schema descriptions ---------------------------

COORDINATOR_ROUTING_ACTION_DESCRIPTION = (
    "Required. One of: forward, reply, ask_user, complete_task, pause_task. "
    "Use forward only with an exact registered target_profile_id. Do not send "
    "routing_proposal; the Control Plane builds the internal proposal."
)


# --- Top-level objectives handed to _create_run_and_request -----------------

FIRST_TURN_OBJECTIVE = "Analyze the task and choose the first single routing action."

RESOLVE_FAILURE_OBJECTIVE = "Resolve the control-plane failure or ask the user for help."

ROUTE_USER_MESSAGE_OBJECTIVE = "Route the user message. Treat mentions as suggestions only."


# --- Worker outbound_message schema description -----------------------------

WORKER_OUTBOUND_MESSAGE_DESCRIPTION = "Complete business content to return through coordinator."
