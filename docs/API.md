# API 设计

> FastAPI 后端对外暴露两类接口
>
> - REST：CRUD 操作
> - WebSocket：实时事件流 + 控制指令

---

## 1. REST API

所有路径前缀 `/api`。请求 / 响应统一 JSON。
错误响应格式：
```json
{ "error": { "code": "WRITER_LOCK_HELD", "message": "...", "detail": {} } }
```

### 1.1 任务

#### `POST /api/tasks` 创建任务

```http
POST /api/tasks
Content-Type: application/json

{
  "title": "实现用户登录模块",
  "description": "支持邮箱+密码登录、JWT 签发、刷新 token",
  "workspace_path": "D:\\my-project",
  "config": {
    "quorum": 2,
    "reviewer_count": 3,
    "veto_roles": ["reviewer-security"]
  }
}
```

→ `201 Created`
```json
{
  "id": "uuid-...",
  "status": "pending",
  "created_at": "2026-07-03T..."
}
```

#### `GET /api/tasks` 列表

```http
GET /api/tasks?status=in_progress&limit=20
```

→ `200 OK`
```json
{
  "tasks": [
    { "id": "...", "title": "...", "status": "in_progress",
      "total_cost_usd": 1.23, "work_item_count": 5,
      "created_at": "...", "updated_at": "..." }
  ],
  "total": 12
}
```

#### `GET /api/tasks/{id}` 详情

→ `200 OK`
```json
{
  "id": "...",
  "title": "...",
  "description": "...",
  "workspace_path": "...",
  "status": "in_progress",
  "config": { "quorum": 2, ... },
  "total_cost_usd": 1.23,
  "work_items": [
    {
      "id": "wi-1", "sequence": 1, "title": "数据库表",
      "status": "done", "commits": [...], "comments": [...],
      "vote_tally": { "approve_count": 2, "reject_count": 0, ... }
    },
    { "id": "wi-2", "sequence": 2, "status": "writing", ... },
    { "id": "wi-3", "sequence": 3, "status": "pending", ... }
  ]
}
```

#### `POST /api/tasks/{id}/abort` 终止任务

→ `200 OK`

#### `DELETE /api/tasks/{id}` 删除（级联 work_items）

→ `204 No Content`

---

### 1.2 Work Item

#### `POST /api/tasks/{task_id}/work_items` Planner 批量拆解

```http
POST /api/tasks/{task_id}/work_items

{
  "items": [
    { "sequence": 1, "title": "DB 表", "description": "..." },
    { "sequence": 2, "title": "API", "description": "..." }
  ],
  "planner_session_id": "uuid-..."
}
```

#### `POST /api/work_items/{id}/claim` Writer 抢 lock

```http
POST /api/work_items/{id}/claim

{
  "agent_role": "backend-engineer",
  "session_id": "claude-session-uuid-..."
}
```

→ `200 OK`
```json
{
  "lock_acquired": true,
  "lock_token": "abc123",          // 用于后续 heartbeat
  "expires_at": "..."
}
```

→ `409 Conflict`（lock 被占）
```json
{
  "error": {
    "code": "WRITER_LOCK_HELD",
    "message": "writer 正在写其他 work item",
    "detail": {
      "current_holder": "writer-session-...",
      "work_item_id": "..."
    }
  }
}
```

#### `POST /api/work_items/{id}/heartbeat` Writer 心跳

```http
POST /api/work_items/{id}/heartbeat
X-Lock-Token: abc123
```

→ `204 No Content`

#### `POST /api/work_items/{id}/release` Writer 主动释放（异常中断）

→ `204 No Content`

#### `POST /api/work_items/{id}/commit` Writer 提交

```http
POST /api/work_items/{id}/commit
X-Lock-Token: abc123

{
  "what": "创建 users 表和 alembic migration",
  "why": "为登录功能提供持久化",
  "how": "用 SQLAlchemy 2.x 声明式，password 字段用 argon2 hash",
  "files_changed": [
    {
      "path": "app/models/user.py",
      "action": "created",
      "diff": "@@ ... @@\n+class User(Base):\n+..."
    }
  ],
  "cost_usd": 0.12,
  "duration_ms": 45000
}
```

→ `201 Created`
```json
{
  "commit_id": "uuid-...",
  "work_item_status": "review",
  "next_action": "等待 reviewer 评审"
}
```

#### `POST /api/work_items/{id}/comments` Reviewer/任意角色发评论

```http
POST /api/work_items/{id}/comments

{
  "session_id": "claude-session-uuid-...",
  "author_role": "reviewer-security",
  "verdict": "request_changes",
  "severity": "high",
  "text": "password 字段缺少 unique 约束；argon2 应该是 hash 函数名而不是 hash 算法；缺少 rate limit"
}
```

→ `201 Created`
```json
{
  "comment_id": "...",
  "vote_tally": { "approve_count": 1, "reject_count": 1, "block_count": 0 },
  "work_item_status": "writing"   // 因为有 request_changes
}
```

#### `GET /api/work_items/{id}/diff` 拿当前 commit 的 diff

→ `200 OK`
```json
{
  "commit_id": "...",
  "files": [
    {
      "path": "app/models/user.py",
      "old_content": null,
      "new_content": "class User(Base):\n...",
      "diff_unified": "@@ ... @@\n+..."
    }
  ]
}
```

---

### 1.3 Agents

#### `GET /api/agents` 当前活跃 agent 列表

→ `200 OK`
```json
{
  "agents": [
    {
      "role": "writer",
      "agent_name": "backend-engineer",
      "session_id": "claude-session-uuid-...",
      "cwd": "D:\\my-project",
      "is_active": true,
      "current_work_item_id": "...",
      "last_active_at": "...",
      "total_cost_usd": 1.45
    },
    {
      "role": "reviewer-security",
      "session_id": "...",
      "is_active": true,
      "last_active_at": "..."
    }
  ]
}
```

#### `GET /api/agents/{session_id}/messages` 拉取 agent 的历史消息

→ `200 OK`（用于刷新页面后恢复）

#### `POST /api/agents/{session_id}/interrupt` 中断当前生成

→ `200 OK`

---

### 1.4 健康检查 / 元信息

#### `GET /api/health`

→ `200 OK`
```json
{
  "status": "ok",
  "version": "0.1.0",
  "writer_lock_held": true,
  "active_agents": 4,
  "claude_exe_count": 4,
  "db_wal_size_mb": 2.3,
  "total_cost_usd": 12.45,
  "uptime_seconds": 3600
}
```

#### `GET /api/settings` / `PUT /api/settings`

```http
GET /api/settings
→ 200 OK
{
  "quorum": 2,
  "reviewer_count": 3,
  "reviewer_timeout_minutes": 30,
  "lock_ttl_seconds": 300,
  "heartbeat_interval_seconds": 30,
  "auto_approve_on_timeout": false,
  "veto_roles": ["reviewer-security"]
}
```

---

## 2. WebSocket 协议

### 2.1 连接

```
ws://localhost:8000/ws
```

连接后客户端**必须**先发 `subscribe` 消息声明订阅范围。

### 2.2 客户端 → 服务端

#### 订阅任务

```json
{ "type": "subscribe", "task_id": "uuid-..." }
```

#### 取消订阅

```json
{ "type": "unsubscribe", "task_id": "uuid-..." }
```

#### 订阅全局事件

```json
{ "type": "subscribe_all" }
```

#### 中断 agent

```json
{
  "type": "interrupt",
  "agent_role": "writer",
  "reason": "用户手动取消"
}
```

#### 心跳（保活）

```json
{ "type": "ping" }
```
→ 服务端回 `{ "type": "pong", "ts": "..." }`

---

### 2.3 服务端 → 客户端

#### Agent 流式输出

```json
{
  "type": "agent_stream",
  "agent_role": "writer",
  "session_id": "uuid-...",
  "work_item_id": "uuid-...",
  "delta_type": "text",           // "text" | "thinking" | "tool_use" | "tool_result"
  "delta": "...",                  // 增量文本或工具调用 JSON
  "ts": "..."
}
```

> **注意**：因为 MiniMax 等非官方端点不发 `content_block_delta`，前端需要兼容两种模式：
> - `delta_type="text"` + 完整 `delta` 字符串（一次发整段）
> - 或 `delta_type="text"` + 增量片段（真流式）

#### Commit 创建

```json
{
  "type": "commit_created",
  "work_item_id": "uuid-...",
  "commit": {
    "id": "uuid-...",
    "sequence": 1,
    "what": "...",
    "why": "...",
    "how": "...",
    "files_changed": [...],
    "cost_usd": 0.12,
    "created_at": "..."
  }
}
```

#### Comment 创建

```json
{
  "type": "comment_created",
  "comment": {
    "id": "uuid-...",
    "work_item_id": "uuid-...",
    "commit_id": "uuid-...",
    "author_role": "reviewer-security",
    "verdict": "request_changes",
    "severity": "high",
    "text": "..."
  },
  "vote_tally": { "approve_count": 1, "reject_count": 1, "block_count": 0 }
}
```

#### Writer Lock 状态变化

```json
{
  "type": "writer_changed",
  "new_holder": {
    "agent_role": "backend-engineer",
    "session_id": "uuid-...",
    "work_item_id": "uuid-...",
    "locked_at": "..."
  }
}
```

或释放：
```json
{
  "type": "writer_changed",
  "new_holder": null,
  "reason": "committed"   // 或 "aborted" / "timeout"
}
```

#### Work Item 状态推进

```json
{
  "type": "work_item_status",
  "work_item_id": "uuid-...",
  "status": "review",
  "previous_status": "writing",
  "reason": "writer committed"
}
```

或：
```json
{
  "type": "work_item_status",
  "work_item_id": "uuid-...",
  "status": "done",
  "vote_tally": { "approve_count": 3, "reject_count": 0, "block_count": 0 }
}
```

#### Agent 异常

```json
{
  "type": "agent_crashed",
  "agent_role": "writer",
  "session_id": "uuid-...",
  "error": "ProcessError: ...",
  "work_item_id": "uuid-...",
  "ts": "..."
}
```

#### Cost 更新

```json
{
  "type": "cost_update",
  "session_id": "uuid-...",
  "delta_usd": 0.023,
  "total_usd": 0.45,
  "ts": "..."
}
```

#### 心跳响应

```json
{ "type": "pong", "ts": "..." }
```

---

## 3. 错误码

| 错误码 | HTTP | 含义 |
|---|---|---|
| `WRITER_LOCK_HELD` | 409 | 另一个 writer 持锁 |
| `WRITER_LOCK_LOST` | 410 | 心跳超时，lock 已失效 |
| `WORK_ITEM_NOT_FOUND` | 404 | work_item 不存在 |
| `WORK_ITEM_WRONG_STATUS` | 409 | 当前状态不允许此操作（如已 done 的 WI 不能再 claim）|
| `SESSION_NOT_FOUND` | 404 | session_id 不存在 |
| `SESSION_FILE_LOCKED` | 423 | Claude session 文件被其他进程持有 |
| `QUORUM_NOT_REACHED` | 425 | 评审未达 quorum |
| `RATE_LIMITED` | 429 | LLM provider 限流 |
| `COST_BUDGET_EXCEEDED` | 402 | 超出当日成本预算 |

---

## 4. 鉴权

MVP 阶段：**无鉴权**（本机单用户）。所有 `/api/*` 和 `/ws` 监听 `127.0.0.1`。

Tauri 打包后，监听 `tauri://localhost`（仅本机访问）。

未来要扩展为团队使用时，加 JWT bearer token（FastAPI Depends）。

---

## 5. 版本与兼容

- URL 路径不加版本前缀（MVP 阶段）
- 后续破坏性变更走 `/api/v2/*`
- WS 消息格式：所有消息加 `"v": 1` 字段，破坏性变更时 +1

---

## 6. TypeScript 共享类型（前端用）

```typescript
// frontend/src/lib/types.ts

export type TaskStatus = "pending" | "in_progress" | "done" | "aborted";
export type WorkItemStatus =
  | "pending" | "writing" | "review" | "done" | "aborted" | "replan";
export type Verdict = "approve" | "request_changes" | "comment" | "block";
export type Severity = "low" | "normal" | "high" | "block";

export interface Task {
  id: string;
  title: string;
  description: string;
  workspace_path: string;
  status: TaskStatus;
  config: TaskConfig;
  total_cost_usd: number;
  created_at: string;
  updated_at: string;
  work_items?: WorkItem[];
}

export interface TaskConfig {
  quorum: number;
  reviewer_count: number;
  reviewer_timeout_minutes: number;
  veto_roles?: string[];
  auto_approve_on_timeout?: boolean;
}

export interface WorkItem {
  id: string;
  task_id: string;
  sequence: number;
  title: string;
  description: string;
  status: WorkItemStatus;
  current_writer_role?: string;
  current_writer_session_id?: string;
  locked_at?: string;
  commits?: Commit[];
  comments?: Comment[];
  vote_tally?: VoteTally;
}

export interface Commit {
  id: string;
  work_item_id: string;
  session_id: string;
  sequence: number;
  what: string;
  why: string;
  how: string;
  files_changed: FileChange[];
  cost_usd: number;
  duration_ms: number;
  created_at: string;
}

export interface FileChange {
  path: string;
  action: "created" | "modified" | "deleted";
  diff?: string;
  new_content?: string;
  old_content?: string;
}

export interface Comment {
  id: string;
  work_item_id: string;
  commit_id?: string;
  session_id: string;
  author_role: string;
  verdict: Verdict;
  severity: Severity;
  text: string;
  addressed: boolean;
  created_at: string;
}

export interface VoteTally {
  work_item_id: string;
  approve_count: number;
  reject_count: number;
  block_count: number;
  comment_count: number;
  last_updated_at: string;
}

// WebSocket 消息
export type WsMessage =
  | { type: "subscribe"; task_id: string }
  | { type: "unsubscribe"; task_id: string }
  | { type: "subscribe_all" }
  | { type: "interrupt"; agent_role: string; reason?: string }
  | { type: "ping" }
  | { type: "pong"; ts: string }
  | { type: "agent_stream"; agent_role: string; session_id: string;
      work_item_id?: string; delta_type: string; delta: string; ts: string }
  | { type: "commit_created"; work_item_id: string; commit: Commit }
  | { type: "comment_created"; comment: Comment; vote_tally: VoteTally }
  | { type: "writer_changed"; new_holder: WriterHolder | null; reason?: string }
  | { type: "work_item_status"; work_item_id: string;
      status: WorkItemStatus; previous_status?: WorkItemStatus;
      vote_tally?: VoteTally; reason?: string }
  | { type: "agent_crashed"; agent_role: string; session_id: string;
      error: string; work_item_id?: string; ts: string }
  | { type: "cost_update"; session_id: string; delta_usd: number;
      total_usd: number; ts: string };

export interface WriterHolder {
  agent_role: string;
  session_id: string;
  work_item_id: string;
  locked_at: string;
}
```