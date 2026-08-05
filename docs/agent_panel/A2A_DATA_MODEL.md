# Agent Panel Control Plane 数据与状态模型

> 状态：目标态设计（v1.1）  
> 架构见 [A2A_ARCHITECTURE.md](./A2A_ARCHITECTURE.md) · 接口见 [A2A_API.md](./A2A_API.md) · 对齐说明见 [LF_A2A_ALIGNMENT.md](./LF_A2A_ALIGNMENT.md)

## 1. 建模原则

- Event Ledger 保存不可变事实，Projection 保存可重建当前状态。
- PanelTask、WorkItem、AgentRun、SessionBinding、WakeRequest 分层建模。
- Message 用于沟通，Artifact 用于任务产物。
- Part 统一承载 text、data、url 和 raw 等内容形态。
- Provider 原始输出永久保留，结构化结果单独投影。
- JSON 字段必须有版本化 Schema；扩展字段必须使用 URI 命名空间。
- 时间统一为 UTC ISO 8601，ID 使用 UUID。

## 2. 核心关系

```mermaid
erDiagram
    TASK ||--|| TASK_WORKFLOW : owns
    TASK ||--o{ WORK_ITEM : contains
    TASK ||--o{ WORKFLOW_EVENT : records
    TASK ||--o{ SESSION_BINDING : binds
    TASK ||--o{ AGENT_RUN : coordinates

    AGENT_PROFILE ||--|| AGENT_DESCRIPTOR : describes
    AGENT_PROFILE ||--o{ SESSION_BINDING : instantiates

    WORK_ITEM ||--o{ AGENT_RUN : delegates
    SESSION_BINDING ||--o{ AGENT_RUN : executes
    AGENT_RUN ||--o{ AGENT_RUN_STATUS_HISTORY : transitions
    AGENT_RUN ||--o{ AGENT_RUN_MESSAGE : converses
    AGENT_RUN ||--o{ ARTIFACT : produces
    AGENT_RUN ||--o{ WAKE_REQUEST : receives

    AGENT_RUN_MESSAGE ||--|{ MESSAGE_PART : contains
    ARTIFACT ||--|{ ARTIFACT_PART : contains

    DISPATCH_DECISION ||--o| CONTEXT_SNAPSHOT : compiles
    DISPATCH_DECISION ||--o| WAKE_REQUEST : creates
    CONTEXT_SNAPSHOT ||--|| WAKE_REQUEST : supplies
    SESSION_BINDING ||--o{ WAKE_REQUEST : queues
    WAKE_REQUEST ||--o{ SESSION_OUTPUT : returns

    JOIN_BARRIER ||--|{ JOIN_BARRIER_MEMBER : waits_for
    AGENT_RUN ||--o{ JOIN_BARRIER_MEMBER : contributes
```

## 3. 状态模型

### 3.1 PanelTask Workflow

| 维度 | 状态 |
|---|---|
| `phase` | `created`, `aligning`, `planning`, `executing`, `verifying`, `completed` |
| `status` | `active`, `waiting_user`, `paused`, `completed`, `failed`, `canceled` |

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
    Created --> Canceled
    Aligning --> Canceled
    Planning --> Canceled
    Executing --> Canceled
    Verifying --> Canceled
```

### 3.2 WorkItem

`pending`, `blocked`, `ready`, `assigned`, `running`, `reviewing`, `revision`, `summarizing`, `done`, `canceled`

### 3.3 AgentRun

`submitted`, `working`, `input_required`, `auth_required`, `completed`, `failed`, `canceled`, `rejected`

```mermaid
stateDiagram-v2
    [*] --> Submitted
    Submitted --> Working
    Working --> InputRequired
    Working --> AuthRequired
    InputRequired --> Working
    AuthRequired --> Working
    Working --> Completed
    Working --> Failed
    Working --> Canceled
    Working --> Rejected
```

### 3.4 SessionBinding

`initializing`, `sleeping`, `queued`, `running`, `failed`, `inactive`

### 3.5 WakeRequest

`pending`, `leased`, `running`, `retry_pending`, `completed`, `failed`, `timed_out`, `canceled`, `dead_letter`

这五类状态不得互换使用。`blocked` 是 WorkItem 状态或 AgentRun 状态原因；`no_action` 只属于 DispatchDecision。

## 4. Agent 与能力

### 4.1 `agent_descriptors`

本地能力描述，借鉴 AgentCard，但不作为官方 AgentCard 发布。

| 字段 | 类型 | 说明 |
|---|---|---|
| `agent_profile_id` | TEXT | PK, FK agent_profiles.id |
| `descriptor_version` | TEXT | 非空 |
| `skills_json` | TEXT | 结构化技能列表 |
| `capabilities_json` | TEXT | streaming/cancel/resume 等 |
| `input_modes_json` | TEXT | MIME type 数组 |
| `output_modes_json` | TEXT | MIME type 数组 |
| `backend_adapter` | TEXT | 非空 |
| `extensions_json` | TEXT | URI 数组 |
| `metadata_json` | TEXT | URI 命名对象 |
| `created_at` | TEXT | 非空 |
| `updated_at` | TEXT | 非空 |

Planner 必须在创建 AgentRun 前校验 Descriptor。

## 5. 编排聚合

### 5.1 `task_workflows`

| 字段 | 类型 | 说明 |
|---|---|---|
| `task_id` | TEXT | PK |
| `context_id` | TEXT | 唯一，Panel 协作上下文 ID |
| `phase` | TEXT | 非空 |
| `status` | TEXT | 非空 |
| `state_version` | INTEGER | 单调递增 |
| `active_work_item_id` | TEXT | 可空 |
| `waiting_reason` | TEXT | 可空 |
| `expected_action` | TEXT | 可空 |
| `last_event_id` | TEXT | 可空 |
| `last_progress_at` | TEXT | 非空 |
| `hop_count` | INTEGER | 默认 0 |
| `coordinator_noop_count` | INTEGER | 默认 0 |
| `created_at` | TEXT | 非空 |
| `updated_at` | TEXT | 非空 |

### 5.2 `workflow_events`

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | TEXT | PK |
| `task_id` | TEXT | 非空 |
| `work_item_id` | TEXT | 可空 |
| `agent_run_id` | TEXT | 可空 |
| `type` | TEXT | `subject.verb` |
| `source_profile_id` | TEXT | 可空 |
| `source_session_binding_id` | TEXT | 可空 |
| `correlation_id` | TEXT | 可空 |
| `causation_id` | TEXT | 可空 |
| `external_id` | TEXT | 可空 |
| `state_version` | INTEGER | 接受事件时版本 |
| `schema_version` | TEXT | 非空 |
| `payload_json` | TEXT | 非空 |
| `created_at` | TEXT | 非空 |
| `processed_at` | TEXT | 可空 |

约束：

- `UNIQUE(task_id, external_id)`，external ID 非空时生效；
- Event payload 不可修改；
- 只允许补写 `processed_at`。

## 6. AgentRun 与多轮消息

### 6.1 `agent_runs`

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | TEXT | PK |
| `task_id` | TEXT | 非空 |
| `context_id` | TEXT | 非空 |
| `work_item_id` | TEXT | 可空 |
| `session_binding_id` | TEXT | 非空 |
| `profile_id` | TEXT | 非空 |
| `state` | TEXT | AgentRun 状态 |
| `objective` | TEXT | 非空 |
| `reference_agent_run_id` | TEXT | 可空，上游 handoff |
| `state_version` | INTEGER | 单调递增 |
| `status_reason` | TEXT | 可空 |
| `last_message_id` | TEXT | 可空 |
| `last_artifact_id` | TEXT | 可空 |
| `started_at` | TEXT | 可空 |
| `finished_at` | TEXT | 可空 |
| `created_at` | TEXT | 非空 |
| `updated_at` | TEXT | 非空 |

一个 AgentRun 可因 `input_required` 接受多个 WakeRequest；恢复时不得创建新 AgentRun。

### 6.2 `agent_run_status_history`

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | TEXT | PK |
| `agent_run_id` | TEXT | 非空 |
| `from_state` | TEXT | 可空 |
| `to_state` | TEXT | 非空 |
| `message_id` | TEXT | 可空，状态说明 |
| `event_id` | TEXT | 非空 |
| `recorded_at` | TEXT | 非空 |

### 6.3 `agent_run_messages`

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | TEXT | PK，消息创建方生成 |
| `agent_run_id` | TEXT | 非空 |
| `context_id` | TEXT | 非空 |
| `role` | TEXT | `user`, `agent`, `system` |
| `purpose` | TEXT | `instruction`, `clarification`, `status`, `comment` |
| `reference_agent_run_ids_json` | TEXT | 默认 `[]` |
| `extensions_json` | TEXT | URI 数组 |
| `metadata_json` | TEXT | URI 命名对象 |
| `created_at` | TEXT | 非空 |

### 6.4 `message_parts`

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | TEXT | PK |
| `message_id` | TEXT | 非空 |
| `position` | INTEGER | 非空 |
| `content_type` | TEXT | `text`, `data`, `url`, `raw` |
| `media_type` | TEXT | MIME type |
| `text_value` | TEXT | 可空 |
| `data_json` | TEXT | 可空 |
| `url` | TEXT | 可空 |
| `raw_blob` | BLOB | 可空 |
| `filename` | TEXT | 可空 |
| `metadata_json` | TEXT | 默认 `{}` |

每行只能设置一种内容值；`UNIQUE(message_id, position)`。

## 7. Artifact

### 7.1 `artifacts`

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | TEXT | PK，在 AgentRun 内唯一 |
| `agent_run_id` | TEXT | 非空 |
| `task_id` | TEXT | 非空 |
| `work_item_id` | TEXT | 可空 |
| `artifact_type` | TEXT | `commit`, `diff`, `plan`, `review`, `report`, `file`, `other` |
| `name` | TEXT | 非空 |
| `description` | TEXT | 可空 |
| `version` | INTEGER | 默认 1 |
| `extensions_json` | TEXT | URI 数组 |
| `metadata_json` | TEXT | URI 命名对象 |
| `created_at` | TEXT | 非空 |
| `updated_at` | TEXT | 非空 |

### 7.2 `artifact_parts`

字段与 `message_parts` 相同，以 `artifact_id` 代替 `message_id`。Artifact 可以包含多个 text/data/file Part。结果不得只写入 Message 文本。

## 8. Session 与可靠派遣

### 8.1 `session_bindings`

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | TEXT | PK |
| `task_id` | TEXT | 非空 |
| `agent_profile_id` | TEXT | 非空 |
| `backend_name` | TEXT | 非空 |
| `backend_session_id` | TEXT | 可空 |
| `cwd` | TEXT | 非空 |
| `status` | TEXT | 非空 |
| `current_request_id` | TEXT | 可空 |
| `lease_owner` | TEXT | 可空 |
| `lease_until` | TEXT | 可空 |
| `last_active_at` | TEXT | 非空 |
| `failure_count` | INTEGER | 默认 0 |
| `total_cost_usd` | REAL | 默认 0 |
| `metadata_json` | TEXT | 默认 `{}` |
| `created_at` | TEXT | 非空 |
| `updated_at` | TEXT | 非空 |

约束：`UNIQUE(task_id, agent_profile_id)`；SessionBinding running 时必须引用唯一 WakeRequest。

### 8.2 `wake_requests`

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | TEXT | PK |
| `message_id` | TEXT | 非空，输入 AgentRunMessage |
| `agent_run_id` | TEXT | 非空 |
| `task_id` | TEXT | 非空 |
| `target_session_binding_id` | TEXT | 非空 |
| `trigger_event_id` | TEXT | 非空 |
| `dispatch_decision_id` | TEXT | 非空 |
| `context_snapshot_id` | TEXT | 非空 |
| `status` | TEXT | 非空 |
| `priority` | INTEGER | 0–100 |
| `attempt` | INTEGER | 默认 0 |
| `max_attempts` | INTEGER | 默认 2 |
| `dedupe_key` | TEXT | 唯一 |
| `available_at` | TEXT | 非空 |
| `deadline_at` | TEXT | 非空 |
| `lease_owner` | TEXT | 可空 |
| `lease_until` | TEXT | 可空 |
| `result_event_id` | TEXT | 可空 |
| `last_error_json` | TEXT | 可空 |
| `created_at` | TEXT | 非空 |
| `updated_at` | TEXT | 非空 |

### 8.3 `session_outputs`

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | TEXT | PK |
| `response_id` | TEXT | 可空，合法响应时唯一 |
| `task_id` | TEXT | 非空 |
| `agent_run_id` | TEXT | 非空 |
| `session_binding_id` | TEXT | 非空 |
| `wake_request_id` | TEXT | 非空 |
| `raw_text` | TEXT | 非空 |
| `envelope_json` | TEXT | 可空 |
| `contract_version` | TEXT | 可空 |
| `protocol_status` | TEXT | 非空 |
| `validation_errors_json` | TEXT | 默认 `[]` |
| `result_event_id` | TEXT | 可空 |
| `cost_usd` | REAL | 默认 0 |
| `duration_ms` | INTEGER | 默认 0 |
| `created_at` | TEXT | 非空 |

原始输出解析后投影为 AgentRun 状态、Message、Part 和 Artifact。

## 9. 决策、上下文与 Barrier

`dispatch_decisions` 保留 action、target、reason、state version、proposal 和 policy result；`no_action` 只在此表表达。

`context_snapshots` 增加：

- `agent_run_id`
- `message_id`
- `reference_agent_run_ids_json`
- `accepted_output_modes_json`
- `extensions_json`

`join_barriers` 与 `join_barrier_members` 使用 AgentRun ID 聚合多个评审结果，不直接依赖 session。

## 10. 合法迁移表

| 实体 | From | To | 触发 |
|---|---|---|---|
| AgentRun | submitted | working | Dispatcher 成功开始 |
| AgentRun | working | input_required | Agent 请求补充信息 |
| AgentRun | input_required | working | 新 Message 投递 |
| AgentRun | working | auth_required | Provider 请求认证 |
| AgentRun | auth_required | working | 认证完成 |
| AgentRun | working | completed | 最终结果与 Artifact 已持久化 |
| AgentRun | working | failed | 不可恢复错误 |
| AgentRun | submitted/working | canceled | 用户或 Control Plane 取消 |
| AgentRun | submitted/working | rejected | Agent 明确拒绝 |
| WakeRequest | pending | leased | Worker 获取 lease |
| WakeRequest | leased | running | Provider 调用开始 |
| WakeRequest | running | completed | Output/Event 事务完成 |
| WakeRequest | running | retry_pending | 可重试失败 |
| WakeRequest | retry_pending | pending | 到达 available_at |
| WakeRequest | running | dead_letter | 重试耗尽 |

未列出的自动迁移一律拒绝。

## 11. 事务边界

### 输入事务

```text
SessionOutput
+ AgentRunMessage / Parts
+ Artifact / Parts
+ AgentRun status history
+ WorkflowEvent
+ 公开 Message 投影（如有）
```

### 协调事务

```text
校验 state_version
+ State Reducer
+ DispatchDecision
+ ContextSnapshot
+ AgentRun / WakeRequest
+ 标记 Event processed
+ 更新 Workflow Projection
```

### 派遣完成事务

```text
WakeRequest 状态
+ SessionBinding 状态
+ SessionOutput
+ WorkflowEvent
```

Provider 网络调用永远不进入数据库事务。

## 12. Migration 策略

1. 新建 AgentDescriptor、AgentRun、Message/Part、Artifact/Part 表；
2. 新建控制面 Event、Workflow、Decision、Snapshot 和 Outbox 表；
3. 将现有 AgentSession 回填为 task-scoped SessionBinding；
4. 将 commit/decision/summary 消息回填为 Artifact；
5. shadow mode 双写并比较状态；
6. 切换读取与派遣路径；
7. 停止旧 Router/Loop 写入；
8. 后续 migration 删除废弃字段。

## Implemented v1 notes

The models in `db/control_plane_models.py` are the executable schema. v1 includes workflow,
descriptor, run/message, session binding, request, output, artifact, decision, snapshot and event
tables. Additive startup compatibility upgrades and session-ledger reconciliation keep existing
development databases usable; destructive prototype migrations are not attempted.
`UNIQUE(task_id, agent_profile_id)` protects SessionBinding and WakeRequest `dedupe_key` plus
SessionOutput `wake_request_id` provide idempotency.

## Session Table Authority

- `session_bindings` owns Control Plane routing state, mailbox occupancy, and the external Provider Session selected for a task/profile.
- `agent_sessions` records the actual Provider Session lifecycle, activity, metadata, and cumulative cost for diagnostics and compatibility.
- `session_bindings.external_session_id` maps to `agent_sessions.session_id`. Startup reconciliation backfills missing ledger rows idempotently.
- Task completion or abort does not delete either record. A later user message can resume the workflow and reuse the binding. Task deletion archives the provider-session ledger according to the existing retention policy.

## 9. 权限模式与工具审批表

### `task_agent_permissions`

任务内角色的 Claude Code 权限模式配置。唯一约束为 `(task_id, agent_profile_id)`。默认模式为 `default`，可选值为 `default`、`acceptEdits`、`plan`、`auto`、`dontAsk`、`bypassPermissions`。该表是任务级配置，不修改全局 `agent_profiles`。

### `tool_approval_requests`

Claude Code SDK `can_use_tool` 触发的持久化审批请求。记录 `task_id`、`wake_request_id`、`agent_run_id`、`session_binding_id`、`profile_id`、`tool_name`、`tool_input_json`、`tool_use_id`、`permission_context_json`、`status`、审批原因和时间戳。唯一约束为 `(wake_request_id, tool_use_id)`，避免同一次工具调用重复生成审批卡片。

新增 WakeRequest 状态：`approval_required`。该状态表示 Provider turn 正等待用户审批，不参与 `lease_next()`。若审批回调仍在进程内，用户决定会直接返回 SDK；若回调已因重启丢失，批准会把 WakeRequest 放回 `retry_pending`，拒绝会标记失败。

## 10. 任务角色模型配置与执行模型

### `task_agent_models`

保存“任务 × 角色”的 Provider 模型选择：

| 字段 | 含义 |
|---|---|
| `task_id` | 所属任务 |
| `agent_profile_id` | Coordinator 或任务组 active 角色 |
| `provider` | Provider 标识；第一版为 `claude-code` |
| `model_id` | Provider 模型目录中的确定性 ID；`default` 表示不覆盖 Provider 默认值 |
| `updated_at` | 最近修改时间 |

唯一约束为 `(task_id, agent_profile_id)`。该配置不修改全局 `agent_profiles`。新任务初始化值依次取 AgentProfile 的 Provider 配置、服务默认模型、Provider 默认值。

### Session 与 Output 模型字段

- `session_bindings` / `agent_sessions.metadata_json` 记录 `requested_model_id` 和 `active_model_id`，用于恢复 Session 后重新应用任务配置。
- `session_outputs` 记录 `requested_model_id` 与 `actual_model_id`。前者是该 WakeRequest 开始时固定的配置，后者来自 Provider 运行时事件。
- 更新 `task_agent_models` 不修改已运行 WakeRequest；协议修复继续使用该请求固定的模型。
- 模型切换不会生成新的 SessionBinding 或 Provider Session，只改变下一个 Turn 的执行模型。

Claude 模型目录不持久化 SDK 初始化结果本身。缓存只保存从 `get_server_info()["models"]` 归一化出的模型条目，账号和其它初始化信息必须在 Provider 边界丢弃。
