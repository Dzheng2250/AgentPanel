"""Prompt rendering helpers for A2A dispatcher turns."""

from __future__ import annotations

import json
from typing import Any

from agent_panel.control_plane.constants import COORDINATOR_PROFILE_ID, USER_PROFILE_ID
from agent_panel.control_plane.prompts import (
    COORDINATOR_REPAIR_COMPLETE_TASK_EXAMPLE,
    COORDINATOR_REPAIR_FORWARD_EXAMPLE,
    COORDINATOR_REPAIR_PROMPT_TEMPLATE,
    COORDINATOR_RESPONSE_CONTRACT,
    COORDINATOR_ROUTING_OPTIONS_HELP,
    SYSTEM_INSTRUCTION_SUFFIX,
    WAKE_PROMPT_FOOTER,
    WAKE_PROMPT_HEADER,
    WORKER_REPAIR_EXAMPLE,
    WORKER_REPAIR_PROMPT_TEMPLATE,
    WORKER_RESPONSE_CONTRACT,
)
from agent_panel.db.control_plane_models import AgentRun, ContextSnapshot, WakeRequest


def build_system_instruction(role_prompt: str) -> str:
    return f"{role_prompt}\n\n{SYSTEM_INSTRUCTION_SUFFIX}"


def build_protocol_repair_prompt(profile_id: str, snapshot: ContextSnapshot) -> str:
    envelope = json.loads(snapshot.content_json)
    members = envelope.get("collaboration", {}).get("members", [])
    allowed_targets = [
        item.get("profile_id")
        for item in members
        if item.get("profile_id") not in {None, "", COORDINATOR_PROFILE_ID, USER_PROFILE_ID}
    ]
    if profile_id == COORDINATOR_PROFILE_ID:
        target = allowed_targets[0] if allowed_targets else "NO_REGISTERED_TARGET"
        forward_example = {
            **COORDINATOR_REPAIR_FORWARD_EXAMPLE,
            "routing_proposal": {
                **COORDINATOR_REPAIR_FORWARD_EXAMPLE["routing_proposal"],
                "target_profile_id": target,
            },
        }
        complete_task_example = COORDINATOR_REPAIR_COMPLETE_TASK_EXAMPLE
        examples_block = (
            f"Forward:\n{json.dumps(forward_example, ensure_ascii=False, indent=2)}\n\n"
            f"Complete_task:\n{json.dumps(complete_task_example, ensure_ascii=False, indent=2)}"
        )
        return COORDINATOR_REPAIR_PROMPT_TEMPLATE.format(
            allowed_targets=allowed_targets,
            examples_block=examples_block,
        )
    return WORKER_REPAIR_PROMPT_TEMPLATE.format(
        worker_example_json=json.dumps(WORKER_REPAIR_EXAMPLE, ensure_ascii=False, indent=2),
    )


def build_wake_prompt(request: WakeRequest, run: AgentRun, snapshot: ContextSnapshot) -> str:
    del request  # Request identity is intentionally hidden from the LLM-visible envelope.
    envelope = json.loads(snapshot.content_json)
    task = envelope.get("task") or {}
    inbound = envelope.get("inbound_message") or {}
    collaboration = envelope.get("collaboration") or {}
    is_coordinator = run.agent_profile_id == COORDINATOR_PROFILE_ID

    visible: dict[str, Any] = {
        "task": {
            "title": task.get("title"),
            **({"description": task.get("description")} if task.get("description") else {}),
        },
        "objective": envelope.get("objective"),
        "message": {
            "kind": inbound.get("kind"),
            "from": inbound.get("logical_from_id"),
            "to": inbound.get("logical_to_id"),
            "content": inbound.get("content"),
        },
        "response": {
            "tool": "submit_turn_result",
            "contract": COORDINATOR_RESPONSE_CONTRACT
            if is_coordinator
            else WORKER_RESPONSE_CONTRACT,
        },
    }
    if is_coordinator:
        visible["routing_options"] = {
            "forward_targets": [
                {
                    "profile_id": member.get("profile_id"),
                    "display_name": member.get("display_name"),
                    "role": member.get("role"),
                    "role_in_group": member.get("role_in_group"),
                    "capabilities": member.get("capabilities", []),
                    "brief": member.get("collaboration_brief", ""),
                }
                for member in collaboration.get("members", [])
                if member.get("profile_id")
                not in {None, "", COORDINATOR_PROFILE_ID, USER_PROFILE_ID}
            ],
            **COORDINATOR_ROUTING_OPTIONS_HELP,
        }
    return (
        f"{WAKE_PROMPT_HEADER}```json\n"
        f"{json.dumps(visible, ensure_ascii=False, indent=2)}\n```"
        f"{WAKE_PROMPT_FOOTER}"
    )


__all__ = [
    "build_protocol_repair_prompt",
    "build_system_instruction",
    "build_wake_prompt",
]
