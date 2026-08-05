# Agent Panel Session Contract、REST 与 WebSocket 接口设计

> 状态：目标态设计（v1.1）  
> 本文定义内部 Session Control Contract，**不声明兼容 Linux Foundation A2A wire protocol**。  
> 架构见 [A2A_ARCHITECTURE.md](./A2A_ARCHITECTURE.md) · 数据模型见 [A2A_DATA_MODEL.md](./A2A_DATA_MODEL.md) · 对齐说明见 [LF_A2A_ALIGNMENT.md](./LF_A2A_ALIGNMENT.md)

## 1. 接口分层

1. **Internal Session Control Contract**：Control Plane 与本地 Provider Session Adapter 的逻辑协议；
2. **REST API**：Frontend、CLI 和用户控制；
3. **WebSocket API**：已提交状态的实时通知与非可靠流式展示；
4. **Future External A2A Adapter**：未来可选，不属于 v1.1 实现范围。

新 REST 接口使用 `/api/v1`。旧 `/api` 在迁移期只做兼容。

## 2. 通用约定

- JSON 使用 UTF-8，时间使用 UTC ISO 8601，ID 使用 UUID；
- 写请求支持 `Idempotency-Key`；
- 状态写入携带 `expected_state_version`；
- 列表使用 cursor pagination；
- MIME type 标识 Part 内容；
- 扩展使用 URI 数组和 URI 命名 metadata；
- 未知枚举和不支持的 required extension 必须拒绝。

错误结构：

```json
{
  "error": {
    "code": "workflow_version_conflict",
    "message": "Task state changed; reload and retry.",
    "details": {
      "expected_version": 12,
      "actual_version": 13
    },
    "request_id": "uuid"
  }
}
```

## 3. Internal Session Control Contract

### 3.1 Part

Part 只能包含一种 content：

```json
{
  "content": {
    "text": "请实现登录接口"
  },
  "media_type": "text/plain",
  "filename": null,
  "metadata": {}
}
```

其他合法 content 形态：

```json
[
  {
    "data": {
      "acceptance_criteria": ["返回 200", "写入 session"]
    }
  },
  {
    "url": "file:///workspace/spec.md"
  },
  {
    "raw": "base64-encoded-bytes"
  }
]
```

数组仅用于展示三种替代形态；实际 Part 的 `content` 只能选择其中一种。

### 3.2 WakeRequest

WakeRequest 是 AgentRun 内的一次输入 Message：

```json
{
  "contract_version": "1.1",
  "request_id": "uuid",
  "message_id": "uuid",
  "panel_task_id": "uuid",
  "context_id": "uuid",
  "work_item_id": "uuid|null",
  "agent_run_id": "uuid",
  "reference_agent_run_ids": ["upstream-agent-run-id"],
  "target": {
    "profile_id": "frontend-impl",
    "role": "writer",
    "session_binding_id": "uuid"
  },
  "trigger": {
    "type": "handoff",
    "event_id": "uuid",
    "from_profile_id": "backend-impl"
  },
  "objective": "根据接口 Artifact 完成前端接入",
  "workflow": {
    "phase": "executing",
    "status": "active",
    "state_version": 12
  },
  "parts": [
    {
      "content": {
        "text": "实现登录页面和错误状态"
      },
      "media_type": "text/plain"
    },
    {
      "content": {
        "data": {
          "source_artifact_ids": ["artifact-api-contract"]
        }
      },
      "media_type": "application/json"
    }
  ],
  "accepted_output_modes": [
    "text/plain",
    "application/json",
    "text/x-diff"
  ],
  "response_contract": {
    "schema": "agent-panel.session-response",
    "version": "1.1"
  },
  "extensions": [
    "https://editboard.local/extensions/git/v1"
  ],
  "metadata": {
    "https://editboard.local/extensions/git/v1": {
      "workspace": "D:/workspace/project"
    }
  },
  "deadline_at": "2026-07-04T12:00:00Z"
}
```

`request_id` 是投递 correlation；`message_id` 是多轮历史中的消息身份；`agent_run_id` 在中断态恢复时保持不变。

### 3.3 SessionResponse

```json
{
  "contract_version": "1.1",
  "response_id": "uuid",
  "correlation_id": "wake-request-id",
  "message_id": "uuid",
  "panel_task_id": "uuid",
  "context_id": "uuid",
  "work_item_id": "uuid|null",
  "agent_run_id": "uuid",
  "session_binding_id": "uuid",
  "profile_id": "frontend-impl",
  "based_on_state_version": 12,
  "state": "completed",
  "final": true,
  "status_message": {
    "role": "agent",
    "purpose": "status",
    "parts": [
      {
        "content": {
          "text": "前端接口接入完成"
        },
        "media_type": "text/plain"
      }
    ]
  },
  "artifacts": [
    {
      "artifact_id": "uuid",
      "artifact_type": "commit",
      "name": "Frontend login integration",
      "description": "页面、API client 和错误状态",
      "parts": [
        {
          "content": {
            "data": {
              "sha": "abc123",
              "files": ["frontend/src/pages/Login.tsx"]
            }
          },
          "media_type": "application/json"
        }
      ],
      "extensions": [],
      "metadata": {}
    }
  ],
  "handoff": {
    "recommended_profile_id": "code-reviewer",
    "recommended_role": "reviewer",
    "objective": "评审登录页面接入",
    "reference_agent_run_ids": ["uuid"]
  },
  "extensions": [],
  "metadata": {}
}
```

AgentRun state 只允许：

- `submitted`
- `working`
- `input_required`
- `auth_required`
- `completed`
- `failed`
- `canceled`
- `rejected`

`final=true` 仅用于终态；中断态必须为 `final=false`。`blocked` 是状态原因/Event，`no_action` 只属于 DispatchDecision。

### 3.4 多轮恢复

```mermaid
sequenceDiagram
    participant CP as Control Plane
    participant DB as Database
    participant Agent as Provider Session
    actor User as 用户

    CP->>DB: 事务：AgentRun(submitted) + Message + WakeRequest
    CP-->>Agent: WakeRequest(agent_run_id=R1)
    Agent-->>CP: state=input_required, final=false
    CP->>DB: 事务：状态历史 + Message + Event
    CP-->>User: user_input_required
    User-->>CP: 补充信息
    CP->>DB: 事务：同一 R1 的新 Message + WakeRequest
    CP-->>Agent: WakeRequest(agent_run_id=R1)
    Agent-->>CP: state=completed, Artifact, final=true
    CP->>DB: 事务：Artifact + AgentRun(completed) + Event
```

恢复必须沿用 AgentRun 和 SessionBinding，只产生新的 Message/WakeRequest。

### 3.5 DispatchProposal

```json
{
  "action": "wake_session",
  "target_profile_id": "frontend-impl",
  "objective": "继续前端接入",
  "reason": "后端 Artifact 已完成",
  "reference_agent_run_ids": ["uuid"],
  "required_input_modes": ["text/plain", "application/json"],
  "expected_artifact_types": ["commit"],
  "confidence": "high"
}
```

Coordinator 不能指定 Provider session ID；Planner 必须通过 AgentDescriptor 和 Policy Validator 解析目标。

### 3.6 校验与修复

拒绝：

- 多个或缺失控制块；
- correlation、PanelTask、AgentRun、SessionBinding 不匹配；
- 非法状态迁移或 `final` 与 state 不一致；
- response ID 重复且内容不同；
- Part 同时包含多种 content；
- 不支持的 MIME 或 required extension；
- handoff 引用不存在的 AgentRun；
- metadata URI 未在 extensions 声明。

格式错误最多修复两次；修复请求不得重新执行 objective。

## 4. REST API

### 4.1 PanelTask

- `POST /api/v1/tasks`
- `GET /api/v1/tasks`
- `GET /api/v1/tasks/{task_id}`
- `GET /api/v1/tasks/{task_id}/view`
- `POST /api/v1/tasks/{task_id}/commands`

Task View：

```json
{
  "task": {},
  "workflow": {},
  "work_items": [],
  "agent_runs": [],
  "sessions": [],
  "messages": [],
  "artifacts": [],
  "pending_requests": [],
  "recent_decisions": [],
  "open_barriers": [],
  "last_event_cursor": "opaque"
}
```

Task command：`pause`, `resume`, `cancel`, `retry_failed`, `reconcile_now`, `approve_plan`。命令只写 Event。

### 4.2 用户消息

`POST /api/v1/tasks/{task_id}/messages`

```json
{
  "agent_run_id": "uuid|null",
  "work_item_id": "uuid|null",
  "parts": [
    {
      "content": {
        "text": "接口错误格式需要统一"
      },
      "media_type": "text/plain"
    }
  ],
  "target_profile_ids": ["backend-impl"],
  "priority": "normal",
  "interrupt": false,
  "expected_state_version": 12
}
```

消息可以继续现有 AgentRun，也可以触发新调度。

### 4.3 AgentRun 与 Artifact

- `GET /api/v1/tasks/{task_id}/agent-runs`
- `GET /api/v1/tasks/{task_id}/agent-runs/{agent_run_id}`
- `GET /api/v1/tasks/{task_id}/agent-runs/{agent_run_id}/messages`
- `GET /api/v1/tasks/{task_id}/agent-runs/{agent_run_id}/artifacts`
- `POST /api/v1/tasks/{task_id}/agent-runs/{agent_run_id}/commands`
- `GET /api/v1/tasks/{task_id}/artifacts`
- `GET /api/v1/tasks/{task_id}/artifacts/{artifact_id}`

AgentRun command：`cancel`, `retry`, `provide_auth`, `reconcile_now`。Artifact raw Part 使用单独下载接口。

### 4.4 Session、派遣与审计

- `GET /api/v1/tasks/{task_id}/sessions`
- `GET /api/v1/tasks/{task_id}/wake-requests`
- `GET /api/v1/tasks/{task_id}/events`
- `GET /api/v1/tasks/{task_id}/decisions`
- `GET /api/v1/tasks/{task_id}/context-snapshots/{snapshot_id}`

原 `/commit`、`/decision`、`/summary` 不再作为 Agent 推进主接口；兼容入口必须转换为 AgentRunMessage、Artifact 和 Workflow Event。

## 5. WebSocket API

`GET /api/v1/ws?task_id={task_id}&after={cursor}`

可恢复状态事件：

- `workflow.state_changed`
- `work_item.state_changed`
- `agent_run.state_changed`
- `session.state_changed`
- `message.created`
- `artifact.created`
- `dispatch.queued/started/completed/retrying`
- `protocol.invalid`
- `workflow.user_input_required`
- `workflow.auth_required`
- `workflow.stalled`

非可靠临时事件：`stream.delta`。

```mermaid
sequenceDiagram
    participant Agent as Provider Session
    participant Adapter as Session Adapter
    participant CP as Control Plane
    participant DB as Database
    participant WS as WebSocket
    participant UI as Frontend

    Agent-->>Adapter: 流式 token/tool event
    Adapter-->>WS: stream.delta（非可靠）
    WS-->>UI: 临时展示
    Agent-->>Adapter: 最终 SessionResponse
    Adapter->>CP: ingest output
    CP->>DB: 事务提交状态/Message/Artifact
    DB-->>CP: committed
    CP-->>WS: committed state events
    WS-->>UI: 更新可恢复视图
```

断线后按 cursor 补发；cursor 过期返回 `resync_required`，客户端重新拉取 Task View。

## 6. 内部应用接口

```text
ingest_session_output(output) → output_id
append_event(event) → event_id
reconcile_task(task_id, event_id) → decision_ids
create_agent_run(plan) → agent_run_id
append_agent_run_message(run_id, message) → message_id
compile_context(decision_id, message_id) → snapshot_id
enqueue_wake_request(run_id, message_id, snapshot_id) → request_id
lease_next_request(worker_id) → WakeRequest?
complete_request(request_id, provider_result) → output_id
```

接口不暴露 SQLAlchemy Model 或 Provider SDK 对象。

## 7. 权限、限制与版本

- 查询资源前执行授权，避免泄露资源是否存在；
- ContextSnapshot 和 raw Part 需要单独权限；
- token、环境变量、Provider 私有文件和 chain-of-thought 永不返回；
- Part、Artifact、raw bytes、URL scheme 和请求复杂度必须限额；
- `contract_version`、Event `schema_version`、REST `/v1` 独立演进；
- extension 不允许静默降级。

## 8. 未来官方 A2A 边界

第一阶段不提供 AgentCard、`message/send`、`tasks/get/list/cancel`、SSE subscribe、push notification、JSON-RPC、gRPC 或 HTTP+JSON A2A binding。

未来 External Adapter 负责 AgentDescriptor↔AgentCard、AgentRun↔A2A Task、Message/Part、Artifact/Part、状态错误、认证和 extension negotiation。内部 REST 与 Session Contract 不因此改变。

## 9. 接口验收

- 不把 Session Contract 称为官方 A2A 协议；
- 多轮输入沿用同一 AgentRun；
- Message 与 Artifact 分开持久化和查询；
- WebSocket 丢失不影响最终状态；
- 重复 response 不重复创建 Artifact 或派遣；
- stale version 返回 409 或仅保存为不生效历史。

## Implemented v1 endpoints

- `GET /api/tasks/{task_id}/control-plane`
- `GET /api/agent-runs/{run_id}`
- `POST /api/agent-runs/{run_id}/messages`
- `POST /api/wake-requests/{request_id}/retry`
- `POST /api/wake-requests/{request_id}/cancel`
- `POST /api/wake-requests/{request_id}/replay`

Legacy WorkItem claim/commit/decision/summary commands return HTTP 410. Structured Session results
are accepted only through `submit_turn_result`; raw Provider text is diagnostic and never drives
state transitions.
## 8. Claude Code 权限与工具审批 API

任务级角色权限：

- `GET /tasks/{task_id}/agent-permissions`：返回当前任务中 coordinator 与组内 active 角色的 provider、profile_id 和 `permission_mode`。
- `PATCH /tasks/{task_id}/agent-permissions/{profile_id}`：更新该任务内角色的 Claude Code `permission_mode`。

请求体：

```json
{ "permission_mode": "auto" }
```

工具审批：

- `GET /tasks/{task_id}/tool-approvals`：返回该任务的工具审批记录。
- `POST /tool-approvals/{approval_id}/approve`：批准一次 pending 工具调用。
- `POST /tool-approvals/{approval_id}/deny`：拒绝一次 pending 工具调用。

请求体：

```json
{ "reason": "允许本次测试命令" }
```

`GET /tasks/{task_id}/control-plane` 额外返回 `task_agent_permissions` 与 `tool_approvals`。审批状态变更通过既有 `control_plane_updated` WebSocket 事件通知前端刷新。

## 9. Provider 模型目录与任务角色模型 API

### 9.1 Provider 模型目录

- `GET /providers/{provider}/models`：返回 Provider 当前可选模型目录。
- `GET /providers/{provider}/models?refresh=true`：跳过短期缓存并重新读取目录。

Claude Code 的目录来自本地 SDK 初始化结果 `get_server_info()["models"]`。响应只包含模型字段，不包含或持久化 SDK 返回的账号、commands、agents 等其它信息。

响应示例：

```json
{
  "provider": "claude-code",
  "models": [
    {
      "id": "sonnet",
      "display_name": "Sonnet",
      "description": "Claude Code 可用模型",
      "is_default": false,
      "capabilities": {}
    }
  ],
  "fetched_at": "2026-07-27T12:00:00Z",
  "stale": false
}
```

目录刷新失败但存在旧缓存时可返回 `stale: true`；没有可用缓存时返回 `503`。不支持模型目录的 Provider 返回 `409`。第一版只有 `claude-code` 支持。

### 9.2 任务角色模型

- `GET /tasks/{task_id}/agent-models`：返回 Coordinator 与任务组 active 成员的模型配置。
- `PATCH /tasks/{task_id}/agent-models/{profile_id}`：更新指定任务角色的模型。

请求体：

```json
{ "model_id": "sonnet" }
```

`model_id` 必须来自当前 Provider 模型目录，不接受自由文本。Profile 必须是当前任务的 Coordinator 或 active 组成员。更新不会打断运行中的 Turn，从该角色的下一个 Turn 生效，并继续复用原 Provider Session。

`GET /tasks/{task_id}/control-plane` 额外返回 `task_agent_models`；Session 与 Output 视图分别返回请求模型、活动模型和实际执行模型。模型配置变化复用 `control_plane_updated` WebSocket 事件通知前端刷新。
