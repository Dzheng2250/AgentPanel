# Backend Developer Guide

> **本目录是后端开发者的内部指南**（how to extend / maintain），与
> `../../docs/` 的用户面向文档互为补充。
>
> 用户面向的总览见 [`../../docs/ARCHITECTURE.md`](../../docs/ARCHITECTURE.md)。
> 设计约束见 [`../../docs/REQUIREMENTS.md`](../../docs/REQUIREMENTS.md)。
>
> 当前代码版本：**v0.4.3**（per `git log` latest tag-equivalent commit）

## 文档结构

```
backend/docs/
├── README.md           # ← 你在这里：索引 + 架构总览
├── ARCHITECTURE.md     # 后端内部架构（layer + request lifecycle）
├── BACKENDS.md         # Provider 抽象层（接 Claude Code / Codex / OpenCode）
├── AGENTS.md           # Agent 生命周期 + 角色继承
├── ORCHESTRATION.md    # Router + Loop + Quorum + 路由规则
├── DATA_MODEL.md       # DB schema + session keying + 软删除语义
├── PROMPTS.md          # Prompt 模板系统 + SnapshotContext
├── API.md              # REST 端点 + WS 事件 payload
├── TESTING.md          # 测试分层 + fixture + smoke 脚本
├── CONFIG.md           # Settings + .env + CORS
├── TROUBLESHOOTING.md  # 常见失败 + debug 食谱
└── CHANGELOG.md        # 文档变更 + 各版本对内部的改动点
```

## 谁应该读哪一份

| 你的目标 | 读 |
|---------|-----|
| 第一次接手，想 5 分钟了解全貌 | 这份 README + `ARCHITECTURE.md` |
| 想新加一个 LLM provider (Codex, OpenCode, 远端) | `BACKENDS.md` |
| 想新加一种 agent 角色 | `AGENTS.md` + `PROMPTS.md` |
| 想理解消息如何被路由到 agent | `ORCHESTRATION.md` |
| 想改 DB schema 或 session 生命周期 | `DATA_MODEL.md` |
| 想加 REST 端点 / 改 WS payload | `API.md` |
| 想跑 / 写 / 扩展测试 | `TESTING.md` |
| 上线 / 配 env / 排查生产问题 | `CONFIG.md` + `TROUBLESHOOTING.md` |
| 想了解哪个版本动了哪里 | `CHANGELOG.md` |

## 全局架构（一图概览）

```mermaid
flowchart LR
    subgraph Client
        FE[Frontend / CLI / SDK]
    end

    subgraph FastAPI[FastAPI layer]
        REST[/api/tasks\n/api/work-items\n/api/messages\n/api/agents/...]
        WS[/ws WebSocket Hub]
    end

    subgraph Core["Orchestration"]
        Router["MessageRouter<br/>@mention routing + busy-gate"]
        Loop["OrchestrationLoop<br/>commit → review → quorum"]
        Quorum["evaluate_quorum"]
        Lock["WriterLock<br/>asyncio.Lock + watchdog"]
    end

    subgraph Agents["Agent instances"]
        Coord["CoordinatorAgent"]
        Arch["ArchitectAgent"]
        Writer["WriterAgent"]
        Rev["ReviewerAgent"]
    end

    subgraph Backends["Provider abstraction"]
        Runtime["AgentRuntimeService<br/>session lookup/persist"]
        Claude["ClaudeCodeProvider"]
        Codex["CodexProvider<br/>stub"]
        OpenCode["OpenCodeProvider<br/>stub"]
    end

    subgraph Data
        DB[("SQLite + WAL<br/>panel.db")]
    end

    FE --> REST
    FE <--> WS
    REST --> Router
    REST --> Loop
    WS <--> Router
    Router -->|wake_set| Agents
    Loop --> Agents
    Agents --> Runtime
    Runtime --> Claude
    Runtime --> Codex
    Runtime --> OpenCode
    Runtime <--> DB
    Loop --> Lock
    Loop --> Quorum
    Loop <--> DB
    Router -->|audit event| DB
```

每条边的细节见 [`ARCHITECTURE.md`](ARCHITECTURE.md)。

## 关键不变量（每次改代码前确认）

| 不变量 | 由谁保证 | 详见 |
|--------|----------|------|
| **每个 (role, task) 一个长生命周期 session** | `AgentRuntimeService.open_session` 按 `(profile_id, task_id, is_active=TRUE)` 查 DB | [DATA_MODEL.md](DATA_MODEL.md) |
| **`agent_sessions` 是 session 的真理来源**（不读 `~/.claude/`）| `Runtime.list_sessions` 只查自己 DB | [BACKENDS.md](BACKENDS.md) |
| **消息只唤醒 task 所在 group 的成员** | `MessageRouter._resolve_group_members` | [ORCHESTRATION.md](ORCHESTRATION.md) |
| **coordinator 在 agent busy 时只收集不唤醒** | `MessageRouter._pick_auto_wake` + `_any_agent_busy` | [ORCHESTRATION.md](ORCHESTRATION.md) |
| **每个 CLI session 启动时一次性注入 system_prompt**（不重发）| `Agent.start` 用 `bootstrap` 字符串 + runtime 缓存 client | [AGENTS.md](AGENTS.md) |
| **Reviewer 借来的 session 不允许它关** | `ReviewerAgent.shutdown/interrupt` 覆写为 no-op | [AGENTS.md](AGENTS.md) |

## 改动文档的流程

每改一处 backend 代码，请按以下顺序更新文档：

1. **用户面向** — 如果涉及用户能感知的 API/行为，先改 [`../../docs/`](../../docs/)
2. **本目录** — 更新受影响的 dev doc（ARCHITECTURE / ORCHESTRATION / 等）
3. **CHANGELOG.md** — 记一行："vX.Y.Z: 简述本次对内部的改动"
4. 跑 `git status backend/docs/` 确认本次 commit 覆盖到的 doc 文件与代码一致

## 反向链接（来自 `../../docs/` 的指针）

顶层用户文档也会反向引用本目录的某些页面。如果它们错了，先在这里改。

| 上层文档 | 引用本目录 |
|---------|----------|
| [`../../docs/ARCHITECTURE.md`](../../docs/ARCHITECTURE.md) | 引用了 AGENTS / ORCHESTRATION 的章节 |
| [`../../docs/PROMPT_FRAMEWORK.md`](../../docs/PROMPT_FRAMEWORK.md) | 引用了 [PROMPTS.md](PROMPTS.md) |
| [`../../docs/API.md`](../../docs/API.md) | 引用了 [API.md](API.md) |
| [`../../docs/PITFALLS.md`](../../docs/PITFALLS.md) | 引用了 [TROUBLESHOOTING.md](TROUBLESHOOTING.md) |