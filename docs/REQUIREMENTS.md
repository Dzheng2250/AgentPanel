# Agent Panel 需求文档（v0.3.x 基线）

> 适用范围：Agent Panel 后端（`backend/src/agent_panel/`）
> 状态：本文件是**「做/不做」边界**的单一来源（Single Source of Truth）。代码对齐以本文为准。

---

## 1. 我们的边界（in one sentence）

**我们只决定每次调用 backend（Claude Code SDK / CLI）时给什么三个输入：`session_id`、`prompt`、`cwd`。**
其余一切——SDK 内部调度、JSONL 持久化、上下文压缩、token 计量、Claude 内部推理——都不是我们的工作。

### 1.1 我们拥有（✅ 在范围内）

| 关注点 | 说明 | 主要代码 |
|---|---|---|
| **A. session_id 映射** | `(agent_profile_id, task_id) → session_id`：每个 task 一个新 session | `agent_sessions` 表 + `AgentRuntimeService.open_session` + `Agent.start(cwd, task_id)` |
| **B. prompt 内容设计** | 每次 wake 时拼什么文本进 Claude | `stages/*.md` / `triggers/*.md` 模板 + `SnapshotContext` 字段填充 + `prompt_addition` 内容 |
| **C. 消息路由** | 哪条 user 消息唤醒哪些 agent | `MessageRouter.dispatch` (group-scoped, busy-gated) |
| **D. CLI / SDK 桥接** | bootstrap 一个新 session，或 resume 已有 session | `ClaudeCodeBackend._bootstrap_session` / `backend.stream()` |

### 1.2 我们不拥有（❌ 明确不在范围内）

| 关注点 | 为什么不是 | 谁负责 |
|---|---|---|
| Claude session JSONL 文件的读写 | 用户明确要求"不要读 claude 本地数据" | Claude Code CLI 自己 |
| SDK 内部 stream cache / context window 压缩 | 黑盒 | Claude Code SDK |
| Agent 的"记忆"管理（跨 session 续接）| 我们不持有历史，session 是黑盒 | Claude Code SDK |
| Cost / token 计量 | SDK 给我们 `result.total_cost_usd`，我们把它存表转发，不自校 | Claude Code SDK |
| Agent 内部的 tool-use / reasoning 行为 | 输入给什么 prompt 是我们的事，输出怎么用不是 | Claude |

> **关键判据**：如果你打算写的代码要"窥探" Claude 内部状态——它的历史、它的缓存、它的 toke 计数——停下来。那不是我们做的。

---

## 2. 我们拥有 A — Session 管理契约

> **基线（v0.3.3+）**：session 绑 **task** 而非 (profile, cwd)。删 task = 把
> `agent_sessions.is_active` 翻成 `False`（归档），**绝不**碰 Claude 的 jsonl 文件
> （那不是我们能管的事）。

### 2.1 不变量

| 性质 | 保证方 | 验证方式 |
|---|---|---|
| `(profile_id, task_id)` 唯一对应一个活跃 `session_id` | `AgentRuntimeService.open_session` 查 `(profile_id, task_id, is_active=TRUE)` | 跨 task 同 cwd → 不同 session；删 task 后同 cwd 新 task → 新 session |
| `session_id` 跨进程持久化 | DB-first（`agent_sessions` 表 + `session_id UNIQUE`） | DB 删了 → CLI bootstrap 一个新的（合理） |
| `wake_with()` 永远用 `self.ctx.session`，从不另开 | `Agent.wake_with` 直接读 `ctx.session`，不重新 select | 不会因重复 wake 而分裂 session |
| 删 task = 软归档（`is_active=False`），不真删 Claude 的 session | task DELETE handler 第一步 `UPDATE ... SET is_active=False`，从不调用 CLI/proc 杀 session | jsonl 文件保留在 `~/.claude/projects/`；我们无视它 |
| **v1.4.0+**：task 创建时 Control Plane 必须知道**全 roster** | `_bootstrap_task_in_session` 末尾调 `_seed_member_bindings`，对每个 active 群成员（除 coordinator/user）eager 插 SessionBinding 行（`status='sleeping'`, `external_session_id=None`） | UI 能列出"等首次调度"的角色；coordinator 卡死时仍能备查可用 workers |
| **v1.4.0+**：Provider session 仍 lazy 创建 | `dispatcher.execute` 首次发现 `external_session_id is None` 时 `provider.create_session()` | 冷启动时不会同时拉起 N 个 Claude CLI 子进程 |

> **类型层强制（v0.4.2+）**：`SessionCreateRequest.task_id` 和
> `Agent.start(task_id=...)` 都是**必填**（无默认值）。空字符串会被
> `Agent.start` 主动 raise。运行时不再有 `(profile, cwd)` 的 legacy fallback
> —— 任何遗漏的 task_id 会在类型构造或 `start()` 调用处直接报错，迫使所有
> caller 显式绑 task。

### 2.2 数据契约

```
agent_sessions (
    id                  TEXT,   -- 主键 UUID
    agent_profile_id    TEXT,   -- role, FK -> agent_profiles.id
    task_id             TEXT,   -- FK -> tasks.id (nullable, ondelete=SET NULL)
    cwd                 TEXT,   -- workspace 绝对路径
    session_id          TEXT,   -- Claude UUID, UNIQUE
    is_active           BOOL,   -- TRUE = 活跃（参与 lookup），FALSE = 归档
    is_streaming        BOOL,
    last_active_at      TEXT,
    total_cost_usd      REAL,
    total_input_tokens  INTEGER,
    total_output_tokens INTEGER,
    created_at          TEXT,
    metadata_json       TEXT,
    UNIQUE (session_id)
)
```

- **逻辑 key** = `(agent_profile_id, task_id, is_active=TRUE)`——一个 task 一个活跃 session
- **物理 PK** = `id UUID`（SQLAlchemy/SQLite 习惯；UNIQUE 保证 session_id 唯一）
- **archived 行**（`is_active=False`）保留供审计 / `last_active_at` 时间戳，绝不被 lookup 用到

### 2.3 启动序列（Agent.start → AgentRuntimeService.open_session）

```
Agent.start(cwd=..., task_id=...)
  ↓
runtime.open_session(SessionCreateRequest(profile_id, cwd, task_id, ...))
  ↓
  SELECT * FROM agent_sessions
   WHERE agent_profile_id = ?
     AND task_id = ?
     AND is_active = TRUE
   ORDER BY created_at DESC LIMIT 1
  ↓
  hit → restore_session(session_id=row.session_id) → returned_provider_ref, resumed=True
  miss → provider.create_session(...) → INSERT new agent_sessions row with is_active=TRUE
```

两条**绝不**做的事：
- 不在 `_persist_session` 之外写 `agent_sessions` 行
- 不删 Claude 的 jsonl 文件——那是 Claude Code CLI 的事

### 2.4 任务删除的副作用（API: DELETE /api/tasks/{id}）

```
1. UPDATE agent_sessions
     SET is_active = FALSE, last_active_at = NOW()
   WHERE task_id = ? AND is_active = TRUE
   —— 把这些行标记为归档，但保留 task_id（任务删除后 ondelete=SET NULL 才会清）
2. DELETE FROM tasks WHERE id = ?
   —— cascade 删 messages / work_items / decisions 等
```

效果：
- 同 (profile, cwd) 再开新 task → `open_session()` 查不到旧行（`is_active=FALSE`），CLI bootstrap 一个新 session
- Claude 的 jsonl 文件原封不动留在 `~/.claude/projects/<hash>/<old-sid>.jsonl`——我们看不到也看不到
- 归档行的 `task_id` 在 DELETE 任务时还是有的；想要彻底清洗就让 `ondelete=SET NULL` 触发 NULL 化（当前 schema 的默认行为）

### 2.5 不需要做的（避免做错）

- ❌ 不读 `~/.claude/projects/<hash>/<sid>.jsonl`
- ❌ **不删 Claude 的 session**——只用 DB flag 归档
- ❌ 不维护"session 失效"列表（CLI 自己处理）
- ❌ 不实现 token 限额器（SDK 给我们 cost，照单转发即可）
- ❌ 不写 session 轮换 / 真删逻辑
- ❌ 不跨 task 共享 session——每个 task 一个干净上下文

---

## 3. 我们拥有 B — Prompt 内容契约

### 3.1 每次 wake 喂什么（这是产品决策）

`wake_with(prompt_addition, snapshot, stage, trigger)` 拼出 4 段：

```
┌─────────────────────────────────────┐
│ 1. stages/{stage}.md 模板           │ ← 产品级：role 在该 stage 应做什么
├─────────────────────────────────────┤
│ 2. _render_snapshot(snap)            │ ← 我们填的 SnapshotContext
├─────────────────────────────────────┤
│ 3. triggers/{trigger}.md 模板        │ ← 产品级：被 @ 与订阅语气不同
├─────────────────────────────────────┤
│ 4. ## 唤醒触发 + prompt_addition     │ ← 由 router/caller 决定
└─────────────────────────────────────┘
```

### 3.2 SnapshotContext 字段（我们填什么）

[backend/src/agent_panel/prompts/loader.py:22-44](backend/src/agent_panel/prompts/loader.py#L22-L44)：

| 字段 | 是否我们填 | 来源 |
|---|---|---|
| `task_id`, `task_title`, `task_description` | ✅ | DB `tasks` 表 |
| `workspace_path` | ✅ | DB `tasks.workspace_path` |
| `work_item_id/title/description/status` | ✅ | DB `work_items` 表 |
| `recent_messages` | ❌ 不填 | **不属于范围**——跨 wake 的"记忆"归 Claude |
| `trigger_reason` | ✅ | `"mentioned"` / `"subscribed"` |
| `trigger_message` | ✅ | 当前消息 `{author_id, type, content, created_at}` |

→ `_render_snapshot` 输出里 `recent_messages` 段会渲染为 "（无）"，这是**预期行为**。如果 agent 似乎"忘了"前面的对话，要么是它自己的 session 上下文压缩，要么是 JSONL 历史被截了——这两者都不归我们修。

### 3.3 调用点矩阵（每个 wake_with 的 stage + trigger + 来源）

> 这是「需求对齐」的硬清单。每次新增 wake_with 调用点都必须落到这张表的某一行，不允许出现"无名"调用。

| 调用点 | stage | trigger | prompt_addition 来源 |
|---|---|---|---|
| `MessageRouter._wake_agent`（用户在 dispatcher） | `executing` | `mentioned`（@点）/ `subscribed`（订阅） | router 拼：`[{author_id}/{type}] {content[:500]}` |
| `OrchestrationLoop.start_new_task` → `coord.wake_with` | `aligning` | `mentioned` | 任务创建时拼接的"请主动追问成功标准"prompt |
| `ArchitectAgent.plan` | `planned` | `mentioned_agent` | 让 architect 拆 WI（alignment_summary + available_writers）|
| `WriterAgent.start_wi` | `executing` | `mentioned_agent` | WI 上下文 + "请探查→设计→实现→commit"|
| `WriterAgent.revise_from_review` | `executing` | `mentioned_agent` | 本轮 `review_text`（orchestrator 透传，不再拉 DB 历史）|
| `ReviewerAgent.review_commit` | `reviewing` | `mentioned_agent` | commit what/why/how + extra context |

> 如果有 wake_with 调用点没在这张表里 → 视为「未对齐需求」，要么补到这，要么删代码。

#### 3.3.1 已知 deviation：`ReviewerAgent.review_commit`

[`agents/reviewer.py:review_commit`](backend/src/agent_panel/agents/reviewer.py) **不通过 `self.wake_with()`**，而是直接调 `self.backend.resume(session_id=writer_session_id, ...)` —— reviewer 借用 **writer 的 session** 看历史（节省成本，无需 reviewer 自己再读一次工作区）。

这与 §2.4「wake_with 永远用 self.ctx.session」不完全一致，但是**有意的优化**：

- ✅ Reviewer 仍然走 `backend.resume(...)`，由 backend 锁定 session_id —— session_id 是我们管的
- ✅ 不读 JSONL 内容
- ⚠️ 但 reviewer 实例上的 `self.ctx.session` 与实际 resume 用的不是同一个 —— reviewer 的"自己 session"目前根本没被使用

**后续**：要么 (a) reviewer 也建独立 session，把"writer 干了啥"全部塞进 prompt；要么 (b) 文档明确把"借用他人 session"列为允许的特例。当前选 (b)。

### 3.4 不需要做的

- ❌ 不在 prompt 里塞"上一轮 reviewer 怎么说的"的清单（那是 recent_messages，我们不填）
- ❌ 不读 messages 表再倒推历史给 agent
- ❌ 不在 prompt 里夹带 SDK 配置、token 余量之类的元信息

---

## 3.5 v1.1 扩展：A2A Control Plane 对 prompt 内容设计的扩展

后端 v1.1 引入 A2A Control Plane（详见 [docs/agent_panel/A2A_CONTROL_PLANE_HANDOFF.md](agent_panel/A2A_CONTROL_PLANE_HANDOFF.md)）。它对本节 §B（prompt 内容设计）有两个新增的约束：

1. **每轮必须调用一次 `submit_turn_result` MCP tool**：所有 role（含 coordinator）的每一 wake 必须在 prompt 里明确"以调用该 tool 终止本轮"；把 `state` / `summary` / `outbound_message` / `routing_hint` / `routing_proposal` / `artifacts` 写齐。
2. **Coordinator 必须返回 `routing_proposal`**：非 coordinator role 的 tool payload 强制非空 `outbound_message` 且**禁止**填写 `routing_proposal`（backend 拒绝 `worker_cannot_submit_routing_proposal`）；coordinator 的 tool payload 强制非空 `routing_proposal`。

这两条约束通过 `prompts/templates/` 下 `agents/`、`stages/`、`fragments/` 模板强注入 prompt 实现。**它们是产品级约束，不是程序级校验**——backend 校验是 fail-safe、prompt 约束是 happy-path。

其余 §4（消息路由契约）的核心规则（group-scoped + busy-gated）仍然成立，但**路由权威已迁移到 ControlPlaneService**——`MessageRouter` 仅作为向后兼容入口，新流量走 `/api/control-plane` 下的端点。详见 handoff doc §3。

---

## 4. 我们拥有 C — 消息路由契约

### 4.1 总则

每条消息按下面优先级决定**唤醒谁**：

```
1. 显式 @mentions ∩ task.group 成员      → 唤醒
2. @mentions ∖ task.group 成员           → 跳过 + log warning
3. auto-wake（仅在 task 已知时）：
   ├─ coordinator ∈ group 且没人 busy    → coordinator
   ├─ coordinator ∈ group 但有人 busy    → 不唤醒（仅收集）
   └─ group 恰好 1 个非 user 成员        → 它
4. task 未知（system 级消息）             → @mentions + coordinator（fallback）
```

### 4.2 不变量

| 性质 | 实现处 |
|---|---|
| 任何被唤醒的 agent 都属于 task.group | `MessageRouter._resolve_group_members` + mentions filter |
| coordinator auto-wake 被 busy gate 保护 | `_any_agent_busy()` |
| 显式 @coordinator **总是真唤醒**（不受 busy 影响） | `mentions` 路径不走 auto-wake 那段 gate |
| `dispatch()` 总是先存 DB + WS 广播，再 wake | step 1/2 在 step 5 之前 |
| 没有 task_id 的消息走老 fallback（@mention + coordinator） | 见 [router.py:181-185](backend/src/agent_panel/orchestration/router.py#L181-L185) |

### 4.3 不需要做的

- ❌ 不为不同 group 设计不同 routing 规则（除非 group 增加字段）
- ❌ 不在 routing 阶段读 agent 内部状态
- ❌ 不实现广播/订阅推送（event sink 是 fire-and-forget 的 WS 桥）

---

## 5. 代码对齐 checklist

> 把这份 checklist 当作 review 时的小抄。下面每条都对应代码里某个点。

### 5.1 session_id 映射（合约 §2）

- [ ] **CLI 改** — 任意 agent 第一次在新 cwd 跑要 bootstrap：[`backends/claude_code.py:_bootstrap_session`](backend/src/agent_panel/backends/claude_code.py)
- [ ] **DB 落** — bootstrap 后必须写表：[`ClaudeCodeBackend._persist_session`](backends/claude_code.py)
- [ ] **续会话** — 已存在 session 必须 resume：`start_session(resume_session_id=...)`
- [ ] **不再造** — `wake_with` 不重新 select、不新开 session
- [ ] **不读 JSONL** — 全仓 grep 不应有读 `~/.claude/projects/*` 的代码

### 5.2 prompt 内容（合约 §3）

- [ ] **stages/*.md 模板存在** — 每个被引用的 stage 都有对应文件
- [ ] **triggers/*.md 模板存在** — 同上
- [ ] **SnapshotContext.recent_messages = None** — 这是预期；grep 看到填它的就违规
- [ ] **每个 wake_with 调用点都对应 §3.3 表格的一行**
- [ ] **不要在 prompt 里塞 SDK 内部信息**

### 5.3 消息路由（合约 §4）

- [ ] **group filter** — `_resolve_group_members` 永远先于 `_wake_agent`
- [ ] **busy gate** — `_any_agent_busy()` 真影响 coordinator auto-wake 选择
- [ ] **`@coordinator` 显式点名不受 gate 影响** — 走 `mentions` 路径
- [ ] **dispatch 顺序** — DB 存消息 → WS 广播 → 再 wake

---

## 6. 变更日志

| 版本 | 日期 | 变更 |
|---|---|---|
| v0.3.2 | 2026-07-04 | coordinator busy-gated（[orchestration/router.py](backend/src/agent_panel/orchestration/router.py)）|
| v0.3.1 | 2026-07-04 | group-scoped routing（@mention + auto-wake）|
| v0.3.0 | 2026-07-03 | 用户可自由创建/删除组，task 删除 UI |
| v0.2.3 | 2026-07-03 | `Path()` undefined 修复 |

---

## 7. 后续 PR 模板

每当我们要改"在范围内"的事，PR 描述里请回答：

```
PR — 在做什么 vs §1.1 的哪一行
□ A. session_id 映射：___________________
□ B. prompt 内容（按 §3.3 表格的行）：___________
□ C. 消息路由：___________________

如果触发 §3.3 表格里没列出的 wake_with 调用点：
- 或者把它补进 §3.3 表格
- 或者删掉那个调用

如果改了"在范围外"的事，请讨论为何必要并把边界重写。
```
