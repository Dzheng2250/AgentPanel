# Prompt Template System

> 用户面向的 prompt 设计框架见 [`../../docs/PROMPT_FRAMEWORK.md`](../../docs/PROMPT_FRAMEWORK.md)。
> 本文讲**开发者侧**：模板怎么加载、SnapshotContext 怎么填、变量怎么替换。

## 1. 模板文件目录

```
prompts/templates/
├── roles/       # 11 个 — 每个 built-in agent role 一个 system prompt
├── stages/      # 5 个  — 当前所处阶段（aligning/planned/executing/reviewing/summarizing）
├── triggers/    # 5 个  — 为什么被唤醒（mentioned / new_commit / user_intervention / idle_reminder / quorum_reached）
├── outputs/     # 4 个  — 期望输出格式（plan / commit / decision / summary）
└── fragments/   # 2 个  — 可复用片段（git_workflow / handoff_protocol）
```

**变量占位符**：`{{var_name}}`，由 `PromptLoader._render` 简单字符串替换。

## 2. PromptLoader API

```python
class PromptLoader:
    def __init__(self, templates_dir: Path):
        self.dir = templates_dir
        self._file_cache: dict[str, str] = {}
        self._db_cache: dict[str, str] = {}  # 用于 prompt_versions

    def load_file(self, rel_path: str) -> str:
        """加载模板文件（带内存缓存）。"""

    async def load_role_prompt(self, profile_id: str) -> str:
        """从 agent_profiles.system_prompt 字段读（DB）。"""

    async def build(
        self, *, profile_id: str, stage: str, snapshot: SnapshotContext, trigger: str,
    ) -> str:
        """**包含** role baseline 的完整 prompt（4 段拼装）。
        ⚠️ Agent.wake_with 不调这个，因为它会把 role baseline 重复塞 user message。
        启动时已经通过 SDK system_prompt 注入了。
        """

    async def build_context_only(
        self, *, stage: str, snapshot: SnapshotContext, trigger: str,
    ) -> str:
        """**不**含 role baseline 的 prompt（仅 stage + snapshot + trigger）。
        Agent.wake_with 走这个，避免污染消息历史。
        """
```

## 3. SnapshotContext

```python
@dataclass
class SnapshotContext:
    task_id: str
    task_title: str
    task_description: str
    workspace_path: str
    work_item_id: str | None = None
    work_item_title: str | None = None
    work_item_description: str | None = None
    work_item_status: str | None = None
    recent_messages: list[dict] | None = None    # （当前未填充）
    trigger_reason: str | None = None
    trigger_message: dict | None = None          # 触发消息原文
    extra: dict | None = None
```

`_render_snapshot()` 输出 markdown：

```
# 上下文快照

- 任务: <title> (<id前8>)
- 任务描述: <description>
- 工作路径: <workspace>
- Work Item: <title> (<id前8>)
  - 状态: <status>
  - 描述: <description>

## 最近消息

（无）  ← 当前未填充，Claude 自己从 session JSONL 读
```

## 4. Agent.wake_with 拼接顺序

```mermaid
flowchart LR
    A["stage.md<br/>stages/executing.md"] --> C["拼装结果"]
    B["_render_snapshot"] --> C
    D["trigger.md<br/>triggers/mentioned.md"] --> C
    E["## 唤醒触发<br/>[user/instruction] {content}"] --> C
    C --> P["full_prompt<br/>发给 Claude SDK"]
```

注意 `role_sp` 不在拼装里 — 它在 `Agent.start` 时通过 `SessionCreateRequest.system_instruction` 一次性注入到 SDK 的 `system_prompt`。

## 5. 加新角色 prompt

### 5.1 Built-in（修改源码）

1. 在 `prompts/templates/roles/<id>.md` 写角色 system prompt
2. 在 `prompts/seed.py:SOFTWARE_DEV_MEMBERS` 加一条：
   ```python
   {
       "id": "my-role",
       "display_name": "My Role",
       "role": "custom",                  # user | facilitator | planner | writer | reviewer | custom
       "git_user_name": "My Role",
       "git_user_email": "agent@local",
       "is_builtin": True,
       "avatar_emoji": "🆕",
       "color": "#aabbcc",
       "system_prompt_file": "my-role.md",
       "capabilities": ["tag1"],
       "role_in_group": "member",          # lead | member | specialist
   }
   ```
3. 启动时 `seed_all()` 幂等写入
4. 若行为需新方法（如 WriterAgent.start_wi），在 `agents/<id>.py` 继承 `Agent`
5. 在 `agents/manager.py:_make_agent` 加分支（或用 `role=custom` 不改）

### 5.2 用户自定义（运行时）

```bash
POST /api/agents/profiles
{
  "id": "data-scientist",
  "display_name": "数据科学",
  "role": "custom",
  "system_prompt": "你是数据科学 agent...",
  "git_user_name": "Data Scientist",
  "git_user_email": "agent@local",
  "capabilities": ["python", "pandas"]
}
```

→ 自动通过 `AgentManager._make_agent` 的 default 分支创建 `Agent` 基类实例。

## 6. 加新 stage / trigger / output 模板

```bash
# 新建文件
echo "# Replanning

当 coordinator 触发重新规划时...（自由写）
" > prompts/templates/stages/replanning.md

# 在 orchestrator 或 agent 里指定 stage="replanning"
```

无需注册 — `load_file` 按相对路径直接读。

## 7. 热重载

```python
# 模板文件改后手动清缓存
loader.invalidate_file_cache()                      # 全部
loader.invalidate_file_cache("stages/executing.md")  # 单个
```

**未来**：自动检测通过 `track_version`（已实现）+ `prompt_versions` 表（每次 hash 变化升 version）。

## 8. 变量替换注意事项

`_render(template, vars)` 是**简单字符串替换**，不是模板引擎：

- 不支持条件分支
- 不支持循环
- 不转义 HTML（虽然发给 LLM 不重要）

如果模板需要复杂逻辑，**写在 Python 调用方**，不要硬塞到 markdown 里。

## 9. 不要做的事

| ❌ | 后果 |
|---|------|
| 在 markdown 里 `{{role_sp}}` 占位但又不通过 `build()` 传 | 渲染出原始占位符 |
| 在 `Agent.wake_with` 里调 `build()`（带 role baseline）| role baseline 重复塞 user message |
| 把敏感信息（API key / 凭据）写进 prompt 模板 | 进 git 历史 = 泄漏 |
| 改模板文件忘了清缓存 | dev 看到旧 prompt |