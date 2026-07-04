# Backend Developer Doc — Changelog

> 本目录随 backend 代码变更更新。每改一处代码，至少要更新本文件。
>
> 用户面向的版本变更见 [`../../docs/ROADMAP.md`](../../docs/ROADMAP.md)。

## 2026-07-04 — v0.4.3（fix(v0.4.3): address 7 code-review findings）

**Code review 7 个 findings 全部修复**：

| # | File | Fix |
|---|------|-----|
| 1 | `agents/reviewer.py` | 借 writer session 时设 `ctx.session = writer_session`；`shutdown` / `interrupt` 覆写为 no-op |
| 2 | `agents/base.py:_emit` | 删掉 terminal 事件的 broadcast guard（cost_update 之前被吞） |
| 3 | `agents/base.py:Agent.start` | `Path(cwd).exists()` → `Path(cwd).is_dir()` |
| 4 | `backends/runtime.py` | 单 `SessionLocal` 包整段；用 `AgentRepo.upsert_session`；commit 失败 → `provider.close_session` 兜底 |
| 5 | `backends/claude_provider.py` | `ClaudeSDKClient` 按 `external_id` 缓存；`close_session` evict |
| 6 | `backends/provider.py` + `runtime.py` | 加 `list_sessions` 到 Protocol + Runtime |
| 7 | `agents/base.py:_emit` | 加 `tool_finished` + `usage` 分支 |

**Doc 影响**：
- 新增 `BACKENDS.md`（provider 抽象 + 加新 provider 步骤）
- 重写 `AGENTS.md`（ReviewerAgent 借 session 语义）
- 重写 `ORCHESTRATION.md`（含 cost_update 修复说明）
- 重写 `DATA_MODEL.md`（AgentRepo.upsert_session 路径）

---

## 2026-07-04 — v0.4.2（drop eager coordinator bootstrap）

**Code 改动**：
- `main.py` lifespan 不再后台预启动 coordinator
- Coordinator session 按 task 绑定（懒启动）

**Doc 影响**：
- `ARCHITECTURE.md` §4 状态图加了 "NoSession → Starting"
- `ORCHESTRATION.md` 引用 start_new_task 的 lazy 语义

---

## 2026-07-03 — v0.4.1 / v0.4.0（refactor(provider): introduce runtime provider abstraction）

**Code 改动**（v0.4.0 refactor）：
- `backends/base.py` (451 行) 拆成 4 文件：
  - `backends/types.py` — 纯 dataclass
  - `backends/provider.py` — Protocol + registry
  - `backends/runtime.py` — `AgentRuntimeService`（DB session lookup/persist）
  - `backends/claude_provider.py` — ClaudeCodeProvider 实现
- `Agent.start(cwd, task_id)` — `task_id` 必填
- Session key: `(profile_id, cwd)` → `(profile_id, task_id)`
- Codex / OpenCode stub 重写为继承 BaseBackend 占位

**Doc 影响**（最大的一次）：
- 新建整组 backend dev docs 体系（README + ARCHITECTURE + BACKENDS + AGENTS + ORCHESTRATION + DATA_MODEL + PROMPTS + API + TESTING + CONFIG + TROUBLESHOOTING + CHANGELOG）
- 旧 `backend/docs/README.md` (555 行) 拆分为上面的子文档

---

## 2026-07-03 — v0.3.3（REQUIREMENTS.md + code alignment）

**Code 改动**：纯文档 + 字段对齐。

---

## 2026-07-04 — v0.3.2（coordinator busy-gated）

**Code 改动**：
- `MessageRouter._any_agent_busy()` 新增
- `MessageRouter._pick_auto_wake` 改：若任何 agent 在 streaming，coordinator 不 wake（仅收集消息）

**Doc 影响**：
- `ORCHESTRATION.md` §2.2 详细说明 busy-gate 规则
- `README.md` 的"关键不变量"表加上 busy-gate

---

## 2026-07-04 — v0.3.1（group-scoped routing）

**Code 改动**：
- `MessageRouter._resolve_group_members` 新增
- `_pick_auto_wake` 改为：coordinator 优先，否则 group 唯一非 user 成员
- `dispatch` 过滤 mentions → group 成员

**Doc 影响**：
- `ORCHESTRATION.md` §2.1 详细说明 group-scoped 规则

---

## 2026-07-04 — v0.3.0（delete tasks + custom group CRUD + minimal-test seed）

**Code 改动**：
- 新增 `DELETE /api/tasks/{id}`、`POST/DELETE /api/agents/groups` + 成员管理
- 种子数据加 `minimal-test` 组（user + assistant）
- 前端 Dashboard / TaskDetail / GroupManager 加删除按钮 + 组 badge

**Doc 影响**：
- `API.md` §1 加新端点
- `ORCHESTRATION.md` group scoping 文档化

---

## 2026-07-04 — v0.2.x（provider abstraction 雏形）

- v0.2.0：CLI bootstrap + SDK resume 模式
- v0.2.1-2.3：清理 `_find_claude_cli`、`_project_dir`、修 `Path()` undefined bug

---

## 模板（复制粘贴填）

```markdown
## YYYY-MM-DD — vX.Y.Z（commit subject）

**Code 改动**：
- `<file>:<lines>` — `<一句话说明>`
- ...

**Doc 影响**：
- `<新增/修改/删除 哪个 backend doc>`
- ...
```