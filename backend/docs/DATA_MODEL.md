# Data Model (DB schema + session keying)

> 用户面向的数据模型见 [`../../docs/DATA_MODEL.md`](../../docs/DATA_MODEL.md)。
> 本文聚焦**实现细节**：表结构、session 键、`is_active` 软删除、repo 模式。

## 1. 表总览

```mermaid
erDiagram
    tasks ||--o{ work_items : "1:N"
    tasks ||--o{ messages : "1:N"
    tasks }o--|| agent_groups : "N:1"
    work_items ||--o{ messages : "1:N"
    work_items ||--o{ decisions : "1:N"
    agent_profiles ||--o{ agent_group_memberships : "1:N"
    agent_groups ||--o{ agent_group_memberships : "1:N"
    agent_profiles ||--o{ agent_sessions : "1:N"
    tasks ||--o{ agent_sessions : "1:N"
    tasks ||--o{ events : "1:N"
    work_items ||--o{ events : "1:N"
    agent_profiles ||--o{ events : "1:N"

    tasks {
        string id PK
        string title
        string description
        string workspace_path
        string group_id FK
        string status
        string created_by
        string created_at
        string updated_at
        float total_cost_usd
        text config_json
    }
    work_items {
        string id PK
        string task_id FK
        int sequence
        string title
        string description
        string status
        string current_writer_profile_id
        string current_writer_role
        string current_writer_session_id
        string locked_at
        string started_at
        string finished_at
        int approve_count
        int reject_count
        int block_count
    }
    messages {
        string id PK
        string task_id FK
        string work_item_id FK
        string author_id
        string author_type
        string type
        text content
        text mentions_json
        text attachments_json
        string parent_id
        string thread_root_id
        bool interrupt
        bool pending_user_change
        string commit_sha
        string decision_verdict
        string decision_severity
        string created_at
    }
    agent_profiles {
        string id PK
        string display_name
        string role
        string backend
        text backend_config_json
        text capabilities_json
        string git_user_name
        string git_user_email
        text system_prompt
        bool is_builtin
        bool is_active
        string avatar_emoji
        string color
        string description
        string created_at
        string updated_at
    }
    agent_groups {
        string id PK
        string name
        string description
        string scenario
        string icon
        bool is_builtin
        string created_at
        string updated_at
    }
    agent_group_memberships {
        string group_id PK,FK
        string agent_profile_id PK,FK
        string role_in_group
    }
    agent_sessions {
        string id PK
        string agent_profile_id FK
        string session_id
        string cwd
        string task_id FK
        bool is_active
        bool is_streaming
        string last_active_at
        float total_cost_usd
        int total_input_tokens
        int total_output_tokens
        string created_at
        text metadata_json
    }
    decisions {
        string id PK
        string work_item_id FK
        string commit_sha
        string message_id
        string reviewer_profile_id
        string reviewer_session_id
        string verdict
        string severity
        text text
        string created_at
    }
    events {
        string id PK
        string type
        string actor_id
        string task_id
        string work_item_id
        text payload_json
        string created_at
    }
    prompt_versions {
        string template_path PK
        string content_hash
        text content
        int version
        string loaded_at
    }
```

## 2. `agent_sessions` 是关键 — session 的真理来源

```mermaid
flowchart LR
    subgraph Lookup["open_session 查找逻辑"]
        Q["SELECT WHERE<br/>agent_profile_id = ?<br/>AND task_id = ?<br/>AND is_active = TRUE<br/>ORDER BY created_at DESC<br/>LIMIT 1"]
    end

    subgraph Mutation["变化路径"]
        Insert["新建：<br/>is_active = True<br/>task_id 写入"]
        SoftDelete["删除 task：<br/>UPDATE is_active = False<br/>（保留 row）"]
        Rebind["切到新 task：<br/>同 Claude session_id<br/>换 task_id 列"]
    end

    Q -->|找到| Return["返回 ProviderSessionRef<br/>resumed=True"]
    Q -->|没找到| New["provider.create_session<br/>+ AgentRepo.upsert_session<br/>resumed=False"]
```

### 2.1 Key（v0.4 修订）

| 版本 | Session key | 含义 |
|------|------------|------|
| v0.3.x | `(profile_id, cwd)` | 同 cwd 同 profile 一个 session |
| **v0.4+** | `(profile_id, task_id)` | 同 task 同 profile 一个 session；删 task 只软删，session 跟着失效 |

`task_id` 必填（见 [`AGENTS.md`](AGENTS.md) §3），且 v0.4 起不再用 cwd 当主键的一部分。

### 2.2 `is_active` 软删除

- 删 task 时 `UPDATE agent_sessions SET is_active=False`（保留 row）
- 旧 session 的 Claude jsonl 文件**不动** — 那是 Claude Code CLI 的事
- 同一个 profile 后续重新 attach 到新 task 时：
  - `task_id` 变了 → 旧 row `is_active=False` → 找不到 → 新建
  - `task_id` 相同 → 找到 → `resume=external_id`

### 2.3 Claude session_id vs agent_sessions.id

| 字段 | 来源 | 用途 |
|------|------|------|
| `agent_sessions.id` | `AgentSession.id = _uuid()` | 本地表主键，给前端用 |
| `agent_sessions.session_id` | Claude SDK `ResultMessage.session_id` | Claude 视角的 session id，给 SDK resume 用 |
| `ProviderSessionRef.external_id` | 同上 | runtime 层用 |

## 3. tasks / work_items / messages

### 3.1 task 状态

```
pending → in_progress → done
              ↘ aborted
```

`pending`：刚创建还未被 orchestrator 启动
`in_progress`：至少有一个 WI 不是 `done` 或 `aborted`
`done`：所有 WI 都 done
`aborted`：用户点终止

### 3.2 work_item 状态

```
pending → planned → executing → reviewing → summarizing → done
                                       ↘ replan ↗
                              ↘ aborted
```

| 状态 | 由谁设置 |
|------|---------|
| `pending` | `ArchitectAgent.plan()` 拆分 |
| `planned` | `OrchestrationLoop.trigger_planning` 写 |
| `executing` | writer claim → `WriterLock.acquire` |
| `reviewing` | writer commit → `OrchestrationLoop.handle_commit` |
| `summarizing` | quorum 达到 |
| `done` | writer `submit_summary` |
| `aborted` | 用户操作 / task 终止 |
| `replan` | quorum 拒绝 → 返工（自动转回 `executing`） |

### 3.3 messages 类型

| `type` | 含义 | 来源 |
|--------|------|------|
| `text` | 普通消息 | user / agent |
| `instruction` | 用户指令（带 mentions） | user |
| `clarification` | 用户追问 | user |
| `approval` | 用户批准 | user |
| `alignment` | coordinator 对齐阶段输出 | agent |
| `plan` | architect 拆 WI 输出 | agent |
| `summary` | writer 总结 | agent |
| `commit_ref` | writer commit 引用（attach commit info） | agent |
| `decision` | reviewer 投票 | agent |
| `system` | 系统消息 | system |

## 4. Repository 模式

每个表配一个 `XxxRepo`：

```
db/repo/
├── task_repo.py
├── work_item_repo.py
├── message_repo.py
├── agent_repo.py        # 含 AgentSession CRUD + cost 累计
├── group_repo.py        # 含 memberships
├── event_repo.py        # 含 DecisionRepo
```

约束：

- **不跨 repo 操作** — 若需多表改事务，由调用方（如 `OrchestrationLoop`）自己管 `async with SessionLocal() as s: ... await s.commit()`
- **每个 repo 方法 `await self.session.flush()` 或 `commit`** — 由调用方决定 commit 边界

## 5. 关键 SQL 模式

### 5.1 查 active session（runtime 用）

```sql
SELECT * FROM agent_sessions
WHERE agent_profile_id = ? AND task_id = ? AND is_active = TRUE
ORDER BY created_at DESC
LIMIT 1;
```

### 5.2 查 group 的所有 agent（router 用）

```sql
SELECT ap.* FROM agent_profiles ap
JOIN agent_group_memberships m ON m.agent_profile_id = ap.id
WHERE m.group_id = ?;
```

### 5.3 列 task 消息（API 用）

```sql
SELECT * FROM messages
WHERE task_id = ?
ORDER BY created_at
LIMIT 200;
```

## 6. 不要做的事

| ❌ | 后果 |
|---|------|
| 直接 `engine.execute("DELETE FROM ...")` | 破坏 ORM 抽象 / 漏 cascade |
| 改 `agent_sessions` schema（加列、改类型）| 旧 row 全部失效（无 migration 工具）|
| 改 task `status` 跳过 WI lifecycle | state machine 错位 |
| 读 `~/.claude/projects/<hash>/<sid>.jsonl` | 违反用户政策 |
| `commit` 后忘 `flush` | 跨 session 看不到新 row |
| 删 task 时 `DELETE FROM agent_sessions WHERE task_id = ?` | 把历史 cost / metadata 都清了，应该 `is_active=False` |
| 在多处 open `SessionLocal()` 做"同一事务" | 不是真事务；改用一个 `async with` 包整段 |