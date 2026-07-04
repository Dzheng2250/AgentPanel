# Backend API (REST + WS)

> 用户面向的 API reference 见 [`../../docs/API.md`](../../docs/API.md)。
> 本文是**开发者视角**：路由文件位置、请求/响应 shape、状态码、WS payload。

## 1. REST 端点速查

| 方法 | 路径 | 文件 | 主要功能 |
|------|------|------|----------|
| GET | `/api/health` | `api/health.py` | 进程健康 + active agents + claude 子进程数 |
| GET | `/api/settings` | `api/health.py` | quorum / timeouts / cost budget |
| GET | `/api/tasks` | `api/tasks.py` | 列 task |
| POST | `/api/tasks` | `api/tasks.py` | 建 task（触发 `loop.start_new_task`） |
| GET | `/api/tasks/{id}` | `api/tasks.py` | 单 task |
| GET | `/api/tasks/{id}/full` | `api/tasks.py` | task + WI + messages |
| POST | `/api/tasks/{id}/abort` | `api/tasks.py` | status="aborted" |
| DELETE | `/api/tasks/{id}` | `api/tasks.py` | 硬删 task + cascade WI / messages |
| GET | `/api/work-items/{id}` | `api/work_items.py` | 单 WI |
| POST | `/api/work-items/{id}/claim` | `api/work_items.py` | writer 抢锁 |
| POST | `/api/work-items/{id}/release` | `api/work_items.py` | 释放锁 |
| POST | `/api/work-items/{id}/heartbeat` | `api/work_items.py` | 续约 |
| POST | `/api/work-items/{id}/commit` | `api/work_items.py` | writer commit → 触发 reviewer |
| POST | `/api/work-items/{id}/decision` | `api/work_items.py` | reviewer 投票 → quorum check |
| POST | `/api/work-items/{id}/summary` | `api/work_items.py` | writer summary → WI done |
| GET | `/api/messages?task_id=...` | `api/messages.py` | 列消息 |
| POST | `/api/messages` | `api/messages.py` | 发消息（走 router） |
| GET | `/api/agents/profiles` | `api/agents.py` | 列 agent |
| POST | `/api/agents/profiles` | `api/agents.py` | 创建 agent |
| DELETE | `/api/agents/profiles/{id}` | `api/agents.py` | 删 agent |
| GET | `/api/agents/groups` | `api/agents.py` | 列组（含 members） |
| GET | `/api/agents/groups/{id}` | `api/agents.py` | 单组 |
| POST | `/api/agents/groups` | `api/agents.py` | 建组（带初始 members） |
| DELETE | `/api/agents/groups/{id}` | `api/agents.py` | 删 non-builtin 组 |
| POST | `/api/agents/groups/{gid}/members` | `api/agents.py` | 加成员 |
| DELETE | `/api/agents/groups/{gid}/members/{aid}` | `api/agents.py` | 删成员 |
| GET | `/api/logs?max_lines=200&level=ERROR` | `api/logs.py` | 读最近日志 |
| GET | `/api/logs/files` | `api/logs.py` | 列日志文件 |
| WS | `/ws` | `api/ws.py` | WebSocket |

## 2. 状态码约定

| 码 | 含义 | 何时 |
|----|------|------|
| 200 | OK | 普通 GET / 普通动作成功 |
| 201 | Created | POST 创建成功 |
| 204 | No Content | DELETE / 部分 POST |
| 400 | Bad Request | 入参 Pydantic 校验失败 |
| 404 | Not Found | task / WI / agent / group 不存在 |
| 409 | Conflict | WriterLock 已被人占 / Group builtin 不可删 / 删除 builtin profile |
| 503 | Service Unavailable | router 未注入 / loop 未注入 |

错误响应统一格式：

```json
{ "detail": "task not found" }
```

## 3. WS 事件 payload 形状

`/ws` 是**单进程内存**广播（无 pub/sub）。客户端连上后应发 `{type: "subscribe_all"}`。

### 3.1 `message_created` — 任何消息写入后

```json
{
  "type": "message_created",
  "message": {
    "id": "msg-uuid",
    "task_id": "task-uuid",
    "work_item_id": "wi-uuid | null",
    "author_id": "user | profile-id | session-id",
    "author_type": "user | agent | system",
    "type": "text | instruction | commit_ref | decision | summary | ...",
    "content": "...",
    "mentions": ["architect", "writer"],
    "attachments": [],
    "parent_id": null,
    "thread_root_id": null,
    "interrupt": false,
    "commit_sha": null,
    "decision_verdict": null,
    "decision_severity": null,
    "created_at": "2026-07-04T12:00:00Z"
  }
}
```

### 3.2 `agent_stream` — agent turn 的流式片段

```json
{
  "type": "agent_stream",
  "agent_profile_id": "architect",
  "delta_type": "text | thinking | tool_use | tool_finished",
  "delta": "string | object",
  "ts": "2026-07-04T12:00:00.123Z"
}
```

### 3.3 `usage_update` — token 计数（v0.4.3）

```json
{
  "type": "usage_update",
  "agent_profile_id": "architect",
  "session_id": "claude-sid-uuid",
  "usage": { "input_tokens": 123, "output_tokens": 45 },
  "ts": "..."
}
```

### 3.4 `cost_update` — 每 turn cost

```json
{
  "type": "cost_update",
  "agent_profile_id": "architect",
  "session_id": "claude-sid-uuid",
  "delta_usd": 0.0123,
  "total_usd": 0,
  "ts": "..."
}
```

注：`cost_update` 在 `_emit` 走到 `completed` / `failed` 分支时构造并广播（v0.4.3 修过 guard bug）。

### 3.5 `work_item_status` — WI 状态切换

```json
{
  "type": "work_item_status",
  "work_item_id": "wi-uuid",
  "status": "executing"
}
```

## 4. 加新端点 checklist

1. 在 `api/<resource>.py` 写 router
2. Pydantic body 用 `BaseModel` 字段校验；写入侧用对应 `XxxRepo`（不直接 `session.execute`）
3. 路径参数用 `{id}`，函数签名 `id: str` → Pydantic 自动校验
4. 错误：不存在 → `raise HTTPException(404, "...")`；冲突 → 409
5. 在 `main.py::create_app` 加 `app.include_router(..., prefix="/api/...")`
6. 如果端点需要触发 agent 协作（如 `POST /api/tasks`），用 `asyncio.create_task(_loop.start_new_task(...))` 异步触发，不 `await`
7. 更新 [`../../docs/API.md`](../../docs/API.md) 用户面向文档

## 5. 不要做的事

| ❌ | 后果 |
|---|------|
| 在 endpoint 里直接 `await self.session.commit()` 同步 | 阻塞 WS / 其他请求 |
| 用 `request.json` 拿 body | 绕过 Pydantic 校验 |
| 把循环 await 写进 endpoint | 长任务卡住响应 |
| 在 endpoint 里启动后台 agent 但 `await` 它 | 失去 fire-and-forget 语义 |
| 返回 `dict` 而不是 Pydantic model | 字段命名不一致 |
| 跨 endpoint 直接 import `SessionLocal()` | 绕开 Depends(get_session) 注入 |