# Agent Panel Control Plane 架构设计

> 状态：目标态设计（v1.1）  
> 适用范围：Agent Panel 后端、前端及 Session Adapter  
> 相关文档：[数据模型](./A2A_DATA_MODEL.md) · [接口设计](./A2A_API.md) · [LF A2A 对齐说明](./LF_A2A_ALIGNMENT.md)

## 1. 与 Linux Foundation A2A 的关系

本设计借鉴 Linux Foundation Agent2Agent Protocol 1.0 的黑盒 Agent、Task 生命周期、Message/Part/Artifact、Context、能力发现、多轮交互和扩展机制，但 **Agent Panel Session Control Contract 不是官方 A2A wire protocol 的实现**。

两者解决不同层面的问题：

- 官方 A2A 解决独立 Agent 系统之间的发现、互操作和任务交换；
- Agent Panel Control Plane 解决本地长期 session 的状态管理、可靠派遣、上下文投影、调度决策与故障恢复。

第一阶段不提供官方 AgentCard endpoint、`message/send`、`tasks/get`、SSE、JSON-RPC、gRPC 或 push notification。未来标准 A2A Client/Server 只能作为边界 Adapter 接入，不得侵入内部领域模型。

## 2. 术语与边界

| 术语 | 定义 | 不负责 |
|---|---|---|
| `PanelTask` | 一次完整的多 Agent 协作上下文 | 不是官方 A2A Task |
| `WorkItem` | PanelTask 内可验收的业务工作单元 | 不表示一次 Provider 调用 |
| `AgentRun` | 分派给一个 Agent 的有状态执行，可包含多轮消息 | 不等于长期 Provider session |
| `SessionBinding` | `(panel_task_id, profile_id)` 到 Provider session 的执行通道 | 不承载业务状态 |
| `WakeRequest` | AgentRun 内一次可靠投递的输入消息 | 不是独立工作任务 |
| `AgentRunMessage` | 目标、澄清、状态或用户输入 | 不承载最终产物 |
| `Artifact` | AgentRun 产生的代码、diff、报告、计划或评审结果 | 不用于聊天路由 |

系统把 Claude Code、Codex 等 session 视为黑盒。内部推理、上下文压缩和工具调用不进入 Control Plane。

## 3. 设计原则

- 数据库是权威事实来源；进程内对象仅作缓存。
- Event 驱动提供低延迟，Reconciler 提供最终恢复能力。
- 固定规则优先，Coordinator 只处理语义歧义。
- Decision Engine 不执行副作用，Dispatcher 不做语义判断。
- 至少一次投递，依靠 ID 和状态版本实现幂等生效。
- 同一 PanelTask 串行协调，不同 PanelTask 可并行。
- AgentRun 可多轮；SessionBinding 可承载多个顺序 AgentRun。
- Message 与 Artifact 分离；流式 delta 不作为可靠事实。
- busy session 进入 mailbox，默认不 interrupt。

## 4. 一图概览：控制原理（简化）

> 给"30 秒想明白这玩意怎么控"的人。完整组件图见 [§5 总体架构](#5-总体架构)。

```mermaid
flowchart TB
    L0["L0 · User & Frontend<br/>user message / 视图"]
    L1["L1 · API & WebSocket<br/>FastAPI 路由"]
    L2["L2 · Control Plane（本项目核心）<br/>Service · Dispatcher · decide_next()<br/>唯一权威路由枢纽"]
    L3["L3 · Database<br/>PanelTask / AgentRun / WakeRequest /<br/>SessionBinding / SessionOutput /<br/>DispatchDecision / WorkflowEvent"]
    L4["L4 · Provider Session（黑盒）<br/>Claude Code · Codex · 其他"]

    L0 -->|user message| L1
    L1 -->|submit_result / route_user_message| L2
    L2 <-->|读 / 写权威状态| L3
    L2 <-->|WakeRequest + submit_turn_result + JSON-Schema| L4
    L2 -->|next wake / ask_user| L1
```

**5 条硬控制约束**（L2 强制）：

1. **L2 是唯一权威路由枢纽**。Worker 完成结果 → L2；L2 看到 `source != coordinator` 时强制 `wake_coordinator`；worker 不能直接 wake 另一个 worker。
2. **L2 只看结构化字段决策**。`decide_next(state, result) → Decision` 是纯函数，不读 `summary` / `outbound_message` / 自然语言；Coordinator 提交 `RoutingProposal`（`action` + `target_profile_id` + `objective` + `forwarded_content`）由 L2 服务端校验。
3. **L3 是权威，L2 内对象只作缓存**。所有状态转移走 DB 事务；服务重启 / 进程崩溃由 Reconciler 从 L3 重放。
4. **L4 是黑盒，LLM 不写内部 ID**。`message_id` / `request_id` / `state_version` / `in_reply_to_message_id` 由 L2 服务端注入；`submit_turn_result` 工具的 JSON-Schema 不暴露这些字段。
5. **L2 服务端校验后才推进状态**。MCP `submit_turn_result` 返回 `accepted` 只表示请求送达；`Pydantic` + `decide_next` 校验失败不会 advance state。

## 5. 总体架构

```mermaid
flowchart TB
    User[用户 / Frontend] -->|Command| API[Command API]
    API --> Gateway[Command / Protocol Gateway]
    Provider[Claude Code / Codex Session] --> Adapter[Session Adapter]
    Adapter -->|Final output| Gateway

    subgraph Persistence[持久化事实层]
        Ledger[(Workflow Event Ledger)]
        Projection[(Workflow Projection)]
        History[(AgentRun History)]
        Outbox[(WakeRequest Outbox)]
    end

    Gateway --> Ledger
    Ledger --> Projector[State Projector]
    Projector --> Projection

    subgraph ControlPlane[A2A Control Plane]
        Reconciler[Reconciliation Engine]
        Decision[Decision Engine]
        Coordinator[Coordinator Bridge]
        Policy[Policy Validator]
        Planner[Dispatch Planner]
        Compiler[Context Compiler]
    end

    Projection --> Reconciler
    Ledger --> Reconciler
    Reconciler --> Decision
    Decision -->|语义不明确| Coordinator
    Coordinator --> Policy
    Decision -->|确定性动作| Policy
    Policy --> Planner
    Planner --> Compiler
    Compiler --> Outbox

    Outbox --> Dispatcher[Dispatcher]
    Dispatcher --> Adapter
    Dispatcher --> Ledger

    External[Future External A2A Adapter] -.未来边界.-> Gateway
```

图中 Event Ledger、AgentRun History 和 Outbox 是恢复依据；WebSocket 与流式输出不参与恢复。

## 6. 四层协作模型

### 5.1 Panel Orchestration Context

PanelTask 保存全局目标、阶段、成功标准、WorkItem、决策和等待原因。它类似官方 A2A `contextId` 的作用，但包含 Agent Panel 自有的编排状态。

```mermaid
stateDiagram-v2
    [*] --> Created
    Created --> Aligning
    Aligning --> Planning
    Planning --> Executing
    Executing --> Verifying
    Verifying --> Completed

    Aligning --> WaitingUser
    Planning --> WaitingUser
    Executing --> WaitingUser
    Verifying --> WaitingUser
    WaitingUser --> Aligning
    WaitingUser --> Planning
    WaitingUser --> Executing
    WaitingUser --> Verifying

    Created --> Cancelled
    Aligning --> Cancelled
    Planning --> Cancelled
    Executing --> Cancelled
    Verifying --> Cancelled

    Aligning --> Failed
    Planning --> Failed
    Executing --> Failed
    Verifying --> Failed
```

### 5.2 AgentRun 生命周期

AgentRun 借鉴官方 A2A TaskState，区分中断态与终态：

```mermaid
stateDiagram-v2
    [*] --> Submitted
    Submitted --> Working
    Working --> InputRequired
    Working --> AuthRequired
    InputRequired --> Working: 用户补充输入
    AuthRequired --> Working: 完成认证
    Working --> Completed
    Working --> Failed
    Working --> Canceled
    Working --> Rejected
```

- 中断态：`input_required`, `auth_required`
- 终态：`completed`, `failed`, `canceled`, `rejected`
- `blocked` 是 Workflow Event 或状态原因，不是 AgentRun 状态。
- `no_action` 仅属于 DispatchDecision。

### 5.3 Session Transport

SessionBinding 负责 Provider session 的创建、恢复、消息投递、流式展示、最终结果、interrupt 和 shutdown。它不更新 Workflow，也不决定下一个角色。

### 5.4 Future External A2A Adapter

未来 Adapter 负责官方 A2A AgentCard、Task、Message、Part、Artifact 与内部模型的转换。PanelTask 不得直接序列化成官方 Task；通常由一个 AgentRun 映射为一个外部 A2A Task。

## 7. 核心组件

### 6.1 Agent Directory

`AgentDescriptor` 是本地能力描述，借鉴 AgentCard：

- Profile 身份、角色和说明；
- skills 与 capabilities；
- input/output media types；
- streaming、cancel、resume 能力；
- backend adapter；
- URI 命名的 extensions。

Descriptor 用于本地选择，不作为官方 AgentCard 发布。

### 6.2 Protocol Gateway

Gateway 保存原始输出，提取唯一控制块，校验：

- schema/version；
- `panel_task_id`, `agent_run_id`, `session_binding_id`；
- message/response ID；
- correlation 和 state version；
- Part media type；
- Artifact 结构；
- extension URI。

合法输出投影成 AgentRun 状态、Message、Artifact 和 Workflow Event。解析失败产生 `protocol.invalid`，不使用其他 LLM猜测字段。

### 6.3 Event Ledger 与 AgentRun History

可靠事实包括：

- PanelTask/WorkItem 状态事件；
- AgentRun 状态历史；
- 完整 AgentRunMessage；
- Artifact 及其 Part；
- DispatchDecision；
- WakeRequest 状态。

流式 `stream.delta` 只用于 UI，可以丢失。关键状态和产物必须能通过数据库重新读取。

### 6.4 Reconciliation Engine

Reconciler 比较期望与实际状态：

```text
期望：AgentRun 已 submitted，应由 frontend-impl 执行
实际：SessionBinding sleeping，且没有 pending/running WakeRequest
差异：创建一次 WakeRequest
```

它由新事件、周期扫描和启动恢复触发，只生成 DispatchPlan 或修复事件。

### 6.5 Decision Engine

固定优先级：

1. 重复/过期输入；
2. PanelTask 或 AgentRun 终态；
3. 协议修复；
4. `input_required/auth_required`；
5. 失败、超时与有限重试；
6. Join Barrier；
7. 明确合法 handoff；
8. 固定 Workflow 规则；
9. Coordinator；
10. wait。

### 6.6 Coordinator Bridge

Coordinator 处理需求对齐、冲突、范围变化、模糊 handoff、重试耗尽和最终完成判断。它只能产生 DispatchProposal，不能直接修改状态或调用 session。

### 6.7 Policy Validator 与 Dispatch Planner

派遣前依次验证：

1. Profile 属于 PanelTask Group；
2. AgentDescriptor skills/capabilities 与 objective 匹配；
3. input/output media types 可接受；
4. 当前状态允许该动作；
5. 没有相同 dedupe key；
6. session 可用或可排队；
7. hop/retry/no-op 限制未超出。

### 6.8 Context Compiler

Compiler 生成不可变 ContextSnapshot：

- 角色约束；
- PanelTask 目标和成功标准；
- WorkItem；
- AgentRun objective；
- 上游 AgentRun 引用；
- 相关 Message、Fact、Decision；
- 用户变更；
- 期望 Artifact 类型；
- Session Control Contract。

它不复制其他 session 的完整聊天历史。

### 6.9 Dispatcher 与 Watchdog

Dispatcher 使用持久化 mailbox、lease、deadline 和 retry。Watchdog 检测 pending 超时、lease 过期、未消费 handoff、已满足 barrier、全体 sleeping 和长期无状态进展。二者都通过事件反馈 Control Plane。

## 8. 标准信息流

```mermaid
sequenceDiagram
    actor User as 用户
    participant CP as Control Plane
    participant DB as Database
    participant Writer as Writer Session
    participant Reviewer as Reviewer Session
    participant Coord as Coordinator Session

    CP->>DB: 事务：AgentRun + WakeRequest + ContextSnapshot
    CP-->>Writer: 异步投递 WakeRequest
    Writer-->>CP: SessionResponse + Artifact + Handoff
    CP->>DB: 事务：Output + Event + Artifact + 状态
    CP->>DB: 事务：Review AgentRun + WakeRequest
    CP-->>Reviewer: 异步投递评审消息
    Reviewer-->>CP: review Artifact
    CP->>DB: 事务：Review Event + Barrier

    alt 评审通过且下一步明确
        CP->>DB: 推进 WorkItem
    else 需要修改
        CP-->>Writer: 同一/新 AgentRun 的修订消息
    else 存在冲突或阻塞
        CP-->>Coord: 请求语义决策
        Coord-->>CP: DispatchProposal
        CP->>DB: Policy 校验后持久化决策
    end

    opt 需要用户输入
        CP-->>User: input_required
        User-->>CP: 同一 AgentRun 的补充 Message
    end
```

### Reviewer Barrier

```mermaid
flowchart LR
    Commit[Writer Artifact] --> A[Reviewer A]
    Commit --> B[Reviewer B]
    Commit --> C[Reviewer C]
    A --> Barrier{Join Barrier}
    B --> Barrier
    C --> Barrier
    Barrier -->|未满足| Wait[Wait]
    Barrier -->|Request changes| Revision[Writer Revision]
    Barrier -->|Block| Coordinator[Coordinator]
    Barrier -->|Quorum reached| Summary[Summarizing]
```

## 9. 并发、一致性与恢复

- 每个 PanelTask 使用独立串行协调锁。
- 每个 SessionBinding 最多一个 running WakeRequest。
- 每个 AgentRun 可以有多个顺序 WakeRequest。
- `message_id`, `response_id`, `event_id`, `dedupe_key` 分别保证幂等。
- `state_version` 拒绝旧结果覆盖新状态。
- 状态、Decision、ContextSnapshot 和 Outbox 在同一事务提交。
- Provider 网络调用不进入数据库事务。
- WebSocket 在提交后广播；断线后通过 REST/Event Ledger 恢复。

## 10. 模块边界

```mermaid
flowchart LR
    API[API / UI Adapter] --> App[Application Services]
    Provider[Provider Adapter] --> App
    External[Future LF A2A Adapter] -.-> App
    App --> Domain[Domain: Workflow / AgentRun / Policy]
    App --> Ports[Repository & Dispatcher Ports]
    Infra[SQLAlchemy / SDK / WebSocket] --> Ports
```

Domain 不依赖 FastAPI、SQLAlchemy、WebSocket、Provider SDK 或官方 A2A SDK。

## 11. 验收标准

- 文档不声明内部协议兼容 LF A2A wire protocol。
- PanelTask、WorkItem、AgentRun、SessionBinding、WakeRequest 无语义重叠。
- `input_required/auth_required` 可在同一 AgentRun 内继续多轮。
- Message 只负责沟通，结果通过 Artifact 表达。
- AgentDescriptor 在派遣前参与能力校验。
- 后端重启、重复输出、busy session 和 stale output 都不会丢失或重复推进。
- UI 能解释当前状态、运行者、等待对象、Artifact 和最近一次派遣原因。

## Implemented v1 boundary

The backend now uses `ControlPlaneService` plus a durable `Dispatcher`. New Tasks bootstrap a
Coordinator AgentRun; message mentions and handoffs create persisted WakeRequests. Provider network
calls occur after lease commit. v1 dispatches one target at a time and intentionally omits join
barriers and quorum. The former `OrchestrationLoop` is no longer wired into application startup.

## Lifecycle, Context, and Session Ledger

A terminal task status closes one dispatch cycle; it does not make the task immutable. A later user message resumes the workflow, increments its state version, and creates a new Coordinator WakeRequest. Existing completed/canceled runs remain audit history. If an uncancelable Provider turn is still running, its SessionBinding remains busy until that call returns, preventing overlapping turns.

Context is role-scoped. Coordinator receives the current route envelope, bounded conversation route history, task description, and active member directory. Ordinary roles receive only the current objective, current inbound message, task identity/title, workflow version, and explicit references; their Provider Session already carries its own turn history.

`session_bindings` is the Control Plane authority for `(task, profile) → Provider Session`. `agent_sessions` is the provider-session ledger used by runtime diagnostics and legacy APIs. Dispatcher creation, restoration, telemetry, and startup reconciliation keep the ledger synchronized; it is not a second routing authority.
## Provider Session Titles

Session naming is a provider capability, not a Claude-specific Control Plane concern. `ProviderCapabilities.session_titles` advertises support, `SessionCreateRequest.session_title` carries the requested initial title, and `AgentProvider.rename_session()` provides post-creation rename. The runtime persists the resulting `session_title` metadata. Claude Code titles use `EditBoard [{display_name}|{role}:{profile_id}] task:{task_id[:8]}`. Because Claude creates its local transcript on the first real turn, the adapter defers an initial `FileNotFoundError` and applies the title after the first `ResultMessage`.
