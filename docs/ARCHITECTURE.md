# Agent Panel — 架构设计文档

> 多本地 Agent 协作面板
>
> 单机 · 个人工具 · 本地优先
>
> **本文档已对齐 [`PROMPT_FRAMEWORK.md`](./PROMPT_FRAMEWORK.md)**，所有 agent 行为、对话、产出都由 Prompt 协议层驱动。

---

## 1. 一句话定位

打开浏览器 → 选工作路径 → 写下任务 → **跟 agent 群聊对齐需求** → **架构师拆任务** → **单个 writer 抢锁干活** → **多个 reviewer 评审投票** → **writer 写总结** → 下一个 → 直到任务完成。**任何阶段用户都能插话**。

---

## 2. 核心设计哲学

| 原则 | 含义 |
|---|---|
| **对话即协议** | 所有交互都是 `Message`（commit、评论、计划、总结、提问都是它的不同 type） |
| **角色越细越好** | 每个角色独立 agent instance（独立 session_id / 独立 git identity） |
| **用户是一等 agent** | 你不只是操作员，能在任意阶段发消息、@任何人、中断 |
| **@mention = 路由 + 唤醒** | 被 @ 的 agent 真的会收到新 prompt（不只是 UI 标记） |
| **Prompt 是模板不是字符串** | 四层结构（role/stage/snapshot/action），渲染确定性，可重放 |
| **多 SDK 兼容** | `AgentBackend` 抽象，每个 agent 可独立选 backend（v1 全 Claude） |

详细见 [`PROMPT_FRAMEWORK.md`](./PROMPT_FRAMEWORK.md)。

---

## 3. 系统架构图

```
┌──────────────────────────────────────────────────────────────┐
│                  浏览器面板 (React SPA)                       │
│  ┌──────────────────────────────────────────────────────┐   │
│  │ Task Dashboard / TaskDetail / AgentSidebar          │   │
│  │   时间线 · Agent 卡片 · @mention 输入 · 文件 diff   │   │
│  └──────────────────────────────────────────────────────┘   │
└────────┬──────────────────────────────────────────┬──────────┘
         │ REST /api/*                             │ WS /ws
         ▼                                          ▼
┌──────────────────────────────────────────────────────────────┐
│              FastAPI 后端 (单进程)                            │
│                                                              │
│  ┌────────────┐  ┌────────────┐  ┌────────────┐  ┌────────┐ │
│  │ REST API   │  │ WS Hub     │  │ AgentMgr   │  │ Loop   │ │
│  │ /tasks     │  │ /ws        │  │ lifecycle  │  │ phase  │ │
│  │ /messages  │  │ broadcast  │  │            │  │ trans  │ │
│  │ /groups    │  │            │  │            │  │        │ │
│  │ /agents    │  │            │  │            │  │        │ │
│  └────────────┘  └────────────┘  └────────────┘  └────────┘ │
│                                                              │
│  ┌────────────┐  ┌────────────┐  ┌────────────┐  ┌────────┐ │
│  │ MsgRouter  │  │ TriggerEng │  │ WriterLock │  │ Prompt │ │
│  │ @mention   │  │ 8 triggers │  │ heartbeat  │  │ Loader │ │
│  │ wake       │  │            │  │            │  │ hot-re │ │
│  └────────────┘  └────────────┘  └────────────┘  └────────┘ │
└────────┬─────────────────────────────────────────────────────┘
         │ spawn subprocess                    │
         ▼                                     ▼
┌────────────────────────────────────┐  ┌──────────────────────┐
│  Claude Code CLI (多个 session)     │  │ SQLite (WAL)         │
│  - coordinator (常驻)               │  │ data/panel.db        │
│  - architect                       │  │ - messages           │
│  - backend-impl / frontend-impl ... │  │ - tasks / work_items │
│  - code-reviewer / security-reviewer│  │ - agent_profiles     │
│  - custom-* (用户创建)             │  │ - agent_groups       │
│                                    │  │ - memberships        │
│  通过 AgentBackend 抽象，未来可换   │  │ - events (audit)     │
│  Codex / OpenCode                  │  └──────────────────────┘
└────────────────────────────────────┘
```

---

## 4. 进程模型

**单 FastAPI 进程** 跑全部后端逻辑。Agent session 是 CLI 子进程。

```
FastAPI main process (Python asyncio)
│
├── REST routes (uvicorn workers=1)
├── WebSocket hub
├── Event loop 上挂的常驻 task：
│   ├── coordinator_session_loop        (常驻)
│   ├── writer_lock_watchdog            (心跳检测)
│   ├── event_bus_consumer
│   └── cleanup_task                    (session 折叠 / log 滚动)
│
├── 当前活跃 agent 的 subprocess：
│   ├── claude.exe (coordinator)        ← 启动后常在
│   ├── claude.exe (writer for WI-N)    ← 0 或 1 个
│   ├── claude.exe (reviewer A)         ← 按需
│   ├── claude.exe (reviewer B)         ← 按需
│   └── claude.exe (architect)          ← 按需
│
└── SQLite (单文件，WAL 模式)
```

**关键约束**：
- 同一 session_id 同时只能被一个 `claude.exe` 持有（OS 文件锁）
- writer lock 在内存（asyncio.Lock），SQLite 只记审计字段
- 任何阶段用户的 @ 都会触发对应 agent 被唤醒（query 或 resume=）

---

## 5. 状态机

### 5.1 Task 状态

```
pending
  ↓ 用户创建 + 至少一个 WI 开始 aligning
in_progress
  ↓ 所有 WI done
done

任一时刻可 → aborted（用户 / coordinator 决定）
```

### 5.2 Work Item 状态（核心）

```
pending
  ↓ coordinator 开启 aligning（task 级）
aligning            ← 群聊对齐需求（task 级，可跨 WI）
  ↓ 共识达成，进入 planned
planned             ← architect 拆出具体 WI
  ↓ 任意 writer 抢锁
executing           ← writer 持有 lock，写代码
  ↓ writer commit + 释放锁
reviewing           ← 多个 reviewer 投票 + 评论
  ↓ quorum 通过
summarizing         ← writer 写阶段总结（强制）
  ↓ summary 完成
done                ← 下一个 WI 开始，或 task 结束

异常分支：
  → aborted    （用户/coordinator 主动终止）
  → replan     （architect 需重新拆解）
```

### 5.3 Message 状态

`Message` 没有状态字段，但有 type 区分语义：

| type | 含义 | 谁发 |
|---|---|---|
| `text` | 普通聊天 / 讨论 | 任何人 |
| `instruction` | 指令 / 修改需求（被 @ 必须响应） | user / coordinator |
| `clarification` | 提问 | 任何人 |
| `approval` | 审批 | user |
| `alignment` | 对齐共识记录 | coordinator |
| `plan` | architect 拆出的 WI 计划 | architect |
| `summary` | 阶段总结 | writer |
| `commit_ref` | 引用 git commit（附 diff） | writer |
| `decision` | reviewer 投票（approve/reject/block） | reviewer |
| `system` | 系统事件（阶段切换、lock 状态） | 系统 |

---

## 6. 三层 Agent 体系

详见 [PROMPT_FRAMEWORK.md §2](./PROMPT_FRAMEWORK.md#2-agent-三层体系)。

```
System Level（永远在）
├── user                  ← 你本人
└── coordinator           ← 跨场景 facilitator

Group Level（按业务场景分）
└── software-dev          ← 当前唯一内置组
    ├── architect (planner)
    ├── product-owner (planner)
    ├── backend-impl (writer)
    ├── frontend-impl (writer)
    ├── data-impl (writer)
    ├── devops-impl (writer)
    ├── code-reviewer (reviewer)
    ├── security-reviewer (reviewer)
    ├── test-reviewer (reviewer)
    └── docs-reviewer (reviewer)

Custom Agents
└── custom-* (用户创建，可加入任意组)
```

**创建任务** 时必须选 group，组里的 agents 才是候选人。architect 拆 WI 时从当前组里选 writer。

---

## 7. Writer Lock 设计

### 7.1 数据结构

```python
class WriterLock:
    """单实例；任意时刻最多一个 agent 持有。"""
    _lock: asyncio.Lock                # 内存互斥
    _current_holder_session_id: str | None
    _current_holder_role: str | None
    _current_work_item_id: str | None
    _acquired_at: datetime | None
    _heartbeat_at: datetime | None

    async def acquire(self, session_id, work_item_id, agent_role,
                      timeout: float = 5.0) -> LockToken: ...
    async def heartbeat(self, token: LockToken) -> None: ...
    async def release(self, token: LockToken, reason: str = "committed") -> None: ...
    async def force_release_if_stale(self, ttl_seconds: int = 300) -> bool: ...
```

### 7.2 心跳

- Writer 拿到 lock 后每 30s 调 `heartbeat()`
- Watchdog 任务每 60s 检查，超 5min 未更新 → 强制释放 + WI 标 `aborted`
- 心跳通过 SQLite + 内存双写，崩溃后可恢复

### 7.3 与 Session 文件锁的关系

- Writer 拿到 lock 后，**writer session_id 唯一对应一个 claude.exe 子进程**
- session 文件锁（OS 进程级）由 SDK 内部管理，我们不直接碰
- 释放 lock 时必须 `await client.disconnect()` 让 CLI 自然死亡，否则下次接手报 `Session ID already in use`

---

## 8. 消息路由（@mention 协议）

详见 [PROMPT_FRAMEWORK.md §9](./PROMPT_FRAMEWORK.md#9-消息路由mention-协议)。

```
Message 写入 DB
   ↓
WS 广播给所有在线客户端（前端显示）
   ↓
mentions 不空？
   ├─ 是 → 给每个被 @ 的 agent 发新 prompt（拼入 snapshot）
   │       ↓
   │       agent 当前在响应？
   │       ├─ 是 → interrupt() 然后 query 新 prompt
   │       └─ 否 → 直接 query
   │
   └─ 否 → coordinator 默认订阅（即使没 @ 它）
   ↓
events 表追加 record（可重放）
```

**用户插话不杀进程**（关键 UX）：用户发 message 默认不 interrupt 当前 agent；用户在 message body 加 `interrupt: true` 才会立刻停。

---

## 9. 阶段流转（一个 WI 的完整生命周期）

```
T0  WI 由 architect 拆出 (status=planned)
    Message(type=plan) 发出

T1  Writer 抢 lock
    POST /work_items/{id}/claim
    → status=executing
    → broadcast writer_changed
    → Writer SDK client.query(WI 描述)

T2  Writer 实时输出
    SDK AssistantMessage / StreamEvent
    → broadcast agent_stream
    → 前端打字机显示

T3  Writer 完成，提交 commit
    POST /work_items/{id}/commit
    body: { what, why, how, files_changed[], commit_sha, git_committed }
    → status=reviewing
    → release lock
    → Message(type=commit_ref, attachments=[diff])
    → 触发所有 reviewer + architect

T4  Reviewers 评审（并行）
    每个 reviewer:
      1. resume=writer_session_id
      2. 看 commit 内容 + diff
      3. 输出 Message(type=decision, content={verdict, text, severity})

T5  Quorum 汇总
    满足：
      - approve >= quorum
      - block == 0
      - request_changes 可配置是否阻塞（默认阻塞一次）
    → status=summarizing
    → 触发 writer 写总结

T6  Writer 写总结
    Message(type=summary)
    → status=done

T7  下一个 WI 重复 T1（或任务结束）
```

---

## 10. 模块划分

### 10.1 后端目录

```
backend/
├── pyproject.toml
├── README.md
├── data/                       # SQLite + log（gitignore）
│   └── panel.db
│
├── src/agent_panel/
│   ├── __init__.py
│   ├── main.py                  # FastAPI app + lifespan
│   ├── config.py                # pydantic-settings
│   │
│   ├── api/
│   │   ├── __init__.py
│   │   ├── tasks.py
│   │   ├── work_items.py
│   │   ├── messages.py          # 通用消息端点
│   │   ├── agents.py            # agent profiles
│   │   ├── groups.py            # groups + memberships
│   │   ├── commits.py           # git commits
│   │   ├── ws.py                # WebSocket
│   │   └── health.py
│   │
│   ├── core/
│   │   ├── writer_lock.py       # asyncio.Lock + heartbeat + token
│   │   ├── event_bus.py         # 进程内 pub/sub
│   │   ├── ws_hub.py            # ConnectionManager
│   │   ├── exceptions.py
│   │   └── logging.py           # structlog
│   │
│   ├── agents/
│   │   ├── base.py              # Agent 抽象基类
│   │   ├── manager.py           # AgentManager (lifecycle + register)
│   │   ├── coordinator.py       # 永远在线
│   │   ├── writer.py
│   │   ├── reviewer.py
│   │   ├── architect.py
│   │   ├── user_agent.py        # 不走 LLM
│   │   └── custom.py            # 用户自定义的运行时壳子
│   │
│   ├── backends/
│   │   ├── base.py              # AgentBackend Protocol
│   │   ├── claude_code.py       # ClaudeAgentSDK 实现
│   │   ├── codex.py             # stub（未来）
│   │   └── opencode.py          # stub（未来）
│   │
│   ├── prompts/
│   │   ├── loader.py            # PromptLoader + hot-reload
│   │   ├── seed.py              # 启动时把 templates/roles/*.md seed 进 DB
│   │   └── templates/
│   │       ├── roles/
│   │       ├── stages/
│   │       ├── triggers/
│   │       ├── outputs/
│   │       └── fragments/
│   │
│   ├── orchestration/
│   │   ├── loop.py              # 主状态机（per WI）
│   │   ├── router.py            # MessageRouter
│   │   ├── triggers.py          # TriggerEngine
│   │   ├── quorum.py            # 投票汇总策略
│   │   └── watchdog.py          # lock / 子进程 / idle 检测
│   │
│   ├── git_ops/
│   │   ├── identity.py          # 每个 agent 配置 git user.name/email
│   │   └── commit.py            # 检测改动 + 提交
│   │
│   └── db/
│       ├── models.py            # SQLAlchemy 2.x async
│       ├── session.py           # engine + WAL 配置
│       └── repo/                # Repository 模式
│           ├── task_repo.py
│           ├── work_item_repo.py
│           ├── message_repo.py
│           ├── agent_repo.py
│           ├── group_repo.py
│           └── event_repo.py
│
├── scripts/
│   ├── run_mvp.py               # CLI 端到端 demo
│   ├── seed_demo_task.py        # 塞一个示例任务进 DB
│   └── health_check.py
│
└── tests/
    ├── test_writer_lock.py
    ├── test_quorum.py
    ├── test_message_router.py
    ├── test_api.py
    └── fixtures/
```

### 10.2 前端目录

```
frontend/
├── package.json
├── vite.config.ts
├── tsconfig.json
├── tailwind.config.js
├── postcss.config.js
├── components.json              # shadcn 配置
├── index.html
│
├── src/
│   ├── main.tsx
│   ├── App.tsx
│   ├── routes.tsx
│   │
│   ├── pages/
│   │   ├── Dashboard.tsx
│   │   ├── TaskDetail.tsx
│   │   ├── GroupManager.tsx
│   │   └── Settings.tsx
│   │
│   ├── components/
│   │   ├── ui/                  # shadcn 组件（手复制）
│   │   ├── layout/
│   │   │   ├── Sidebar.tsx
│   │   │   ├── Header.tsx
│   │   │   └── AgentSidebar.tsx
│   │   ├── task/
│   │   │   ├── TaskCard.tsx
│   │   │   ├── TaskCreateForm.tsx
│   │   │   ├── WorkItemColumn.tsx
│   │   │   └── WorkItemCard.tsx
│   │   ├── timeline/
│   │   │   ├── MessageList.tsx
│   │   │   ├── MessageItem.tsx
│   │   │   ├── MessageComposer.tsx
│   │   │   ├── MentionAutocomplete.tsx
│   │   │   └── AttachmentList.tsx
│   │   ├── agent/
│   │   │   ├── AgentCard.tsx
│   │   │   ├── AgentAvatar.tsx
│   │   │   ├── RoleBadge.tsx
│   │   │   └── StreamingText.tsx
│   │   ├── git/
│   │   │   ├── CommitList.tsx
│   │   │   └── DiffViewer.tsx
│   │   └── status/
│   │       ├── HealthBadge.tsx
│   │       ├── CostDisplay.tsx
│   │       └── ProcessMonitor.tsx
│   │
│   ├── stores/
│   │   ├── useTaskStore.ts
│   │   ├── useMessageStore.ts
│   │   ├── useAgentStore.ts
│   │   └── useUiStore.ts
│   │
│   ├── hooks/
│   │   ├── useWebSocket.ts      # 自动重连
│   │   ├── useAgentStream.ts    # 流式批处理
│   │   ├── useMention.ts        # @ 自动补全
│   │   └── useApi.ts
│   │
│   ├── lib/
│   │   ├── api.ts               # REST client
│   │   ├── ws.ts                # WS client
│   │   ├── format.ts            # 时间、cost 格式化
│   │   └── types.ts             # 与后端共享
│   │
│   └── styles/
│       └── globals.css
│
└── public/
```

---

## 11. 关键子系统设计

### 11.1 Prompt Loader

```python
# agent_panel/prompts/loader.py
class PromptLoader:
    """四层 prompt 组装器。"""

    def __init__(self, templates_dir: Path, repo: PromptRepo):
        self.dir = templates_dir
        self.repo = repo      # DB-backed；模板文件做 seed
        self._file_cache: dict[str, str] = {}

    def load_file(self, rel_path: str) -> str:
        """从磁盘加载模板（带缓存，dev 时手动 invalidate）。"""
        if rel_path not in self._file_cache:
            full = self.dir / rel_path
            self._file_cache[rel_path] = full.read_text(encoding="utf-8")
        return self._file_cache[rel_path]

    def build(
        self,
        *,
        role_id: str,
        stage: str,
        snapshot: dict,
        trigger: str,
    ) -> str:
        parts = [
            self._role_baseline(role_id),       # 从 DB 读
            self.load_file(f"stages/{stage}.md"),
            self._render_snapshot(snapshot),
            self.load_file(f"triggers/{trigger}.md"),
        ]
        return "\n\n---\n\n".join(parts)

    def invalidate_file_cache(self):
        self._file_cache.clear()
```

### 11.2 Agent Backend 抽象

```python
# agent_panel/backends/base.py
class AgentBackend(Protocol):
    """所有 backend 必须实现的接口。"""

    name: str                       # "claude-code" / "codex" / "opencode"

    async def start_session(
        self, *, profile: AgentProfile, cwd: str
    ) -> SessionHandle: ...

    async def query(
        self, *, session: SessionHandle, prompt: str,
        options: BackendOptions,
    ) -> BackendResponse: ...

    async def stream(
        self, *, session: SessionHandle, prompt: str,
        options: BackendOptions,
    ) -> AsyncIterator[BackendEvent]: ...

    async def resume(
        self, *, session_id: str, cwd: str, prompt: str,
        options: BackendOptions,
    ) -> AsyncIterator[BackendEvent]: ...

    async def interrupt(self, session: SessionHandle) -> None: ...

    async def list_sessions(self, cwd: str) -> list[SessionInfo]: ...

    async def shutdown(self, session: SessionHandle) -> None: ...


@dataclass
class BackendOptions:
    system_prompt: str
    tools: list[str]
    permission_mode: str
    max_turns: int | None
    extra: dict = field(default_factory=dict)     # backend 特定参数


@dataclass
class BackendResponse:
    text: str
    thinking: str | None
    tool_uses: list[dict]
    cost_usd: float
    duration_ms: int
    session_id: str
```

### 11.3 Claude Code Backend 实现

```python
# agent_panel/backends/claude_code.py
class ClaudeCodeBackend:
    name = "claude-code"

    async def stream(self, *, session, prompt, options):
        client = session.handle  # ClaudeSDKClient
        await client.query(prompt)
        async for msg in client.receive_response():
            yield self._convert(msg)

    def _convert(self, msg) -> BackendEvent:
        if isinstance(msg, AssistantMessage):
            for block in msg.content:
                if isinstance(block, TextBlock):
                    yield BackendEvent(type="text", data=block.text)
                elif isinstance(block, ToolUseBlock):
                    yield BackendEvent(type="tool_use", data={...})
        elif isinstance(msg, ResultMessage):
            yield BackendEvent(type="result", data={...})
```

### 11.4 Message Router

```python
# agent_panel/orchestration/router.py
class MessageRouter:
    async def dispatch(self, msg: Message):
        await self.repo.save(msg)
        await self.ws_hub.broadcast({"type": "message_created", "message": msg})

        # @mention 唤醒
        for agent_id in msg.mentions:
            agent = self.agent_manager.get(agent_id)
            if agent:
                await agent.wake_with(msg, interrupt=msg.interrupt)

        # coordinator 默认订阅
        coord = self.agent_manager.get("coordinator")
        if coord and "coordinator" not in msg.mentions:
            await coord.wake_with(msg, interrupt=False)

        # 用户插话标记 pending change
        if msg.author_id == "user" and msg.type == "instruction":
            await self.repo.mark_pending_change(msg)

        # audit
        await self.event_repo.append("message.created", msg.to_dict())
```

### 11.5 WriterLock

```python
# agent_panel/core/writer_lock.py
@dataclass
class LockToken:
    holder_session_id: str
    work_item_id: str
    acquired_at: datetime

class WriterLock:
    def __init__(self, repo: WorkItemRepo, watchdog_interval: int = 60):
        self._lock = asyncio.Lock()
        self._token: LockToken | None = None
        self._repo = repo
        self._watchdog_task = asyncio.create_task(self._watchdog(watchdog_interval))

    async def acquire(self, *, session_id, work_item_id, role,
                      timeout: float = 5.0) -> LockToken:
        try:
            await asyncio.wait_for(self._lock.acquire(), timeout=timeout)
        except asyncio.TimeoutError:
            raise LockHeldError(current_holder=self._token)
        token = LockToken(holder_session_id=session_id,
                          work_item_id=work_item_id,
                          acquired_at=datetime.utcnow())
        self._token = token
        await self._repo.set_writer(work_item_id, session_id, role, token.acquired_at)
        return token

    async def heartbeat(self, token: LockToken):
        assert token is self._token, "lock token mismatch"
        self._token = dataclasses.replace(token, acquired_at=datetime.utcnow())
        await self._repo.heartbeat(token.work_item_id)

    async def release(self, token: LockToken, reason: str = "committed"):
        if token is not self._token:
            return
        await self._repo.clear_writer(token.work_item_id)
        self._token = None
        self._lock.release()
        # 触发后续逻辑
        await self.event_bus.publish("writer.released", {...})

    async def _watchdog(self, interval: int):
        while True:
            await asyncio.sleep(interval)
            if self._token and (datetime.utcnow() - self._token.acquired_at).total_seconds() > 300:
                logger.warning("writer lock stale, force releasing")
                await self.release(self._token, reason="timeout")
                # 触发 WI abort
```

### 11.6 Git 集成

```python
# agent_panel/git_ops/identity.py
class GitIdentityManager:
    def __init__(self, repo: AgentRepo):
        self.repo = repo

    async def apply_to_workspace(self, workspace: Path, profile: AgentProfile):
        """在该 workspace 设置 git identity（如果还没设置）。"""
        await self._run_git(workspace, "config", "user.name", profile.git_user_name)
        await self._run_git(workspace, "config", "user.email", profile.git_user_email)

    async def commit_changes(self, workspace: Path, message: str,
                             author: AgentProfile) -> str | None:
        """把所有未提交改动 commit，返回 sha 或 None（无改动）。"""
        # 确保 git identity
        await self.apply_to_workspace(workspace, author)
        # add
        await self._run_git(workspace, "add", "-A")
        # 检查有无改动
        diff = await self._run_git(workspace, "diff", "--cached", "--stat",
                                    check=False, capture=True)
        if not diff.stdout.strip():
            return None
        # commit
        result = await self._run_git(
            workspace, "commit", "-m", message,
            env={**os.environ,
                 "GIT_AUTHOR_NAME": author.git_user_name,
                 "GIT_AUTHOR_EMAIL": author.git_user_email,
                 "GIT_COMMITTER_NAME": author.git_user_name,
                 "GIT_COMMITTER_EMAIL": author.git_user_email},
            check=False,
        )
        # 返回 sha
        sha_result = await self._run_git(workspace, "rev-parse", "HEAD", capture=True)
        return sha_result.stdout.strip()
```

**Hook 提醒 commit**：

```python
# 接到 PostToolUse hook：如果某 WI 期间 10 分钟没 commit，提示 agent
async def remind_commit_hook(input_data, tool_use_id, context):
    if input_data["tool_name"] in ("Write", "Edit"):
        wi_id = context.session_metadata["work_item_id"]
        last_commit = await git_repo.get_last_commit_for(wi_id)
        if last_commit and (time.time() - last_commit.ts) > 600:
            return {
                "hookSpecificOutput": {
                    "hookEventName": "PostToolUse",
                    "additionalContext": "⚠️ 已 10 分钟未 commit，建议提交以便追踪进度"
                }
            }
```

---

## 12. 与其他文档的关系

| 想了解 | 看 |
|---|---|
| 角色清单 + prompt 模板 | [`PROMPT_FRAMEWORK.md`](./PROMPT_FRAMEWORK.md) |
| 数据库表结构 | [`DATA_MODEL.md`](./DATA_MODEL.md) |
| REST + WebSocket 协议 | [`API.md`](./API.md) |
| 踩过的坑 | [`PITFALLS.md`](./PITFALLS.md) |
| 实施路线图 | [`ROADMAP.md`](./ROADMAP.md) |