# Agents (lifecycle + role inheritance)

> 角色人设 / system prompt 模板见 [`PROMPTS.md`](PROMPTS.md)。
> Provider / session 持久化见 [`BACKENDS.md`](BACKENDS.md)。

## 1. 类继承树

```mermaid
classDiagram
    class Agent {
        +profile: AgentProfile
        +ctx: AgentContext
        +runtime: AgentRuntimeService
        +loader: PromptLoader
        +_write_event
        +_repo_getter
        +start(cwd, task_id)
        +wake_with(prompt, snapshot, stage, trigger)
        +shutdown()
        +interrupt()
        +_emit(ev: RuntimeEvent)
    }

    class CoordinatorAgent {
        +bootstrap(cwd)
        +start_aligning_phase(task)
    }

    class WriterAgent {
        +start_wi(wi_id, title, description)
        +revise_from_review(comments, ...)
    }

    class ReviewerAgent {
        +review_commit(commit, writer_session_id, ...)
        -shutdown() no-op*
        -interrupt() no-op*
    }

    class ArchitectAgent {
        +plan(task_id, ..., available_writers)
    }

    Agent <|-- CoordinatorAgent
    Agent <|-- WriterAgent
    Agent <|-- ReviewerAgent
    Agent <|-- ArchitectAgent
```

`AgentManager._make_agent`（`agents/manager.py:62-72`）按 `profile.id` / `profile.role` 分派：

| 条件 | 类 |
|------|----|
| `profile.id == "coordinator"` | `CoordinatorAgent` |
| `profile.role == "writer"` | `WriterAgent` |
| `profile.role == "reviewer"` | `ReviewerAgent` |
| `profile.role in ("planner", "facilitator")` | `ArchitectAgent` |
| 其他（含 `custom`） | `Agent` (基类) |

## 2. AgentContext 字段

```python
@dataclass
class AgentContext:
    profile: AgentProfile
    session: ProviderSessionRef | None = None   # 由 Agent.start 设置；Reviewer 临时借用
    is_streaming: bool = False                  # wake_with 内部 toggle
    current_text: str = ""                      # 当前 wake 的累积 text
    task_id: str | None = None                  # 当前 wake 关联的 task
    work_item_id: str | None = None             # 当前 wake 关联的 WI
    current_work_item_id: str | None = None
    pending_messages: list[dict] = []
    last_active_at: str                         # UTC ISO
    system_prompt: str = ""                     # 启动时一次性注入的内容（不再重发）
```

字段使用约束：

| 字段 | 谁能写 | 谁读 |
|------|--------|------|
| `session` | `Agent.start` / `ReviewerAgent.review_commit` | `Agent.shutdown`, `Agent.interrupt`, `Agent._emit` |
| `is_streaming` | `Agent.wake_with` (`try/finally`) | `MessageRouter._any_agent_busy` |
| `task_id` / `work_item_id` | `Agent.wake_with` | `Agent._emit` 写消息时用 |
| `current_text` | `Agent._emit` (`text_delta` 累积) | `Agent._emit` (`completed/failed` flush) |
| `system_prompt` | `Agent.start` | （目前不读，仅 debug）|

## 3. Agent.start 流程（v0.4 task-bound）

```mermaid
sequenceDiagram
    autonumber
    participant Caller
    participant Agent
    participant Runtime
    participant Provider
    participant DB

    Caller->>Agent: start(cwd=..., task_id=...)
    Agent->>Agent: validate task_id not empty
    Agent->>Agent: validate cwd is dir (Path(cwd).is_dir())
    
    Agent->>Agent: role_sp = profile.system_prompt.strip()
    Agent->>Agent: bootstrap = "## Role 人设...{role_sp}\n---\n## Session 启动上下文..."
    
    Agent->>Runtime: open_session(SessionCreateRequest(<br/>profile_id, cwd, task_id,<br/>system_instruction=bootstrap,<br/>permission_policy,<br/>provider_options))
    
    Runtime->>DB: SELECT active session for (profile, task)
    alt found
        Runtime->>Provider: restore_session(ref)
        Provider-->>Runtime: ref
    else not found
        Runtime->>Provider: create_session(request)
        Provider-->>Runtime: ref
        Runtime->>DB: AgentRepo.upsert_session (in same txn)
    end
    Runtime-->>Agent: (ref, resumed)
    
    Agent->>Agent: ctx.session = ref
    Agent-->>Caller: log "started, session={id[:8]}"
```

关键不变量：

- **`task_id` 必填**（v0.4 起）：每次 `start` 必须传 — 每个 task 一个独立 session
- **`cwd` 必须是目录**（v0.4.3 修复）：`Path(cwd).is_dir()` 校验，文件路径直接 `RuntimeError`
- **`system_instruction` 在 SDK `system_prompt` 里一次性注入**：`Agent.wake_with` 不重发（避免污染消息历史）

## 4. Agent.wake_with 流程

```python
async def wake_with(self, prompt_addition, snapshot, stage="executing", trigger="mentioned"):
    if self.ctx.session is None:
        return                                  # 没 session → 静默（router 会在 _wake_agent 里 lazy-start）

    if self.ctx.is_streaming:
        await self._cancel_if_supported()      # 尝试打断上一轮
        await asyncio.sleep(0.1)

    self.ctx.task_id = snapshot.task_id or None
    self.ctx.work_item_id = snapshot.work_item_id or None
    self.ctx.current_text = ""

    full_prompt = await self.loader.build_context_only(
        stage=stage, snapshot=snapshot, trigger=trigger,
    )
    full_prompt += "\n\n---\n\n## 唤醒触发\n\n" + prompt_addition + "\n"

    self.ctx.is_streaming = True
    try:
        async for ev in self.runtime.run_turn(
            self.ctx.session, TurnRequest(prompt=full_prompt, ...),
        ):
            await self._emit(ev)
    finally:
        self.ctx.is_streaming = False
        self.ctx.last_active_at = now_iso()
```

**`_emit` 状态机**（`agents/base.py:208-307`）：

```mermaid
stateDiagram-v2
    [*] --> Receiving: wake_with starts
    Receiving --> Accumulating: text_delta<br/>ctx.current_text += data
    Accumulating --> Receiving: more events
    
    Receiving --> EmittingStream: thinking_delta / tool_started /<br/>tool_finished / usage<br/>broadcast agent_stream
    EmittingStream --> Receiving
    
    Receiving --> Flushing: completed / failed
    Flushing --> WritingDB: full text → MessageRepo.create<br/>broadcast message_created
    WritingDB --> BroadcastingCost: cost_update
    BroadcastingCost --> [*]
```

## 5. ReviewerAgent 特殊契约

`ReviewerAgent.review_commit` **借** writer 的 session（`external_id` 已知）：

```python
writer_session = await self.runtime.restore_external_session(
    external_id=writer_session_id,
    profile_id="",                       # 不冒充任何 profile 当 owner
    cwd=workspace,
)
self.ctx.session = writer_session        # 让 _emit 能拿到非空 session_id
self.ctx.task_id = task_id
self.ctx.work_item_id = work_item_id
self.ctx.is_streaming = True
try:
    async for ev in self.runtime.run_turn(writer_session, ...):
        await self._emit(ev)
finally:
    self.ctx.is_streaming = False
    self.ctx.session = None               # 借的 session 归还给 runtime / writer
```

**`shutdown` / `interrupt` 覆写为 no-op**（v0.4.3 修复）：

```python
async def shutdown(self) -> None:
    return    # 不要关借来的 writer session
async def interrupt(self) -> None:
    return    # 不要打断 writer 的 stream
```

→ 改 Reviewer 时要保留这两个覆写。

## 6. 加新角色

### 6.1 纯 prompt 差异（推荐）

不需要新 class — 加 `AgentProfile`（role=custom）+ system_prompt 即可：

```bash
POST /api/agents/profiles
{
  "id": "frontend-reviewer",
  "display_name": "前端审查员",
  "role": "custom",
  "system_prompt": "你专门审查前端代码 ...",
  "git_user_name": "Frontend Reviewer",
  "git_user_email": "agent@local",
  "capabilities": ["react", "css"]
}
```

→ 自动通过基类 `Agent` 行为工作。

### 6.2 自定义行为（要 new class）

如果角色有特定方法（如 `WriterAgent.start_wi`），新建 `agents/<role>.py`：

```python
from agent_panel.agents.base import Agent

class MyRoleAgent(Agent):
    async def my_custom_method(self, ...):
        prompt = await self.loader.build_context_only(stage="...", snapshot=..., trigger="...")
        await self.wake_with(prompt_addition=..., snapshot=...)
```

然后在 `agents/manager.py:_make_agent` 加分支：

```python
if profile.role == "my-role":
    return MyRoleAgent(profile=profile, runtime=runtime, prompt_loader=self.loader)
```

### 6.3 加 role prompt 模板

放 `prompts/templates/roles/<role_id>.md` + 在 `prompts/seed.py:SOFTWARE_DEV_MEMBERS` 注册。

详见 [`PROMPTS.md`](PROMPTS.md)。

## 7. 改动 checklist

- [ ] 新 agent 类继承 `Agent`，override `wake_with` / 自定义方法
- [ ] 新 role 在 `agents/manager.py:_make_agent` 加分支（或用 `role=custom` 不改代码）
- [ ] 如果新 role 借别人的 session：override `shutdown` / `interrupt` 为 no-op（参照 `ReviewerAgent`）
- [ ] `Agent.start` 不需要改（除非有特殊 system_prompt 注入逻辑）
- [ ] `_emit` 不需要改（除非新事件类型；记得加到 RuntimeEventType + 各 provider 的 run_turn）
- [ ] 跑 `pytest backend/tests/test_provider_runtime.py`

## 8. 不要做的事

| ❌ | 后果 |
|---|------|
| 在 agent 类里直接 `import sqlite3` / 用 `panel.db` | 绕过 repo 层，破坏 ORM 抽象 |
| 在 agent 类里调 `MessageRouter.dispatch` 触发消息 | 循环依赖（agent → orchestration → agent） |
| 在 `wake_with` 里 `await` 长时间阻塞 I/O | stream 转发卡住 |
| 在 `_emit` 里 `await session.commit()` 同步落消息 | stream 延迟；当前是 fire-and-forget `create_task` |
| Reviewer 不 override shutdown/interrupt | 误关 writer session（v0.4.3 修过）|