# A2A Control Plane 实施交接文档

> **文档状态：历史演进与修复记录。**
>
> 本文采用阶段性追加方式，包含已经被后续实现替代的描述。当前项目总览、真实运行链路、
> 能力边界和接手清单请以 [项目总览与交接手册](../PROJECT_HANDOFF.md) 为入口；
> 判断行为时始终以当前代码和测试为最终事实来源。

## 1. 交接范围

本文覆盖当前工作区相对 `HEAD` 的全部未提交改动。核心目标是把原先由前端 `@角色`、旧 Router/Loop 和角色自行 handoff 驱动的流程，替换为可持久化、可恢复、可解释的 Coordinator 中心路由式 A2A Control Plane；同时完成 Provider 抽象、Claude Code RuntimeTool、Session 生命周期、前端诊断、日志和角色管理修复。

本次改动尚未提交。建议提交前再次检查 `git status`，避免混入本地数据库、日志或个人配置。

## 2. 设计演进与最终决策

### 2.1 从直接唤醒到中心路由

早期模型允许普通角色通过 handoff 直接唤醒另一个角色。这使角色必须理解组成员、Session 状态和调度约束，也让回复链、失败恢复和审计难以统一。

最终采用严格 Hub-and-Spoke：

```text
用户/普通角色
    → Coordinator（语义路由、转发内容）
    → Control Plane（校验、持久化、派遣）
    → 目标角色 Session
    → Coordinator
    → 原请求者、下一角色或用户
```

普通角色物理上只与 Coordinator 通信；`logical_from_id`、`logical_to_id`、`return_to_profile_id` 和 `in_reply_to_id` 保留逻辑上的角色间对话关系。Coordinator 不能直接操作 Session 或修改数据库，只提交 `RoutingProposal`；Control Plane 是唯一状态与副作用执行者。

### 2.2 规则与模型的边界

程序负责幂等、状态版本、目标合法性、Session busy、重试、协议修复、事务和 lease。Coordinator 负责“下一步找谁、转发什么、是否回复用户或结束任务”。普通角色的 routing hint 仅供 Coordinator 参考，不产生直接 WakeRequest。

### 2.3 单路串行优先

第一版一次决策最多派遣一个角色。每个任务串行推进，不实现并行 fan-out、join barrier、quorum 或多个 Coordinator。该限制降低了第一版的状态组合和恢复复杂度。

## 3. 已实现架构

```text
FastAPI Task/Message API
        ↓
ControlPlaneService
  - A2A 消息与 Run 创建
  - 状态归约与决策校验
  - 结果事务提交
        ↓
WakeRequest mailbox + SessionBinding
        ↓
Dispatcher
  - lease / retry / crash recovery
  - ContextSnapshot → Prompt
  - RuntimeTool 注入
        ↓
AgentProvider Protocol
        ↓
ClaudeCodeProvider
  - SDK Session create/resume
  - Claude 事件标准化
  - submit_turn_result MCP tool
        ↓
SessionOutput → Coordinator → 下一轮
```

主要实现目录：

- `backend/src/agent_panel/control_plane/`：领域决策、服务和 Dispatcher。
- `backend/src/agent_panel/db/control_plane_models.py`：控制面持久化模型。
- `backend/src/agent_panel/api/control_plane.py`：诊断和人工处置 API。
- `backend/src/agent_panel/backends/`：Provider 契约、Runtime 和 Claude Adapter。
- `frontend/src/components/control-plane/`：控制面诊断 UI。

## 4. 核心数据与状态

### 4.1 权威实体

- `task_workflows`：任务控制面状态、阶段、版本和最后进展。
- `a2a_messages`：不可变路由信封及逻辑回复链。
- `agent_runs` / `agent_run_messages`：角色承担的一轮目标及补充消息。
- `session_bindings`：`(task_id, profile_id)` 到 Provider Session 的调度权威映射。
- `wake_requests`：持久化 mailbox、lease、重试和 dead-letter 状态。
- `session_outputs`：结构化结果、原始文本、校验状态、成本和耗时。
- `dispatch_decisions` / `workflow_events` / `context_snapshots`：解释、回放和审计。
- `artifacts`：commit、diff、报告等结果引用。

### 4.2 Session 双表边界

`session_bindings` 是 Control Plane 的路由权威；`agent_sessions` 是 Provider Session 账本和兼容查询来源。Dispatcher 在创建、恢复、成本更新和启动 reconciliation 时同步账本。两者不是两个独立调度源。

启动后会把具有 `external_session_id` 的 binding 幂等补入 `agent_sessions`。当前数据库审计结果为：外键错误 0、孤立 WakeRequest 0、孤立 SessionOutput 0、孤立 Run/A2A Message 0。

### 4.3 Task 结束与恢复

`done`、`aborted`、`paused` 或失败状态只结束当前调度周期，不使 Task 永久不可写。用户发送新消息时：

1. Task 恢复为 `in_progress`；
2. Workflow 恢复为 `active/routing` 并递增版本；
3. 创建新的用户 A2A message 和 Coordinator WakeRequest；
4. 保留旧 Run、Output 和 Decision 作为审计历史；
5. 复用原 `(task, profile)` SessionBinding。

Claude 当前不支持可靠的运行中 cancel。若终止时 Provider Turn 正在运行，binding 保持 busy，直到旧调用返回后再释放；恢复请求先排队，避免同一 Session 并发执行。

## 5. A2A 消息和结果协议

普通角色提交：

```json
{
  "state": "completed",
  "summary": "简短摘要",
  "outbound_message": "交给 Coordinator 转发的完整内容",
  "routing_hint": {
    "preferred_recipient_id": "可选",
    "reason": "可选"
  },
  "artifacts": []
}
```

Coordinator 提交：

```json
{
  "state": "completed",
  "summary": "路由摘要",
  "routing_proposal": {
    "action": "forward",
    "target_profile_id": "writer",
    "objective": "目标角色本轮唯一目标",
    "forwarded_content": "实际转发内容",
    "in_reply_to_message_id": "当前消息 ID",
    "reason": "路由依据"
  }
}
```

`state` 描述当前 WakeRequest，不描述整个 Task。工具 schema 不再向模型暴露冗余 `final`，也不提供 `in_progress`；后端仍兼容旧输入并归一。Coordinator schema 强制非空 `routing_proposal`，普通角色 schema 强制非空 `outbound_message` 且禁止 routing proposal。缺少有效工具提交时在同一 Session 修复一次，再失败则记录 `protocol.invalid`。

## 6. 上下文隔离

Context Builder 已按角色裁剪：

- Coordinator：当前路由信封、最多 20 条当前 conversation 路由历史、完整任务说明、Workflow 状态、活跃成员目录及能力简介。
- 普通角色：当前 objective、当前 inbound message、任务 ID/标题、Workflow 版本和显式引用。

普通角色不再接收完整面板历史、完整任务描述、组成员目录或 Control Plane 内部 lease/队列信息。Provider Session 本身保留该角色既有对话上下文；新 Prompt 只负责告知下一步请求和相关反馈。

## 7. Provider 抽象与 Claude Code

公共契约包括：

- `ProviderCapabilities`
- `SessionCreateRequest` / `ProviderSessionRef` / `TurnRequest`
- `RuntimeEvent` / `RuntimeTool` / `TurnExecutionContext`
- create、restore、run、cancel、close、rename 等 Session 能力

Session title 已作为 Provider 能力抽象：

- `ProviderCapabilities.session_titles`
- `SessionCreateRequest.session_title`
- `AgentProvider.rename_session()`
- `AgentRuntimeService.rename_session()`

Claude 新 Session 标题格式：

```text
EditBoard [{display_name}|{role}:{profile_id}] task:{task_id前8位}
```

Claude 本地 transcript 可能直到首个真实 Turn 才生成。Adapter 会先尝试命名，遇到 `FileNotFoundError` 后缓存请求，并在首个 `ResultMessage` 后重试；标题同时保存在 binding/session metadata。官方 Claude Code CLI 的 `/resume` picker 不展示 Agent SDK 创建的 Session，因此 title 主要服务 SDK session browser、日志和数据库检索；CLI 恢复仍应保留 `claude --resume <session-id>`。

## 8. API、WebSocket 与前端

新增控制面接口：

- `GET /tasks/{id}/control-plane`
- `GET /agent-runs/{id}`
- `POST /agent-runs/{id}/messages`
- `POST /wake-requests/{id}/retry`
- `POST /wake-requests/{id}/cancel`
- `POST /wake-requests/{id}/replay`

旧 claim/commit/decision/summary 编排不再驱动流程，相关端点返回 `410 Gone`。普通 Task、Message、Agent API 保留。所有用户消息，包括显式 `@角色`，首先进入 Coordinator；mention 仅作为建议。

TaskDetail 新增 Control Plane 页签，展示 Workflow、A2A 路由链、AgentRun、WakeRequest、结构化输出、Artifact 和校验错误，并支持 retry、cancel、replay 及 input-required 定向回复。WebSocket 增加 `control_plane_updated`；断线后通过 REST 快照恢复。

日志读取和前端日志窗口已修复；日志目录忽略规则改为仅忽略仓库根 `/logs/`，避免误忽略前端源码目录。自定义角色删除路径也已修正并纳入当前前端/API 改动。

## 9. Prompt 边界

角色 Prompt 已删除 `query()`、裸 `resume=`、直接 interrupt、直接内部 API 调用和自行唤醒 Session 等虚假能力。统一约束为：

- 角色只完成当前 objective；
- 只能提交事实、outbound message、Artifact、routing hint 或 RoutingProposal；
- 只有 Control Plane 能修改状态和唤醒 Session；
- 每轮必须调用一次 `submit_turn_result`；
- 模板渲染后残留 `{{...}}` 直接失败；
- system prompt 只在新建 Provider Session 时注入；当前仅 `AgentProfile.system_prompt` 的哈希变化会触发新 Session，Markdown 模板变化不会自动轮换已有 Session。

## 10. 测试与验证

当前验证结果：

- Ruff：通过。
- mypy（Provider 与 Control Plane）：通过。
- Pytest：`29 passed`。
- Frontend TypeScript：`tsc --noEmit` 通过。
- Vite production build：通过。
- `git diff --check`：无 whitespace error，仅 Windows LF/CRLF 提示。

测试覆盖领域决策、幂等、Coordinator proposal、普通角色回流、最小上下文、Task 恢复、不可取消 Turn 的并发保护、Session 账本 reconciliation、RuntimeTool schema、Claude MCP 映射、Provider runtime、API 和日志读取。

可复现真实测试：

```powershell
cd backend
.venv\Scripts\python.exe -m agent_panel.scripts.smoke_a2a `
  --cwd "D:\path\to\workspace" `
  --confirm-live
```

脚本使用临时 SQLite、UTC 时间和 run ID，不污染项目数据库，但会产生真实 Claude 调用费用。最近一次完整真实 A2A smoke 已成功完成 7 个串行步骤；本轮 Session title 改动只执行了模拟测试，没有额外真实调用。

## 11. 能力边界与已知问题

### P1：Provider 与执行能力

- 只有 `claude-code` 可运行；Codex/OpenCode 仍是 unavailable skeleton。
- Claude `cancel=false`，终止不能立刻杀死正在运行的 SDK Turn，只能阻止后续推进并等待返回。
- 交互式工具权限审批未实现；只有 capability/type 预留和 `auth_required` 状态。
- Session title 不会让 SDK Session 出现在 Claude Code `/resume` picker；旧 Session 也不自动批量补标题。

### P1：调度能力

- 仅单路串行，不支持并行派遣、广播、join barrier、quorum 或多个 Coordinator。**这是 v1.1 的明确边界**——后续真出现并行 fan-out 需求，再单独 v1.2 启 new plan 形态。
- Coordinator 仍可能产生语义上不佳但 schema 合法的路由。程序会校验目标、回复链和循环，但无法证明内容质量。
- 相同非法 proposal 修复一次；连续无效或循环路由会暂停并要求用户处置。
- **（v1.1 已加硬暂停）** `Dispatcher.PROTOCOL_LOOP_THRESHOLD = 3`：连续 3 次 `protocol.invalid` 同一个 task 会自动 `workflow.status = "paused"` 并写一条 `user_input_required` WorkflowEvent，**不再跳回 Coordinator 循环**。
- Watchdog 的长期停滞检测仍弱于设计目标，目前主要依赖 lease recovery、重试耗尽和显式循环保护。

### P1：数据与部署

- 当前按单进程、多协程运行；SQLite lease 结构为多 Worker 预留，但未做多进程/多机压力验证。
- 数据库只有有限的 additive startup compatibility（新增列和 Session reconciliation），没有正式版本化 migration 工具。
- `agent_sessions` 是账本投影，`session_bindings` 才是路由权威；后续代码不得反向从账本决定调度。
- **（v1.1 已修复 DELETE handler）** `DELETE /api/tasks/{id}` 现在先调 `_control_plane.cancel_task(task_id)`（让 workflow / bindings / wake_requests 一致），再 archive legacy `agent_sessions`，最后再 DELETE Task。这一步保证新旧两张表一起收敛到 task 删除。
- `_utcnow()` 仍使用 `datetime.utcnow()`，测试产生弃用警告，应单独迁移为 timezone-aware UTC。

### P2：产品和可观测性

- 前端没有自动化测试框架，当前依赖 TypeScript、build 和人工交互验收。
- Control Plane API 暂未直接返回 `session_title`，虽然 metadata 已持久化；若要在 UI 一键复制恢复命令，需要补 API 字段和按钮。
- Coordinator 全过程展示在主时间线，便于调试但信息密度高；后续可增加“业务视图/路由调试视图”切换。
- **（v1.1 已收紧）** Coordinator `conversation_history` 窗口从 20 截到 10。**仍是 count-based** — token-budget 截断、摘要、相关性检索继续 deferred 到 v1.2。
- 旧 `run_mvp.py` 等脚本仍描述旧 WorkItem 编排，不能作为新 Control Plane 的权威示例，应迁移或标记废弃。

### v1.1 边界陈述（用户已确认）

短期不动的几条，由用户在 `[2026-07-05]` 的 handoff 评审中确认：

- **单点 Coordinator**：所有 user 和 role 流量都过同一个 coordinator session。后续做并行 fan-out 时再拆。
- **Tool schema 单名分支**（`submit_turn_result` 在运行时按 `profile_id` 改 schema）：保留单 tool、运行时改 schema 的设计。改 design 风险大于收益，留 v1.2 再说。
- **Coordinator session 长生命周期**：coordinator session 不停被复用，每条用户消息都从同一个 session 起。改 stateless 路由风险大、收益待评估，留 v1.2。

### v1.1 已应用的小补丁（不影响 v1.1 目标态，仅收紧边界）

| 编号 | 改动 | 文件 | 测试 |
|---|---|---|---|
| F1 | `DELETE /api/tasks/{id}` 先调 `_control_plane.cancel_task()`，再 archive `agent_sessions`，最后 DELETE；保证新旧两张表一致收敛 | `backend/src/agent_panel/api/tasks.py` | `test_delete_task_handler_archives_legacy_ledger_and_cancels_via_control_plane` |
| F2 | `Dispatcher.PROTOCOL_LOOP_THRESHOLD=3`：连续 3 次 `protocol.invalid`（同一 task）硬暂停 workflow，不再无脑回 Coordinator | `backend/src/agent_panel/control_plane/dispatcher.py`（`_maybe_pause_on_protocol_loop` / `_pause_for_user`） | `test_protocol_loop_hard_pauses_after_threshold` |
| F3 | Coordinator snapshot `conversation_history` 窗口 20 → 10（仅 count-based；token budget deferred） | `backend/src/agent_panel/control_plane/service.py` | `test_coordinator_snapshot_history_trimmed_to_ten` |
| F4 | `ControlPlaneService.submit_result` 在 Pydantic 校验前做"空串 → None"递归归一：`submit_turn_result` 的 JSON Schema 允许 nullable 字段为 `""`，但 `SessionResult` 拒绝空字符串。空串归 None 后，coordinator 的 `routing_proposal` 缺失 → 落入 `invalid_coordinator_proposal` 修复路径 | `backend/src/agent_panel/control_plane/service.py` (`_normalize_empty_payload`) | `test_submit_result_tolerates_empty_routing_proposal_string` |

新测试在 `backend/tests/test_control_plane_fixes.py`，4 个全绿；既有 29 个测试继续全绿 = **33 passed**。

### v1.1 已观察到的模型行为偏差（待 prompt 层硬化）

F4 的 Pydantic 错误其实泄露了一个更深的脆弱性：**模型会在 `routing_proposal` 里塞空字符串**。可能的原因：

- 模型被 schema 的"必须存在"压力驱动，但它**不知道该填什么 proposal**，所以塞个空串占位。
- 模型把 `routing_proposal` 错当成一个标量字符串（不是对象）。

backend 的归一化只是**容错**，不解决行为问题。**真正的根治**要在 prompt 层：

- 让 `submit_turn_result` 的 schema 在 prompt 里**显式展示一个完整示例**（"routing_proposal 是对象，包含 action/target_profile_id/objective/..."），让模型学会调用结构。
- 或者 v1.2 拆成两个 tool（`submit_turn_result` 给 worker，`submit_routing_proposal` 给 coordinator），让 LLM 用 tool name 区分角色。

这部分留 v1.2 / v1.3 修。F4 只是让当前 Coordinator 不崩。

### v1.1.2 — 补一处 prompt-level 防御（v1.1.1 的 prompt 文档化补丁）

适用情景：F4 normalize 已落地，但若 Coordinator 仍然频繁触发 `invalid_coordinator_proposal` 修复路径，说明**模型在不同会话状态下也会持续犯错**。

`backend/src/agent_panel/prompts/templates/roles/coordinator.md` 在原有规则段后新增 "## `routing_proposal` is an OBJECT, not a string" 段：

- 显式列出 `routing_proposal` 的 JSON 结构
- 列出 4 种典型错误模式（`""` / `null` / 字符串 / 缺字段），并标注它们都会被 Control Plane 当作 `invalid_coordinator_proposal` 重新唤醒
- 说明若确实无处可派，正确动作是 `action: "complete_task"` + `forwarded_content: ""` + 有意义的 `reason`，**不是** `routing_proposal: ""`

这条改动只动一个 markdown 模板文件；不改代码、不动 schema、不改 validator。配合 F4（normalize）即可让 Coordinator 在 F3 conversation_history 收窄后仍维持高命中。

### v1.4.0-a2a — Eager SessionBinding seed（Control Plane 必须知道全 roster）

**用户反馈**：`xiangsheng-team` task 创建后，DB 里只有 coordinator 1 条 binding；`new_dou` / `new_peng` 完全没有，直到 coordinator 第一次 forward 时才 lazy-create。这让 Control Plane 失去"全局视图"：

- UI 不能列出"这个 task 的所有可用 workers"
- Coordinator 卡死时（常见的"22 次 submit duplicate=true 死循环"场景），没有任何"提前备好"的 binding 可被另起调度
- 调试时我们必须进 DB 才能知道 task 本应有几个角色

**修复**（[backend/src/agent_panel/control_plane/service.py:174-251](backend/src/agent_panel/control_plane/service.py#L174-L251)）：新增 `ControlPlaneService._seed_member_bindings()`，在 `_bootstrap_task_in_session` 末尾调用：

- 查 `agent_profiles` JOIN `agent_group_memberships` WHERE `group_id = task.group_id` AND `is_active = True` AND `id != 'user'`
- 对每个成员（**排除 coordinator**——coordinator binding 由 `_create_run_and_request` 已有路径创建）：
  - 若 `SessionBinding(task_id, agent_profile_id)` 已存在 → skip（idempotent）
  - 否则 INSERT：`status='sleeping'`, `external_session_id=None`, `metadata_json='{}'`
- 同一 session.begin() 事务里；和原 coordinator 创建原子提交

**关键设计选择**：

- **Eager 的是 binding 行，不是 Claude provider session**。`external_session_id=None` 意味着 Claude CLI 子进程仍然 lazy spawn——`dispatcher.execute` 第一次 dispatch 某个 role 时才 `provider.create_session()`。避免冷启动时 N 个 Claude 子进程同时拉起。
- **老 task 不受影响**。`_seed_member_bindings` 只在 `_bootstrap_task_in_session` 的"新 task"分支跑（line 95 的 `existing is not None` 早返回）。现有 task 没有 binding 的，**用户自己删**——harness doc 14 节记了这个 followup。
- **Coordinator 的 binding 仍由原路径创建**（避免双源）。`_create_run_and_request` 是 coordinator binding 的 single source of truth。

**测试**（[tests/test_control_plane_service.py](backend/tests/test_control_plane_service.py)）：

- 新增 `test_bootstrap_eagerly_registers_bindings_for_active_group_members`：fixture 有 3 个 active 群成员 → bootstrap 后 3 条 binding 各就位，非 coordinator 的 `status='sleeping'` + `external_session_id=None`
- 新增 `test_bootstrap_member_bindings_are_idempotent`：re-bootstrap 后 binding 数量不变（不重复 INSERT）
- 修复 3 个老 test：原本 `select(SessionBinding).where(task_id=...).scalar_one()` 在新设计下返回 3 行报 `MultipleResultsFound`，已改为按 `(task_id, agent_profile_id='coordinator')` 过滤

**UI / API 收益**（已有，无需改前端）：

- `GET /api/v1/tasks/{id}/control-plane` 现在返回 3 个 `session_bindings` 槽（而不是 1 个）
- 每个 binding 显式标 `status='sleeping'` 或 `'running'`，UI 能列出"等首次调度"的角色
- Dispatcher 决策时 `target_profile_id` 命中现有 binding 即可（不再 lazy-create 触发延迟）

**未改**：

- 没改 `dispatcher.execute` 的 lazy session 创建逻辑
- 没改 `_create_run_and_request` 的 binding 创建路径（coordinator 仍走原路径）
- 没改任何 prompt 模板或 Pydantic 模型

### v1.4.0-a2a post-mortem（用户反馈：没修协调者死循环）

新 task 4c9ed1f0 测试表明：**v1.4.0-a2a 不解决 coordinator 提交 null/空 routing_proposal 后的"修复 → 修复"循环**。这是另一个独立的问题面：

- v1.4.0-a2a 改的层面 = "CP 状态表（`session_bindings`）的 roster 预填充"——这是事实锚/视图层；
- 协调者死循环发生在 "submit_turn_result → decide_next → service.py:683 拦截 → 修复 wake / pause" 这条**决策链路**上，跟 binding 表无关。

修复见下面 v1.4.1-a2a。再次致歉——v1.4.0-a2a 的 commit message 含糊地暗示了它修了"协调者卡死"，那是文字上的越界，留作反面教材。

### v1.4.1-a2a — Coordinator repair wake 的 prompt directive

**根因**（基于 task 4c9ed1f0 DB dump + 代码读）：

1. Coordinator 提交 `routing_proposal: null`（或 `""`）时，[`service.py:683`](backend/src/agent_panel/control_plane/service.py#L683) 拦截：第一次无效 → 创建**新一条 coordinator wake**（action=`wake_coordinator`，reason=`proposal_repair`），目的是给 coordinator 一次同 session 内的修复机会。
2. 这条 repair wake 走的是普通 `_build_prompt`，唯一与首轮不同的是 `objective` 字段：[旧文本是空泛的 `Repair the invalid routing proposal. Submit one valid proposal.`](backend/src/agent_panel/control_plane/service.py#L707)（v1.4.1 之前）。
3. **没有 JSON 示例、没有 complete_task 退路、没有解释为什么 rejected**。模型在同一长生命周期 session 内，看到：
   - System prompt（包含 "routing_proposal is OBJECT" + "complete_task" 的提示）
   - 它自己的上一次 submit（被 MCP 返 `accepted=true`，所以它**以为**是被接受的）
   - 新 objective 要求 "repair"
   - 出于不确定性，模型要么再次提交 null/""，要么花长时间想怎么修。
4. 第二次无效后 service.py:683 才会进入 `else: workflow.status="paused" + user_input_required`。在这之前模型已经在原 session 上空转 4+ 分钟（task 4c9ed1f0 wake #2 用时 ~4 分 22 秒后用户主动 abort）。

**修复**（两处，只动 prompt，不动 schema / 不动 decide_next / 不动 service.py:683 拦截逻辑 / 不动 system_prompt）：

- [`service.py:701-752`](backend/src/agent_panel/control_plane/service.py#L701-L752)：把 repair wake 的 `objective` 换成正式 directive，包含：
  1. 显式声明 "PROTOCOL REPAIR — 之前的 submit 被 CP 拒绝，因为 routing_proposal 缺失/null/空串/非结构化对象"
  2. 解释 "MCP 'accepted' 仅表示 call 落地；CP 才做校验"——消除模型以为"我之前已经被接受了"的认知偏差
  3. 列 4 种合法 action（forward / ask_user / complete_task / pause_task）各自的必填字段
  4. **两个**完整 JSON 示例：  
     a. `complete_task`（带真实的 `in_reply_to_message_id` 注入）  
     b. `forward`（带 `target_profile_id` 等 placeholder）
- [`dispatcher.py:_protocol_repair_prompt` 的 coordinator 分支](backend/src/agent_panel/control_plane/dispatcher.py#L335-L400)：原本只演示 `action: forward`，现在**并列**演示 `forward` 和 `complete_task`（Path B 也会走到这里——即 Coordinator 第一次根本没调 submit_turn_result 时的修复 prompt）。

**为什么不改 schema / 不改 decide_next**：

- 设计硬约束是 "Coordinator 必出有效 routing_proposal；连续无效 → 暂停并询问用户"。这两个改动都在 prompt 层鼓励模型产出合法值，**不绕过**设计硬约束。
- 如果改 schema 让 null 不可接受，模型可能改成提交 `""`（空串），经过 `_normalize_empty_payload` 仍归 None → 同一个 invalid 路径——schema 改动对此无助。
- 如果改 decide_next 让 null+outbound_message 直接变成 reply-to-user，会**绕过** "Coordinator 必出有效 routing_proposal" 的硬约束——设计书 §5 明确反对。

**测试**（[`tests/test_control_plane_fixes.py`](backend/tests/test_control_plane_fixes.py)）：

- 扩展 `test_protocol_repair_prompt_contains_exact_object_shape`：增加对 `'"action": "complete_task"'` / `"Forward:"` / `"Complete_task:"` 的断言，确保以后回归不会把 complete_task 例子去掉。
- 新增 `test_coordinator_proposal_repair_objective_contains_examples`：跑一遍真的 "Coordinator 提交空 proposal" 路径，读出 repair wake 的 snapshot objective，断言：
  - objective 包含 `"PROTOCOL REPAIR"` 字样
  - 包含 `"routing_proposal field was missing"` 的明确归因
  - 同时包含 `'"action": "complete_task"'` 和 `'"action": "forward"'` 两个 JSON 模板
  - **示例里的 `in_reply_to_message_id` 等于真实 a2a_message 的 id**（不再像旧 prompt 留 placeholder）
- pytest：41 passed（38 → 41，新增 1 + 扩展 1）。

**期望行为变化**：

- Coordinator 在同 session 看到 directive prompt 后，绝大多数能立即产出有效 RoutingProposal（要么 `complete_task`，要么 `forward` 到合法 target）。
- 极少数仍然出错 → 走 service.py:683 的"第二次无效 → pause + user_input_required"——这是设计内建出口，不会再让 coordinator 在原 session 空转数分钟。

**未改**（明确保留）：

- Coordinator schema 仍接受 `null` / 空串作为兼容入口（向后兼容 v1.1.1 的 F4 normalize）
- `decide_next` 对 null proposal 的返回仍是 `ask_user + invalid_coordinator_proposal`
- `service.py:683` 的 prior_invalid==1 → pause 触发逻辑（设计内建出口）
- Coordinator session 长生命周期（v1.1 用户确认保留）
- Dispatcher.PROTOCOL_LOOP_THRESHOLD=3（Path B 的硬暂停）

**独立 lint 债（与本 commit 无关）**：`dispatcher.py:89` 的 SIM105 `try/except/pass → contextlib.suppress(TimeoutError)` 在 f41ed09 起就存在，留待独立 lint 清理。

### v1.4.2-a2a — Coordinator 提交 null proposal 时的 natural-language salvage + schema 拒绝 null

**用户截图证据**（2026-07-05 task 4c9ed1f0 16:50:24 / 16:52:48 两次提交）：

```json
{
  "state": "completed",
  "summary": "Restart crosstalk: forward opener to new_dou (Yue Yunpeng)",
  "outbound_message": "Restarting the crosstalk performance on theme two ma gua. Forwarding the opener to the dou-gen (Yue Yunpeng) to lead the routine again.",
  "routing_hint": null,
  "routing_proposal": null
}
```

模型 **意图清晰**——summary 直接点名 `new_dou`，outbound_message 也点名 dou-gen (Yue Yunpeng)，但 **submit 的 `routing_proposal` 字段是 null**。Control Plane 收到这条：
- decide_next 看到 `proposal is None` → 返 `Decision(ask_user, invalid_coordinator_proposal)`
- service.py:683 拦截：prior_invalid ≥ 1 → workflow.status="paused" + `user_input_required` 事件
- 截图下方 UI 显示 "Routing decision for 重新开始表演: action=forward, target=new_dou"——这是 UI 从 outbound_message 文本里抓出来的（**UI 在渲染假决策**），但 Control Plane 自己从来**没有**唤醒 new_dou / new_peng。
- 5 个 wake_requests 全是 coordinator 上的，new_dou / new_peng 的 `session_bindings.status` 始终是 `sleeping`，`external_session_id` 始终是 `None`。

**之前两次提交（v1.4.0-a2a + v1.4.1-a2a）都没修这个症状**：

- v1.4.0-a2a 只动 `session_bindings` 预填充——表面和"wake 谁"无关
- v1.4.1-a2a 只动 Path A（service.py:683 修复 wake 的 objective）——但截图里的两次都是 **普通 user_message wake**（不是修复 wake），那一段 directive 文本根本不会被看到

**这次修复做三件事**：

**1) domain.py: 新增 `_salvage_routing_proposal_from_text`（pure function）**

当 `result.routing_proposal is None` 且 source 是 coordinator 时，扫 `(summary + outbound_message).lower()` 看有没有出现 `available_profiles` 里的某个 profile_id（按字母序选第一个匹配，跳过 `coordinator` 和 `user`）。命中就构造一个 **合法** `RoutingProposal(action="forward", target=命中id, objective=summary, forwarded_content=outbound_message or summary, in_reply_to_message_id, reason="Coordinator 的结构化 proposal 缺失，从自然语言文本拼出")`。

`decide_next` 在原来 `if proposal is None: return ask_user + invalid` 之前先调 salvage：
- 命中 → 用 salvaged proposal 继续（`was_salvaged=True`），返回 `wake_session → 命中 role`
- 不命中 → 走原来 `ask_user + invalid_coordinator_proposal` 路径（→ service.py:683 的两次无效 → pause + user_input_required）

`Decision` 模型加了 `was_salvaged: bool = False` 字段。`service.py:_apply_next_decision` 在调 `decide_next` 之后检查 `decision.was_salvaged`，为 True 时写一条 `WorkflowEvent(event_type="coordinator_proposal_salvaged", payload={salvaged_target, reason_code})`。

**2) dispatcher.py: schema 拒绝 `routing_proposal: null`**

coordinator 的 `_submission_tool` 之前 anyOf 是 `[RoutingProposal object, "", null]`——这条让 Claude 在 MCP 层提交 `null` 时被**接受**、`accepted=true` 返回、CP 收到后才发现 null。现在改成 `[RoutingProposal object, ""]`（保留空串 F4 兼容入口），加上要求 `routing_proposal` 是必填字段。

实际效果：
- Claude 提交 `null` → MCP 层拒收 → `_run_provider_turn` 看到 `result_submitted=False` → 走 Path B（`_protocol_repair_prompt` 已在 v1.4.1-a2a 里给了 forward + complete_task 两个示例）→ 第二次还失败 → `mark_protocol_invalid` → `_maybe_pause_on_protocol_loop` (THRESHOLD=3)
- Claude 提交 `""` → MCP 接受 → handler `_normalize_empty_payload` 把 `""` 变 `None` → decide_next 看到 null → salvage 不命中（如果文本里**有** profile_id 才命中）→ 走 salvage 或者 invalid
- Claude 提交合法 object → 正常路径

schema + salvage 一起提供的真实链路：

| 模型 submit | MCP layer | normalize | salvage | 结果 |
|---|---|---|---|---|
| 合法 RoutingProposal object | 通过 | — | 不触发 | 正常 dispatch 到 target |
| `""` | 通过 | `→ None` | 看文本 | 命中 → wake target；不命中 → repair wake → pause |
| `null` | **拒绝** | — | — | retry → `_protocol_repair_prompt` (Path B) → 仍失败 → protocol.invalid × THRESHOLD → pause |

**为什么不只 salvage、不动 schema**：

- 不紧 schema，模型继续交 null 也会被接受——salvage 救场但模型从此不再学习构造合法 object，永远依赖 salvager
- 紧 schema 强制模型必须出合法 object 或显式空串，对 prompt 改造是 silent 的：下次 Claude 看到 tool 返回值是 tool error 而不是 accepted=true，自然会去读 prompt 学怎么修
- salvage 是**过渡期救场**，schema 收紧是**长期合规**——两者不冲突

**为什么不直接"decide_next 让 null+outbound_message 直接变 reply-to-user"**：

我之前提过这个替代方案（用户确认 design 硬约束后撤回了）。这里 salvage 表面像回复给 user，本质区别：
- reply-to-user = `action=ask_user`, `target=user`, 把 coordinator 的 outbound_message 当 user-facing 消息发出去 → **任务继续待 user 回复**
- salvage = `action=forward`, `target=提到的 role` → **任务继续推进**，让 role 干活

截图里 coordinator 说 "Forwarding the opener to new_dou"——这是 **期望 forward 干活**，不是期望 user 拍板。salvage 保留了 coordinator 的真实意图。

**测试**（共 +5 条）：

- `test_coordinator_null_proposal_salvages_target_from_text`（domain.py）：salvage 命中 → `wake_session`, target=dougen, was_salvaged=True
- `test_coordinator_null_proposal_no_salvage_when_text_has_no_profile_id`：salvage 不命中 → `ask_user + invalid_coordinator_proposal`, was_salvaged=False
- `test_worker_null_proposal_does_not_trigger_salvage`：worker 提 null 是合法的（worker 本来就不该有 proposal），salvage 不该触发（salvage 是 coordinator only），走 `wake_coordinator`
- `test_structured_proposal_takes_precedence_over_salvage`：coordinator 已交合法 proposal，salvage 不该被调用（`if result.routing_proposal is not None: return None`），target=显式路由值
- `test_coordinator_tool_schema_rejects_null_payload_at_mcp_layer`（fixes.py）：用 `jsonschema.Draft202012Validator` 真校验 MCP schema——`object_payload`、`""` 通过，`null_payload` 报错

`test_coordinator_tool_schema_routes_empty_legacy_value_to_handler` 扩展了对 `{"type": "null"} not in variants` 的断言。

**测试结果**：46 passed（41 → 46）。

**已经验证的语义**：

- v1.4.2-a2a 完全替代 v1.4.1-a2a 的故障形态：之前是 coordinator 卡死的根因没了
- 用户截图描述的症状（说"forward to new_dou"但没人 wake）——salvage 第一次提交就能直接恢复
- 即使 salvage 也没法救（极端情况：coordinator 在 summary 里**完全没**提任何 profile_id 名），原本的 `pause + user_input_required` 仍然在工作——设计硬约束的出口没被破坏

**未改**：

- service.py:683 的 prior_invalid 计数逻辑不变
- `_protocol_repair_prompt` 还是空意图 → 退路用，原 v1.4.1-a2a 的 directive 文本也保留
- Coordinator session 长生命周期
- `agent_sessions` 是账本投影，`session_bindings` 还是路由权威

**UI 那边的 "Routing decision for 重新开始表演: ..." 显示**——这看起来是 UI 层从 outbound_message 文本抽出来的（**不是 Control Plane 真做的决策**）。它 misleading 用户以为 new_dou 已经被 wake 了，但 CP 实际是 invalid path。这条在 §12 后续建议里有"修控制面 UI 显示"的事项；后端 v1.4.2-a2a 不动前端。

**独立 lint 债**：仍是 `dispatcher.py:89` 的 SIM105，不属于本 commit。

### v1.4.3-a2a — salvage 自循环 bug 修复（coord → new_dou → new_dou 委托）

**用户截图证据（2026-07-05 task 4c9ed1f0 conversation `90123c0e-…45b1`）**：

对话链：

```
1. user_request     · user → coordinator        [用户说"重新开始表演"]
2. delegation       · user → new_dou            [coord 转发给 dou-gen 开场]      ← 17:07:13 salvage ✅
3. result           · new_dou → coordinator      [new_dou 完成开场]
4. delegation       · new_dou → new_dou  ← BUG  [coord 想转给 peng-gen，17:07:40 salvage 误抓 new_dou]
5. result           · new_dou → coordinator      [new_dou 收到"自己发给自己"的消息，再次回应]
6. delegation       · new_dou → new_peng        [17:08:07 salvage 终于抓到 new_peng]
7. result           · new_peng → coordinator
```

UI 上看到第 4 条"new_dou → new_dou 委托"是不合理的——coord 显然不应该把 dou-gen 的开场再传回给 dou-gen 自己念一遍。

**根因（v1.4.2-a2a 引入）**：

`domain.py:_salvage_routing_proposal_from_text` v1.4.2 版本：

```python
for profile_id in sorted(state.available_profiles):       # 字母序
    if profile_id in (state.coordinator_profile_id, "user"):
        continue
    if profile_id.lower() in text_lower:
        return RoutingProposal(action="forward", target_profile_id=profile_id, ...)
    # return 第一个匹配
```

两次触发截图上的 self-loop：
1. coord 想表达 "from new_dou ... to new_peng"，text 同时提到两个 profile，salvage 字母序取 new_dou（在 new_peng 前面）
2. CP 创建 wake_for(new_dou) 时 `logical_from = inbound.logical_from_id = "new_dou"`（前一轮 worker→coord 那条留下的），`logical_to = profile.id = "new_dou"`，`return_to_profile_id = logical_from = "new_dou"`——conversation view 里凭空造出"new_dou 给 new_dou 派活"

**修复**：

[backend/src/agent_panel/control_plane/domain.py:140-203](backend/src/agent_panel/control_plane/domain.py#L140-L203):

`_salvage_routing_proposal_from_text` 改两个动作：

1. **Last-mentioned 取代 alphabetical-first**：用 `re.finditer(pattern, text_lower)`（带 word-boundary `\b`）找每个候选 `profile_id` 的最后一次出现位置，按 end position 排序取最靠后的那一个。`"from new_dou ... to new_peng"` 自然命中 new_peng，符合 coord 真实意图。

2. **Self-loop guard**：`DecisionState` 新增 `inbound_logical_from_id: str | None`，salvage 选出的 target 如果等于它（"new_dou 给 new_dou 派活"），返回 None——让原本的 null proposal 落回 `ask_user + invalid_coordinator_proposal`（→ service.py:683 拦截：首次失败修复 wake；再次失败 pause + user_input_required）。

[backend/src/agent_panel/control_plane/service.py:652-664](backend/src/agent_panel/control_plane/service.py#L652-L664):

`_apply_next_decision` 把 `inbound.logical_from_id` 透传给 `DecisionState`。

**为什么不做"多 profile 提及则拒绝 salvage"**：

那会更严格，但 coord 在 "from X to Y" 模式下经常两人同时提——拒了等于又退回到 v1.4.2 之前的 stuck 形态。last-mentioned + self-loop guard 把最常见模式（"X … Y"）一次性命中、把不对的 self-loop 拒掉，比单纯"多 profile 就拒"好得多。

**测试**（`backend/tests/test_control_plane_domain.py`，+4 条）：

- `test_salvage_picks_last_mentioned_when_text_names_two_profiles`：text "from new_dou ... to new_peng" → target=`new_peng`，`was_salvaged=True`
- `test_salvage_refuses_self_loop_target_equals_inbound_logical_from`：text 只提到 inbound source（同 profile）→ salvage 拒收 → `ask_user + invalid_coordinator_proposal`；同 text 配 `inbound_logical_from_id="user"` → 正常 salvages
- `test_salvage_distinguishes_substring_matches_word_boundary`：smoke 检查 word-boundary 不会误匹配
- `test_salvage_alphabetical_first_picked_wrong_target_regression`：直接回放用户截图场景 + `inbound_logical_from_id="new_dou"` → 严格要求 `target == "new_peng"`

pytest: 50 passed（46 → 50，新增 +4）。ruff: 本 commit 改动部分 clean。

**真实场景验证**：

以 task 4c9ed1f0 conversation `90123c0e…` 的 17:07:40 那次 coord submit 为例，coord 的 text 是 "Forward opener from new_dou (Yue Yunpeng) to new_peng (Sun Yue) as peng-gen"，`inbound.logical_from_id="new_dou"`：

- v1.4.2 行为：字母序命中 `new_dou`（在 new_peng 前面）→ salvage 到 new_dou → wake_for(new_dou) + `logical_from`/`logical_to`/`return_to` 都是 new_dou —— self-loop（用户截图）
- v1.4.3 行为：regex word-boundary 找末次位置 → new_peng 出现最晚 → 若 new_peng != new_dou（inbound_logical_from_id）则 salvage → 正常 wake_for(new_peng)，链 `user→coord→new_dou→coord→new_peng` 与 design 一致

**这次还顺带验证了一个长期疑点**：UI 之前显示的"new_dou→new_dou 委托"是因为后端真造了这条消息，**不是** UI 单纯抽文本渲染出来的假象。这次后端修对了，UI 那条显示应该也跟着自动消失。

**未改**（与 v1.4.2-a2a 互补）：

- `anyOf: [RoutingProposal obj, ""]` schema 收紧不变——null 仍拒收
- service.py:683 prior_invalid 计数不变——salvage 拒收时仍按 invalid → repair / pause
- `_protocol_repair_prompt` 完整 forward + complete_task 示例不变——coord 真不会构造 proposal 时仍走 Path B 修复路径
- Coordinator 长生命周期 / 单 Coordinator / 单路串行 / session_bindings 是路由权威——不动

**独立 lint 债**：仍是 `dispatcher.py:89` 的 SIM105，留独立清理。

### v1.4.4-a2a — 撤回 salvage：CP 重回严格确定性

**用户审视反馈（2026-07-05）**：v1.4.2-a2a 引入 `_salvage_routing_proposal_from_text` 扫描 coord 的 summary/outbound_message 文本猜路由，然后 v1.4.3 在它上面叠 last-mentioned + self-loop guard。本质是在确定性程序里加正则解析自然语言——是反模式。用户直接指出："为什么会出现正则匹配自然语言来确定转发的？不应该有 agent 调用 control panel 服务时，发送确定的字段吗？"

**承认**：

- v1.4.2-a2a 的 salvage 是错误的设计哲学。CP 是状态机（receive structured fields → validate → dispatch），不应该承担 NLU 任务。
- v1.4.3 的 last-mentioned + self-loop guard 是在错设计上的补丁，不是根治。
- "替 model 的不听话做妥协"应当通过 (a) 强化 prompt / 系统约定 (b) 收紧 schema 拒收 (c) 让走 repair→pause 的硬暂停出口——而不是 (d) 让 CP 替它猜。

**撤回**（删/还原到 f41ed09 那种严格 determinism）：

| 项 | 撤回前（v1.4.2 / v1.4.3） | 撤回后（v1.4.4） |
|---|---|---|
| `domain.py:_salvage_routing_proposal_from_text` 函数 | 存在 | **删除** |
| `domain.py:Decision.was_salvaged` 字段 | 存在 | **删除** |
| `domain.py:DecisionState.inbound_logical_from_id` 字段 | 存在 | **删除**（仅为 salvage guard 服务） |
| `decide_next` 对 `proposal is None or in_reply_to_mismatch` 的处理 | 先调 salvage，命中→wake_session，未命中→invalid | **直接返回 `ask_user + invalid_coordinator_proposal`** |
| `domain.py:Decision` 所有出口的 `was_salvaged=salvaged_flag` 字段 | 全部去掉 | — |
| `service.py:_apply_next_decision` 写 `coordinator_proposal_salvaged` workflow_event 的分支 | 存在 | **删除** |

`domain.py:decide_next` 现在长这样（节选）：

```python
proposal = result.routing_proposal
if proposal is None or proposal.in_reply_to_message_id != state.inbound_message_id:
    return Decision(action="ask_user", reason_code="invalid_coordinator_proposal")
if proposal.action == "complete_task":
    ...
```

CP 现在的严格链路（撤销后）：

```
Coordinator submit
  ├─ routing_proposal = valid object + 正确 in_reply_to_id → normal dispatch
  ├─ routing_proposal = null          ─┐
  ├─ routing_proposal = ""            ─┼──→ invalid → decide_next 返 ask_user + invalid_coordinator_proposal
  └─ routing_proposal 合法但 in_reply 不对 ┘       │
                                                ↓
                       service.py:683 prior_invalid 计数:
                         1 次失败 → 修复 wake（objective 含 forward + complete_task JSON 模板）
                         2 次失败 → workflow.status="paused" + user_input_required 事件
```

设计 §5 / §11 写的"连续两次无效→暂停并询问用户"的硬出口现在被**唯一**承接路径执行，salvage 不再把它当作绕道。

**未触碰**（保留 v1.4.1 / v1.4.2 的好部分）：

- MCP schema 仍拒 `null`（`anyOf: [RoutingProposal obj, ""]`），维持 v1.4.2-a2a 的 schema 收紧。空串仍走 normalize → None → invalid path。
- `_protocol_repair_prompt` 仍含 forward + complete_task 两份 JSON 模板（v1.4.1-a2a 加的）。
- service.py:683 的 prior_invalid 拦截逻辑不变（v1.1.0-a2a 加的）。
- `_apply_next_decision` 在 `decision.action in {"ask_user","wait","pause_task"}` 通用分支里把 coordinator 的 ask_user 落到 user_message 列 / Message 表（design §5 行为）—— 这是个纯结构化流程，没有 salvage。
- Coordinator 长生命周期、单 Coordinator、单路串行、session_bindings 是路由权威——不动。

**测试**（`backend/tests/test_control_plane_domain.py`，净 -3 条）：

- 撤掉的（v1.4.2 系列）：
  - test_coordinator_null_proposal_salvages_target_from_text
  - test_coordinator_null_proposal_no_salvage_when_text_has_no_profile_id
  - test_worker_null_proposal_does_not_trigger_salvage
  - test_structured_proposal_takes_precedence_over_salvage
- 撤掉的（v1.4.3 系列）：
  - test_salvage_picks_last_mentioned_when_text_names_two_profiles
  - test_salvage_refuses_self_loop_target_equals_inbound_logical_from
  - test_salvage_distinguishes_substring_matches_word_boundary
  - test_salvage_alphabetical_first_picked_wrong_target_regression
- 新加的（strict-path）：
  - test_coordinator_null_proposal_always_invalid_path
  - test_coordinator_empty_string_proposal_always_invalid_path
  - test_coordinator_in_reply_to_mismatch_always_invalid_path
  - test_worker_null_proposal_still_wakes_coordinator
  - test_structured_proposal_targets_correct_role_no_text_consultation

pytest: 47 passed（50 → 47）。新增的 5 条断言"不管 text 里写什么，只要 routing_proposal 不合规就走 invalid_path，CP 永远不看文本"。这是对 v1.4.4 设计哲学的直接验证。

ruff: 本 commit 改动 clean。`dispatcher.py:89` 的 SIM105 仍是历史 lint 债，不属于本 commit。

**给后续 PR 的设计边界**：

v1.4.x 之后想再加"对 coord 文本的 fallback 解析"，需要先在 [docs/PROMPT_FRAMEWORK.md](../PROMPT_FRAMEWORK.md) 这类 doc 里改写"CP 是 NLU"这一假设，且需要 user 评审通过——纯粹的"在 decide_next 里加正则"会被立刻打回。短期最优策略是让 coord 通过 system_prompt + 完整 JSON schema + repair prompt 学会出合法 `RoutingProposal`；实在不出来的，pause + user_input_required 让用户在 UI / 后续手动 wake API 上手动干预（这是 §12 里没补全的"Control Plane API"followup）。

### v1.4.5-a2a — Coordinator MCP schema 不再接受空串、description 收成结构化

**用户截图（2026-07-05 task 4c9ed1f0 之后，coord 提交 `routing_proposal: ""`）**：

```
Tool: submit_turn_result
Input: {
  "state": "completed",
  "summary": "Restart crosstalk: forward opener to new_dou (Yue Yunpeng)",
  "outbound_message": "Restarting the crosstalk ... Forwarding to dou-gen ...",
  "routing_proposal": ""
}
Output: {"accepted": true, ...}
```

MCP 返 `accepted=true` 但 `routing_proposal=""`——v1.4.2-a2a 那次 `{"type":"string","maxLength":0}` F4 compat 后门。v1.4.4 撤 salvage 时**没**对应撤这条，CP 嘴上说"必须 RoutingProposal 对象"、schema 偷偷放空串过——hole。

用户原话："Routing_proposal 居然能为空，这就是你写的狗屎代码，control panel 应该也要动态维护一个数据结构，即当前组内有哪些角色，以及角色的描述是什么，作为 agent 可以调用的 tool 的参数与描述。"

**两件事**：

**1) MCP 不再接受空串**

[backend/src/agent_panel/control_plane/dispatcher.py:_submission_tool](backend/src/agent_panel/control_plane/dispatcher.py) 的 coordinator branch：

```python
properties["routing_proposal"] = {
    "description": "...",                 # 静态、结构化、可读
    "$ref": "#/$defs/RoutingProposal",
}
required.append("routing_proposal")
```

`anyOf: [RoutingProposal obj, ""]` 整个撤掉。空串、null 都被 `$ref` 自身拒收——任何不是完整对象的东西 schema validation 直接报错，模型收到 tool error 后会重试（Dispatcher Path B 拿 `_protocol_repair_prompt`，v1.4.1 已加 forward + complete_task 两份示例）。

**2) Schema description 不"动态塞 roster"，而是指向单一来源**

用户原话要"动态维护当前组内有哪些角色+角色描述"。Coordinator wake 的 envelope 在 `collaboration.members` 字段已经由 `service.py:_create_run_and_request` 注入 `_build_group_roster` 的输出（[service.py:386](backend/src/agent_panel/control_plane/service.py#L386)）。同一份事实塞进两处是冗余 + 维护噩梦。

正确做法：schema description 静态、**指向** "去 snapshot 的 `collaboration.members` 找当前 roster，去 `inbound_message.message_id` 找你必须回填的 id"；system prompt 后缀同步说明这条。Coord 醒来 envelope 里 `collaboration.members` 一直就在——这是单一来源。

新 description（结构化、不啰嗦、可读）：

```
Required. A structured RoutingProposal object.

Allowed action values:
  - forward        target_profile_id MUST be one of the active
                   group members listed in this wake's snapshot under
                   collaboration.members. objective and forwarded_content
                   MUST be non-empty.
  - reply          forwarded_content MUST be non-empty. Routes to the
                   inbound message's default requester.
  - ask_user       forwarded_content MUST be non-empty.
  - complete_task  forwarded_content may be empty; reason MUST describe
                   what is finished.
  - pause_task     reason MUST describe why the workflow should hold.

in_reply_to_message_id MUST equal the inbound_message.message_id of THIS
wake (visible in the snapshot).

Empty strings and null are rejected by this schema — only a fully-populated
object satisfies it. If you cannot construct a valid object, use
action=ask_user and surface the gap to the human.
```

[dispatcher.py:_system_instruction](backend/src/agent_panel/control_plane/dispatcher.py) 后缀也明说：

```
... The Control Plane is a strict dispatcher over structured fields and
never parses your natural-language text.

- The Coordinator returns exactly one routing_proposal — a structured
  object, not null and not an empty string. The currently-active group
  members eligible for action=forward are listed in EVERY wake envelope
  under `collaboration.members`; copy a profile_id verbatim from there
  into target_profile_id. The current inbound message id is at
  `inbound_message.message_id`; copy it verbatim into
  `routing_proposal.in_reply_to_message_id`.
```

**测试**：

- `test_control_plane_fixes.py::test_coordinator_tool_schema_rejects_null_and_empty_payload_at_mcp_layer`：合并原本两个紧 schema 测试；`Draft202012Validator` 真校验 `null` 和 `""` payload 都被拒收；schema.description 文案点名 `collaboration.members` 和 `inbound_message.message_id`。
- `test_control_plane_fixes.py::test_coordinator_tool_schema_description_points_at_collaboration_members`：description 必须明示告诉 coord 去 `collaboration.members` 找当前 roster、去 `inbound_message.message_id` 拿要回填的 id；并明文"empty strings ... rejected"。
- `test_control_plane_service.py::test_submission_tool_schema_is_role_specific`：更新读新 `$ref` 结构（不再有 `anyOf`），断言 worker 路径 `routing_proposal.type == "null"`。

pytest: 47 passed（撤 1 旧测试，加 2 新测试）。ruff: 本 commit 改动 clean；`dispatcher.py:89` SIM105 仍是历史 lint 债。

**真实场景对照**：

| | v1.4.4 行为 | v1.4.5 行为 |
|---|---|---|
| coord submit `routing_proposal: ""` | MCP 接受 `accepted=true`（schema F4 兼容） → normalize → None → invalid → 修复 wake；看上去 submit 成功但实际走 repair | **MCP 直接拒收**，ToolResult 含 schema validation error，coord 看不到 `accepted=true` 而是看到 JSON-Schema 报"missing or invalid" |
| coord submit `routing_proposal: null` | MCP 已拒（v1.4.2 收紧过） | 不变，仍拒 |
| coord 不知道 target_profile_id 该填什么 | 静态 description 只说"one of …" 列举抽象类别 | description 指向 `collaboration.members`，coord 在 envelope 里能看到**当前回合** `xiangsheng-team` 实际有 new_dou / new_peng |

**承认的"屎山代码"债——v1.4.6 follow-up**：

用户指出 dispatcher.py 现在 765 行、塞了 wake lifecycle / lease / retry / dispatch / reconciliation / recovery / pause / system-instruction / build-prompt / protocol-repair-prompt / submission-tool schema construction 至少 9 个关注点。"屎山"成立。

**本次 v1.4.5 不拆**：实质修复（拒空串 + description 收成结构化）是 schema properties / 描述文本层面的修改，可独立 ship。拆 dispatcher.py 是结构性 cleanup，应独立 commit、独立 code review、独立避免 fixture 冲突——混在同一个 commit 会让 handoff §11 又加一段混淆"v1.4.5 也做了 X"。前几次的纪律就是"每个 commit 只解决一件事"。

v1.4.6 计划：把 `_submission_tool` / `_protocol_repair_prompt` / `_system_instruction`（+ 未来的 `_render_routable_members_for_schema` 等）拆到一个新文件 `backend/src/agent_panel/control_plane/submission_tool.py`，dispatcher 只负责 lease / execute / reconcile / recovery / pause。这就是用户原话"屎山代码"的直接修法。

**未触碰**：

- `_normalize_empty_payload` 在 `submit_result` 里**保留**。它是 server-side 容错（direct internal call / 旧数据 migration），不是 MCP 边界。删了它可能影响已落库的旧 SessionOutput 解析。
- decide_next 的 invalid → repair → pause 出口（v1.4.1 directive + v1.4.2 schema 拒 null + v1.4.4 撤 salvage）全部保留。
- service.py:_create_run_and_request 里 `collaboration.members` 注入——本来就是 live roster 的 single source of truth，本 commit 没动它。
- Coordinator 长生命周期 / 单 Coordinator / 单路串行 / session_bindings 是路由权威——不动。

## 12. 后续建议优先级

1. 增加数据库 schema version 和 Alembic/等价 migration，消除启动时手写 ALTER。
2. 为 `workflow.stalled` 增加正式 Watchdog：无 open request、无 input wait、长时间无 state progress 时报警。
3. 在 Control Plane API/UI 暴露 session title、session ID 和“复制 Claude resume 命令”。
4. 实现 Provider cancellation/interrupt 的能力分支和交互式审批闭环。
5. 增加 parallel dispatch + barrier 数据模型后再开放并行，不要在现有单动作 Decision 上打补丁。
6. 引入前端测试，至少覆盖 task resume、控制面刷新和人工 retry/cancel/replay。
7. 清理旧 Router/Loop、旧脚本和失效 Prompt 文档，避免两套架构继续并存。
8. 接入 Codex/OpenCode 时先通过同一 Provider contract test，再标记为 available。

## 13. 建议 Git Commit Message

```text
feat(a2a): implement durable coordinator-routed control plane

- persist workflows, A2A messages, agent runs, wake requests, outputs,
  decisions, artifacts, context snapshots, and session bindings
- route all user and role traffic through coordinator proposals
- add leased dispatch, retries, crash recovery, task resume, and session
  ledger reconciliation
- introduce provider runtime tools, role-specific result schemas, and
  Claude session titles
- add control-plane REST/WS diagnostics, manual recovery UI, logging
  fixes, smoke tests, and architecture documentation

BREAKING CHANGE: legacy claim/commit/decision/summary orchestration no
longer drives execution; session_bindings is now the routing authority
and legacy workflow endpoints return 410 Gone.
```

如果要求严格的一次提交，该 message 能覆盖当前变更。更理想的历史应拆成 `feat(a2a)`、`refactor(provider)`、`fix(ui)`、`docs(a2a)` 四个提交，但当前文件交叉较多，拆分前必须逐组运行测试，不能仅按目录机械切分。

## 14. v1.4.6-a2a —— Control Plane 确定性路由加固

### 14.1 本次修复的原因

`f41ed09b2df5a04a4d7ca18852d82a7028cec595` 之后的一些修改违背了 Agent Panel 的核心设计：Control Plane 开始把模型输出的自然语言当成路由控制数据使用。具体问题包括：

- 用正则或文本启发式解析 `summary` / `outbound_message` 来猜测目标角色；
- 从自然语言里自动补齐缺失的 `routing_proposal` 字段；
- 把 `in_reply_to_message_id` 这类内部关联字段暴露给 LLM；
- 要求 LLM 复制隐藏 ID，导致一次复制错误就卡死链路；
- 空字符串、错误类型或缺字段的路由 payload 仍可能推进 workflow；
- 路由目标为空时没有确定性失败出口，而是进入异常循环。

这是不允许的。Control Plane 是确定性状态机，不是自然语言理解兜底层。不能用可信结构化字段表达的路由，就必须被拒绝、进入一次修复、暂停或交给用户处理，绝不能从 prose 里猜。

### 14.2 后续 Agent 修改必须遵守的硬约束

以下规则是强约束，后续 Claude/Codex/OpenCode 修改都必须遵守：

1. 不得解析自然语言来做调度决策。
   - 禁止：用 regex、字符串包含、分词、display name 匹配、Markdown 文本解析等方式选择目标角色。
   - 允许：只验证显式结构化字段，并且字段值必须来自当前任务已注册的成员和当前 workflow 状态。

2. 不得让 LLM 生成内部元数据。
   - 隐藏字段包括 message id、request id、run id、session id、state version、lease、`in_reply_to_message_id` 和持久化关联键。
   - 这些字段只能由服务端根据当前 `WakeRequest`、`AgentRun`、`SessionBinding` 和 `A2AMessage` 生成或注入。

3. LLM 只能从确定性可见选项中选择。
   - Coordinator 的可转发目标必须来自当前任务注册的活跃成员目录。
   - 工具 schema 应把 `target_profile_id` 限制为当前 wake 允许的 profile_id 枚举。
   - 如果没有合法目标，正确行为是 `ask_user`、`pause_task` 或校验失败，不是猜测。

4. Worker 与 Coordinator 的提交契约必须分离。
   - 普通 Worker 只提交业务结果 `outbound_message`，不能提交 `routing_proposal`。
   - Coordinator 只能提交一个结构化 `routing_proposal`，不能直接调用或唤醒 Session。

5. 非法工具输入不得推进状态。
   - 错误 Coordinator proposal、缺失 proposal、错误 payload 类型、Worker 越权提交 proposal，都必须返回 `accepted=false` 或工具 schema 校验错误。
   - 这些输入不得创建 `SessionOutput`，不得创建新的 `WakeRequest`，不得像有效进展一样递增 workflow。

6. Control Plane 必须保持可解释、可回放。
   - 决策只基于持久化状态和结构化事件 payload。
   - 相同状态 + 相同事件必须产生相同决策。
   - 如果未来要增加 fallback 路径，必须是有表驱动测试和文档说明的确定性状态迁移，不能是模型行为补丁。

### 14.3 LLM 可见信息边界

发给角色的 prompt 必须是裁剪后的业务信封，不能是数据库或 Control Plane 原始 dump。

普通 Worker 可见：

- task 标题和可选 task 描述；
- 当前唯一 objective；
- 逻辑发送者 / 接收者标签；
- 入站业务内容；
- 结果提交契约说明。

Coordinator 可见：

- 当前业务消息；
- 逻辑发送者 / 接收者标签；
- 默认回复语义；
- 确定性的 `routing_options.forward_targets` 成员目录，其中包含精确 `profile_id` 和人类可读的角色说明；
- 结果提交契约说明。

任何 LLM 都不可见：

- `WakeRequest.id`；
- `AgentRun.id`；
- `SessionBinding.id`；
- 需要复制的 `A2AMessage.id`；
- `conversation_id`；
- `in_reply_to_id` / `in_reply_to_message_id`；
- workflow `state_version`；
- Provider session id；
- lease、retry 等内部调度字段。

如果 LLM 需要指代某个人或角色，只能使用可见业务标签，或者从 `routing_options.forward_targets` 中选择允许的 `profile_id`。绝不能要求 LLM 保留隐藏关联元数据。

### 14.4 本次修复后的实现状态

本次修复做了以下具体改动：

- `SessionResult` 不再从 `summary` 或 `outbound_message` 自动恢复 Coordinator 缺失字段。
- `submit_result()` 会在校验前，基于当前 `WakeRequest.route_message_id` 服务端注入 `routing_proposal.in_reply_to_message_id`。
- Coordinator payload 必须包含结构化 `routing_proposal` 对象；Worker payload 不允许包含该字段。
- 非法 payload 返回 `accepted=false`，不会静默创建 output 或 dispatch。
- Coordinator MCP tool schema 不再向模型暴露 `in_reply_to_message_id`。
- Coordinator MCP tool schema 会把 `target_profile_id` 限制为当前 context snapshot 中的活跃任务成员。
- Prompt Builder 不再 dump 原始 `ContextSnapshot`，而是渲染裁剪后的业务信封。
- Coordinator 角色模板明确说明内部关联元数据由 Control Plane 注入，模型不要复制。
- 协议修复 prompt 不再教模型填写 message id 或其他隐藏字段。

### 14.5 必须保留的回归测试

任何后续改动只要碰到 Control Plane 路由、提交工具、prompt envelope 或 Coordinator 模板，都必须保留以下行为测试：

- Coordinator schema 拒绝缺失或格式错误的 `routing_proposal`；
- Coordinator schema 不暴露 `in_reply_to_message_id`；
- `target_profile_id` 被 enum 限制为当前活跃任务成员；
- 服务端会覆盖 agent 自报的 `in_reply_to_message_id`，使用权威 route message id；
- 错误 Coordinator payload 不创建 `SessionOutput` 或下游 `WakeRequest`；
- Worker 提交 `routing_proposal` 会被拒绝；
- prompt 渲染隐藏 request/run/session/message id 和 state version；
- 决策路径不会读取自由文本来选择路由目标。

本次修复的最近验证命令：

```powershell
cd backend
.venv\Scripts\ruff.exe check src/agent_panel/control_plane/domain.py src/agent_panel/control_plane/service.py src/agent_panel/control_plane/dispatcher.py tests/test_control_plane_domain.py tests/test_control_plane_fixes.py tests/test_control_plane_service.py
.venv\Scripts\mypy.exe src/agent_panel/control_plane
$env:TEMP='D:\tmp\editboard-pytest'; $env:TMP='D:\tmp\editboard-pytest'; .venv\Scripts\python.exe -m pytest -q -p no:cacheprovider
```

验证结果：Ruff 通过，mypy 通过，`48 passed`。现存 `datetime.utcnow()` 弃用警告与本次修复无关。

### 14.6 后续 Claude/Codex 修改的审查清单

后续 review agent 生成的 diff 时，重点检查以下红线：

- 新增 `re`、regex、`split`、`contains` 或文本搜索逻辑来选择路由目标；
- 读取 `summary`、`outbound_message` 或 `reason` 来填充 `target_profile_id`、`objective`、`forwarded_content`；
- prompt 或工具 schema 要求模型复制 ID、state version、request id、run id、session id；
- fallback 把非法结构化数据转换成可接受的 dispatch 数据；
- 普通 Worker 直接唤醒或派发到另一个 Worker；
- Coordinator 的模型可见 schema 接受 `routing_proposal: ""`、`null` 或任意字符串；
- 把 `agent_sessions` 当作路由权威，而不是 `session_bindings`；
- 绕过 Coordinator 做语义路由。

如果出现以上任一情况，除非同时有明确设计文档更新和针对性回归测试证明它仍然是确定性流程，否则应直接拒绝该补丁。

## 15. v1.4.6 确定性路由修复的 Git message

```text
fix(a2a): 隐藏 LLM 不应生成的路由元数据

- 移除从 summary/outbound_message 等自然语言内容中恢复路由字段的逻辑
- 由服务端基于当前 WakeRequest 注入 in_reply_to_message_id
- 将 Coordinator 的 target_profile_id 限制为当前任务已注册的活跃成员
- 拒绝格式错误的 Coordinator/Worker 工具提交，避免错误推进状态
- 渲染精简后的 Wake Prompt，隐藏 request/run/session/message 等内部元数据
- 更新 Coordinator Prompt 契约和回归测试，保证路由决策保持确定性
```

如果这次提交包含前面 P0/P1 修复和本次确定性路由修复，可以使用更完整的 message：

```text
fix(a2a): 修复控制面路由、会话账本与任务恢复问题

- 修复 agent_sessions 账本不同步问题，确保 session_bindings 与旧会话表保持一致
- 修复任务终止或 done 后无法继续的问题，用户新消息可重新激活 workflow 并唤醒 Coordinator
- 收紧 Worker/Coordinator 的上下文注入，避免给普通角色塞入无关历史和控制面内部信息
- 修复 submit_turn_result 工具 schema 与字段约束问题，降低模型错误调用概率
- 移除从 summary/outbound_message 等自然语言内容中推断路由目标的逻辑
- 由服务端基于当前 WakeRequest 注入 in_reply_to_message_id，禁止 LLM 生成内部关联字段
- 将 Coordinator 的 target_profile_id 限制为当前任务已注册的活跃成员
- 拒绝格式错误、空 routing_proposal 或 Worker 越权提交，避免错误推进状态和循环卡死
- 渲染精简后的 Wake Prompt，隐藏 request/run/session/message/state_version 等内部元数据
- 更新 Coordinator Prompt、控制面交接文档和回归测试，明确确定性路由边界
```
## 15. Claude Code 权限模式与前端审批闭环

本轮新增任务级角色 `permission_mode` 与工具审批闭环。实现原则：Agent Panel 不限制 Claude Code 原生工具能力，不设置 `tools`、`allowed_tools` 或 `disallowed_tools` 来收窄工具集合；Provider 只追加 EditBoard MCP server，并把任务内角色配置的 Claude Code 原生 `permission_mode` 传给 SDK。

任务详情页 Control Plane 现在展示“角色权限”和“待审批工具调用”。角色权限来自 `task_agent_permissions`，作用域是当前 task + profile，不写入全局 AgentProfile。用户可以为每个角色选择 `default`、`acceptEdits`、`plan`、`auto`、`dontAsk` 或 `bypassPermissions`。

Claude Provider 接入 SDK `can_use_tool`：

- `mcp__editboard__submit_turn_result` 是协议工具，永远允许；否则 A2A 闭环会断。
- 其它工具请求进入 `tool_approval_requests`，当前 WakeRequest 标记为 `approval_required`。
- 前端批准/拒绝后，后端把结果返回给等待中的 SDK callback。
- 如果服务重启导致 callback 丢失，批准会把原 WakeRequest 标记为 `retry_pending`，由 Dispatcher 重新派发；拒绝则失败该请求。

后续如果要做 LLM 自动审批，必须作为独立审批器接在 `ToolApprovalService` 之后，不能让业务角色审批自己的工具调用，也不能靠自然语言解析来决定权限。

## 16. Claude Code 模型选择与动态切换

本轮增加 Provider-neutral 模型目录和任务角色模型配置。模型是运行配置，不是 Coordinator 的路由字段；LLM 不生成或猜测模型 ID，Control Plane 只接受 Provider 目录中已登记的确定性选项。

### 16.1 目录来源与隐私边界

Claude Provider 创建不发送 Prompt 的临时 SDK Client，并从本地 Claude Code 初始化信息 `get_server_info()["models"]` 提取可选模型。实现只能读取并归一化 `models`，不得保存或返回 `account`、commands、agents 等其它字段，不调用 Anthropic `/v1/models`，也不要求额外 API Key。目录使用短期缓存；刷新失败时仅可返回明确标记 `stale` 的旧目录。

### 16.2 配置与执行语义

- 配置表为 `task_agent_models`，唯一键是 `(task_id, agent_profile_id)`。
- 初始化覆盖唯一 Coordinator 和任务组内 active 成员。
- 前端只能从动态目录选择，不能输入任意模型字符串。
- Dispatcher 在 WakeRequest 开始时固定本轮 `model_id`。
- 修改配置不打断正在执行的 Turn，从该角色下一个 Turn 生效。
- Claude 已有 Session 使用 SDK `set_model()`；Session ID、SessionBinding 和历史均保持不变。
- 新 Session 通过创建选项设置模型；`default` 清除显式模型覆盖。
- 协议修复 Turn 必须沿用原 WakeRequest 的模型，避免同一请求中途改变运行条件。
- `requested_model_id` 与 Provider 报告的 `actual_model_id` 分开记录，不得假定二者相同。

### 16.3 Provider 能力边界

通用契约新增 `ProviderModel`、`ProviderModelCatalog`、`list_models()` 以及 `model_catalog`、`model_selection`、`in_session_model_switch` 能力声明。第一版只有 `claude-code` 可用；Codex/OpenCode 骨架必须声明不支持，直到完成相同契约测试后才能在前端开放。
