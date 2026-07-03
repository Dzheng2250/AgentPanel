"""Quorum - 投票汇总策略。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class QuorumResult:
    reached: bool
    next_status: str       # "summarizing" | "writing" | "aborted"
    reason: str
    approve: int
    reject: int
    block: int


def evaluate_quorum(
    *,
    approve: int,
    reject: int,
    block: int,
    required: int = 2,
    veto_block: bool = True,
) -> QuorumResult:
    """根据 reviewer 投票决定下一步状态。

    规则:
    - block > 0  →  强制 abort (veto)
    - approve >= required AND reject == 0  →  summarizing
    - 否则  →  writing (回退给 writer)
    """
    if block > 0 and veto_block:
        return QuorumResult(False, "writing", "blocked_by_reviewer", approve, reject, block)

    if approve >= required and reject == 0:
        return QuorumResult(True, "summarizing", "approved", approve, reject, block)

    return QuorumResult(False, "writing", "need_more_approvals", approve, reject, block)