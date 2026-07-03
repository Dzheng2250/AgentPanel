"""Agent 实现。

详见 docs/ARCHITECTURE.md §11.5 和 PROMPT_FRAMEWORK.md §3。
"""

from .base import Agent, AgentContext
from .coordinator import CoordinatorAgent
from .writer import WriterAgent
from .reviewer import ReviewerAgent
from .architect import ArchitectAgent
from .manager import AgentManager

__all__ = [
    "Agent",
    "AgentContext",
    "CoordinatorAgent",
    "WriterAgent",
    "ReviewerAgent",
    "ArchitectAgent",
    "AgentManager",
]