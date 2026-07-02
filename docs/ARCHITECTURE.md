# Agent Panel — 架构设计文档

> 多本地 Claude Code Agent 协作面板
>
> 单机、个人工具、本地优先

---

## 1. 项目定位

**一个本地运行的控制面板**，让多个 Claude Code Agent session 扮演不同角色协同完成复杂任务：

- **Writer（独占写入）**：当前唯一有写权限的 agent
- **Reviewer × N（只读审阅）**：旁观 + 给出修改建议
- **Planner（只读规划）**：拆解任务、决定下一步谁写

每次只有一个 Writer，其余 agent 处于只读 / 评论状态。Writer 完成一个工作点 → 提交 commit → 触发 Reviewer 评审 → 多数同意后推进下一个工作点；不通过则 Writer 据此修改。

---

## 2. 核心场景

```
┌─────────────────────────────────────────────────────────────┐
│  场景：在 D:\my-project 实现「用户登录模块」                     │
└─────────────────────────────────────────────────────────────┘

[Planner] 拆解为 5 个 work items：
   WI-1: 数据库表结构 + migration
   WI-2: 后端 API（POST /auth/login, POST /auth/register）
   WI-3: 密码哈希工具 + JWT 签发
   WI-4: 前端登录页 UI
   WI-5: 集成测试

[Writer = "backend-engineer"] 抢到 lock → 写 WI-1 → commit
   ↓
[Reviewer "security", "tech-lead"] 各自 resume= → 评
   - security: ✅ 通过（密码用 argon2）
   - tech-lead: ❌ request_changes（缺索引）
   ↓
Writer 修改 → 再 commit → 再评 → ✅ 全通过 → 进入 WI-2
```

---

## 3. 技术栈（已确认）

| 层 | 选型 | 版本 | 理由 |
|---|---|---|---|
| 后端 | **Python + FastAPI** | ≥3.11 | 与 Claude Agent SDK 同语言，async 原生 |
| Agent 运行时 | **claude-agent-sdk** | ≥0.2.110 | 包装本地 Claude Code CLI |
| DB | **SQLite + WAL** | ≥3.40 | 零运维，足够个人工具规模 |
| ORM | **SQLAlchemy 2.x async** | ≥2.0 | 类型安全 + async |
| 实时 | **WebSocket**（FastAPI 原生） | — | 双向、低延迟 |
| 前端 | **React + Vite + TS** | React 18+ | 生态最广 |
| UI 库 | **shadcn/ui + Tailwind** | latest | 可复制可改 |
| 状态管理 | **Zustand** | ≥4 | 轻量，比 Redux 简单 |
| 桌面壳（可选） | **Tauri 2** | ≥2.0 | 比 Electron 小 10× |
| 包管理 | **uv**（后端）/ **pnpm**（前端） | latest | 都比原生快 |
| Python lint | **ruff** | latest | 替代 flake8+black+isort |
| TS lint | **biome** | latest | 替代 eslint+prettier |

---

## 4. 系统架构

### 4.1 总览图

```
┌──────────────────────────────────────────────────────────────┐
│                  浏览器面板 (React SPA)                       │
│  ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌──────────┐   │
│  │ Planner  │  │ Writer   │  │ Reviewer │  │ Reviewer │   │
│  │   卡片    │  │   卡片    │  │  A 卡片  │  │  B 卡片  │   │
│  └─────┬────┘  └─────┬────┘  └─────┬────┘  └─────┬────┘   │
│        │ WebSocket / REST                                    │
└────────┼─────────────┼──────────────┼──────────────┼─────────┘
         │             │              │              │
         ▼             ▼              ▼              ▼
┌──────────────────────────────────────────────────────────────┐
│              FastAPI 后端 (单一进程)                          │
│                                                              │
│  ┌──────────────────────────────────────────────────────┐  │
│  │ REST API (/api/*)                                     │  │
│  │  - /tasks    /commits    /comments    /agents        │  │
│  └──────────────────────────────────────────────────────┘  │
│  ┌──────────────────────────────────────────────────────┐  │
│  │ WebSocket Hub (/ws)                                   │  │
│  │  - agent_stream  - task_events  - system_events      │  │
│  └──────────────────────────────────────────────────────┘  │
│  ┌─────────────┐  ┌──────────────┐  ┌──────────────────┐  │
│  │ AgentMgr    │  │ WriterLock   │  │ EventBus         │  │
│  │ (lifecycle) │  │ (asyncio     │  │ (in-memory queue)│  │
│  │             │  │  .Lock)      │  │                  │  │
│  └─────────────┘  └──────────────┘  └──────────────────┘  │
│                                                              │
│  ┌──────────────────────────────────────────────────────┐  │
│  │ SQLite (./data/panel.db, WAL mode)                   │  │
│  └──────────────────────────────────────────────────────┘  │
└────────────────────┬─────────────────────────────────────────┘
                     │ spawn subprocess
                     ▼
        ┌────────────────────────────────────────┐
        │  Claude Code CLI (subprocess)           │
        │  - planner session                      │
        │  - writer session   (one at a time)     │
        │  - reviewer A session                   │
        │  - reviewer B session                   │
        └────────────────────────────────────────┘
                     │
                     ▼ HTTPS / SSE
        ┌────────────────────────────────────────┐
        │  LLM Provider (MiniMax / Anthropic)     │
        │  https://api.minimaxi.com/anthropic     │
        └────────────────────────────────────────┘
```

### 4.2 进程模型

**单 FastAPI 进程**，内部用 `asyncio` 并发跑 4-5 个 agent。每个 agent = 一个 `ClaudeSDKClient`（或 `query()` 一次性调用）。

```
fastapi main process
├── asyncio event loop
│   ├── task: writer_session_loop         (常驻)
│   ├── task: reviewer_a_session_loop     (常驻)
│   ├── task: reviewer_b_session_loop     (常驻)
│   ├── task: planner_session_loop        (按需)
│   ├── task: writer_lock_holder          (协调)
│   ├── task: event_bus_consumer          (广播到 WS)
│   └── task: cleanup_watchdog            (定期检查)
│
├── subprocess: claude.exe (writer)        ← 任意时刻 0 或 1 个
├── subprocess: claude.exe (reviewer A)    ← 任意时刻 0 或 1 个
├── subprocess: claude.exe (reviewer B)    ← 任意时刻 0 或 1 个
└── subprocess: claude.exe (planner)       ← 任意时刻 0 或 1 个
```

**关键约束**：同一 session_id 同时只能被一个 `claude.exe` 持有（OS 进程级锁）。

---

## 5. 角色与权限矩阵

| 操作 | Planner | Writer | Reviewer |
|---|:---:|:---:|:---:|
| 读任务 / commit / 评论 | ✅ | ✅ | ✅ |
| 创建任务 | ✅ | ❌ | ❌ |
| 拆解 work item | ✅ | ❌ | ❌ |
| 修改代码 / 文件 | ❌ | ✅（持有 lock 时）| ❌ |
| 创建 commit | ❌ | ✅ | ❌ |
| 创建 comment | ✅ | ✅ | ✅ |
| Approve / Request changes | ❌ | ❌ | ✅ |
| 释放 writer lock | n/a | ✅（commit 后）| n/a |
| 抢 writer lock | n/a | ✅ | ❌ |

**Writer 是同一时刻的角色**，不是固定的 agent：可以是 `backend-engineer` agent 扮演，也可以是 `frontend-engineer` agent 扮演，**角色在抢 lock 时由 Planner 决定**。

---

## 6. 协作 Loop 详细流程

### 6.1 状态机

```
                    ┌────────────────┐
                    │  pending       │
                    │  (刚创建)       │
                    └───────┬────────┘
                            │ Planner 拆解出 work items
                            ▼
        ┌───────────────────────────────────────┐
        │  in_progress                          │
        │  (当前 work item 在执行)               │
        └─┬─────────┬─────────┬─────────────────┘
          │         │         │
   Writer 抢│lock    │         │ Planner 重新拆解
          ▼         │         ▼
   ┌──────────┐    │    ┌──────────┐
   │ writing  │    │    │ replan   │
   │ (active) │    │    └──────────┘
   └────┬─────┘    │
        │          │
   Writer commit   │ (等待 lock)
        ▼          ▼
   ┌──────────────────┐
   │  review          │
   │  (等待 reviewer 投票)│
   └────┬─────────┬───┘
        │         │
   多数通过│     │ 任一 reject
        ▼         ▼
   ┌────────┐  ┌────────┐
   │ done   │  │ writing│  (回到 writing)
   └────────┘  └────────┘
```

### 6.2 单个 work item 的完整流程

```
T0: Planner 拆解出 work item WI-N
    SQLite: INSERT work_items (status='pending', planned_by=planner_sid)

T1: Writer 抢 lock
    POST /work_items/{id}/claim
    → 拿 lock 成功 → status='writing', current_writer=writer_sid
    → broadcast WS: writer_changed
    → Writer SDK: client.query(WI-N 描述)

T2: Writer 实时输出（流式）
    SDK 发 AssistantMessage / StreamEvent
    → 实时转成 WS 消息: agent_stream (writer, text, ...)
    → UI 显示打字机效果

T3: Writer 完成，提交 commit
    POST /work_items/{id}/commit
    body: { what, why, how, files_changed[] }
    → SQLite: INSERT commits
    → status='review'
    → release lock
    → broadcast WS: commit_created
    → 异步触发：每个 reviewer 调用 resume= 加载 writer session

T4: Reviewers 评审（并行）
    每个 reviewer:
      1. resume=writer_sid → 看到 writer 完整历史
      2. 看 commit 内容 + 关联的 file diff
      3. 生成 comment: { verdict: approve | request_changes, text, severity }
      4. POST /work_items/{id}/comments

T5: 投票汇总
    当满足以下条件之一，状态推进：
      - 多数 reviewer vote=approve 且无 request_changes（quorum=2/3）
      - 超时 30 分钟 → 默认策略（可配置）
      - 任意 reviewer vote=block（veto）→ 强制回退

T6: 推进
    若 approve: status='done'，下一个 work item 重复 T1
    若 reject: status='writing'，回到 T2，Writer 读 comments 修改
```

### 6.3 异常分支

| 异常 | 处理 |
|---|---|
| Writer 崩溃 / 进程泄漏 | Cleanup watchdog 5 分钟内检测到 → 释放 lock → 标记 work item 为 `aborted` |
| Reviewer 30 分钟不投票 | 按配置默认通过 / 默认拒绝 / 升级为人工决策 |
| Writer commit 后 Reviewer 发现阻塞性 bug | 任意 reviewer 可发 `severity=block` 评论 → 立即停止后续 work item |
| 网络断开导致 WS 断开 | 前端指数退避重连；后端状态不变 |
| 重启后恢复 | 从 SQLite 加载所有未完成任务；agent session 用 `resume=` 重连 |

---

## 7. 模块划分

### 7.1 后端目录结构

```
backend/
├── pyproject.toml                  # uv 管理
├── src/agent_panel/
│   ├── __init__.py
│   ├── main.py                     # FastAPI app + lifespan
│   ├── config.py                   # pydantic-settings
│   │
│   ├── api/
│   │   ├── __init__.py
│   │   ├── tasks.py                # /tasks 路由
│   │   ├── work_items.py           # /work_items 路由
│   │   ├── commits.py              # /commits 路由
│   │   ├── comments.py             # /comments 路由
│   │   ├── agents.py               # /agents 路由
│   │   └── ws.py                   # /ws WebSocket
│   │
│   ├── core/
│   │   ├── writer_lock.py          # asyncio.Lock + 心跳
│   │   ├── event_bus.py            # 进程内 pub/sub
│   │   ├── ws_hub.py               # ConnectionManager
│   │   └── exceptions.py           # 自定义异常
│   │
│   ├── agents/
│   │   ├── manager.py              # AgentManager 生命周期
│   │   ├── planner.py              # PlannerAgent
│   │   ├── writer.py               # WriterAgent
│   │   ├── reviewer.py             # ReviewerAgent
│   │   ├── roles.py                # 角色 / 系统提示模板
│   │   └── hooks.py                # 通用 hooks（日志、监控）
│   │
│   ├── db/
│   │   ├── models.py               # SQLAlchemy 模型
│   │   ├── session.py              # async engine + session factory
│   │   ├── migrations/             # alembic
│   │   └── repo/                   # Repository 模式
│   │       ├── task_repo.py
│   │       ├── commit_repo.py
│   │       └── comment_repo.py
│   │
│   ├── orchestration/
│   │   ├── loop.py                 # 主循环（提交 → 评审 → 推进）
│   │   ├── quorum.py               # 投票汇总策略
│   │   └── watchdog.py             # 进程泄漏检测
│   │
│   └── observability/
│       ├── logging.py              # structlog 配置
│       └── tracing.py              # 链路追踪（可选）
│
└── tests/
    ├── test_writer_lock.py
    ├── test_quorum.py
    └── test_api.py
```

### 7.2 前端目录结构

```
frontend/
├── package.json
├── vite.config.ts
├── tsconfig.json
├── src/
│   ├── main.tsx
│   ├── App.tsx
│   │
│   ├── routes/
│   │   ├── Dashboard.tsx           # 任务看板
│   │   ├── WorkItemDetail.tsx      # 单个 WI 详情
│   │   └── Settings.tsx            # 配置
│   │
│   ├── components/
│   │   ├── ui/                     # shadcn/ui 复制来的
│   │   ├── AgentCard.tsx           # 单个 agent 实时输出卡
│   │   ├── CommitCard.tsx
│   │   ├── CommentThread.tsx
│   │   ├── FileDiff.tsx            # diff 渲染
│   │   └── WriterLockBadge.tsx     # 谁在写
│   │
│   ├── stores/
│   │   ├── useTaskStore.ts         # Zustand
│   │   ├── useAgentStore.ts
│   │   └── useWsStore.ts
│   │
│   ├── hooks/
│   │   ├── useWebSocket.ts         # 自动重连
│   │   └── useAgentStream.ts       # 流式输出批处理
│   │
│   └── lib/
│       ├── api.ts                  # REST client
│       ├── ws.ts                   # WS client
│       └── types.ts                # 与后端共享的 schema
│
└── tests/
```

---

## 8. 数据模型

详见 [DATA_MODEL.md](./DATA_MODEL.md)。

核心实体：

```sql
-- 任务（最高层）
tasks (id, title, description, status, created_at)

-- 工作项（任务的拆解）
work_items (id, task_id, sequence, title, description,
            status, current_writer_session_id, locked_at,
            lock_heartbeat_at, planned_by_session_id)

-- 提交（writer 的工作产出）
commits (id, work_item_id, session_id, what, why, how,
         files_changed_json, created_at)

-- 评论（reviewer / planner 的意见）
comments (id, work_item_id, session_id, verdict, severity,
          text, created_at)

-- 角色与 session 绑定
agent_sessions (id, role, agent_name, session_id, cwd,
                is_active, last_active_at, total_cost_usd)

-- 投票汇总（冗余表，统计加速）
vote_tallies (work_item_id, approve_count, reject_count,
              block_count, last_updated_at)

-- 事件日志（可重放）
events (id, ts, type, payload_json, actor_session_id)
```

---

## 9. API 设计

详见 [API.md](./API.md)。

### 9.1 REST 概览

| 方法 | 路径 | 用途 |
|---|---|---|
| POST | `/api/tasks` | 创建任务 |
| GET | `/api/tasks` | 列表任务 |
| GET | `/api/tasks/{id}` | 任务详情（含 work_items）|
| POST | `/api/work_items/{id}/claim` | Writer 抢 lock |
| POST | `/api/work_items/{id}/release` | Writer 主动释放 |
| POST | `/api/work_items/{id}/commit` | Writer 提交 commit |
| GET | `/api/work_items/{id}/comments` | 列评论 |
| POST | `/api/work_items/{id}/comments` | Reviewer 发评论 |
| GET | `/api/work_items/{id}/diff` | 拿 commit 的文件 diff |
| GET | `/api/agents` | 当前活跃 agent 列表 |
| GET | `/api/health` | 健康检查 |

### 9.2 WebSocket 消息

**服务端 → 客户端**：

```json
{ "type": "agent_stream", "agent_role": "writer", "session_id": "...", "delta": "..." }
{ "type": "commit_created", "work_item_id": "...", "commit": {...} }
{ "type": "comment_created", "comment": {...} }
{ "type": "writer_changed", "agent_role": "writer", "session_id": "..." }
{ "type": "work_item_status", "work_item_id": "...", "status": "writing|review|done" }
{ "type": "agent_crashed",    "agent_role": "...", "session_id": "...", "error": "..." }
{ "type": "cost_update",      "session_id": "...", "delta_usd": 0.023 }
```

**客户端 → 服务端**：

```json
{ "type": "subscribe", "task_id": "..." }    // 订阅某个任务的事件
{ "type": "interrupt", "agent_role": "writer" }  // 中断当前 writer
```

---

## 10. Writer Lock 设计

### 10.1 数据结构

```python
class WriterLock:
    """单实例；任意时刻最多一个 agent 持有。"""
    _lock: asyncio.Lock
    _current_holder: str | None      # session_id
    _current_work_item: str | None
    _acquired_at: datetime | None
    _heartbeat_at: datetime | None

    async def acquire(self, session_id: str, work_item_id: str,
                     timeout: float = 5.0) -> bool: ...
    async def heartbeat(self) -> None: ...   # writer 每 30s 调一次
    async def release(self, session_id: str) -> None: ...
    async def force_release_if_stale(self, ttl: int = 300) -> None: ...
```

### 10.2 心跳机制

- Writer 拿到 lock 后，每 30 秒调 `lock.heartbeat()`
- Watchdog 任务每 60 秒检查 `heartbeat_at`，超过 5 分钟未更新 → 自动释放
- 释放时 broadcast `writer_changed` + 标记对应 work_item 为 `aborted`

### 10.3 与 SQLite 的关系

Lock 状态**只活在内存**（`asyncio.Lock` + 内存变量），不持久化。
SQLite 只记 `current_writer_session_id` 和 `lock_heartbeat_at` 作为审计字段。
重启后 lock 自然释放，watchdog 根据 SQLite 字段决定哪些 work_item 是 `aborted` 状态。

---

## 11. Agent 实现骨架

### 11.1 Writer Agent

```python
class WriterAgent:
    def __init__(self, role_config: RoleConfig):
        self.client: ClaudeSDKClient | None = None
        self.config = role_config

    async def start(self, work_item: WorkItem, workspace: Path):
        opts = ClaudeAgentOptions(
            cwd=str(workspace),
            system_prompt=build_writer_prompt(self.config, work_item),
            allowed_tools=["Read", "Write", "Edit", "Bash", "Grep", "Glob"],
            permission_mode="acceptEdits",     # 自动接受自己的修改
            max_turns=30,
            include_partial_messages=True,
            stderr=self._log_stderr,
            hooks=self._build_hooks(),
        )
        self.client = ClaudeSDKClient(options=opts)
        await self.client.connect()

    async def do_work(self, work_item: WorkItem, event_sink):
        await self.client.query(work_item.description)
        async for msg in self.client.receive_response():
            await event_sink.emit("agent_stream", role="writer", msg=msg)

    async def commit(self, what: str, why: str, how: str,
                     files_changed: list[str]) -> Commit:
        # 1. 写 SQLite commits 表
        # 2. release lock
        # 3. 触发 reviewer 唤醒
        ...

    async def shutdown(self):
        if self.client:
            await self.client.disconnect()
```

### 11.2 Reviewer Agent

```python
class ReviewerAgent:
    async def review(self, work_item: WorkItem, commit: Commit,
                     writer_session_id: str, event_sink):
        # 关键：用 resume= 加载 writer session 旁观
        opts = ClaudeAgentOptions(
            cwd=str(work_item.workspace),
            resume=writer_session_id,
            system_prompt=build_reviewer_prompt(self.config, work_item),
            max_turns=5,
            tools=[],  # reviewer 只读，不给任何写工具
        )

        async for msg in query(
            prompt=build_review_prompt(work_item, commit),
            options=opts,
        ):
            await event_sink.emit("agent_stream", role="reviewer", msg=msg)
            if isinstance(msg, AssistantMessage):
                # 解析出 verdict
                verdict = parse_verdict(msg)
                await self._post_comment(work_item, verdict, msg)
```

### 11.3 Planner Agent

```python
class PlannerAgent:
    async def plan(self, task: Task, workspace: Path) -> list[WorkItem]:
        opts = ClaudeAgentOptions(
            cwd=str(workspace),
            system_prompt=PLANNER_PROMPT,
            tools=["Read", "Grep", "Glob"],     # planner 只读
            max_turns=10,
        )
        output_format = {
            "type": "json_schema",
            "schema": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string"},
                        "description": {"type": "string"},
                        "sequence": {"type": "integer"},
                    },
                    "required": ["title", "description", "sequence"],
                },
            },
        }
        async for msg in query(
            prompt=f"把任务拆解为可执行的 work items:\n{task.description}",
            options=ClaudeAgentOptions(**opts, output_format=output_format),
        ):
            # 解析 structured output
            ...
```

---

## 12. 部署

### 12.1 开发模式

```bash
# 后端
cd backend
uv sync
uv run python -m agent_panel.main
# → http://localhost:8000

# 前端
cd frontend
pnpm dev
# → http://localhost:5173
```

### 12.2 生产（桌面 App）

```bash
# 构建后端单文件 exe
cd backend
uv run pyinstaller --onefile src/agent_panel/main.py
# → dist/agent-panel.exe

# 构建前端 + Tauri 壳
cd frontend
pnpm tauri build
# → src-tauri/target/release/agent-panel.exe (~10MB)
```

Tauri 启动时调用 `wait_for_backend()` 等待 FastAPI 起来，再显示主界面。

### 12.3 数据目录

```
~/.agent-panel/
├── panel.db                 # SQLite（含 WAL .db-wal, .db-shm）
├── sessions/                # 备份 Claude Code session 文件（可选）
│   └── <project-key>/
│       └── <session-id>.jsonl
└── logs/
    └── panel-YYYY-MM-DD.log
```

---

## 13. 监控与可观测性

### 13.1 关键指标

| 指标 | 阈值 | 告警 |
|---|---|---|
| `claude.exe` 子进程数 | > 3 | 泄漏 |
| 单个 work item 耗时 | > 30 min | 卡住 |
| 单个 commit 后无 reviewer 响应 | > 30 min | 推进 |
| 总 cost | > $X/天 | 暂停 |
| SQLite WAL 文件大小 | > 100 MB | 折叠旧 session |

### 13.2 健康检查端点

```python
@app.get("/api/health")
async def health():
    return {
        "status": "ok",
        "writer_lock_held": writer_lock.is_held(),
        "active_agents": agent_mgr.active_count(),
        "claude_exe_count": watchdog.count_claude_processes(),
        "db_wal_size_mb": db.wal_size() / 1024 / 1024,
        "total_cost_usd": sum(s.total_cost_usd for s in agent_mgr.all_sessions()),
    }
```

---

## 14. 详细注意事项与坑

详见 [PITFALLS.md](./PITFALLS.md)。摘要：

| 类别 | 关键风险 |
|---|---|
| **SDK** | CLI 子进程泄漏、session 文件锁、session 跨 cwd 不互通、MiniMax 不真流 |
| **多 Agent** | 死锁、过期上下文、token 成本失控、quorum 定义模糊 |
| **Web** | WS 断线、SQLite 高并发锁、React 频繁 setState、CORS |
| **本地** | 端口冲突、路径硬编码、启动顺序、关窗时子进程清理 |

---

## 15. 路线图

详见 [ROADMAP.md](./ROADMAP.md)。

| 阶段 | 时间 | 目标 |
|---|---|---|
| W1 | CLI MVP | 4 agent + SQLite + writer lock，纯命令行跑通 loop |
| W2 | FastAPI 后端 | REST + WebSocket，事件流 |
| W3 | React 前端 | 任务看板 + agent 卡片 + 评论审批 |
| W4 | 打磨 + Tauri | 错误恢复、监控、可重放、桌面安装包 |
| 后续 | — | 多任务并行、agent 模板化、cost 预算 |

---

## 附录 A：术语表

| 术语 | 定义 |
|---|---|
| Task | 最高层任务，由用户创建 |
| Work Item (WI) | Task 拆解出的可执行单元 |
| Writer | 持有 lock、有写权限的 agent |
| Reviewer | 只读、产出评论的 agent |
| Planner | 拆解任务、决定下一个 writer 的 agent |
| Commit | Writer 完成 WI 后的产出（what/why/how + diff） |
| Comment | Reviewer 对 commit 的评审意见 |
| Quorum | 推进所需的最低投票数（默认 2/3） |
| Lock | 写权限互斥锁，任意时刻最多一个 writer |

---

## 附录 B：参考文档

- [Claude Agent SDK 官方文档](../../claude_sdk_docs/python_sdk.md)
- [Claude Code CLI 参考](https://code.claude.com/docs/cli-reference)
- [数据模型](./DATA_MODEL.md)
- [API 设计](./API.md)
- [开发注意事项](./PITFALLS.md)
- [路线图](./ROADMAP.md)