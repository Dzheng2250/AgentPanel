# EditBoard 项目总览与交接手册

> 文档性质：当前实现快照与开发交接入口  
> 审查基线：e5745ba（2026-07-25）  
> 最终事实来源：当前代码与测试

## 1. 项目定位与结论

EditBoard 是本地优先的多 Agent 协作面板。当前唯一可运行的 Agent Provider 是 Claude Code，协作采用严格的 Coordinator 中心路由：

~~~mermaid
flowchart LR
    U[用户] -->|任务或消息| C[Coordinator<br/>理解内容并决定下一步]
    C -->|结构化路由提案| P[Control Plane<br/>校验、落库、排队、恢复]
    P -->|WakeRequest| W[普通角色 Session<br/>执行唯一目标]
    W -->|结构化结果| P
    P -->|结果回送| C
    C -->|回复、改派或完成| P
~~~

必须牢记：

- **Coordinator 决定“下一步找谁、转发什么”**，它是语义路由器。
- **Control Plane 决定“动作是否合法、如何可靠执行”**，它不从自然语言猜路由。

当前主链已具备 Session 复用、持久化 mailbox、lease 恢复、结果幂等、协议修复、任务重开、任务级权限模式和前端工具审批。Codex、OpenCode 只有不可运行的 Provider 骨架。

## 2. 已实现范围与非目标

已实现：

- 创建任务并绑定工作目录与 Agent Group；
- 自动唤醒 Coordinator，在组内 active 角色之间路由；
- 每个 (task_id, profile_id) 复用一个 Provider Session；
- 通过 submit_turn_result MCP 工具提交结构化结果；
- 主时间线展示公开消息，Control Plane 面板展示诊断状态；
- 每个任务内角色可设置 Claude Code permission_mode；
- 需人工确认的原生工具调用可送到前端审批；
- 服务重启后恢复未完成 WakeRequest 和丢失的审批回调。

未实现：

- 多 Coordinator、并行广播、join barrier、quorum；
- Codex/OpenCode 真实接入；
- 跨机器分布式调度；
- Claude Turn 真正运行中取消（Provider 声明 cancel=false）；
- 数据库迁移框架、前端自动化测试、LLM 自动审批。

## 3. 当前运行链路

### 3.1 新任务

POST /api/tasks 保存 Task 后调用 ControlPlaneService.bootstrap_task()。初始化事务会创建：

1. TaskWorkflow；
2. 用户到 Coordinator 的首条 A2AMessage；
3. 当前 Group active 成员的 SessionBinding；
4. Coordinator AgentRun、ContextSnapshot、DispatchDecision；
5. 第一条持久化 WakeRequest。

Dispatcher 租用请求、创建或恢复 Claude Session，再发送本轮 Prompt。Session 标题为：

~~~text
EditBoard [显示名|角色:profile_id] task:<task_id 前缀>
~~~

### 3.2 一轮 A2A

普通角色只收到本轮目标、当前业务消息和必要上下文。完成后必须调用 mcp__editboard__submit_turn_result，结果总是先回 Coordinator，不能直接唤醒下一角色。

Coordinator 收到当前入站消息、逻辑发送者、默认回复对象、可用角色目录和少量任务锚点。它提交 forward、reply、ask_user、complete_task 或 pause_task。Control Plane 注入内部关联 ID，校验目标属于当前任务组且 active，再创建下一条 WakeRequest。

### 3.3 用户插话与任务重开

所有用户消息，包括显式 @角色，都先进入 Coordinator；mention 只是建议。对已完成、失败或取消的任务发送新消息时，Control Plane 会重新激活 Task、Workflow 和可复用 Binding。

“继续、重试、恢复”等输入有确定性恢复路径：若上一轮已产生路由但派遣失败，系统优先重放原路由，避免 Coordinator 把“继续推进”误解为新的业务要求。

## 4. 代码地图

| 位置 | 当前职责 | 注意事项 |
|---|---|---|
| backend/src/agent_panel/main.py | FastAPI 生命周期、依赖装配、Dispatcher 启停 | 当前 A2A 入口 |
| control_plane/service.py | 工作流事务、结果落库、决策、用户消息恢复 | 核心领域服务，仍偏大 |
| control_plane/dispatcher.py | lease、Session、Provider Turn、失败恢复 | 副作用执行层，仍偏大 |
| control_plane/domain.py | Provider 无关模型与纯决策函数 | 禁止自然语言解析 |
| control_plane/submission_schema.py | 面向模型的扁平 MCP Schema | Coordinator/worker Schema 不同 |
| control_plane/submission_validator.py | 业务校验与内部字段注入 | 内部 ID 不暴露给模型 |
| control_plane/prompt_builder.py | System/Wake/Repair Prompt | 负责上下文体积 |
| control_plane/permissions.py | 权限模式、审批等待、重启恢复 | callback 只存在于进程内 |
| backends/provider.py、types.py | Provider 协议、Registry、公共类型 | 新 Provider 从这里接入 |
| backends/claude_provider.py | Claude SDK Adapter、MCP、审批 | 唯一可运行 Provider |
| db/control_plane_models.py | A2A 持久化模型 | 当前调度事实来源 |
| db/models.py | Task/Profile/Group/公开 Message 和兼容表 | 含旧模型 |
| frontend/src/components/control-plane/ControlPlanePanel.tsx | 诊断、权限、审批 UI | 前端控制面入口 |

agents/、orchestration/、WorkItem、WriterLock 和部分 Runtime API 是兼容或历史实现，不驱动当前 A2A 主链。main.py 给 MessageRouter 传入 agent_manager=None，因此它只做公开消息持久化和 WebSocket 投影。

## 5. 核心数据与状态

| 实体 | 含义 |
|---|---|
| tasks | 用户可见任务、工作目录、Group、总体状态 |
| task_workflows | Control Plane 阶段、版本、最后进展 |
| a2a_messages | 不可变逻辑路由信封和 reply/return-to 链 |
| agent_runs | 某角色承担的一次具体目标 |
| session_bindings | (task, profile) 到 Provider Session 的调度权威映射 |
| agent_sessions | Provider Session 诊断/兼容台账，不是路由权威 |
| wake_requests | 持久化 mailbox 和可恢复执行请求 |
| context_snapshots | 某次唤醒的不可变上下文 |
| session_outputs | 原文、结构化提交、校验错误、成本 |
| dispatch_decisions | 可解释派遣决策 |
| artifacts / workflow_events | 产物与状态时间线 |
| task_agent_permissions | 任务内角色权限模式 |
| tool_approval_requests | 工具审批记录 |

状态速查：

- Workflow：active、routing、paused、completed、failed、canceled。
- AgentRun：working、completed、input_required、auth_required、failed、rejected。
- WakeRequest：pending → leased → running → completed；异常分支有 retry_pending、approval_required、failed、dead_letter、canceled。
- SessionBinding：queued、running、sleeping、inactive。

Task 状态和 Workflow 状态是两个投影。修改终态逻辑时必须同时验证，不能只更新一张表。

## 6. Prompt 与提交协议

### 6.1 模型可见边界

模型应看到自然语言业务信息和有限确定性选项：任务标题与短描述、本轮唯一 objective、当前入站消息、相关反馈、Coordinator 可选的 Group 成员，以及工具调用说明。

模型不应填写 task_id、wake_request_id、session_binding_id、state_version、in_reply_to_message_id 等元数据。这些由 TurnExecutionContext 和服务器 Validator 注入。

### 6.2 MCP Schema

Coordinator 使用扁平字段：

~~~text
state, summary, status_reason?, artifacts?,
routing_action, target_profile_id?, objective?,
forwarded_content?, reason
~~~

target_profile_id 的 JSON Schema enum 每轮从当前任务 Group 的 active 成员动态生成，不含 Coordinator 自身。

普通角色使用：

~~~text
state, summary, status_reason?, artifacts?, outbound_message
~~~

模型可提交 completed、input_required、auth_required、failed、rejected。旧 in_progress 只在服务器兼容边界归一化，不再暴露给模型。

严禁：

- 用正则、关键词或摘要猜目标角色和状态迁移；
- 让模型生成数据库 ID、关联 ID、state version；
- 让普通角色提交 routing proposal；
- 允许空字符串冒充结构化 proposal；
- 在 Provider 通用层引入 Claude SDK 私有类型。

### 6.3 上下文策略

同一角色在同一任务中恢复原 Session。System prompt 只在首次创建时注入。Coordinator 后续只收当前增量、最多 400 字任务锚点和压缩角色简介；Session 重建时才补恢复上下文。普通角色不重复接收完整面板历史。

角色 system prompt 或工具契约变化会改变 prompt_version，Dispatcher 将关闭旧连接并新建 Session，避免协议不一致。

## 7. Provider 与工具审批

Provider 公共协议包含能力声明、健康检查、创建/恢复/命名 Session、运行 Turn、取消、关闭和列出 Session。Claude Code 当前能力：

~~~text
streaming=yes, resume=yes, cancel=no, tool_events=yes,
interactive_approval=yes, usage_reporting=yes,
runtime_tools=yes, session_titles=yes
~~~

Agent Panel 不设置 tools、allowed_tools、disallowed_tools，不削弱 Claude Code 原生工具或子代理能力；只追加 submit_turn_result MCP。

任务内权限模式：

~~~text
default | acceptEdits | plan | auto | dontAsk | bypassPermissions
~~~

submit_turn_result 是协议工具，永远自动允许。其他需确认工具经 SDK can_use_tool 进入：

~~~mermaid
flowchart LR
    T[Claude 请求工具] --> A[落库 approval_required]
    A --> F[前端审批卡]
    F -->|批准/拒绝| S[ToolApprovalService]
    S -->|callback 存活| T
    S -->|服务已重启| R[retry_pending 或 failed]
~~~

callback 存活时原 Turn 继续；已丢失时，批准会把 WakeRequest 转为 retry_pending 后重放，拒绝会失败。审批等待不应消耗普通 Provider 超时和重试次数。bypassPermissions 仅适合隔离工作区和明确可信任务。

## 8. 崩溃恢复与幂等

Dispatcher 启动时依次：

1. reconcile_unbootstrapped_tasks()：修复 Task 已提交但 Control Plane 未初始化；
2. reconcile_legacy_routes()：为旧请求补路由信封；
3. reconcile_session_ledger()：将 SessionBinding 投影到 agent_sessions；
4. recover_expired_leases()：把过期 leased/running 恢复为 pending。

关键保证：

- Provider 调用前 WakeRequest 已落库；
- 同一 Binding 同时只运行一个请求；
- SessionOutput 对 WakeRequest 唯一，重复提交不重复派遣；
- dedupe_key 防止同一逻辑动作重复入队；
- 缺少工具提交只补交一次，仍失败记录 protocol.invalid；
- Provider 临时失败按次数退避；
- WebSocket 只发变更提示，REST 快照才是前端事实来源。

| 现象 | 先检查 | 处置 |
|---|---|---|
| 任务不推进 | wake_requests、WorkflowEvent | 等待 lease 恢复；必要时 retry/replay |
| 提交工具不可见 | MCP 注册、prompt_version | 新 Session 验证，不限制原生 tools |
| 连续 protocol.invalid | SessionOutput 校验错误、角色 Schema | 修 Schema/Prompt，不做文本兜底 |
| 等待权限 | tool_approval_requests | 前端批准/拒绝；重启后 retry/failed |
| 路由错误 | A2A 入站、成员 enum、proposal | 修语义 Prompt，不绕过 CP |
| Session 表似乎不更新 | 区分 session_bindings / agent_sessions | 前者是权威，后者是同步台账 |
| 8765 无法绑定 | 端口占用/Windows 保留端口 | 结束占用或修改 backend/.env |

## 9. API、WebSocket 与前端

主要业务 API：

- /api/tasks：创建、查询、终止、删除；
- /api/messages：保存用户消息并转入 Control Plane；
- /api/agents/profiles、/api/agents/groups：角色与组管理。

Control Plane API：

- GET /api/tasks/{task_id}/control-plane
- GET /api/tasks/{task_id}/agent-permissions
- PATCH /api/tasks/{task_id}/agent-permissions/{profile_id}
- GET /api/tasks/{task_id}/tool-approvals
- POST /api/tool-approvals/{id}/approve 或 deny
- GET /api/agent-runs/{id}
- POST /api/agent-runs/{id}/messages
- POST /api/wake-requests/{id}/retry、cancel 或 replay

WebSocket 地址是 /ws。control_plane_updated 只表示“状态已变”，前端会重拉 REST 快照。旧 WorkItem claim/heartbeat/release/commit/summary/decision 写接口返回 410 Gone，查询暂时兼容。

## 10. 初始化、启动与验证

~~~powershell
cd backend
uv sync
Copy-Item .env.example .env
uv run python -m agent_panel.cli init
uv run python -m agent_panel.main
~~~

数据库默认是 backend/data/panel.db，日志在 backend/data/logs/。路径与启动 CWD 无关，.env 固定从 backend/.env 读取；AGENT_PANEL_DATA_DIR 可覆盖，相对值按 backend/ 解析。

~~~powershell
cd frontend
npm install
npm run dev
~~~

前端默认 http://localhost:5173，后端默认 http://127.0.0.1:8765，OpenAPI 为 http://127.0.0.1:8765/docs。

提交前：

~~~powershell
cd backend
uv run ruff check src/ tests/
uv run mypy src/
uv run pytest

cd ../frontend
npm run lint
npm run build
~~~

真实 Claude smoke 会产生调用成本：

~~~powershell
cd backend
New-Item -ItemType Directory -Force D:\temp\editboard-smoke
uv run python -m agent_panel.scripts.smoke_provider --cwd D:\temp\editboard-smoke --confirm-live
uv run python -m agent_panel.scripts.smoke_mcp_tool --cwd D:\temp\editboard-smoke --confirm-live
uv run python -m agent_panel.scripts.smoke_a2a --cwd D:\temp\editboard-smoke --confirm-live
~~~

smoke_a2a 使用临时 SQLite，不写项目 panel.db，报告包含 run_id 和 started_at。前两个脚本直接验证 Provider/MCP，也不走业务数据库，但会在指定 cwd 启动真实 Claude Session。

数据库目前只用 create_all，没有 Alembic。模型变化且旧数据不重要时，应停止服务、备份、删除 backend/data/panel.db，再执行 CLI init；不要在服务运行时删除数据库。

### 10.3 本次审查的验证结果

在审查基线 e5745ba 上实际执行：

| 检查 | 结果 |
|---|---|
| backend pytest | 60 passed；另有 1326 条 warning，主要来自 datetime.utcnow() 弃用 |
| frontend npm run lint | 通过 |
| frontend TypeScript build + Vite production build | 通过 |
| git diff --check | 通过；仅有 Windows LF/CRLF 提示 |
| backend Ruff | 未通过：113 项既有问题，多数位于旧 API、旧 orchestration 和格式规则 |
| backend mypy | 未通过：39 项既有问题，集中在 prompt seed、旧 orchestration 和 API generator 标注 |

因此当前状态是“功能测试和前端构建通过”，不是“全部质量门禁通过”。后续修复 Ruff/mypy 时应将旧兼容代码与当前 Control Plane 分批处理，避免一次自动修复混入行为变化。

## 11. 当前技术债与风险

当前最直接的工程质量债是 Ruff/mypy 尚未形成可通过的基线；CI 若直接启用全量门禁会立即失败。

1. **文档分叉**：根 README、docs/ARCHITECTURE.md、API.md、DATA_MODEL.md 与 backend/docs/ 大量描述旧 Writer/Reviewer/WorkItem 编排。
2. **核心服务仍偏大**：service.py、dispatcher.py 事务和执行逻辑较多；拆分前必须锁定状态机和恢复测试。
3. **单进程假设**：SQLite 加进程内 lease lock 适合当前单服务，多进程需要真正原子 claim。
4. **审批 callback 在进程内**：重启后只能重放 Turn；有副作用工具必须依赖幂等或人工确认。
5. **Provider 不完整**：只有 Claude 可用，且无可靠 cancel。
6. **旧代码共存**：agents/、orchestration/、WriterLock、旧 Runtime 和兼容表增加理解成本。
7. **前端无自动测试**：仅有 TypeScript lint、build 和人工验收。
8. **部分角色模板仍为 TODO**：真实任务前应检查角色 description/system prompt。
9. **版本号未统一**：Python、前端与 FastAPI 版本不能代表协议兼容性。

## 12. 不可破坏的设计约束

1. Coordinator 做语义路由，Control Plane 只做结构化校验和可靠执行。
2. 普通角色结果先回 Coordinator，禁止 worker-to-worker 直连。
3. 内部关联 ID 由程序注入，不让 LLM 看见或生成。
4. 可选目标来自任务组 active 成员并进入动态 enum。
5. 不用自然语言解析控制状态迁移。
6. 一个 (task, profile) 只绑定一个可复用 Session，同一 Binding 不并发。
7. 状态、决策、WakeRequest、Output 必须可回放且幂等。
8. 不限制 Claude Code 原生工具或子代理，只追加协议工具和审批。
9. Prompt 构造与调度决策分离，不重复塞完整历史。
10. 恢复测试必须覆盖“已落库、Provider 尚未响应时进程退出”。

## 13. 接手顺序与测试底线

新维护者建议：

1. 运行数据库初始化、后端测试、前端 lint/build；
2. 从 main.py 跟踪 bootstrap_task() → lease_next() → execute() → submit_result()；
3. 在临时目录运行 smoke_mcp_tool；
4. 用前端创建两角色 Group，观察完整 Control Plane 时间线；
5. 在审批等待时重启后端，验证恢复；
6. 最后再处理遗留代码或拆分核心服务。

修改 A2A 时至少覆盖：首次 Coordinator 唤醒、worker 回 Coordinator、非法目标拒绝、重复提交幂等、Session 恢复、lease 过期、协议修复、审批中重启、terminal Task 新消息恢复。

## 14. 文档可信度

阅读顺序：

1. 当前代码和测试：最终事实来源；
2. 本文：当前实现与交接入口；
3. docs/agent_panel/A2A_ARCHITECTURE.md、A2A_API.md、A2A_DATA_MODEL.md：专项细节，计划章节不代表已实现；
4. docs/agent_panel/A2A_CONTROL_PLANE_HANDOFF.md：历史演进和修复记录；
5. 旧架构/API/数据模型和 backend/docs/：早期方案参考。

每次交接至少更新本文的审查基线、能力边界、风险和验证结果，不要继续把阶段性修复无限追加到历史交接文档。
