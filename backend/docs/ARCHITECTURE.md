# Backend Architecture (developer-internal)

> 用户面向的架构图见 [`../../docs/ARCHITECTURE.md`](../../docs/ARCHITECTURE.md)。
> 本文聚焦**开发者视角**：每个 layer 的边界、依赖方向、改代码时需要遵守的不变量。

## 1. 源码目录与职责

```
backend/src/agent_panel/
├── main.py               # FastAPI lifespan + CORS + 路由挂载
├── config.py             # Settings (pydantic-settings) — 所有 env 字段
│
├── api/                  # REST + WS 路由层（薄）
│   ├── tasks.py          # /api/tasks  CRUD + start_new_task fire-and-forget
│   ├── work_items.py     # /api/work-items/{claim,release,heartbeat,commit,decision,summary}
│   ├── messages.py       # /api/messages  统一消息入口（走 router.dispatch）
│   ├── agents.py         # /api/agents/profiles + /api/agents/groups
│   ├── health.py         # /api/health + /api/settings
│   ├── logs.py           # /api/logs + /api/logs/files
│   └── ws.py             # /ws WebSocket
│
├── core/                 # 基础设施（不依赖 agents / api）
│   ├── ws_hub.py         # ConnectionManager — 单进程广播
│   ├── writer_lock.py    # WriterLock — asyncio.Lock + heartbeat + watchdog
│   └── logging.py        # setup_logging + read_recent_logs
│
├── orchestration/        # 状态机 + 路由 + 投票
│   ├── router.py         # MessageRouter.dispatch — group-scoped + busy-gated
│   ├── loop.py           # OrchestrationLoop — per-WI 状态机
│   └── quorum.py         # evaluate_quorum — approve/reject/block 计数
│
├── agents/               # Agent 类（每个角色一个文件）
│   ├── base.py           # Agent 基类 + AgentContext + wake_with + _emit
│   ├── manager.py        # AgentManager — profile_id → Agent 实例缓存
│   ├── coordinator.py    # CoordinatorAgent — bootstrap + aligning
│   ├── writer.py         # WriterAgent — start_wi + revise_from_review
│   ├── reviewer.py       # ReviewerAgent — review_commit (借 writer session)
│   └── architect.py      # ArchitectAgent — plan()
│
├── backends/             # Provider 抽象层（v0.4 重构后）
│   ├── types.py          # SessionCreateRequest / TurnRequest / RuntimeEvent / ProviderSessionRef / ...
│   ├── provider.py       # AgentProvider Protocol + registry
│   ├── runtime.py        # AgentRuntimeService — DB session lookup/persist
│   ├── claude_provider.py # ClaudeCodeProvider — Claude SDK 实现
│   ├── codex.py          # stub
│   └── opencode.py       # stub
│
├── db/                   # 数据层
│   ├── models.py         # SQLAlchemy 模型（agent_profiles / agent_sessions / tasks / ...）
│   ├── session.py        # engine + WAL + SessionLocal
│   └── repo/             # Repository 模式（TaskRepo / AgentRepo / ...）
│
├── prompts/              # Prompt 模板系统
│   ├── loader.py         # PromptLoader — 文件加载 + SnapshotContext
│   ├── seed.py           # seed_all — 内置 profile + group 幂等写入
│   └── templates/
│       ├── roles/        # 11 个角色 system prompt（built-in）
│       ├── stages/       # 5 个阶段说明
│       ├── triggers/     # 5 个触发器 prompt
│       ├── outputs/      # 4 种输出格式
│       └── fragments/    # 2 个可复用片段（git_workflow / handoff_protocol）
│
├── git_ops/              # git 操作（commit_ref message 解析等）
└── scripts/
    └── run_mvp.py        # CLI 端到端 demo
```

## 2. Layer 依赖图

```mermaid
flowchart TB
    subgraph Entry[Entry]
        main[main.py]
    end

    subgraph API["api/"]
        api_tasks["tasks"]
        api_wi["work_items"]
        api_msg["messages"]
        api_ag["agents"]
        api_health["health"]
        api_logs["logs"]
        api_ws["ws"]
    end

    subgraph Orchestration["orchestration/"]
        orch_router["router"]
        orch_loop["loop"]
        orch_quorum["quorum"]
    end

    subgraph Agents["agents/"]
        agent_base["base.py<br/>Agent + AgentContext"]
        agent_coord["coordinator"]
        agent_writer["writer"]
        agent_reviewer["reviewer"]
        agent_arch["architect"]
        agent_mgr["manager"]
    end

    subgraph Backends["backends/"]
        be_types["types"]
        be_provider["provider<br/>Protocol + registry"]
        be_runtime["runtime"]
        be_claude["claude_provider"]
    end

    subgraph Core["core/"]
        core_lock["writer_lock"]
        core_hub["ws_hub"]
        core_log["logging"]
    end

    subgraph Data["db/"]
        db_models["models"]
        db_session["session"]
        db_repo["repo/"]
    end

    subgraph Prompts[prompts/]
        pr_loader[loader]
        pr_seed[seed]
        pr_templates[templates/]
    end

    main --> api_tasks & api_wi & api_msg & api_ag & api_health & api_logs & api_ws
    main --> core_lock & core_hub & core_log
    main --> agent_mgr
    main --> orch_router & orch_loop
    main --> db_session
    main --> pr_loader & pr_seed

    api_tasks --> orch_loop
    api_wi --> orch_loop & core_lock
    api_msg --> orch_router
    api_health --> agent_mgr & core_lock
    api_ws --> core_hub

    orch_router --> agent_mgr
    orch_loop --> orch_router & agent_mgr & core_lock & orch_quorum
    orch_loop --> db_repo

    agent_mgr --> agent_base & agent_coord & agent_writer & agent_reviewer & agent_arch
    agent_mgr --> be_runtime
    agent_coord & agent_writer & agent_reviewer & agent_arch -.->|继承| agent_base

    agent_base --> be_runtime
    agent_base --> pr_loader

    be_runtime --> be_provider & be_types & db_models
    be_claude --> be_types

    pr_loader --> pr_templates & db_models

    db_repo --> db_models
    db_session --> db_models
```

**关键依赖方向**（谁可以 import 谁）：

- `api/` 可以依赖 `orchestration/`, `agents/`, `backends/`, `core/`, `db/`, `prompts/`
- `orchestration/` 可以依赖 `agents/`, `backends/`, `core/`, `db/`
- `agents/` 可以依赖 `backends/`, `core/`, `db/`, `prompts/`
- `backends/` 可以依赖 `db/`, **不**依赖 `agents/`
- `core/` 只依赖 stdlib + log config，**不**依赖任何上层模块
- `db/` 不知道 `agents/`, `orchestration/`, `api/` 的存在
- `prompts/` 只依赖 `db/`（读 `agent_profiles.system_prompt`）

→ 任何反向依赖（如下层 import 上层）都是 layering violation，要拆。

## 3. 一次 POST /api/messages 的完整生命周期

```mermaid
sequenceDiagram
    autonumber
    participant Client
    participant API as api/messages.py
    participant Router as MessageRouter
    participant Repo as db/repo (MessageRepo / EventRepo)
    participant Mgr as AgentManager
    participant Agent as Agent (base + role subclass)
    participant Runtime as AgentRuntimeService
    participant Provider as ClaudeCodeProvider
    participant WS as WSHub / WebSocket clients

    Client->>API: POST /api/messages {task_id, content, mentions}
    API->>API: parse via Pydantic MessageCreate
    API->>Router: dispatch(author_id="user", ...)
    
    Note over Router: Step 1: DB 存消息 (MessageRepo.create)
    Router->>Repo: insert message row
    Router->>Repo: commit
    
    Note over Router: Step 2: WS 广播 message_created
    Router->>WS: broadcast("message_created", payload)
    
    Note over Router: Step 3: 反查 task.group members
    Router->>Repo: SELECT task + group members
    
    Note over Router: Step 4: 计算 wake_set
    alt 4a. mentions 过滤
        Router->>Router: mentions ∩ group_members
    else 4b. auto-wake
        Router->>Router: _pick_auto_wake(coordinator busy-gated)
    end
    
    Note over Router: Step 5: 真正唤醒
    loop for agent_id in wake_set
        Router->>Mgr: get_or_create_agent(profile_id)
        Mgr->>Runtime: open_session (若需) or reuse
        Runtime->>Provider: create_session / restore_session
        Provider-->>Runtime: ProviderSessionRef
        Runtime->>Repo: AgentRepo.upsert_session (in same txn)
        Router->>Agent: _wake_agent(agent, msg, gentle=...)
    end
    
    Agent->>Agent: ctx.task_id / ctx.work_item_id / ctx.current_text = ""
    Agent->>Runtime: run_turn(session, TurnRequest)
    Runtime->>Provider: provider.run_turn(session, request)
    Provider-->>Agent: async iter RuntimeEvent
    
    loop for ev in events
        Agent->>Agent: _emit(ev)
        alt ev.type == "text_delta"
            Agent->>Agent: ctx.current_text += data
            Agent->>WS: broadcast("agent_stream", {delta_type:"text"})
        else ev.type == "thinking_delta"
            Agent->>WS: broadcast("agent_stream", {delta_type:"thinking"})
        else ev.type == "tool_started / tool_finished"
            Agent->>WS: broadcast("agent_stream", {delta_type:...})
        else ev.type == "usage"
            Agent->>WS: broadcast("usage_update")
        else ev.type == "completed / failed"
            Agent->>Repo: MessageRepo.create (text full)
            Agent->>WS: broadcast("message_created")
            Agent->>WS: broadcast("cost_update")
        end
    end
```

关键代码位置：

| 步骤 | 文件 | 函数 |
|------|------|------|
| 1 | `orchestration/router.py` | `MessageRouter.dispatch` step 1 |
| 2 | `orchestration/router.py` | `dispatch` step 2 + `_safe_emit` |
| 3 | `orchestration/router.py` | `_resolve_group_members` |
| 4 | `orchestration/router.py` | `_pick_auto_wake` + busy check |
| 5 | `orchestration/router.py` | `dispatch` step 5 + `_wake_agent` |
| stream | `backends/runtime.py` | `AgentRuntimeService.run_turn` → `provider.run_turn` |
| _emit | `agents/base.py` | `Agent._emit` |

详细规则（group-scoped / busy-gated）见 [`ORCHESTRATION.md`](ORCHESTRATION.md)。

## 4. Session 生命周期

```mermaid
stateDiagram-v2
    [*] --> NoSession: Agent created
    NoSession --> Starting: agent.start(cwd, task_id)
    Starting --> HasSession: provider.create_session returns ref
    Starting --> Failed: provider raises (logged, ctx.session stays None)
    HasSession --> Streaming: wake_with → run_turn
    Streaming --> HasSession: result event (is_streaming=False)
    HasSession --> Closed: agent.shutdown → provider.close_session
    HasSession --> Closed: shutdown_all
    HasSession --> Removed: task delete (is_active=False in DB)
    Removed --> HasSession: re-attach to new task → open_session re-bootstrap
    Closed --> [*]
```

Session 持久化在 `agent_sessions` 表（按 `profile_id + task_id`）。详见 [`DATA_MODEL.md`](DATA_MODEL.md)。

## 5. 并发约束

| 资源 | 约束 | 由谁保证 |
|------|------|---------|
| **同一 work_item 同时只有一个 writer** | `WriterLock`（asyncio.Lock + DB row `current_writer_*` + heartbeat） | `core/writer_lock.py` |
| **同一 profile 在同一 task 只有一个 agent 实例** | `AgentManager._agents` 缓存 | `agents/manager.py` |
| **同一 (provider, external_id) 只有一个 ClaudeSDKClient** | `ClaudeCodeProvider._clients` 缓存 | `backends/claude_provider.py` |
| **同 session 同时只有一个 turn** | `ctx.is_streaming` flag + `wake_with` 内部 interrupt | `agents/base.py` |
| **coordinator 不被 busy 时打断** | `_any_agent_busy()` check in `_pick_auto_wake` | `orchestration/router.py` |

→ 改任何一处都先确认上面这张表还成立。

## 6. 改动 checklist

每改一处 backend 代码前：

1. 找到本目录对应 doc（ARCHITECTURE / BACKENDS / AGENTS / ORCHESTRATION / DATA_MODEL / PROMPTS / API）
2. 看该 doc 的"改动 checklist"小节
3. 改代码 + 同步 doc
4. 跑 `pytest backend/tests/` 至少不破坏现有测试
5. 在 [CHANGELOG.md](CHANGELOG.md) 加一行

## 7. 不要做的事

| ❌ | 后果 |
|---|------|
| 在 `backends/` 里 import `agents/` 或 `orchestration/` | 循环依赖 + 抽象泄漏 |
| 在 `db/` 里 import 上层任何东西 | ORM 变成单点失败 |
| 在 `_emit` 里 `await` 长操作 | 阻塞 stream 转发 → 前端体感卡 |
| 在 `MessageRouter.dispatch` 里 `await session.commit()` 之后才 `asyncio.create_task(_wake_agent(...))` | DB 失败但 agent 已经醒 |
| 改 `agent_sessions` 表结构 | 既有 row 全部失效（无 migration 工具）|
| 启动时 `bootstrap()` coordinator session 不带 task_id | 违反 per-task session 契约 |