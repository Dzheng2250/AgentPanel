"""Prompt 模板加载器。

四层 prompt 组装：role baseline + stage + snapshot + action trigger。
详见 docs/PROMPT_FRAMEWORK.md §1。
"""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agent_panel.db.models import AgentProfile, PromptVersion
from agent_panel.db.session import SessionLocal

log = logging.getLogger(__name__)


@dataclass
class SnapshotContext:
    """组装 prompt 时注入的上下文快照。"""

    task_id: str
    task_title: str
    task_description: str
    workspace_path: str

    work_item_id: str | None = None
    work_item_title: str | None = None
    work_item_description: str | None = None
    work_item_status: str | None = None

    # 最近 N 条消息（已格式化为 markdown）
    recent_messages: list[dict[str, Any]] | None = None

    # 触发原因（@mention / new_commit / 等）
    trigger_reason: str | None = None
    trigger_message: dict[str, Any] | None = None  # 触发消息原文

    # 自由变量
    extra: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        base = {
            "task_id": self.task_id,
            "task_title": self.task_title,
            "task_description": self.task_description,
            "workspace_path": self.workspace_path,
            "work_item_id": self.work_item_id or "",
            "work_item_title": self.work_item_title or "",
            "work_item_description": self.work_item_description or "",
            "work_item_status": self.work_item_status or "",
            "recent_messages": self._format_recent(),
            "trigger_reason": self.trigger_reason or "",
            "trigger_message": self.trigger_message or {},
            "trigger_message_content": (self.trigger_message or {}).get("content", ""),
            "author": (self.trigger_message or {}).get("author_id", ""),
        }
        if self.extra:
            base.update(self.extra)
        return base

    def _format_recent(self) -> str:
        if not self.recent_messages:
            return "（无）"
        lines = []
        for m in self.recent_messages[-10:]:
            author = m.get("author_id", "?")
            type_ = m.get("type", "text")
            content = m.get("content", "")[:200]
            lines.append(f"- [{author} / {type_}] {content}")
        return "\n".join(lines)


class PromptLoader:
    """从 disk + DB 加载 prompt 模板。"""

    def __init__(self, templates_dir: Path):
        self.dir = templates_dir
        self._file_cache: dict[str, str] = {}
        self._db_cache: dict[str, str] = {}  # template_path -> content_hash

    # ---------- 磁盘文件（triggers / stages / outputs / fragments）----------

    def load_file(self, rel_path: str) -> str:
        """加载模板文件（带缓存）。"""
        if rel_path in self._file_cache:
            return self._file_cache[rel_path]
        full = self.dir / rel_path
        if not full.exists():
            log.warning(f"Template file missing: {full}")
            return f"<!-- TODO: {rel_path} not found -->"
        content = full.read_text(encoding="utf-8")
        self._file_cache[rel_path] = content
        return content

    def invalidate_file_cache(self, rel_path: str | None = None) -> None:
        """清除文件缓存（dev hot-reload 用）。None = 全清。"""
        if rel_path is None:
            self._file_cache.clear()
        else:
            self._file_cache.pop(rel_path, None)

    # ---------- DB 内容（role system prompts）----------

    async def load_role_prompt(self, profile_id: str) -> str:
        """从 agent_profiles.system_prompt 字段读。"""
        async with SessionLocal() as session:
            p = await session.get(AgentProfile, profile_id)
            return p.system_prompt if p else ""

    # ---------- 组装完整 prompt ----------

    async def build(
        self,
        *,
        profile_id: str,
        stage: str,
        snapshot: SnapshotContext,
        trigger: str,
    ) -> str:
        """组装四层 prompt（含 role baseline）。

        ⚠️  这个方法会在 user message 里拼 role system_prompt。
        后端 wake_with() 应该用 build_context_only()，因为 role 的
        system_prompt 已在 session 启动时通过 preset+append 注入到
        SDK system_prompt 里，重复发会污染消息历史。
        """
        parts = [
            await self.load_role_prompt(profile_id),
            self._render(self.load_file(f"stages/{stage}.md"), snapshot.to_dict()),
            self._render_snapshot(snapshot),
            self._render(self.load_file(f"triggers/{trigger}.md"), snapshot.to_dict()),
        ]
        return "\n\n---\n\n".join(p for p in parts if p.strip())

    async def build_context_only(
        self,
        *,
        stage: str,
        snapshot: SnapshotContext,
        trigger: str,
    ) -> str:
        """组装不含 role baseline 的 prompt（仅 stage + snapshot + trigger）。

        用于 wake_with() —— role 的 system_prompt 已在 session 启动时
        注入到 SDK system_prompt 里，这里只发当轮任务上下文。
        """
        parts = [
            self._render(self.load_file(f"stages/{stage}.md"), snapshot.to_dict()),
            self._render_snapshot(snapshot),
            self._render(self.load_file(f"triggers/{trigger}.md"), snapshot.to_dict()),
        ]
        return "\n\n---\n\n".join(p for p in parts if p.strip())

    def _render_snapshot(self, snapshot: SnapshotContext) -> str:
        d = snapshot.to_dict()
        return (
            "# 上下文快照\n\n"
            f"- 任务: {d['task_title']} ({d['task_id'][:8]})\n"
            f"- 任务描述: {d['task_description']}\n"
            f"- 工作路径: {d['workspace_path']}\n"
            f"- Work Item: {d['work_item_title']} ({d['work_item_id'][:8]})\n"
            f"  - 状态: {d['work_item_status']}\n"
            f"  - 描述: {d['work_item_description']}\n"
            f"\n## 最近消息\n\n{d['recent_messages']}\n"
        )

    def _render(self, template: str, vars: dict[str, Any]) -> str:
        """简单 {{var}} 占位符替换。"""
        out = template
        for k, v in vars.items():
            out = out.replace("{{" + k + "}}", str(v))
        unresolved = sorted(set(re.findall(r"\{\{[A-Za-z_][A-Za-z0-9_]*\}\}", out)))
        if unresolved:
            raise ValueError(f"Unresolved prompt placeholders: {', '.join(unresolved)}")
        return out

    # ---------- 版本追踪（用于 reload 提示）----------

    async def track_version(self, template_path: str, content: str) -> bool:
        """记录/检查版本。如果内容变了 → reload 提示。返回是否变化。"""
        new_hash = hashlib.sha256(content.encode()).hexdigest()[:16]
        async with SessionLocal() as session:
            existing = await session.get(PromptVersion, template_path)
            if existing is None:
                session.add(
                    PromptVersion(
                        template_path=template_path,
                        content_hash=new_hash,
                        content=content,
                        version=1,
                    )
                )
                await session.commit()
                return True
            if existing.content_hash != new_hash:
                existing.content_hash = new_hash
                existing.content = content
                existing.version += 1
                await session.commit()
                self.invalidate_file_cache(template_path)
                log.warning(f"Template {template_path} changed, version={existing.version}")
                return True
            return False
