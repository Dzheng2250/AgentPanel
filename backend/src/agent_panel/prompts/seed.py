"""启动 seed：内置 agent profiles + groups + software-dev 默认成员。"""

from __future__ import annotations

import logging
from pathlib import Path

from agent_panel.db.repo import AgentRepo, GroupRepo
from agent_panel.db.session import SessionLocal
from agent_panel.prompts.loader import PromptLoader

log = logging.getLogger(__name__)

TEMPLATES_DIR = Path(__file__).parent / "templates"


# ============================================================
# 12 个内置 agent profile 定义
# ============================================================
# 系统级（不在任何组里）
SYSTEM_PROFILES = [
    {
        "id": "user",
        "display_name": "你",
        "role": "user",
        "backend": "null",  # 不走 LLM
        "git_user_name": "you",
        "git_user_email": "you@local",
        "is_builtin": True,
        "avatar_emoji": "🧑",
        "color": "#94a3b8",
        "system_prompt": "（用户无 system prompt）",
    },
    {
        "id": "coordinator",
        "display_name": "协调者",
        "role": "facilitator",
        "git_user_name": "Coordinator",
        "git_user_email": "claude@anthropic.com",
        "is_builtin": True,
        "avatar_emoji": "🎯",
        "color": "#f59e0b",
        "system_prompt_file": "coordinator.md",
    },
]

# software-dev 组成员（10 个）
SOFTWARE_DEV_MEMBERS = [
    {
        "id": "architect",
        "display_name": "架构师",
        "role": "planner",
        "git_user_name": "Architect",
        "git_user_email": "claude@anthropic.com",
        "is_builtin": True,
        "avatar_emoji": "🏛️",
        "color": "#8b5cf6",
        "system_prompt_file": "architect.md",
        "capabilities": ["system-design", "tech-selection", "task-decomposition"],
        "role_in_group": "lead",
    },
    {
        "id": "product-owner",
        "display_name": "产品",
        "role": "planner",
        "git_user_name": "Product Owner",
        "git_user_email": "claude@anthropic.com",
        "is_builtin": True,
        "avatar_emoji": "📋",
        "color": "#ec4899",
        "system_prompt_file": "product-owner.md",
        "capabilities": ["requirements", "acceptance-criteria"],
        "role_in_group": "member",
    },
    {
        "id": "backend-impl",
        "display_name": "后端实现",
        "role": "writer",
        "git_user_name": "Backend Implementer (writer)",
        "git_user_email": "claude@anthropic.com",
        "is_builtin": True,
        "avatar_emoji": "⚙️",
        "color": "#3b82f6",
        "system_prompt_file": "backend-impl.md",
        "capabilities": ["python", "fastapi", "sqlalchemy", "rest-api"],
        "role_in_group": "member",
    },
    {
        "id": "frontend-impl",
        "display_name": "前端实现",
        "role": "writer",
        "git_user_name": "Frontend Implementer (writer)",
        "git_user_email": "claude@anthropic.com",
        "is_builtin": True,
        "avatar_emoji": "🎨",
        "color": "#10b981",
        "system_prompt_file": "frontend-impl.md",
        "capabilities": ["react", "typescript", "vite", "tailwind"],
        "role_in_group": "member",
    },
    {
        "id": "data-impl",
        "display_name": "数据实现",
        "role": "writer",
        "git_user_name": "Data Implementer (writer)",
        "git_user_email": "claude@anthropic.com",
        "is_builtin": True,
        "avatar_emoji": "🗄️",
        "color": "#0ea5e9",
        "system_prompt_file": "data-impl.md",
        "capabilities": ["sql", "sqlalchemy", "alembic", "database-design"],
        "role_in_group": "member",
    },
    {
        "id": "devops-impl",
        "display_name": "DevOps 实现",
        "role": "writer",
        "git_user_name": "DevOps Implementer (writer)",
        "git_user_email": "claude@anthropic.com",
        "is_builtin": True,
        "avatar_emoji": "🔧",
        "color": "#f97316",
        "system_prompt_file": "devops-impl.md",
        "capabilities": ["ci-cd", "docker", "bash-scripting"],
        "role_in_group": "member",
    },
    {
        "id": "code-reviewer",
        "display_name": "代码审查",
        "role": "reviewer",
        "git_user_name": "Code Reviewer",
        "git_user_email": "claude@anthropic.com",
        "is_builtin": True,
        "avatar_emoji": "🔍",
        "color": "#06b6d4",
        "system_prompt_file": "code-reviewer.md",
        "capabilities": ["code-quality", "readability", "complexity"],
        "role_in_group": "specialist",
    },
    {
        "id": "security-reviewer",
        "display_name": "安全审查",
        "role": "reviewer",
        "git_user_name": "Security Reviewer",
        "git_user_email": "claude@anthropic.com",
        "is_builtin": True,
        "avatar_emoji": "🛡️",
        "color": "#dc2626",
        "system_prompt_file": "security-reviewer.md",
        "capabilities": ["security", "owasp-top-10", "secret-detection"],
        "role_in_group": "specialist",
    },
    {
        "id": "test-reviewer",
        "display_name": "测试审查",
        "role": "reviewer",
        "git_user_name": "Test Reviewer",
        "git_user_email": "claude@anthropic.com",
        "is_builtin": True,
        "avatar_emoji": "🧪",
        "color": "#7c3aed",
        "system_prompt_file": "test-reviewer.md",
        "capabilities": ["testing", "coverage", "edge-cases"],
        "role_in_group": "specialist",
    },
    {
        "id": "docs-reviewer",
        "display_name": "文档审查",
        "role": "reviewer",
        "git_user_name": "Docs Reviewer",
        "git_user_email": "claude@anthropic.com",
        "is_builtin": True,
        "avatar_emoji": "📚",
        "color": "#a855f7",
        "system_prompt_file": "docs-reviewer.md",
        "capabilities": ["docs", "comments", "api-documentation"],
        "role_in_group": "specialist",
    },
]


async def seed_all() -> dict[str, int]:
    """Seed built-in profiles + groups. Idempotent."""
    loader = PromptLoader(TEMPLATES_DIR)
    counts = {"profiles": 0, "groups": 0, "memberships": 0}

    async with SessionLocal() as session:
        ar = AgentRepo(session)
        gr = GroupRepo(session)

        # 1. 系统级 profiles (user, coordinator)
        for profile in SYSTEM_PROFILES:
            sp = ""
            if "system_prompt_file" in profile:
                sp = loader.load_file(f"roles/{profile['system_prompt_file']}")
            else:
                sp = profile.get("system_prompt", "")
            await ar.upsert_profile(
                id=profile["id"],
                display_name=profile["display_name"],
                role=profile["role"],
                backend=profile.get("backend", "claude-code"),
                capabilities=profile.get("capabilities", []),
                git_user_name=profile["git_user_name"],
                git_user_email=profile["git_user_email"],
                system_prompt=sp,
                is_builtin=profile.get("is_builtin", True),
                avatar_emoji=profile.get("avatar_emoji"),
                color=profile.get("color"),
            )
            counts["profiles"] += 1

        # 2. software-dev 组
        await gr.upsert_group(
            id="software-dev",
            name="软件开发组",
            description="完整软件交付流程：规划、写代码、写测试、做审查",
            scenario="software-development",
            icon="🛠️",
            is_builtin=True,
        )
        counts["groups"] += 1

        # 3. software-dev 组内的 profiles + 成员关系
        for member in SOFTWARE_DEV_MEMBERS:
            sp = loader.load_file(f"roles/{member['system_prompt_file']}")
            await ar.upsert_profile(
                id=member["id"],
                display_name=member["display_name"],
                role=member["role"],
                capabilities=member.get("capabilities", []),
                git_user_name=member["git_user_name"],
                git_user_email=member["git_user_email"],
                system_prompt=sp,
                is_builtin=member.get("is_builtin", True),
                avatar_emoji=member.get("avatar_emoji"),
                color=member.get("color"),
            )
            counts["profiles"] += 1
            await gr.add_member(
                group_id="software-dev",
                agent_profile_id=member["id"],
                role_in_group=member.get("role_in_group", "member"),
            )
            counts["memberships"] += 1

        # 4. minimal-test 组 — 最小可用测试组（user + 一个助手 agent）
        # 不再是 built-in —— 用户可以自由创建/删除自己的测试组
        existing_minimal = await gr.get("minimal-test")
        if existing_minimal is None or existing_minimal.is_builtin:
            await gr.upsert_group(
                id="minimal-test",
                name="最小测试组",
                description="最小可用组：user + assistant，方便快速验证流程",
                scenario="testing",
                icon="🧪",
                is_builtin=False,
            )
            counts["groups"] += 1
        # assistant profile (幂等)
        await ar.upsert_profile(
            id="assistant",
            display_name="助手",
            role="custom",
            capabilities=["general"],
            git_user_name="Assistant",
            git_user_email="claude@anthropic.com",
            system_prompt=(
                "你是一个简洁、协作意识强的通用助手。"
                "你会回应用户的 @ 消息，必要时使用 Read/Glob/Grep/Edit/Write 工具协助。"
                "默认用中文回复，保持简短。"
            ),
            is_builtin=False,
            avatar_emoji="🤝",
            color="#0ea5e9",
        )
        counts["profiles"] += 1

        async def _ensure_member(gid: str, aid: str) -> None:
            ms = await gr.get_members(gid)
            if not any(m.agent_profile_id == aid for m, _ in ms):
                await gr.add_member(group_id=gid, agent_profile_id=aid)
                counts["memberships"] += 1

        await _ensure_member("minimal-test", "user")
        await _ensure_member("minimal-test", "assistant")

        await session.commit()
        log.info(f"Seeded: {counts}")

    return counts