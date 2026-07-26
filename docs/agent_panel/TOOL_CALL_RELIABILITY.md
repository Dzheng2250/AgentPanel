# Agent 工具调用可靠性复盘与系统优化方案

> 更新日期：2026-07-27  
> 当前实现基线：`e5745ba`  
> 范围：Agent Panel 向 Claude Code 暴露的运行时工具、A2A 结果提交、路由、权限审批、Session 恢复与故障处置。
>
> 面试场景化讲解请阅读：[AGENT_TOOL_RELIABILITY_INTERVIEW.md](./AGENT_TOOL_RELIABILITY_INTERVIEW.md)。

## 1. 核心结论

我们遇到的并不是单一的“LLM 参数偶尔填错”，而是一组系统性问题：

1. **概率性输出承担了确定性控制职责**：曾要求模型生成消息 ID、回复关联、路由目标等内部控制字段，甚至从自然语言中猜测路由。
2. **Prompt、JSON Schema、Pydantic 与状态机不是同一份契约**：某一层允许 `""`、`null` 或旧字段，下一层却拒绝，模型看到的“成功”与系统实际结果不一致。
3. **单个工具承载了太多条件分支**：Coordinator 与 Worker 共用同名工具，却具有不同字段和状态约束，模型容易套用错误的调用形状。
4. **执行生命周期没有把等待、失败和恢复严格分开**：审批等待、Provider 超时、协议错误、进程中断曾被混为同一种失败。
5. **错误反馈只修正当次参数，没有消除结构性诱因**：模型在同一 Session 中反复尝试错误形状，造成无效调用、Token 浪费、路由停滞和 Session 污染。

因此，可靠性的正确方向不是继续堆 Prompt，而是：

> LLM 只表达业务语义；Schema 约束有限选择；服务端注入关联元数据；Control Plane 独占状态迁移；每次工具意图、审批、执行和结果都可持久化、幂等、恢复和审计。

## 2. 已出现问题的完整复盘

### 2.1 参数与 Schema 错误

| 问题 | 典型表现 | 实际根因 | 后果 |
|---|---|---|---|
| `completed` 与 `final=false` 冲突 | `completed must set final=true` | 同一语义由两个字段重复表达 | 模型容易生成自相矛盾的组合 |
| 非法状态 `in_progress` | Schema 只接受 `completed/input_required/...` | Prompt、旧协议和新枚举不一致 | MCP 在入口直接拒绝 |
| `routing_proposal` 类型错误 | 反复提交 `""`、`null` 或自然语言 | Schema 曾允许兼容哨兵；字段嵌套复杂 | 连续修复调用仍失败 |
| 缺少路由目标 | `target_profile_id` 为空或不存在 | Coordinator 不知道任务成员，目标是自由文本 | 路由链中断 |
| 回复 ID 错误 | `'<正确 ID>' was expected` | 要求 LLM 复制 `in_reply_to_message_id` | 即使业务内容正确也无法提交 |
| 多余字段或角色越权 | Worker 提交路由提案 | Worker/Coordinator 共用过宽契约 | 普通角色可能绕过中心路由 |
| 高级 JSON Schema 导致工具不可见 | Claude 表示找不到 `submit_turn_result` | SDK MCP 暴露链对 `$ref/$defs/anyOf` 等结构兼容不稳定 | Agent 改用自然语言、Agent/SendMessage 等错误替代 |

这些错误频繁出现并不说明模型“不够先进”。当契约包含冗余状态、条件必填、嵌套对象、内部 ID 和历史兼容分支时，LLM 必须同时完成语义任务与协议拼装，错误率必然升高。

### 2.2 路由确定性错误

曾出现以下错误尝试：

- 从 `summary`、`outbound_message` 或普通回复文本中用正则、字符串匹配和 display name 推断下一角色；
- Coordinator 不知道组内有哪些成员，只能猜测 `profile_id`；
- 普通角色被要求自行 handoff，绕过 Coordinator；
- 用户发出“继续推进”后，由于原始关联丢失，Coordinator 把本应 `new_dou → new_peng` 的链路重新派给 `new_dou`；
- `routing_proposal` 无效后，从自然语言进行 salvage，看似恢复了任务，实际引入了不可回放、不可解释的隐式决策。

这类补救违反了 Control Plane 的设计边界：自然语言可以说明“为什么转发、转发什么”，但不能成为状态机选择目标的权威来源。

### 2.3 LLM 可见信息过载

早期 WakeRequest 把大段半结构化 JSON 直接塞给 Session，其中包含：

- `request_id`、`agent_run_id`、`session_id`；
- `conversation_id`、`message_id`、`in_reply_to_id`；
- `state_version`、lease、内部状态；
- 完整面板历史和与当前角色无关的消息。

这造成两个问题：

1. 模型误以为这些字段需要理解、保存或回填；
2. 真正重要的 objective、上游反馈和输出要求被淹没。

普通角色本来已经有自己的 Provider Session 历史，每轮只需要当前目标、必要反馈和提交要求。Coordinator 才需要有限、裁剪后的对话与角色目录。

### 2.4 工具注册与 Session 契约漂移

实际出现过：

- Prompt 强制调用 `submit_turn_result`，但 Claude Code 当前工具列表中没有该工具；
- 为了强制协议工具而限制 Claude Code 原生工具，导致 Agent/子代理等能力不可用；
- 修改工具 Schema 或 System Prompt 后仍恢复旧 Session，模型继续沿用旧调用习惯；
- 同一任务重复唤醒 Coordinator 时错误创建新 Session；
- `agent_sessions` 账本与 `session_bindings` 路由状态不同步。

这些问题说明“Prompt 里写了必须调用”并不能保证工具真的被 SDK 注册，也不能保证当前 Session 使用的是同一版本契约。

### 2.5 失败、重试和协议修复循环

当 Agent 没有调用工具，或工具调用一直不合法时，系统曾发生：

- 同一 Session 反复收到含糊的“请修复提交”；
- MCP 返回 `accepted=true`，但后续业务校验仍失败，使模型误以为上次已经成功；
- Coordinator 多次提交空提案，Control Plane 不断重新唤醒 Coordinator；
- 重试没有实质状态进展，却持续消耗时间和成本；
- 服务在 A 完成、准备唤醒 B 时中断，重启后未完成转发没有自动恢复。

协议修复应该是有限、结构化、可观测的异常路径，不能成为常态编排机制。

### 2.6 工具权限审批错误

在 `manual/default` 权限模式下，Claude Code 的 Bash、Edit 等工具需要用户审批。已经出现：

- 审批等待被包含在普通 Provider Turn 的 deadline 中；
- 用户长时间未处理审批时，Dispatcher 将其误判为执行异常；
- WakeRequest 消耗重试，最终进入 failed/dead-letter；
- 同一审查者 Session 后续请求持续显示 `dispatcher failed request`；
- 审批回调因超时或服务重启丢失后，即使批准，旧 deadline 也会让请求立即再次超时。

本质上，`approval_required` 是可恢复的暂停态，不是 Provider 失败。

## 3. 已经落地的解决方案

### 3.1 收紧 LLM 可见边界

当前 Prompt Builder 不再把原始 ContextSnapshot JSON 直接交给模型，而是渲染自然语言工作卡：

- 任务标题和必要描述；
- 本轮唯一 objective；
- 逻辑发送者、接收者和业务消息；
- Coordinator 的 active 角色目录；
- Worker 或 Coordinator 对应的提交要求。

内部 ID、版本、lease 和持久化关联键由 `TurnExecutionContext` 与当前 WakeRequest 在服务端注入。模型不再生成 `in_reply_to_message_id`。

### 3.2 使用角色专用、扁平、动态 Schema

`SubmissionSchemaBuilder` 已做以下收口：

- 避免 `$defs`、`$ref`、`anyOf`、`allOf` 和条件 Schema；
- `additionalProperties=false`；
- Worker 只提交 `state/summary/outbound_message/...`；
- Coordinator 提交扁平的 `routing_action/target_profile_id/objective/forwarded_content/reason`；
- `target_profile_id` 是当前任务 active 成员的动态枚举；
- 新 Schema 不再暴露 `final` 和 `in_progress`；
- 内部嵌套 RoutingProposal 由服务端构造。

这降低了 MCP 暴露失败和模型拼装嵌套对象的概率。

### 3.3 恢复确定性路由

当前约束是：

- 新任务启动时预登记任务组成员的 SessionBinding；
- Coordinator 从明确的 `profile_id` 枚举中选目标；
- Worker 的结果始终回到 Coordinator；
- 不再用正则或自然语言 salvage 选择角色；
- 非法目标、越权字段或无效 payload 不得推进状态；
- 相同输入通过幂等键、唯一约束和持久化状态防止重复派遣。

### 3.4 Provider 只追加能力，不削弱 Claude Code

`ClaudeCodeProvider` 通过进程内 MCP Server 追加 `mcp__editboard__submit_turn_result`，不使用 `tools/allowed_tools/disallowed_tools` 收窄 Claude Code 原生工具和子代理能力。

协议工具在 `can_use_tool` 中始终允许，因为它是每轮闭环所必需的控制面回执；其他原生工具按照任务级角色 `permission_mode` 进入 Claude 原生权限模型或前端审批。

### 3.5 Session 复用与契约版本

- `(task_id, profile_id)` 的 SessionBinding 是路由权威；
- `agent_sessions` 仅作为 Provider Session 账本投影；
- 同一任务同一角色优先恢复原 Session；
- System Prompt 与工具契约版本参与 `prompt_version`；
- 契约变化时重建 Provider Client/Session，避免旧 Session 继续使用旧 Schema；
- Session 创建后写入包含角色和任务标识的标题，便于在 Claude Code 中排查。

### 3.6 有限协议修复与循环保护

当前流程是：

1. 正常 Turn 必须提交一次有效结果；
2. 缺失提交时，在同一 Session 进行一次结构化协议修复；
3. 再次失败记录 `protocol.invalid`；
4. 连续错误达到阈值后暂停任务并请求用户介入；
5. 非法提交不创建下游 WakeRequest，不伪装为进展。

### 3.7 持久化派遣与故障恢复

WakeRequest、SessionBinding、DispatchDecision、ContextSnapshot、SessionOutput 和 WorkflowEvent 都持久化。Dispatcher 使用 lease、`retry_pending`、dedupe 和启动 reconciliation 恢复未闭环请求，避免仅依赖内存回调。

### 3.8 权限审批闭环与最新超时修复

当前实现包括：

- `task_agent_permissions`：按 task + profile 保存 Claude 原生 `permission_mode`；
- `tool_approval_requests`：持久化角色、工具、输入、tool_use_id 和审批状态；
- 前端展示待审批工具调用并支持批准/拒绝；
- `approval_required` 不参与正常 lease；
- 等待审批超过 Turn deadline 时不再消耗 dispatch attempt；
- SDK callback 仍在线时，批准前恢复请求为 `running`；
- callback 已丢失时，批准将原 WakeRequest 置为 `retry_pending`，并重置完整执行期限。

## 4. 当前可靠链路

```mermaid
flowchart TD
    A["Context Builder<br/>只生成必要业务工作卡"] --> B["角色专用 RuntimeTool<br/>扁平 JSON Schema"]
    B --> C["Claude Code SDK<br/>原生工具 + EditBoard MCP"]
    C --> D{"Schema 是否通过？"}
    D -- 否 --> E["返回结构化 Tool Error<br/>不推进状态"]
    D -- 是 --> F["服务端注入 task/run/request/message 关联"]
    F --> G{"角色、目标、状态机与幂等校验"}
    G -- 否 --> H["accepted=false / protocol.invalid<br/>最多修复一次"]
    G -- 是 --> I["同一事务保存 Output/Event/Decision/WakeRequest"]
    I --> J["Coordinator 决定下一跳<br/>Dispatcher 可靠派遣"]

    C --> K{"原生工具需要审批？"}
    K -- 是 --> L["approval_required<br/>持久化并通知前端"]
    L --> M{"用户决定"}
    M -- callback 在线 --> C
    M -- callback 丢失且批准 --> N["retry_pending + 新 deadline"]
    N --> C
```

这个链路的关键不是“让模型永远不犯错”，而是保证任何错误都满足：

- 不产生错误状态迁移；
- 不重复派遣；
- 不丢失关联；
- 能向模型或用户返回明确原因；
- 服务重启后仍能继续；
- 达到阈值后停止，而不是无限循环。

## 5. 当前仍存在的不足

### P0：审批仍可能阻塞全局 Dispatcher 循环

当前 Dispatcher 主循环串行 `await execute(request_id)`。SDK `can_use_tool` 等待用户期间，虽然最终不会把审批误判为失败，但在普通 Turn deadline 到来前，Dispatcher 协程仍可能长时间占用，影响其他任务的派遣延迟。

目标修复：每个已 lease 请求使用独立受控 Task 执行，主轮询器只负责 lease；按 SessionBinding 保持单 Session 串行，不同 Session/Task 可以并行。

### P0：重放原生副作用工具缺少“执行恰好一次”保证

服务重启后可以重派同一 WakeRequest，但 Bash/Edit 等原生工具是否已经实际完成，Control Plane 未必能确定。简单重放可能重复写文件或重复执行命令。

目标修复：持久化每次 ToolCallIntent 与 `tool_started/tool_finished`，使用规范化输入哈希和操作状态区分：

- `approved_not_started`：可安全重放；
- `started_unknown`：必须人工确认或先执行探测；
- `succeeded`：禁止重复执行；
- `failed_retryable`：按策略重试。

### P0：运行中 lease 缺少持续心跳与周期性回收

当前恢复主要发生在启动 reconciliation。长时间运行、进程内协程异常或未来多 Worker 场景，需要独立的 lease heartbeat 和周期 reaper，不能只依赖启动时修复。

### P1：单一工具名仍承载两种角色契约

目前 `submit_turn_result` 会根据 profile 动态改变 Schema，已经比统一宽 Schema 稳定，但模型和 Provider 工具缓存仍可能混淆 Worker 与 Coordinator 调用形状。

长期建议拆分：

- `submit_worker_result`
- `submit_routing_decision`
- `request_user_input`
- `report_turn_failure`

工具名本身表达意图，可进一步移除跨字段条件。

### P1：审批去重只覆盖同一 `tool_use_id`

唯一约束是 `(wake_request_id, tool_use_id)`。Provider 重放后可能生成新的 tool_use_id，即使工具名和输入完全相同，也可能再次产生审批卡片。

建议增加 `canonical_input_hash + objective_version + approval_scope`，支持“仅本次”“本轮相同调用”“当前任务相同调用”等明确授权范围。

### P1：拒绝、过期和取消后的业务回流不够统一

callback 丢失后拒绝会将请求标为失败，但是否自动生成 error message、唤醒 Coordinator 或请求用户，应由明确状态表决定，不能由各入口自行处理。

### P1：错误分类与可观测性仍不足

`dispatcher_exception` 过于笼统。至少应区分：

- `schema_rejected`
- `domain_validation_failed`
- `protocol_tool_missing`
- `approval_waiting`
- `approval_callback_lost`
- `provider_timeout`
- `provider_process_crashed`
- `session_restore_failed`
- `lease_expired`
- `side_effect_state_unknown`

前端、日志和指标应显示同一 error code，而不是只保存自由文本。

### P1：Prompt、Schema、服务端模型仍可能再次漂移

目前三处由人工同步。未来新增字段时仍可能出现“Prompt 要求、MCP 不接受”或“MCP 接受、Pydantic 拒绝”。

建议建立单一契约源，由同一声明生成：

- LLM 可见 JSON Schema；
- Prompt 字段说明和示例；
- 服务端 Pydantic/validator；
- TypeScript 类型；
- 契约测试样例。

### P2：测试和文档债务

- 前端尚无自动化测试；
- 真实 Claude smoke test 仍应加入固定 CI/manual gate；
- 需要对不同 Claude/SDK 版本运行工具暴露兼容矩阵；
- `A2A_CONTROL_PLANE_HANDOFF.md` 保留了大量历史方案，部分旧字段说明与当前扁平契约并存；
- `REQUIREMENTS.md` 中仍有旧的 `routing_hint/routing_proposal` 描述，应明确标记历史协议。

## 6. 完整系统优化方案

### 6.1 建立单一 Tool Contract Registry

使用 Provider-neutral 声明描述每个工具：

```text
tool name
role scope
business fields
server-injected fields
allowed enum source
state preconditions
side-effect level
approval policy
idempotency strategy
success transition
failure transition
contract version
```

Schema、Prompt、后端验证和前端类型都从 Registry 生成。禁止在 Prompt、Provider Adapter 和业务服务中分别手写不同版本。

### 6.2 用动作型工具消除条件参数

与其让模型填写 `state + routing_action + 可选字段组合`，更可靠的方式是按意图拆工具：

```text
submit_worker_result(outbound_message, summary, artifacts?)
forward_to_role(target_profile_id, objective, forwarded_content, reason)
reply_to_sender(objective, forwarded_content, reason)
ask_user(question, reason)
complete_task(summary, reason)
report_failure(summary, error_category, recoverable)
```

调用哪个工具就是动作；服务端不再解释多字段组合。内部 state、reply relation 和 correlation 全部注入。

### 6.3 引入持久化 ToolCallIntent

新增统一工具执行账本：

```text
id
task_id / wake_request_id / session_binding_id
provider_tool_use_id
tool_name
canonical_input_json / input_hash
side_effect_level
approval_scope
status
attempt
started_at / finished_at
result_digest
error_code
```

推荐状态：

```text
proposed
approval_required
approved
executing
succeeded
failed_retryable
failed_terminal
denied
canceled
unknown_after_crash
```

所有 Provider 的工具事件都投影到该表，协议工具与原生工具使用同一观测模型。

### 6.4 重构 Dispatcher 为非阻塞执行模型

```text
Lease Poller
  ├─ Task A / Session 1 executor
  ├─ Task B / Session 2 executor
  └─ Task C / Session 3 executor

SessionBinding lease：同一 Session 只运行一个请求
Task queue：不同 Session 可并行
Approval：挂起当前 executor，不阻塞 Lease Poller
```

同时增加：

- lease heartbeat；
- 周期 expired-lease reaper；
- executor registry；
- 优雅停机与取消；
- 每任务和全局并发上限；
- Provider 崩溃隔离。

### 6.5 明确审批策略

审批是独立策略层，不属于业务 Agent：

1. `always_allow`：仅协议工具；
2. `provider_native`：使用 Claude 原生模式；
3. `user_required`：持久化并等待前端；
4. `policy_allow/deny`：确定性规则，例如只读命令、工作区路径约束；
5. `llm_review`：未来可选的独立审批模型；
6. 高风险操作始终由用户审批，LLM 无权覆盖。

LLM 审批器只输出结构化风险判断，不直接放行。最终仍由 Policy Engine 根据工具、路径、命令、任务授权和风险等级决定。

### 6.6 设计结构化错误与修复反馈

工具错误应返回稳定 error code、字段路径和允许值，例如：

```json
{
  "accepted": false,
  "error_code": "invalid_target_profile_id",
  "field": "target_profile_id",
  "allowed_values": ["new_dou", "new_peng"],
  "retryable": true
}
```

禁止把整段 Pydantic 堆栈直接交给模型，也禁止从模型的修复说明中解析控制字段。每个错误码最多允许一次定向修复；相同错误签名再次出现即暂停或改派。

### 6.7 完善幂等与副作用恢复

- Control Plane 状态提交：数据库唯一键保证 exactly-once；
- Provider 消息投递：at-least-once + dedupe；
- 只读工具：可自动重试；
- 可写工具：必须有输入哈希、执行结果和补偿/探测策略；
- 状态未知的外部副作用：不得盲目重放；
- 已批准的相同 ToolCallIntent 重放时复用授权，不重复弹窗。

### 6.8 建立可靠性测试矩阵

必须覆盖：

- 每个工具 Schema 的合法/非法/边界输入；
- Prompt、Schema、Pydantic、TypeScript 的契约一致性；
- Worker/Coordinator 越权；
- 动态目标枚举为空、单个、多个；
- MCP 工具真实注册和可见性；
- Agent 不调用、调用两次、参数错误、自然语言替代；
- SDK 在 tool_started 前、执行中、tool_finished 后崩溃；
- 审批前、审批后、回调返回前重启；
- Session 恢复、契约升级、Provider 版本变化；
- 重复事件、重复 ToolResult、重复审批；
- 多任务并发和同 Session 串行；
- 基于历史真实失败样本的固定回放集；
- Schema fuzz/property-based tests；
- 真实 Claude smoke test 与调用错误率统计。

## 7. 分阶段落地建议

### Phase 0：先消除卡死与重复副作用

- Dispatcher 改为每请求独立执行，审批不阻塞全局轮询；
- 增加 lease heartbeat 和周期 reaper；
- 新增 ToolCallIntent 账本；
- 审批重放使用 canonical input hash；
- 统一拒绝/取消/过期后的 Coordinator 回流；
- 前端增加“阻塞原因、等待时长、恢复动作”。

### Phase 1：发布 Tool Contract v3

- 建立 Contract Registry；
- 拆分 Worker Result 与 Coordinator Routing 工具；
- 移除 LLM 可填写的通用 `state`，改由工具动作决定；
- 自动生成 Schema、Prompt 说明、服务端模型和前端类型；
- 契约版本与 Session prompt_version 强绑定。

### Phase 2：可观测性与质量门禁

- 统一 error code；
- 增加工具调用成功率、首调成功率、修复率、重复率、审批等待时间、卡死时间指标；
- 建立真实失败样本回放；
- CI 中执行 Fake Provider、Schema fuzz 和 Provider contract tests；
- 发布前执行固定真实 Claude smoke。

### Phase 3：策略审批和多 Provider

- 引入可审计 Policy Engine；
- 在低风险范围试运行独立 LLM Approver；
- 为 Codex/OpenCode 实现同一 RuntimeTool、审批和 ToolCallIntent 契约；
- Provider 差异只存在于 Adapter，不渗透到 Control Plane。

## 8. 必须长期保持的系统不变量

1. LLM 不生成内部关联 ID、lease、state version 或 Session ID。
2. 路由目标只能来自当前任务 active 成员枚举。
3. 自由文本永远不能直接决定状态迁移或目标角色。
4. 非法工具输入不得创建 Output、Decision 或下游 WakeRequest。
5. `accepted=true` 只表示已通过全部校验并完成持久化提交。
6. 每个 WakeRequest 最多接受一个最终结果；重复提交返回幂等 ACK。
7. 同一 SessionBinding 同时最多一个执行中的 Provider Turn。
8. `approval_required/input_required` 是暂停态，不消耗 Provider 重试。
9. 协议工具每轮必须真实注册、可见并自动允许。
10. 不得为了 Control Plane 限制 Claude Code 原生工具或子代理能力。
11. 服务在任意数据库事务边界或 Provider 事件处崩溃后，都能解释当前状态并给出安全恢复动作。
12. 无实质进展的重复修复必须有上限，达到阈值后请求用户。

## 9. 建议的可靠性指标

上线后应持续统计：

| 指标 | 建议目标 |
|---|---|
| 协议工具首调成功率 | ≥ 99% |
| 需要协议修复的 WakeRequest 比例 | ≤ 1% |
| 相同错误连续发生次数 | 最大 1 次自动修复 |
| 非法提交导致的错误状态迁移 | 0 |
| 重复路由或重复最终输出 | 0 |
| 已确认重复副作用 | 0 |
| 无解释卡死超过 1 分钟 | 0 |
| 审批等待被计为 Provider 失败 | 0 |
| 服务重启后不可恢复请求 | 0 |
| 工具 Schema/服务端契约漂移 | 0 |

## 10. 我们还能做到什么

- 做一个 Control Plane Simulator，不调用真实 LLM 就能回放事件、决策和故障；
- 将线上失败的脱敏 ToolCall 自动加入回归语料；
- 给前端增加“为什么停在这里”和“一键安全恢复”诊断；
- 对危险 Bash 命令展示路径、影响文件和风险摘要；
- 提供 dry-run/plan-first 工具执行模式；
- 用独立 Reviewer Agent 对高风险工具调用做建议，但保留用户最终决定权；
- 实现 Provider 能力协商：某 Provider 不支持审批、恢复或取消时提前拒绝不可能的配置；
- 为每个契约版本建立兼容矩阵和淘汰策略；
- 使用 shadow validation：新契约先旁路校验，不影响生产派遣，确认稳定后切换；
- 对 Coordinator 路由做离线评估，但评估对象是结构化 Proposal，不是从自然语言猜状态。

## 11. 相关修改时间线

| 版本/提交 | 主要改进 |
|---|---|
| `f41ed09` | 引入持久化 Coordinator-routed Control Plane |
| `962858c` | 任务启动时预登记完整角色 roster |
| `d84899e` | 移除自然语言 salvage，恢复确定性路由 |
| `5b66221` | 收紧空 `routing_proposal` 与工具描述 |
| `4952ca2` | 修复非确定性路由、Session 账本与任务恢复 |
| `138b594` | 隐藏 LLM 不应生成的路由元数据，收口提交契约 |
| `eecc418` | 修复 Claude MCP 工具暴露，改用扁平 Schema 并增加 smoke test |
| `d86cc38` | 增加任务级权限模式与前端工具审批 |
| `841f249` | Coordinator Prompt 改为增量上下文，减少重复历史 |
| `e5745ba` | 审批等待与派遣超时隔离，支持 callback 丢失后恢复 |

这份时间线也说明了一条重要经验：许多早期补丁只修复了某一层的症状。以后任何工具协议变更都必须同时审查 **LLM 可见 Prompt、SDK MCP Schema、服务端验证、状态迁移、持久化恢复、前端反馈和真实 Provider 测试** 七个层面。
