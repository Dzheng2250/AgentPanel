"""Prompt rendering helpers for A2A dispatcher turns."""

from __future__ import annotations

import json
from typing import Any

from agent_panel.control_plane.constants import COORDINATOR_PROFILE_ID, USER_PROFILE_ID
from agent_panel.control_plane.policy import (
    COORDINATOR_MEMBER_ANCHOR_MAX_CHARS,
    COORDINATOR_TASK_ANCHOR_MAX_CHARS,
)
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
            "target_profile_id": target,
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


def _text(value: Any, default: str = "未提供") -> str:
    if value is None:
        return default
    rendered = str(value).strip()
    return rendered or default


def _member_label(profile_id: str | None, members: list[dict[str, Any]]) -> str:
    if not profile_id:
        return "未指定"
    if profile_id == USER_PROFILE_ID:
        return "用户"
    for member in members:
        if member.get("profile_id") == profile_id:
            name = _text(member.get("display_name"), profile_id)
            return f"{name}（profile_id: {profile_id}）"
    return profile_id


def _quote_block(content: str) -> str:
    lines = content.splitlines() or [""]
    return "\n".join(f"> {line}" if line else ">" for line in lines)


def _truncate(value: str, limit: int) -> str:
    if len(value) <= limit:
        return value
    return value[: limit - 1].rstrip() + "…"


def _render_forward_targets(
    members: list[dict[str, Any]], *, compact: bool = False
) -> str:
    targets = [
        member
        for member in members
        if member.get("profile_id") not in {None, "", COORDINATOR_PROFILE_ID, USER_PROFILE_ID}
    ]
    if not targets:
        return "- 当前没有可转发的 active 业务角色。"
    lines: list[str] = []
    for member in targets:
        profile_id = _text(member.get("profile_id"))
        display_name = _text(member.get("display_name"), profile_id)
        role_in_group = _text(member.get("role_in_group"), "成员")
        role = _text(member.get("role"), "未标注")
        capabilities = member.get("capabilities") or []
        capabilities_text = (
            ", ".join(str(item) for item in capabilities) if capabilities else "未标注"
        )
        brief = _text(member.get("collaboration_brief"), "无补充描述")
        if compact:
            brief = _truncate(brief, COORDINATOR_MEMBER_ANCHOR_MAX_CHARS)
        lines.append(
            f"- `{profile_id}` — {display_name}；组内职责：{role_in_group}；"
            f"角色类型：{role}；能力：{capabilities_text}；说明：{brief}"
        )
    return "\n".join(lines)


def _render_conversation_history(
    history: list[dict[str, Any]], members: list[dict[str, Any]]
) -> str:
    if not history:
        return "无。"
    lines: list[str] = []
    for item in history:
        sender = _member_label(item.get("logical_from_id"), members)
        receiver = _member_label(item.get("logical_to_id"), members)
        kind = _text(item.get("kind"), "消息")
        content = _text(item.get("content"), "")
        lines.append(f"- {kind}：{sender} → {receiver}：{content}")
    return "\n".join(lines)


def build_wake_prompt(
    request: WakeRequest,
    run: AgentRun,
    snapshot: ContextSnapshot,
    *,
    include_recovery_context: bool = True,
) -> str:
    del request  # Request identity is intentionally hidden from the LLM-visible work card.
    envelope = json.loads(snapshot.content_json)
    task = envelope.get("task") or {}
    inbound = envelope.get("inbound_message") or {}
    collaboration = envelope.get("collaboration") or {}
    members = collaboration.get("members", [])
    is_coordinator = run.agent_profile_id == COORDINATOR_PROFILE_ID

    sender = _member_label(inbound.get("logical_from_id"), members)
    receiver = _member_label(inbound.get("logical_to_id"), members)
    message_kind = _text(inbound.get("kind"), "消息")
    message_content = _text(inbound.get("content"), "")

    sections = [
        WAKE_PROMPT_HEADER.rstrip(),
        "## 任务",
        f"- 标题：{_text(task.get('title'))}",
    ]
    if task.get("description"):
        description = _text(task.get("description"))
        if not include_recovery_context:
            description = _truncate(description, COORDINATOR_TASK_ANCHOR_MAX_CHARS)
        sections.append(f"- 描述：{description}")

    sections.extend(
        [
            "",
            "## 本轮目标",
            _text(envelope.get("objective")),
            "",
            "## 收到的业务消息",
            f"- 类型：{message_kind}",
            f"- 逻辑发送者：{sender}",
            f"- 逻辑接收者：{receiver}",
            "- 内容：",
            _quote_block(message_content),
        ]
    )

    if is_coordinator:
        sections.extend(
            [
                "",
                "## 可路由角色目录",
                "`target_profile_id` 只能从下列 active 角色中选择：",
                _render_forward_targets(members, compact=not include_recovery_context),
            ]
        )
        if include_recovery_context:
            sections.extend(
                [
                    "",
                    "## 路由动作说明",
                    f"- reply：{COORDINATOR_ROUTING_OPTIONS_HELP['reply']}",
                    f"- ask_user：{COORDINATOR_ROUTING_OPTIONS_HELP['ask_user']}",
                    "- forward：转发给上方某一个 registered profile_id。",
                    "- complete_task：当前任务已完成或本轮没有合法下一步。",
                    "- pause_task：需要外部处理，暂时停止自动调度。",
                    "",
                    "## Session 恢复上下文",
                    _render_conversation_history(
                        envelope.get("conversation_history", []), members
                    ),
                ]
            )
        sections.extend(
            [
                "",
                "## 提交要求",
                COORDINATOR_RESPONSE_CONTRACT,
            ]
        )
    else:
        sections.extend(
            [
                "",
                "## 协作边界",
                "只完成本轮目标并把完整业务结果交回 Coordinator。不要决定下一位角色，不要转发消息，不要填写 routing_proposal 或 routing_hint。",
                "",
                "## 提交要求",
                WORKER_RESPONSE_CONTRACT,
            ]
        )

    return "\n".join(sections) + WAKE_PROMPT_FOOTER


__all__ = [
    "build_protocol_repair_prompt",
    "build_system_instruction",
    "build_wake_prompt",
]
