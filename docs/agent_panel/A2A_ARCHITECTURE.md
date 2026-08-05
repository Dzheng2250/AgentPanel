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

> 先把它理解成“Control Plane 拿着遥控器，逐个叫醒黑盒 Agent 干活；Agent 只交回执，不自己调度别人”。完整组件图见 [§5 总体架构](#5-总体架构)。

```mermaid
flowchart LR
    User["👤 用户 / 前端<br/>提出任务、补充信息、审批工具"]

    CP["🎛️ Control Plane<br/><b>唯一遥控器</b><br/>决定：叫醒谁、说什么、是否等待"]

    Coord["🧭 Coordinator Session<br/>语义路由员<br/>判断下一步该找谁"]

    Agent["🤖 角色 Session<br/>黑盒执行者<br/>只完成本轮请求"]

    DB[("📒 数据库账本<br/>任务状态 / WakeRequest / 输出 / 审批")]

    User -->|用户消息| CP
    CP -->|记录事实| DB
    CP -->|① 需要判断路线| Coord
    Coord -->|② 提交路由回执| CP
    CP -->|③ 唤醒目标角色| Agent
    Agent -->|④ 提交工作回执| CP
    CP -->|更新状态、决定下一轮| DB
    CP -->|需要补充 / 审批 / 展示进度| User

    classDef user fill:#ecfeff,stroke:#06b6d4,color:#164e63;
    classDef control fill:#eef2ff,stroke:#6366f1,color:#312e81;
    classDef session fill:#fff7ed,stroke:#f97316,color:#7c2d12;
    classDef db fill:#f8fafc,stroke:#64748b,color:#334155;
    class User user;
    class CP control;
    class Coord,Agent session;
    class DB db;
```

最小心智模型：

1. **Control Plane 是唯一遥控器**：用户、Coordinator、普通角色都不能直接唤醒其它角色。
2. **Coordinator 只决定路线**：它提交“下一步找谁、转发什么内容、为什么”的路由回执。
3. **普通角色只完成本轮请求**：它提交工作回执；结果先回 Control Plane，不直接发给另一个角色。
4. **数据库是账本**：每次唤醒、审批、结果和错误都先落库，所以服务重启后可以恢复。

核心状态只需要先记这 4 个：

| 状态 | 白话含义 |
|---|---|
| `pending` | 已经决定要叫醒某个 session，但还没投递 |
| `running` | session 已被叫醒，正在执行本轮请求 |
| `approval_required` / `input_required` | 暂停，等用户审批工具或补充信息 |
| `completed` / `failed` / `paused` | 本轮或任务已经结束，不再自动往下跑 |

这张简图刻意不展示 API、Dispatcher、Context Builder、Provider Adapter 等内部部件；那些属于实现细节，放在下面的总体架构图里。

**5 条硬控制约束**（L2 强制）：

1. **L2 是唯一权威路由枢纽**。Worker 完成结果 → L2；L2 看到 `source != coordinator` 时强制 `wake_coordinator`；worker 不能直接 wake 另一个 worker。
2. **L2 只看结构化字段决策**。`decide_next(state, result) → Decision` 是纯函数，不读 `summary` / `outbound_message` / 自然语言；Coordinator 提交 `RoutingProposal`（`action` + `target_profile_id` + `objective` + `forwarded_content`）由 L2 服务端校验。
3. **L3 是权威，L2 内对象只作缓存**。所有状态转移走 DB 事务；服务重启 / 进程崩溃由 Reconciler 从 L3 重放。
4. **L4 是黑盒，LLM 不写内部 ID**。`message_id` / `request_id` / `state_version` / `in_reply_to_message_id` 由 L2 服务端注入；`submit_turn_result` 工具的 JSON-Schema 不暴露这些字段。
5. **L2 服务端校验后才推进状态**。MCP `submit_turn_result` 返回 `accepted` 只表示请求送达；`Pydantic` + `decide_next` 校验失败不会 advance state。

## 5. 总体架构

§5 只回答“系统由哪几块组成、谁依赖谁”。不要在这张图里表达所有状态流转；状态流转放到后面的 WakeRequest 状态机。

```mermaid
flowchart TB
    UI["前端 / API<br/>用户入口、审批、状态展示"]
    DB[("数据库账本<br/>权威事实与恢复依据")]

    subgraph CP["Control Plane"]
        Intake["Command / Result Intake<br/>接收用户命令、Agent 回执、审批结果"]
        Guard["Guard + Policy<br/>校验状态、目标、权限、重复提交"]
        Context["Context Builder<br/>生成最小上下文与提交协议"]
        Mailbox["WakeRequest Mailbox<br/>pending / leased / running / retry_pending"]
        Dispatch["Dispatcher + Reconciler<br/>lease、投递、超时恢复"]

        Intake --> Guard --> Context --> Mailbox --> Dispatch
        Dispatch -.恢复事件.-> Intake
    end

    subgraph Runtime["Provider Runtime"]
        SessionRuntime["AgentRuntimeService<br/>SessionBinding → ProviderSessionRef"]
        Adapter["ClaudeCodeProvider<br/>SDK 调用、MCP 注入、事件转换"]
        SessionRuntime --> Adapter
    end

    subgraph Sessions["Agent Sessions"]
        Coord["Coordinator<br/>语义路由 / RoutingProposal"]
        Roles["普通角色池<br/>执行任务 / 工作回执"]
    end

    UI -->|用户消息 / 审批 / 权限设置| Intake
    Intake -->|状态快照 / 等待用户| UI

    Intake <--> DB
    Guard <--> DB
    Mailbox <--> DB
    Dispatch <--> DB
    SessionRuntime <--> DB

    Dispatch -->|WakeRequest| SessionRuntime
    Adapter -->|唤醒协调者| Coord
    Adapter -->|唤醒被选中的普通角色| Roles
    Coord -->|RoutingProposal| Adapter
    Roles -->|outbound_message / 工作回执| Adapter
    Adapter -->|RuntimeEvent / submit_turn_result / tool approval| Intake

    classDef ui fill:#ecfeff,stroke:#06b6d4,color:#164e63;
    classDef cp fill:#eef2ff,stroke:#6366f1,color:#312e81;
    classDef runtime fill:#f0fdf4,stroke:#22c55e,color:#14532d;
    classDef agent fill:#fff7ed,stroke:#f97316,color:#7c2d12;
    classDef db fill:#f8fafc,stroke:#64748b,color:#334155;
    class UI ui;
    class Intake,Guard,Context,Mailbox,Dispatch cp;
    class SessionRuntime,Adapter runtime;
    class Coord,Roles agent;
    class DB db;
```

读图规则：

- **Coordinator 是路由脑**：它决定下一步应该交给哪个普通角色，以及转发什么业务内容。
- **Control Plane 是控制壳**：它接收输入、校验 Proposal、构造上下文、创建 WakeRequest、投递和恢复。
- **Provider Runtime 是连接器**：它负责 session 创建/恢复、Claude SDK 调用、MCP 注入和事件转换，不做语义路由。
- **普通角色池是执行者**：一次只接收 Control Plane 投递的一轮请求，结果回到 Control Plane，不直接找其它角色。
- **数据库是权威事实源**：保存消息、请求、session 绑定、输出、审批和决策；用于重启恢复和审计。

组件说明：

| 组件 | 负责 | 不负责 |
|---|---|---|
| Command / Result Intake | 接收用户命令、Agent 回执、工具审批结果，统一进入控制面 | 判断下一步找谁 |
| Guard + Policy | 校验状态版本、目标角色、权限、重复提交、终态、任务组成员 | 生成自然语言路由判断 |
| Context Builder | 为目标 session 生成最小上下文、角色目录和提交协议 | 塞入完整历史或内部元数据 |
| WakeRequest Mailbox | 持久化待投递请求及 `pending/leased/running/retry_pending` 状态 | 直接调用 Provider |
| Dispatcher + Reconciler | lease、投递、超时恢复、重启恢复 | 语义路由 |
| AgentRuntimeService | 维护 `SessionBinding`，创建/恢复 Provider session | 修改任务状态 |
| ClaudeCodeProvider | 调 Claude Code SDK，注入 EditBoard MCP，转换 RuntimeEvent | 解释业务目标 |
| Coordinator | 语义路由，输出 `RoutingProposal` | 修改任务状态、直接唤醒角色 |
| 普通角色池 | 执行本轮业务请求，输出工作回执 | 选择下一角色、直接转发消息 |
| 数据库账本 | 记录权威事实，支持恢复与审计 | 业务决策 |

### 5.1 WakeRequest 状态机

`WakeRequest` 是“某个 AgentRun 的一次投递”。它不是业务任务，也不是聊天消息。状态机按三条路径看：正常路径、人工暂停路径、故障恢复路径。

```mermaid
flowchart LR
    Start([创建]) --> Pending["pending<br/>已入队，未投递"]
    Pending -->|Dispatcher 获取 lease| Leased["leased<br/>已抢占，准备调用 Provider"]
    Leased -->|Provider turn 开始| Running["running<br/>Session 正在执行"]
    Running -->|有效 submit_turn_result| Completed["completed<br/>本次投递完成"]

    Running -->|Claude 请求工具审批| Approval["approval_required<br/>等待用户审批"]
    Approval -->|批准，callback 仍存在| Running
    Approval -->|批准，但 callback 丢失| Retry["retry_pending<br/>等待重新派发"]
    Approval -->|拒绝且无替代方案| Failed["failed<br/>本次投递失败"]

    Leased -->|进程崩溃 / lease 超时| Retry
    Running -->|Provider 中断 / lease 超时| Retry
    Retry -->|Reconciler 恢复| Pending

    Running -->|协议修复仍失败| Dead["dead_letter<br/>需要人工处置"]
    Failed --> Dead

    Pending -->|用户取消| Canceled["canceled<br/>用户取消"]
    Leased -->|用户取消| Canceled
    Retry -->|用户取消| Canceled

    Completed --> End([终态])
    Dead --> End
    Canceled --> End

    classDef normal fill:#ecfeff,stroke:#06b6d4,color:#164e63;
    classDef running fill:#eef2ff,stroke:#6366f1,color:#312e81;
    classDef wait fill:#fff7ed,stroke:#f97316,color:#7c2d12;
    classDef bad fill:#fef2f2,stroke:#ef4444,color:#7f1d1d;
    classDef done fill:#f0fdf4,stroke:#22c55e,color:#14532d;
    class Pending,Leased normal;
    class Running running;
    class Approval,Retry wait;
    class Failed,Dead bad;
    class Completed,Canceled,End done;
```

状态解释：

| 状态 | 含义 | 谁处理 |
|---|---|---|
| `pending` | 已决定要投递，但还没交给 Provider | Dispatcher 可领取 |
| `leased` | Dispatcher 已领取，正在准备调用 Provider | Dispatcher 持有 lease |
| `running` | Provider turn 正在执行 | Dispatcher 等待结果或事件 |
| `approval_required` | Provider 请求工具审批，自动调度暂停 | 前端用户审批，结果落库 |
| `retry_pending` | 运行中断或 callback 丢失，需要恢复派发 | Reconciler 重新排队 |
| `completed` | 收到有效结构化回执，本次投递完成 | Control Plane 推进下一步 |
| `failed` | 本次投递失败，但仍可被上层策略处理 | Control Plane / Coordinator 处理 |
| `dead_letter` | 自动修复失败或超过恢复上限 | 人工处置 |
| `canceled` | 用户取消本次投递 | 不再自动执行 |

关键约束：

- `pending` 和 `retry_pending` 是恢复入口，不能长期无人处理。
- `leased` 和 `running` 必须有 lease deadline，否则服务崩溃后会卡死。
- `approval_required` 不是失败；审批 callback 丢失时必须转为 `retry_pending`。
- `completed`、`dead_letter`、`canceled` 是终态，重复输出不能再次推进。

## 6. 四层协作模型

### 6.1 Workflow 生命周期

旧版文档里的 `Aligning → Planning → Executing → Verifying` 更像软件开发流水线，不适合当前“任意角色组 + Coordinator 路由”的通用 A2A。当前实现应按 `WorkflowState` 理解：

```mermaid
stateDiagram-v2
    [*] --> active: 任务创建
    active --> routing: 正在等待 Coordinator 或路由决策
    routing --> active: 已派发给目标角色
    active --> paused: 用户暂停 / 需要人工处置
    routing --> paused: 路由失败 / 无有效 Proposal
    paused --> active: 用户继续 / retry / replay
    active --> completed: Coordinator 提议完成且校验通过
    routing --> completed: 无待处理请求且任务完成
    active --> failed: 不可恢复错误
    routing --> failed: 重试耗尽
    active --> canceled: 用户取消
    paused --> canceled: 用户取消
    completed --> [*]
    failed --> [*]
    canceled --> [*]
```

### 6.2 AgentRun 生命周期

`AgentRun` 表示某个角色承担的一次有状态目标，不等于 Provider session。Provider session 可被同一任务同一角色复用，AgentRun 可以结束后再创建新的 Run。

```mermaid
stateDiagram-v2
    [*] --> working: 创建 AgentRun
    working --> input_required: Agent 请求用户补充
    working --> auth_required: Agent 请求认证或权限
    input_required --> working: 用户补充后继续
    auth_required --> working: 认证或审批完成后继续
    working --> completed: 有效结果已提交
    working --> failed: 执行失败或协议修复失败
    working --> rejected: Control Plane 拒绝非法结果
    completed --> [*]
    failed --> [*]
    rejected --> [*]
```

- 中断态：`input_required`, `auth_required`
- 运行态：`working`
- 终态：`completed`, `failed`, `rejected`
- `in_progress` 只作为旧协议兼容别名，不应出现在新图和新 Prompt 里。

### 6.3 Session Transport

SessionBinding 负责 Provider session 的创建、恢复、消息投递、流式展示、最终结果、interrupt 和 shutdown。它不更新 Workflow，也不决定下一个角色。

### 6.4 Future External A2A Adapter

未来 Adapter 负责官方 A2A AgentCard、Task、Message、Part、Artifact 与内部模型的转换。PanelTask 不得直接序列化成官方 Task；通常由一个 AgentRun 映射为一个外部 A2A Task。

## 7. 核心组件

### 7.1 Agent Directory

`AgentDescriptor` 是本地能力描述，借鉴 AgentCard：

- Profile 身份、角色和说明；
- skills 与 capabilities；
- input/output media types；
- streaming、cancel、resume 能力；
- backend adapter；
- URI 命名的 extensions。

Descriptor 用于本地选择，不作为官方 AgentCard 发布。

### 7.2 Protocol Gateway

Gateway 保存原始输出，提取唯一控制块，校验：

- schema/version；
- `panel_task_id`, `agent_run_id`, `session_binding_id`；
- message/response ID；
- correlation 和 state version；
- Part media type；
- Artifact 结构；
- extension URI。

合法输出投影成 AgentRun 状态、Message、Artifact 和 Workflow Event。解析失败产生 `protocol.invalid`，不使用其他 LLM猜测字段。

### 7.3 Event Ledger 与 AgentRun History

可靠事实包括：

- PanelTask/WorkItem 状态事件；
- AgentRun 状态历史；
- 完整 AgentRunMessage；
- Artifact 及其 Part；
- DispatchDecision；
- WakeRequest 状态。

流式 `stream.delta` 只用于 UI，可以丢失。关键状态和产物必须能通过数据库重新读取。

### 7.4 Reconciliation Engine

Reconciler 比较期望与实际状态：

```text
期望：WakeRequest 处于 pending，应投递给 frontend-impl
实际：SessionBinding 空闲，但请求长期未进入 running
差异：将请求恢复为 retry_pending 或重新排入 pending
```

它由新事件、周期扫描和启动恢复触发，只生成 DispatchPlan 或修复事件。

### 7.5 Decision Engine

固定优先级：

1. 重复/过期输入；
2. Workflow、AgentRun 或 WakeRequest 终态；
3. 协议错误与一次自动修复；
4. `input_required/auth_required/approval_required` 等等待态；
5. Provider 失败、超时与有限重试；
6. Coordinator Proposal 校验与执行；
7. 普通角色结果回流后唤醒 Coordinator；
8. 用户消息进入 Coordinator 路由；
9. 无可执行动作则 `wait` 或 `paused`。

v1 不做普通角色之间的直接交接，也不做 join barrier。所有语义路由都经过 Coordinator，但 Coordinator 的 Proposal 必须由 Control Plane 校验后才生效。

### 7.6 Coordinator Bridge

Coordinator 处理需求对齐、冲突、范围变化、模糊路由、重试耗尽和最终完成判断。它只能产生 RoutingProposal / DispatchProposal，不能直接修改状态或调用 session。

### 7.7 Policy Validator 与 Dispatch Planner

派遣前依次验证：

1. Profile 属于 PanelTask Group；
2. AgentDescriptor skills/capabilities 与 objective 匹配；
3. input/output media types 可接受；
4. 当前状态允许该动作；
5. 没有相同 dedupe key；
6. session 可用或可排队；
7. hop/retry/no-op 限制未超出。

### 7.8 Context Compiler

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

### 7.9 Dispatcher 与 Watchdog

Dispatcher 使用持久化 mailbox、lease、deadline 和 retry。Watchdog / Reconciler 检测 pending 超时、lease 过期、approval callback 丢失、retry_pending 未恢复、全体 sleeping 和长期无状态进展。二者都通过事件反馈 Control Plane。

## 8. 标准信息流

旧版 Writer / Reviewer / Barrier 流程已经不再是 v1 主路径。当前实现采用 Coordinator 中心路由，但物理投递必须经过 `WakeRequest → Dispatcher → SessionBinding`，不能画成 Control Plane 直接调用 session。

```mermaid
sequenceDiagram
    autonumber
    actor User as 用户
    participant CP as Control Plane
    participant DB as 数据库
    participant D as Dispatcher
    participant Coord as Coordinator Session
    participant Worker as 普通角色 Session

    User->>CP: 用户消息（@角色只作为路由建议）
    CP->>DB: 事务：保存 A2AMessage(user_request)
    CP->>DB: 事务：创建 Coordinator AgentRun + WakeRequest(pending) + ContextSnapshot

    D->>DB: lease Coordinator WakeRequest，pending → leased → running
    D->>Coord: 投递路由上下文、成员目录、routing 提交要求
    Coord->>D: submit_turn_result(routing_action, target_profile_id, forwarded_content)
    D->>CP: 提交 Coordinator 结构化回执
    CP->>DB: 事务：保存 SessionOutput，校验 Proposal，写 DispatchDecision

    alt Proposal 合法且目标可运行
        CP->>DB: 事务：创建 delegation message + Worker AgentRun + WakeRequest(pending)
        D->>DB: lease Worker WakeRequest，pending → leased → running
        D->>Worker: 投递本轮 objective + forwarded_content + submit 要求
        Worker->>D: submit_turn_result(outbound_message / result)
        D->>CP: 提交 Worker 结构化回执
        CP->>DB: 事务：保存 SessionOutput / result message
        CP->>DB: 事务：创建下一轮 Coordinator WakeRequest(pending)
    else Proposal 非法或目标不可用
        CP->>DB: 事务：记录拒绝原因 / protocol.invalid / failed decision
        CP->>DB: 事务：创建 Coordinator 修正 WakeRequest 或暂停为 input_required
    else 需要用户介入
        CP->>DB: 事务：标记 input_required / approval_required
        CP-->>User: 通过 API/WS 展示补充输入或工具审批
    end
```

这条流的核心约束：

- 用户 `@某角色` 不直接创建目标角色 WakeRequest，只作为 Coordinator 的路由建议。
- Control Plane 不直接调用 Coordinator 或普通角色；所有 session 唤醒都通过 `WakeRequest` 和 Dispatcher。
- 普通角色不能直接把结果转发给另一个普通角色；结果必须先落库，再触发下一轮 Coordinator 路由。
- Coordinator 只能提交 Proposal；目标是否合法、是否属于当前任务组、是否能被唤醒，由 Control Plane 校验。
- 所有可恢复节点都落在数据库：A2AMessage、WakeRequest、ContextSnapshot、SessionOutput、DispatchDecision、ToolApprovalRequest。

### 未来：并行 Barrier（v1 未实现）

并行评审、quorum、join barrier 不是当前 v1 的调度能力。保留这个目标态只用于说明未来方向，不能把它当作当前实现或 Prompt 约束。

```mermaid
flowchart LR
    Start[同一输入] -.未来并行派发.-> A[Reviewer A]
    Start -.未来并行派发.-> B[Reviewer B]
    Start -.未来并行派发.-> C[Reviewer C]
    A -.结果.-> Barrier{Join Barrier}
    B -.结果.-> Barrier
    C -.结果.-> Barrier
    Barrier -.未到齐.-> Wait[wait]
    Barrier -.到齐.-> Coord[Coordinator 汇总 / 冲突处理]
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

模块边界按“谁允许依赖谁”理解，不按运行顺序理解：

```mermaid
flowchart TB
    UI["Frontend<br/>TaskDetail / Control Plane Panel"] --> API["FastAPI Routes<br/>tasks / control_plane / approvals"]
    API --> Service["ControlPlaneService<br/>应用服务入口"]
    Service --> Domain["Domain Rules<br/>Decision / Policy / Submission Schema"]
    Service --> Repo["Repositories / SQLAlchemy Models"]
    Service --> Dispatcher["Dispatcher / Reconciler"]
    Dispatcher --> Runtime["AgentRuntimeService"]
    Runtime --> Provider["Provider Adapter<br/>ClaudeCodeProvider"]
    Provider --> SDK["Claude Code SDK / MCP"]
    Repo --> DB[("SQLite")]

    Domain -.不得依赖.-> API
    Domain -.不得依赖.-> Provider
    Domain -.不得依赖.-> SDK
```

边界规则：

- `Domain Rules` 不依赖 FastAPI、SQLAlchemy session、WebSocket、Provider SDK 或 Claude 专有类型。
- `ControlPlaneService` 可以编排 Repository、Decision、Dispatcher，但不直接调用 Claude SDK。
- `Dispatcher / Runtime` 负责 Provider 调用和恢复，不决定语义路由。
- `Provider Adapter` 只做外部 SDK 适配和事件转换，不读写业务数据库。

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
Coordinator AgentRun; user messages and Coordinator proposals create persisted WakeRequests. Provider network
calls occur after lease commit. v1 dispatches one target at a time and intentionally omits join
barriers and quorum. The former `OrchestrationLoop` is no longer wired into application startup.

## Lifecycle, Context, and Session Ledger

A terminal task status closes one dispatch cycle; it does not make the task immutable. A later user message resumes the workflow, increments its state version, and creates a new Coordinator WakeRequest. Existing completed/canceled runs remain audit history. If an uncancelable Provider turn is still running, its SessionBinding remains busy until that call returns, preventing overlapping turns.

Context is role-scoped. Coordinator receives the current route envelope, bounded conversation route history, task description, and active member directory. Ordinary roles receive only the current objective, current inbound message, task identity/title, workflow version, and explicit references; their Provider Session already carries its own turn history.

`session_bindings` is the Control Plane authority for `(task, profile) → Provider Session`. `agent_sessions` is the provider-session ledger used by runtime diagnostics and legacy APIs. Dispatcher creation, restoration, telemetry, and startup reconciliation keep the ledger synchronized; it is not a second routing authority.

## Provider Session Titles

Session naming is a provider capability, not a Claude-specific Control Plane concern. `ProviderCapabilities.session_titles` advertises support, `SessionCreateRequest.session_title` carries the requested initial title, and `AgentProvider.rename_session()` provides post-creation rename. The runtime persists the resulting `session_title` metadata. Claude Code titles use `EditBoard [{display_name}|{role}:{profile_id}] task:{task_id[:8]}`. Because Claude creates its local transcript on the first real turn, the adapter defers an initial `FileNotFoundError` and applies the title after the first `ResultMessage`.

## Claude Code 权限模式与工具审批（实现态）

Control Plane 不限制 Claude Code 原生工具集合，只在 Provider 层追加 EditBoard MCP server。每个任务内的角色都有独立的 `permission_mode`，由任务详情页设置并在 Dispatcher 创建 `TurnRequest` 时传给 Claude Code SDK。支持值保持 Claude Code 原生枚举：`default`、`acceptEdits`、`plan`、`auto`、`dontAsk`、`bypassPermissions`。

当 Claude Code 通过 SDK `can_use_tool` 请求工具审批时，协议工具 `mcp__editboard__submit_turn_result` 直接放行；其它工具调用被记录为 `tool_approval_requests`，当前 `WakeRequest` 进入 `approval_required`，前端展示角色、工具名和参数供用户批准或拒绝。若服务重启导致 SDK 回调丢失，批准后同一 `WakeRequest` 会进入 `retry_pending`，由 Dispatcher 重新派发同一个任务上下文。

## Claude Code 模型目录与 Session 内切换（实现态）

模型选择是 Provider 能力，不属于 Coordinator 的语义路由职责。通用 Provider 契约通过 `ProviderModelCatalog`、`ProviderCapabilities.model_catalog/model_selection/in_session_model_switch` 和 `list_models()` 暴露能力；当前只有 `claude-code` 实现。

Claude Provider 使用一个不发送 Prompt 的临时 SDK Client，从本地 Claude Code 初始化结果 `get_server_info()["models"]` 读取当前环境实际可选的模型。Provider **只提取 `models`**；`account`、commands、agents 等其它初始化信息不会保存、记录或返回前端，也不会调用 Anthropic `/v1/models`。

模型配置作用域固定为“任务 × 角色”，与 `(task_id, profile_id)` 的 SessionBinding 对齐。Dispatcher 在领取 WakeRequest 后读取配置，并为该次 Turn 固定 `model_id`：

- 正在运行的 Turn 不会被设置变更打断；
- 修改配置从该角色的下一个 Turn 生效；
- 协议修复 Turn 沿用原 WakeRequest 已固定的模型；
- 已有 Claude Session 调用 SDK `set_model()`，不会创建新 Session，也不会清空历史；
- 新 Session 在创建选项中携带模型；
- `default` 表示清除显式覆盖，交由 Claude Code 选择默认模型。

Session 账本记录请求模型和当前活动模型，SessionOutput 同时记录 `requested_model_id` 与 Provider 实际报告的 `actual_model_id`。两者必须区分，以便审计别名、网关映射或 Provider 路由造成的差异。
