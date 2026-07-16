"""Coordinator prompt projection tests.

The persisted snapshot may contain recovery history, but an already-open
provider session must receive only the current business delta.
"""

from __future__ import annotations

import json

from agent_panel.control_plane.prompt_builder import build_wake_prompt
from agent_panel.db.control_plane_models import AgentRun, ContextSnapshot, WakeRequest


def _coordinator_turn() -> tuple[WakeRequest, AgentRun, ContextSnapshot]:
    snapshot = ContextSnapshot(
        id="snapshot-1",
        task_id="task-1",
        agent_run_id="run-1",
        state_version=3,
        content_json=json.dumps(
            {
                "task": {
                    "id": "task-1",
                    "title": "Demo task",
                    "description": "Keep the original goal stable.",
                },
                "objective": "Route the current result.",
                "inbound_message": {
                    "kind": "result",
                    "logical_from_id": "worker",
                    "logical_to_id": "coordinator",
                    "content": "CURRENT RESULT",
                },
                "conversation_history": [
                    {
                        "kind": "delegation",
                        "logical_from_id": "coordinator",
                        "logical_to_id": "worker",
                        "content": "OLD DELEGATION",
                    }
                ],
                "collaboration": {
                    "members": [
                        {"profile_id": "coordinator", "display_name": "Coordinator"},
                        {
                            "profile_id": "worker",
                            "display_name": "Worker",
                            "role": "writer",
                            "role_in_group": "member",
                            "capabilities": ["writing"],
                            "collaboration_brief": "Writes the requested content.",
                        },
                    ]
                },
            },
            ensure_ascii=False,
        ),
    )
    request = WakeRequest(
        id="wake-1",
        agent_run_id="run-1",
        task_id="task-1",
        target_session_binding_id="binding-1",
        dispatch_decision_id="decision-1",
        context_snapshot_id="snapshot-1",
        route_message_id="message-1",
        dedupe_key="dedupe-1",
        deadline_at="2099-01-01T00:00:00+00:00",
    )
    run = AgentRun(
        id="run-1",
        task_id="task-1",
        agent_profile_id="coordinator",
        objective="Route the current result.",
    )
    return request, run, snapshot


def test_continuation_prompt_sends_current_delta_without_recovery_history() -> None:
    request, run, snapshot = _coordinator_turn()

    prompt = build_wake_prompt(
        request,
        run,
        snapshot,
        include_recovery_context=False,
    )

    assert "CURRENT RESULT" in prompt
    assert "OLD DELEGATION" not in prompt
    assert "Session 恢复上下文" not in prompt
    assert "路由动作说明" not in prompt
    assert "`worker`" in prompt
    assert "Keep the original goal stable." in prompt


def test_bootstrap_prompt_includes_recovery_history() -> None:
    request, run, snapshot = _coordinator_turn()

    prompt = build_wake_prompt(
        request,
        run,
        snapshot,
        include_recovery_context=True,
    )

    assert "CURRENT RESULT" in prompt
    assert "OLD DELEGATION" in prompt
    assert "Session 恢复上下文" in prompt
    assert "路由动作说明" in prompt
