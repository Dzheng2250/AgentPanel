# API 设计

> FastAPI 后端 + WebSocket
>
> REST CRUD + WebSocket 事件流 + 控制指令
>
> **本文档已对齐 [`PROMPT_FRAMEWORK.md`](./PROMPT_FRAMEWORK.md) 和 [`DATA_MODEL.md`](./DATA_MODEL.md)**

---

## 1. 总览

所有 REST 路径前缀 `/api`。请求 / 响应统一 JSON。

错误响应：
```json
{
  "error": {
    "code": "WRITER_LOCK_HELD",
    "message": "...",
    "detail": {}
  }
}
```

WebSocket 单端点 `/ws`，双向消息。

---

## 2. Tasks

| 方法 | 路径 | 用途 |
|---|---|---|
| `POST` | `/api/tasks` | 创建任务（自动进入 aligning 阶段） |
| `GET` | `/api/tasks` | 列表（支持 status / group_id / limit 过滤） |
| `GET` | `/api/tasks/{id}` | 详情（含 work_items + 最近消息） |
| `PATCH` | `/api/tasks/{id}` | 改标题/描述/config |
| `POST` | `/api/tasks/{id}/abort` | 终止 |
| `DELETE` | `/api/tasks/{id}` | 删除（级联） |

### 创建任务
```http
POST /api/tasks
{
  "title": "实现用户登录",
  "description": "支持邮箱+密码登录，JWT 签发，refresh token",
  "workspace_path": "D:\\my-project",
  "group_id": "software-dev",
  "config": {
    "quorum": 2,
    "reviewer_timeout_minutes": 30,
    "auto_approve_on_timeout": false
  }
}
```
→ `201` 返回 task，status=pending，coordinator 自动开启 aligning

---

## 3. Work Items

| 方法 | 路径 | 用途 |
|---|---|---|
| `POST` | `/api/tasks/{task_id}/work_items` | architect 批量创建 |
| `GET` | `/api/work_items/{id}` | 详情（含 messages） |
| `PATCH` | `/api/work_items/{id}` | 改标题/描述 |
| `POST` | `/api/work_items/{id}/claim` | Writer 抢锁 |
| `POST` | `/api/work_items/{id}/heartbeat` | 心跳 |
| `POST` | `/api/work_items/{id}/release` | 主动释放 |
| `POST` | `/api/work_items/{id}/commit` | 提交 commit（触发 review） |
| `POST` | `/api/work_items/{id}/summary` | 提交阶段总结 |
| `POST` | `/api/work_items/{id}/abort` | 中止 |
| `GET` | `/api/work_items/{id}/diff` | 取最近 commit 的 file diffs |

### Claim
```http
POST /api/work_items/{id}/claim
{
  "agent_profile_id": "backend-impl",
  "session_id": "claude-session-uuid"
}
```
→ `200` 返回 `{ "lock_token": "..." }`
→ `409 WRITER_LOCK_HELD` 如果被占

### Commit
```http
POST /api/work_items/{id}/commit
X-Lock-Token: <token>

{
  "what": "创建 users 表",
  "why": "持久化用户",
  "how": "SQLAlchemy 2.x + argon2 hash",
  "files_changed": [
    {
      "path": "app/models/user.py",
      "action": "created",
      "diff": "@@ ... @@\n+..."
    }
  ],
  "commit_sha": "abc123...",        // 可选，writer 已 git commit
  "cost_usd": 0.12,
  "duration_ms": 45000
}
```
→ `201` 返回 message + 触发 reviewer

### Summary
```http
POST /api/work_items/{id}/summary
X-Lock-Token: <token>
{
  "summary": "WI-3 完成。创建 users 表，3 个字段... 决策：用 argon2id（更安全）。已知风险：..."
}
```
→ 状态从 summarizing → done

---

## 4. Messages（核心）

| 方法 | 路径 | 用途 |
|---|---|---|
| `GET` | `/api/messages` | 按 task_id / work_item_id 列出 |
| `POST` | `/api/messages` | 发消息（用户或 agent 都用） |
| `GET` | `/api/messages/{id}` | 详情（含 attachments） |
| `PATCH` | `/api/messages/{id}` | 改 content（5min 内只能改自己发的） |
| `DELETE` | `/api/messages/{id}` | 删除（软删，加 deleted_at） |

### 发消息
```http
POST /api/messages
{
  "task_id": "uuid",
  "work_item_id": "uuid",            // 二选一
  "type": "text" | "instruction" | "clarification" | "approval"
        | "alignment" | "plan" | "summary" | "commit_ref" | "decision" | "system",
  "content": "请用 PostgreSQL 而不是 SQLite",
  "mentions": ["backend-impl", "architect"],
  "attachments": [
    {
      "title": "用户系统设计文档",
      "url": "https://...",
      "kind": "doc"
    }
  ],
  "parent_id": "uuid-of-message-being-replied-to",
  "interrupt": false,
  "commit_sha": "abc",              // 当 type=commit_ref
  "decision_verdict": "approve",   // 当 type=decision
  "decision_severity": "normal"
}
```
→ `201` 返回 message
→ 后端：写入 DB + WS 广播 + @mention 唤醒 + events 审计
→ 如果 `author_id == "user"` 且 `type == "instruction"` → 标记 `pending_user_change`

### 列消息（分页）
```http
GET /api/messages?task_id=xxx&limit=50&after=2026-07-03T01:00:00Z
```
→ cursor-based 分页（用 created_at）

---

## 5. Agents（profile + session）

### Profile
| 方法 | 路径 | 用途 |
|---|---|---|
| `GET` | `/api/agents` | 列所有 agent profile |
| `POST` | `/api/agents` | 创建 custom agent |
| `GET` | `/api/agents/{id}` | profile 详情 |
| `PATCH` | `/api/agents/{id}` | 改 custom agent（不可改 builtin） |
| `DELETE` | `/api/agents/{id}` | 删除 custom agent |
| `POST` | `/api/agents/{id}/import-prompt` | 从 .md 文件导入 system_prompt |

### 创建 custom
```http
POST /api/agents
{
  "id": "custom-data-scientist",
  "display_name": "数据科学家",
  "role": "custom",
  "backend": "claude-code",
  "capabilities": ["python", "pandas", "ml"],
  "git_user_name": "Data Scientist (custom)",
  "git_user_email": "claude@anthropic.com",
  "system_prompt": "你是一位数据科学 agent...",
  "avatar_emoji": "📊",
  "color": "#10b981"
}
```

### Session
| 方法 | 路径 | 用途 |
|---|---|---|
| `GET` | `/api/agents/{profile_id}/sessions` | 列历史 session |
| `POST` | `/api/agents/{profile_id}/sessions/wake` | 手动唤醒（拼 prompt 注入新消息） |
| `POST` | `/api/agents/{profile_id}/interrupt` | 中断当前输出 |
| `POST` | `/api/agents/{profile_id}/sessions/{session_id}/shutdown` | 关闭 session |
| `GET` | `/api/sessions/{id}/stream` | SSE 流（agent 输出） |

---

## 6. Groups

| 方法 | 路径 | 用途 |
|---|---|---|
| `GET` | `/api/groups` | 列所有组 |
| `POST` | `/api/groups` | 创建组 |
| `GET` | `/api/groups/{id}` | 详情（含成员） |
| `PATCH` | `/api/groups/{id}` | 改名 / 描述 |
| `DELETE` | `/api/groups/{id}` | 删除（仅非 builtin） |
| `POST` | `/api/groups/{id}/members` | 添加 agent（profile_id + role_in_group） |
| `DELETE` | `/api/groups/{id}/members/{agent_id}` | 移除 |
| `PATCH` | `/api/groups/{id}/members/{agent_id}` | 调整 role_in_group |

### 添加成员
```http
POST /api/groups/software-dev/members
{
  "agent_profile_id": "custom-data-scientist",
  "role_in_group": "specialist"
}
```

---

## 7. Decisions（reviewer 投票）

| 方法 | 路径 | 用途 |
|---|---|---|
| `GET` | `/api/work_items/{id}/decisions` | 列投票 |
| `POST` | `/api/work_items/{id}/decisions` | 投票（也通过 messages + decision 类型） |

reviewer 投票**首选通过 POST /api/messages**（type=decision）走统一消息流。`POST /api/decisions` 是快捷方式，最终都生成同一条 message + decision 记录。

---

## 8. Git Commits

| 方法 | 路径 | 用途 |
|---|---|---|
| `GET` | `/api/workspaces/{path}/commits` | 列某 workspace 的 git log（带作者角色） |
| `GET` | `/api/commits/{sha}` | commit 详情 |
| `GET` | `/api/commits/{sha}/diff` | commit 的完整 diff |
| `POST` | `/api/workspaces/{path}/commits` | 触发 agent commit（让 writer 提交改动） |

---

## 9. Health / Settings / Events

| 方法 | 路径 | 用途 |
|---|---|---|
| `GET` | `/api/health` | 健康检查（lock 状态、agent 数、cost） |
| `GET` | `/api/settings` | 全局配置 |
| `PATCH` | `/api/settings` | 改配置 |
| `GET` | `/api/events?task_id=xxx` | 事件日志（用于审计 / 重放） |

---

## 10. WebSocket

### 10.1 连接

```
ws://localhost:8765/ws
```

### 10.2 客户端 → 服务端

```json
// 订阅某 task 的所有事件
{ "type": "subscribe", "task_id": "uuid" }

// 订阅全局
{ "type": "subscribe_all" }

// 取消订阅
{ "type": "unsubscribe", "task_id": "uuid" }

// 中断 agent
{ "type": "interrupt", "agent_profile_id": "backend-impl", "reason": "用户主动" }

// 心跳
{ "type": "ping" }
```

### 10.3 服务端 → 客户端

#### 消息流
```json
{
  "type": "message_created",
  "message": {
    "id": "uuid",
    "task_id": "...",
    "work_item_id": "...",
    "author_id": "backend-impl",
    "author_type": "agent",
    "type": "text",
    "content": "...",
    "mentions": ["..."],
    "attachments": [...],
    "created_at": "..."
  }
}
```

#### Agent 流式输出
```json
{
  "type": "agent_stream",
  "agent_profile_id": "backend-impl",
  "session_id": "uuid",
  "work_item_id": "uuid",
  "delta_type": "text" | "thinking" | "tool_use" | "tool_result",
  "delta": "...",
  "ts": "..."
}
```

#### 阶段状态变化
```json
{
  "type": "work_item_status",
  "work_item_id": "uuid",
  "status": "reviewing",
  "previous_status": "executing",
  "reason": "writer committed"
}
```

#### Writer Lock 状态
```json
{
  "type": "writer_changed",
  "new_holder": {
    "agent_profile_id": "backend-impl",
    "session_id": "uuid",
    "work_item_id": "uuid"
  }
}
```
或释放：`"new_holder": null, "reason": "committed" | "aborted" | "timeout"`

#### 决策汇总更新
```json
{
  "type": "decision_recorded",
  "work_item_id": "uuid",
  "decision": {...},
  "vote_tally": { "approve_count": 2, "reject_count": 1, "block_count": 0 }
}
```

#### Quorum 达成
```json
{
  "type": "quorum_reached",
  "work_item_id": "uuid",
  "next_status": "summarizing"
}
```

#### Agent 异常
```json
{
  "type": "agent_crashed",
  "agent_profile_id": "...",
  "session_id": "...",
  "error": "...",
  "work_item_id": "..."
}
```

#### Cost 更新
```json
{
  "type": "cost_update",
  "agent_profile_id": "...",
  "session_id": "...",
  "delta_usd": 0.023,
  "total_usd": 0.45
}
```

#### 心跳
```json
{ "type": "pong", "ts": "..." }
```

---

## 11. 错误码

| 错误码 | HTTP | 含义 |
|---|---|---|
| `WRITER_LOCK_HELD` | 409 | 别的 writer 持锁 |
| `WRITER_LOCK_LOST` | 410 | 心跳超时，锁失效 |
| `WORK_ITEM_NOT_FOUND` | 404 | WI 不存在 |
| `WORK_ITEM_WRONG_STATUS` | 409 | 状态不允许此操作 |
| `MESSAGE_NOT_FOUND` | 404 | message 不存在 |
| `AGENT_PROFILE_NOT_FOUND` | 404 | profile 不存在 |
| `AGENT_PROFILE_BUILTIN` | 403 | 不能改 / 删 builtin |
| `GROUP_NOT_FOUND` | 404 | group 不存在 |
| `SESSION_FILE_LOCKED` | 423 | Claude session 文件被占 |
| `BACKEND_NOT_REGISTERED` | 501 | 指定 backend 没实现 |
| `RATE_LIMITED` | 429 | LLM 限流 |
| `COST_BUDGET_EXCEEDED` | 402 | 超当日成本预算 |

---

## 12. TypeScript 共享类型

```typescript
// frontend/src/lib/types.ts

export type TaskStatus = "pending" | "in_progress" | "done" | "aborted";
export type WorkItemStatus =
  | "pending" | "aligning" | "planned" | "executing"
  | "reviewing" | "summarizing" | "done" | "aborted" | "replan";

export type MessageType =
  | "text" | "instruction" | "clarification" | "approval"
  | "alignment" | "plan" | "summary" | "commit_ref" | "decision" | "system";

export type AgentRole = "user" | "facilitator" | "planner" | "writer" | "reviewer" | "custom";
export type Verdict = "approve" | "request_changes" | "comment" | "block";
export type Severity = "low" | "normal" | "high" | "block";
export type GroupRole = "lead" | "member" | "specialist";
export type Backend = "claude-code" | "codex" | "opencode";

export interface Task {
  id: string;
  title: string;
  description: string;
  workspace_path: string;
  group_id: string;
  status: TaskStatus;
  created_by: string;
  created_at: string;
  updated_at: string;
  config: TaskConfig;
  total_cost_usd: number;
  work_items?: WorkItem[];
}

export interface TaskConfig {
  quorum: number;
  reviewer_timeout_minutes: number;
  auto_approve_on_timeout: boolean;
  reviewer_pool?: string[];
  veto_roles?: string[];
}

export interface WorkItem {
  id: string;
  task_id: string;
  sequence: number;
  title: string;
  description: string;
  status: WorkItemStatus;
  current_writer_profile_id?: string;
  current_writer_session_id?: string;
  locked_at?: string;
  lock_heartbeat_at?: string;
  planned_by_session_id?: string;
  started_at?: string;
  finished_at?: string;
  approve_count: number;
  reject_count: number;
  block_count: number;
  messages?: Message[];
}

export interface Message {
  id: string;
  task_id?: string;
  work_item_id?: string;
  author_id: string;
  author_type: "user" | "agent" | "system";
  type: MessageType;
  content: string;
  mentions: string[];
  attachments: Attachment[];
  parent_id?: string;
  thread_root_id?: string;
  interrupt: boolean;
  pending_user_change: boolean;
  commit_sha?: string;
  decision_verdict?: Verdict;
  decision_severity?: Severity;
  created_at: string;
}

export interface Attachment {
  id: string;
  title: string;
  url: string;
  kind: "doc" | "diff" | "commit" | "external" | "image";
  size_hint?: number;
}

export interface AgentProfile {
  id: string;
  display_name: string;
  role: AgentRole;
  backend: Backend;
  capabilities: string[];
  git_user_name: string;
  git_user_email: string;
  system_prompt: string;
  is_builtin: boolean;
  is_active: boolean;
  avatar_emoji?: string;
  color?: string;
  description?: string;
  created_at: string;
  updated_at: string;
}

export interface AgentGroup {
  id: string;
  name: string;
  description: string;
  scenario: string;
  icon?: string;
  is_builtin: boolean;
  created_at: string;
  memberships: Array<{
    agent_profile_id: string;
    role_in_group: GroupRole;
    agent?: AgentProfile;
  }>;
}

export interface AgentSession {
  id: string;
  agent_profile_id: string;
  session_id: string;
  cwd: string;
  task_id?: string;
  is_active: boolean;
  is_streaming: boolean;
  last_active_at: string;
  total_cost_usd: number;
}

export interface Decision {
  id: string;
  work_item_id: string;
  commit_sha?: string;
  reviewer_profile_id: string;
  reviewer_session_id: string;
  verdict: Verdict;
  severity: Severity;
  text: string;
  created_at: string;
}

export interface GitCommit {
  sha: string;
  workspace_path: string;
  agent_profile_id: string;
  agent_session_id: string;
  work_item_id?: string;
  author_name: string;
  author_email: string;
  message: string;
  files_changed: Array<{ path: string; additions?: number; deletions?: number }>;
  committed_at: string;
}

// WebSocket 客户端 → 服务端
export type WsClientMessage =
  | { type: "subscribe"; task_id: string }
  | { type: "unsubscribe"; task_id: string }
  | { type: "subscribe_all" }
  | { type: "interrupt"; agent_profile_id: string; reason?: string }
  | { type: "ping" };

// WebSocket 服务端 → 客户端
export type WsServerMessage =
  | { type: "message_created"; message: Message }
  | { type: "agent_stream"; agent_profile_id: string; session_id: string;
      work_item_id?: string; delta_type: string; delta: string; ts: string }
  | { type: "work_item_status"; work_item_id: string;
      status: WorkItemStatus; previous_status?: WorkItemStatus; reason?: string }
  | { type: "writer_changed"; new_holder: WriterHolder | null; reason?: string }
  | { type: "decision_recorded"; work_item_id: string;
      decision: Decision; vote_tally: { approve: number; reject: number; block: number } }
  | { type: "quorum_reached"; work_item_id: string; next_status: WorkItemStatus }
  | { type: "agent_crashed"; agent_profile_id: string; session_id: string;
      error: string; work_item_id?: string; ts: string }
  | { type: "cost_update"; agent_profile_id: string; session_id: string;
      delta_usd: number; total_usd: number }
  | { type: "pong"; ts: string };

export interface WriterHolder {
  agent_profile_id: string;
  session_id: string;
  work_item_id: string;
  locked_at: string;
}
```

---

## 13. 鉴权

MVP：**无鉴权**（本机单用户）。所有 `/api/*` 和 `/ws` 监听 `127.0.0.1`。

Tauri 打包后用 `tauri://localhost`。未来扩展团队用 JWT bearer token。