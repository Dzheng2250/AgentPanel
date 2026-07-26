# 面试讲解：如何系统性解决 Agent 工具调用不稳定

> 项目：EditBoard Agent Panel  
> 核心场景：多 Agent 协作过程中，LLM 必须调用结构化工具提交结果，但频繁出现参数错误、无效重试、错误路由、审批超时和任务卡死。  
> 讲解目标：说明我们踩过什么坑、早期设计为什么失败、如何逐层优化，以及怎样把系统继续演进到生产级可靠性。

## 1. 30 秒项目概述

我们做的是一个本地多 Agent 协作面板。每个角色对应一个长期存在的 Claude Code Session，例如 Coordinator、开发者和审查者。

角色之间并不直接控制彼此，而是采用中心路由模型：

```text
用户或业务角色
      ↓
Coordinator：理解业务语义并提出下一步
      ↓
Control Plane：校验、持久化、选择 Session、可靠派遣
      ↓
目标 Claude Code Session
      ↓
通过 submit_turn_result 工具返回结构化结果
```

项目最棘手的问题不是“如何调用一次 LLM”，而是：

> 如何保证 Agent 在长时间、多轮、可恢复的工作流里，能够稳定调用工具、提交合法参数，并且任何错误都不会破坏任务状态或让协作链永久卡死。

## 2. 面试时可以直接使用的核心回答

### 2.1 一分钟版本

早期我们把太多控制职责交给了 LLM：让它生成路由目标、消息 ID、回复关联和复杂嵌套 JSON。Prompt、MCP Schema、Pydantic 和状态机又各自维护一套约束，导致模型经常提交 `null`、空字符串、错误状态或错误 ID。

更严重的是，系统曾经尝试从模型自然语言中用正则“补救”路由。这虽然短期让部分请求继续执行，却让 Control Plane 失去确定性，同一状态无法稳定复现相同决策。

后来我们把问题按边界重新拆分：

1. LLM 只负责业务语义；
2. 路由目标通过动态枚举提供；
3. 内部元数据全部由服务端注入；
4. 工具 Schema 改成角色专用的扁平结构；
5. 非法提交不推进状态；
6. 每轮最多一次协议修复，重复失败就暂停；
7. WakeRequest、SessionBinding、审批和输出全部持久化；
8. `approval_required` 被设计成可恢复暂停态，不再当作执行失败。

最终我们不是要求模型“永远不犯错”，而是把系统设计成：模型犯错时也不会错误推进、重复执行、丢失状态或无限循环。

### 2.2 两分钟版本

这个问题最初看起来像 Prompt 问题，因为 Claude 经常传错参数。但分析调用链后发现，它其实是一个分布式工作流和契约治理问题。

一次工具调用要经过：

```text
Prompt
→ Claude Code SDK
→ MCP JSON Schema
→ RuntimeTool handler
→ Pydantic/domain validation
→ Control Plane 状态机
→ 数据库事务
→ 下一次派遣
```

只要其中任意两层的契约不一致，就会出现“模型认为调用成功，但控制面拒绝”“MCP 入口拒绝，handler 根本没有执行”或者“业务内容正确，但关联 ID 不匹配”等问题。

我们的优化重点是建立清晰的可信边界：

- 模型生成内容、目标意图和理由；
- Schema 限制可选动作和合法角色；
- 服务端注入 request/message/session/state version；
- Control Plane 独占状态迁移；
- 数据库保证幂等、恢复和审计；
- Provider Adapter 只负责 SDK 与事件转换。

同时我们承认 Provider Session 和原生工具不是事务系统，因此采用“持久化意图 + at-least-once 派遣 + 幂等提交 + 副作用状态追踪”，而不是虚假宣称端到端 exactly-once。

## 3. 业务场景：一次代码审查为什么会把系统拖死

以实际遇到的场景为例：

1. Coordinator 将代码审查任务转发给 Reviewer；
2. Reviewer 的 Claude Code 权限模式是 `default/manual`；
3. Reviewer 为了检查代码，请求执行 Bash；
4. SDK 触发 `can_use_tool`，后端把审批请求推送到前端；
5. 用户暂时没有处理；
6. Provider Turn 达到普通执行 deadline；
7. Dispatcher 把“等待用户审批”误判成“Provider 执行失败”；
8. WakeRequest 消耗重试次数，最终 failed 或 dead-letter；
9. SessionBinding 状态没有正确恢复；
10. Coordinator 后续再次向 Reviewer 发消息时，Dispatcher 持续失败。

这个场景暴露出一个关键设计错误：

> 等待外部输入是一种业务暂停状态，不是执行异常。把等待、超时和失败混在一起，必然破坏恢复语义。

但这只是最后出现的一个问题。此前工具参数错误已经经历过多轮演进。

## 4. 早期设计是什么样的

### 4.1 让模型输出一个“万能结果对象”

早期工具大致要求模型提交：

```json
{
  "state": "completed",
  "final": true,
  "summary": "...",
  "outbound_message": "...",
  "routing_hint": {},
  "routing_proposal": {
    "action": "forward",
    "target_profile_id": "...",
    "objective": "...",
    "forwarded_content": "...",
    "in_reply_to_message_id": "..."
  }
}
```

这个对象同时承担：

- 当前 Turn 状态；
- 整个任务是否完成；
- Worker 业务结果；
- Coordinator 路由决策；
- 消息关联；
- 下一角色选择；
- 用户输入请求；
- Artifact 描述。

表面上字段齐全，实际却把大量条件分支压给了模型。

### 4.2 把原始 WakeRequest JSON 直接塞给 Agent

模型会看到：

- task ID；
- request ID；
- run ID；
- session ID；
- state version；
- message ID；
- conversation ID；
- in-reply-to ID；
- lease 与内部状态；
- 全量历史消息。

这导致模型无法区分：

- 哪些是业务信息；
- 哪些只是调试元数据；
- 哪些需要原样回填；
- 哪些绝对不应该由它生成。

### 4.3 Coordinator 不知道有哪些合法角色

任务启动时只创建 Coordinator 的 SessionBinding，其他成员在第一次路由时才懒创建。

于是 Coordinator 面临的问题是：

```text
“我应该转发给谁？”
```

但它既没有确定性的成员目录，也没有字段枚举，只能从角色名称、Prompt 或历史文本中猜测 profile ID。

### 4.4 Prompt、Schema、Validator 各写一套

Prompt 可能说字段必填，MCP Schema 却允许 `null` 或空字符串；MCP 接受后，Pydantic 又拒绝。

典型错误包括：

```text
completed + final=false
state=in_progress
routing_proposal=""
routing_proposal=null
target_profile_id=""
in_reply_to_message_id 使用了上一轮 ID
```

模型看到工具返回后，会尝试修正，但因为错误信息、示例和真实 Schema 仍然不一致，经常连续调用八次以上仍然失败。

## 5. 我们实际踩过的坑

### 5.1 坑一：重复字段表达同一状态

### 表现

```json
{
  "state": "completed",
  "final": false
}
```

### 为什么会发生

`state` 和 `final` 都在表达当前回合是否结束，但两者可以组合出矛盾状态。

### 早期错误思路

继续在 Prompt 中强调：

```text
completed 时 final 必须为 true
```

这只能降低概率，不能消灭非法状态空间。

### 最终优化

从 LLM 可见 Schema 中移除冗余 `final`。当前回合状态只由一个字段表达；长期方案则进一步用不同动作型工具替代通用 `state`。

### 面试要点

> 如果两个字段表达同一事实，最可靠的校验不是提醒模型保持一致，而是删除其中一个字段。

### 5.2 坑二：允许 `routing_proposal` 使用多种类型

### 表现

Coordinator 反复提交：

```json
{
  "routing_proposal": ""
}
```

或者：

```json
{
  "routing_proposal": null
}
```

### 根因

为了兼容旧 Session，Schema 曾允许对象、空字符串和 null。模型会选择最容易满足“字段存在”的空值。

### 错误补丁

后端把空字符串归一成 None，再唤醒 Coordinator 修复。

这个补丁避免了 Pydantic 直接崩溃，却没有解决模型为什么持续产生空值。

### 最终优化

- MCP 入口不再接受空字符串和 null；
- Coordinator 工具改用扁平字段；
- `additionalProperties=false`；
- 必填字段在入口明确；
- 非法输入不能推进任何状态。

### 面试要点

> 容错入口不能成为新协议的一部分。兼容逻辑应该留在服务端旧数据边界，而不是继续暴露给模型。

### 5.3 坑三：要求模型复制内部消息 ID

### 表现

工具返回：

```text
'412edd65-aaf6-4384-9100-74d60ae4cada' was expected
```

模型提交的业务内容完全正确，只是 `in_reply_to_message_id` 使用了另一条消息的 UUID。

### 根因

我们把数据库关联完整性错误地交给 LLM。

### 最终优化

LLM 不再看见或提交：

- request ID；
- run ID；
- session ID；
- message ID；
- state version；
- lease；
- in-reply-to ID。

服务端根据当前 WakeRequest 和 A2AMessage 注入这些字段。

### 面试要点

> LLM 不应该充当数据库 ORM。能由程序从当前上下文唯一确定的字段，绝不能要求模型复制。

### 5.4 坑四：从自然语言中“抢救”路由

### 表现

当 `routing_proposal` 无效时，代码尝试从 summary 或回复文本中寻找角色名和 profile ID。

### 为什么当时看起来有效

模型通常会在自然语言中写：

```text
下一步交给 new_peng
```

正则可以提取 `new_peng`，让任务暂时继续。

### 为什么这是严重设计缺陷

- 相同文本格式稍有变化就会产生不同结果；
- display name 可能重名；
- 文本中可能同时提到多个角色；
- 模型在解释历史时也可能提到角色，但不代表要派遣；
- 决策无法稳定回放；
- 错误输入被伪装成有效状态迁移。

### 最终优化

- 完全移除 regex/salvage 路由；
- target 只能来自当前任务 active profile ID 枚举；
- 非法 proposal 直接拒绝；
- 没有合法目标时 ask_user 或 pause。

### 面试要点

> 自然语言可以作为语义输入，但不能作为控制面的权威状态。控制数据必须有明确来源和有限取值。

### 5.5 坑五：模型根本不知道可调用谁

### 表现

Coordinator 不知道组内成员，Worker 也不知道上游和返回关系。

### 根因

角色目录没有在任务初始化时注册，SessionBinding 采用过度懒加载。

### 最终优化

任务 bootstrap 时：

1. 查询 group 的 active profiles；
2. 为每个成员预创建 `(task_id, profile_id)` SessionBinding；
3. Provider Session 仍然按第一次真正派遣时懒创建；
4. Coordinator Prompt 展示人类可读角色目录；
5. Tool Schema 把 `target_profile_id` 动态限制为这些成员。

### 设计取舍

我们 eager 创建的是轻量 Binding，不是同时拉起所有 Claude 进程，因此兼顾了确定性目录与资源开销。

### 5.6 坑六：半结构化 JSON 上下文过载

### 表现

模型把时间花在理解内部状态和 ID，而不是本轮目标；普通角色收到大量无关历史。

### 最终优化

Context Builder 改为自然语言工作卡：

```text
任务
本轮唯一目标
逻辑发送者和接收者
上游业务消息
必要的角色目录
提交要求
```

普通 Worker 不注入完整历史；Coordinator 只获得裁剪后的相关上下文。后续又进一步改成增量 Prompt，避免长期 Session 重复收到同一任务描述和角色目录。

### 面试要点

> 对 Agent 来说，上下文不是越多越好。稳定性依赖“相关、权威、最小”的上下文投影。

### 5.7 坑七：MCP 工具在 Prompt 中存在，在 SDK 中却不存在

### 表现

Claude 明确表示：

```text
I don't see submit_turn_result in my available tools.
```

然后尝试使用 Agent、SendMessage 或自然语言回复。

### 根因

- MCP server 注册失败；
- 高级 JSON Schema 导致 SDK 没有正确暴露工具；
- Provider Client 复用了旧工具签名；
- Prompt 与实际工具列表没有一致性检查。

### 最终优化

- 通过 `create_sdk_mcp_server` 注册进程内 MCP；
- MCP Schema 改成扁平基础结构；
- Provider 按 runtime tool signature 管理 Client；
- 工具契约版本参与 prompt version；
- 增加真实 MCP smoke test；
- 协议工具在权限回调中始终允许。

### 重要边界

我们不通过 `tools/allowed_tools/disallowed_tools` 限制 Claude Code 原生能力，只追加 EditBoard MCP。

### 5.8 坑八：MCP 接受不等于业务提交成功

### 表现

模型看到 `accepted=true`，认为路由已经提交，但 Control Plane 后续又因 proposal 无效而修复。

### 根因

“MCP handler 被调用”和“业务状态成功提交”使用了同一个 accepted 语义。

### 最终优化

标准链路必须先完成：

```text
JSON Schema
→ 角色权限
→ 目标合法性
→ 状态机前置条件
→ 幂等检查
→ 数据库事务
```

只有全部成功才返回 `accepted=true`。非法输入不创建 SessionOutput、Decision 或下游 WakeRequest。

### 面试要点

> ACK 的语义必须精确。Transport ACK、validation ACK 和 durable commit ACK 不能混成一个模糊的“成功”。

### 5.9 坑九：协议修复变成无限循环

### 表现

Agent 不调用工具或重复提交错误参数，系统不断唤醒同一 Session 修复。

### 根因

- 修复 Prompt 不够针对；
- 相同 Session 保留错误调用历史；
- 没有相同错误签名计数；
- 没有最大修复次数和停滞保护。

### 最终优化

- 每个 WakeRequest 只允许一次协议修复；
- Repair Prompt 展示当前角色对应的合法形状；
- 再次失败写入 `protocol.invalid`；
- 同一任务连续错误达到阈值后暂停；
- 用户可以查看错误并 retry/replay；
- 不再把失败自然语言转换成有效路由。

### 5.10 坑十：Session 生命周期与契约版本脱节

### 表现

- 同一任务重复 @Coordinator 却创建新 Session；
- 工具 Schema 已修复，旧 Session 仍按旧习惯提交；
- Session 账本没有记录工作目录或任务绑定；
- 失败 Session 污染后续轮次。

### 最终优化

- SessionBinding 唯一键是 `(task_id, profile_id)`；
- `session_bindings` 是路由权威，`agent_sessions` 是账本投影；
- 同一角色复用原 Provider Session；
- System Prompt 只在创建时注入；
- 后续 Turn 使用 resume；
- prompt/tool contract version 不一致时创建新 Session；
- Session 标题包含角色与任务标识，方便人工排查。

### 5.11 坑十一：服务中断后转发链不恢复

### 表现

角色 A 已完成并调用工具，但准备唤醒 B 时服务退出。服务恢复后任务停在中间，只有用户手动说“继续推进”才会动，而且 Coordinator 可能误解成新任务。

### 根因

状态更新与消息发送没有可靠事务边界，或重启时没有 reconciliation。

### 最终优化

- DispatchDecision、WakeRequest 和状态更新在事务中持久化；
- Dispatcher 只消费数据库中的 pending/retry_pending；
- 使用 lease 防止重复执行；
- 服务启动时恢复过期 leased/running 请求；
- 用户“继续”不再作为恢复丢失路由的主要机制。

### 面试要点

> 用户自然语言不能承担基础设施恢复职责。恢复应该由持久化状态和 reconciliation 驱动。

### 5.12 坑十二：把审批等待当作执行失败

### 表现

Reviewer 请求 Bash 审批，用户未及时操作，最终出现 `dispatcher failed request`。

### 根因

Provider Turn deadline 同时覆盖了：

- 模型推理；
- 工具执行；
- 用户审批等待。

但用户等待时间不属于 Provider 执行耗时。

### 已完成优化

- `approval_required` 成为独立暂停态；
- 等待超时不增加 request attempt；
- 不进入 dead-letter；
- callback 在线时批准后恢复 running；
- callback 因超时或重启丢失时，批准后进入 retry_pending；
- 重派时重置完整 deadline；
- 同一 Session 的后续请求留在 mailbox，不丢失。

### 仍存在的问题

当前 Dispatcher 主循环仍串行等待 execute。在审批 deadline 到来前，其他任务可能受到延迟。这是下一阶段 P0 优化。

## 6. 为什么不能把责任简单归咎于 LLM

高级模型仍然会在以下条件下频繁调用失败：

1. 工具字段有多重含义；
2. 一个字段允许对象、字符串和 null；
3. 字段是否必填依赖另一个字段；
4. Prompt 示例与 JSON Schema 不一致；
5. 旧 Session 中存在过时调用历史；
6. 需要复制模型不理解的 UUID；
7. 错误反馈只有 Pydantic 堆栈；
8. 工具实际没有注册；
9. 同名工具在不同角色下具有不同形状；
10. 模型看到大量与任务无关的内部数据。

因此，正确问题不是：

```text
“怎么写 Prompt 才能让模型不传错？”
```

而是：

```text
“怎样缩小非法状态空间，并保证错误输入无法伤害系统？”
```

## 7. 优化后的架构

```mermaid
flowchart TD
    User["用户 / 上游角色"] --> CP["Control Plane"]
    CP --> Context["Context Builder<br/>生成最小业务工作卡"]
    Context --> Provider["ClaudeCodeProvider"]
    Provider --> Claude["Claude Code Session<br/>原生工具 + EditBoard MCP"]
    Claude --> Schema{"角色专用 JSON Schema"}
    Schema -- 非法 --> ToolError["结构化错误<br/>不推进状态"]
    Schema -- 合法 --> Inject["服务端注入关联元数据"]
    Inject --> Validate{"角色 / 目标 / 状态 / 幂等校验"}
    Validate -- 非法 --> Repair["最多一次定向修复"]
    Validate -- 合法 --> Tx["事务提交 Output / Event / Decision"]
    Tx --> Route["Coordinator 下一跳"]
    Route --> CP

    Claude --> Approval{"原生工具是否需审批"}
    Approval -- 是 --> Pause["approval_required<br/>持久化并通知前端"]
    Pause --> Resume["批准后继续或 retry_pending"]
    Resume --> Claude
```

## 8. 分层解决方案

### 8.1 Prompt 层

Prompt 只承担：

- 角色说明；
- 当前业务目标；
- 必要上下文；
- 可选动作的人类解释；
- 必须调用哪个工具。

Prompt 不承担：

- 数据库关联；
- 幂等控制；
- 角色 ID 推测；
- 状态机校验；
- 恢复策略。

### 8.2 Schema 层

Schema 负责尽可能提前消除非法输入：

- 基础类型；
- required；
- enum；
- minLength；
- additionalProperties=false；
- 按角色生成不同结构；
- 从任务 roster 动态生成 target 枚举。

Schema 不使用复杂高级结构去追求“理论完整”，因为 Provider SDK 对 Schema 子集的兼容性比表达能力更重要。

### 8.3 服务端验证层

即使 Schema 已经校验，服务端仍要验证：

- 当前调用者角色；
- WakeRequest 是否 running；
- 目标是否 active 且属于任务；
- 当前状态是否允许动作；
- 是否重复提交；
- 是否存在未处理请求；
- complete_task 是否满足静默条件。

LLM 的所有字段都被视为不可信输入。

### 8.4 元数据注入层

由程序注入：

```text
task_id
agent_run_id
wake_request_id
session_binding_id
profile_id
state_version
route_message_id
in_reply_to_message_id
correlation
timestamps
```

这些字段不进入 LLM Schema。

### 8.5 状态机层

需要明确区分：

```text
pending
leased
running
approval_required
input_required
retry_pending
completed
failed
dead_letter
canceled
```

特别是：

- waiting 不是 failed；
- retryable failure 不是 terminal failure；
- Provider completed 不等于业务 completed；
- Task completed 不等于 Session 不可继续。

### 8.6 持久化与幂等层

我们采用：

```text
数据库持久化意图
+ at-least-once 派遣
+ 幂等提交
+ 唯一约束
+ lease
+ reconciliation
```

而不是宣称所有外部工具都能 exactly-once。

对于 Control Plane 自身状态，可以通过事务和唯一键实现一次有效提交；对于 Bash/Edit 等外部副作用，还需要额外 ToolCallIntent 账本。

### 8.7 Provider Adapter 层

Provider Adapter 只负责：

- 创建和恢复 Session；
- 设置 System Prompt；
- 注入 RuntimeTool；
- 设置权限模式；
- 转换 Text/ToolUse/ToolResult/Usage/Completed 事件；
- 提供取消、标题等 capability。

它不负责：

- 选择下一角色；
- 拼业务路由；
- 读写任务数据库；
- 解释自然语言结果。

## 9. 如何验证优化真正有效

### 9.1 单元测试

- 合法 Worker 提交；
- Worker 越权路由；
- Coordinator 缺目标；
- 非法 target enum；
- 空字符串、null、多余字段；
- completed/failed/input_required；
- 同一提交重复两次；
- 不同角色工具 Schema。

### 9.2 契约测试

同一组样例同时验证：

- JSON Schema；
- Pydantic；
- service validator；
- TypeScript 类型；
- Prompt 示例。

目的是防止四套契约漂移。

### 9.3 Provider 测试

- MCP 工具真实注册；
- Claude 原生工具仍然存在；
- submit_turn_result 始终允许；
- Session resume 使用同一 ID；
- System Prompt 只注入一次；
- permission_mode 动态变化；
- ToolUse/ToolResult 正确映射。

### 9.4 故障注入测试

在以下位置强制中断：

```text
Decision 写入前
Decision 写入后、WakeRequest 派遣前
Provider query 后
tool_started 后
审批创建后
用户批准前
用户批准后、callback 返回前
tool_finished 后、SessionOutput 写入前
```

每种情况都要验证重启后：

- 当前状态可解释；
- 不丢请求；
- 不重复路由；
- 不盲目重复副作用；
- 用户有明确恢复动作。

### 9.5 真实模型回放

保存脱敏后的历史失败样例：

- `routing_proposal=""`；
- `state=in_progress`；
- 错误 message ID；
- 工具缺失；
- 连续八次参数错误；
- Coordinator 找不到成员；
- 审批长时间未处理。

每次修改 Prompt、Schema 或 SDK 后，固定回放这些场景。

## 10. 当前优化前后对比

| 维度 | 早期设计 | 当前设计 |
|---|---|---|
| 路由目标 | 模型自由生成或文本解析 | 当前任务 active profile ID 枚举 |
| 内部 ID | LLM 复制 | 服务端注入 |
| 工具结构 | 万能嵌套对象 | 角色专用扁平 Schema |
| 上下文 | 原始 JSON + 全量历史 | 最小自然语言工作卡 |
| 非法输入 | 归一、salvage 后可能继续 | 拒绝且不推进状态 |
| 工具注册 | Prompt 假设存在 | SDK MCP 注册 + smoke test |
| 原生能力 | 曾尝试限制工具 | 只追加 MCP，不削弱 Claude |
| Session | 可能重复创建或继续旧契约 | task/profile 绑定 + contract version |
| 协议错误 | 反复修复 | 一次修复 + 阈值暂停 |
| 审批等待 | 当作执行超时 | approval_required 可恢复暂停 |
| 服务重启 | 依赖用户说“继续” | WakeRequest/lease/reconciliation |
| 可观测性 | 日志自由文本 | 持久化请求、输出、审批和事件 |

## 11. 目前仍然不足的地方

### 11.1 Dispatcher 并发模型

主轮询器仍可能被一个长时间 Provider Turn 或审批等待占住。

目标结构：

```text
Lease Poller
  ├── Executor task-1/session-A
  ├── Executor task-2/session-B
  └── Executor task-3/session-C
```

同一 Session 串行，不同 Session 并行。

### 11.2 原生工具副作用恢复

如果 Bash 已经执行完成，但服务在 ToolResult 持久化前崩溃，重放可能再次执行。

需要新增 ToolCallIntent：

```text
proposed
approval_required
approved
executing
succeeded
failed
unknown_after_crash
```

对 `unknown_after_crash` 不得自动重放写操作。

### 11.3 同名工具的角色切换

Worker 与 Coordinator 仍使用 `submit_turn_result` 这个同名工具，只是 Schema 动态不同。

长期更优设计：

```text
submit_worker_result
forward_to_role
reply_to_sender
ask_user
complete_task
report_failure
```

工具名即动作，能进一步减少字段条件。

### 11.4 审批去重

当前主要按 provider tool_use_id 去重。重放后 tool_use_id 可能变化，造成同一工具输入再次弹审批。

需要加入：

```text
canonical tool input hash
objective version
approval scope
side-effect level
```

### 11.5 契约单一来源

Prompt、Schema、Pydantic 和前端类型仍是人工同步。

建议建立 Tool Contract Registry，自动生成：

- JSON Schema；
- Prompt 字段说明；
- Pydantic 模型；
- TypeScript 类型；
- 合法与非法测试向量；
- contract version。

## 12. 完整的下一阶段优化方案

### 第一阶段：消除 P0 卡死风险

1. Dispatcher 每个请求使用独立 executor；
2. 增加 lease heartbeat；
3. 周期扫描过期 running/leased；
4. 审批等待立即释放全局调度循环；
5. 拒绝、过期、取消统一回流 Coordinator；
6. 增加 ToolCallIntent 账本。

### 第二阶段：Tool Contract v3

1. 拆分动作型工具；
2. 移除 LLM 可填通用 state；
3. 建立 Contract Registry；
4. 自动生成各层契约；
5. contract version 与 Session 强绑定；
6. 新旧契约不能在同一 Session 混用。

### 第三阶段：可观测性

统一错误码：

```text
schema_rejected
domain_validation_failed
invalid_target
protocol_tool_missing
approval_waiting
approval_callback_lost
provider_timeout
provider_crashed
session_restore_failed
lease_expired
side_effect_state_unknown
```

指标包括：

- 工具首调成功率；
- 协议修复率；
- 相同错误重复率；
- 审批等待时长；
- Provider 超时率；
- Session 恢复成功率；
- 重复副作用数量；
- 无进展 WakeRequest 数量。

### 第四阶段：自动审批

可以增加独立 LLM Approver，但必须满足：

- 业务 Agent 不审批自己的操作；
- 审批器只输出结构化风险；
- 确定性 Policy Engine 做最终裁决；
- 高风险命令始终需要用户；
- 所有判断可审计；
- 不能从自然语言模糊匹配工具权限。

## 13. 面试官可能追问的问题

### Q1：为什么不用更强的模型解决参数错误？

更强模型只能降低概率，不能提供系统不变量。只要非法状态空间仍然存在，长期运行就一定会命中。工程上应该删除冗余字段、限制枚举、注入元数据，并保证非法输入不会推进状态。

### Q2：为什么不直接解析模型最终文本？

文本格式不稳定、不可回放、可能包含多个候选目标，也无法可靠区分“提到某角色”和“派遣给某角色”。自然语言适合表达业务语义，不适合作为控制协议。

### Q3：为什么既有 JSON Schema，还要服务端验证？

Schema 只能验证形状，不能验证当前任务状态、角色权限、目标是否 active、是否重复提交以及是否允许完成任务。Schema 是第一道边界，领域验证和状态机才是权威。

### Q4：为什么不追求 exactly-once？

数据库内部状态可以通过事务和唯一键做到一次有效提交，但 Claude Code 的 Bash/Edit 是外部副作用。进程在命令完成和结果持久化之间崩溃时，系统无法天然判断是否已经执行。真实方案是 at-least-once 投递、幂等业务提交和副作用状态追踪，而不是虚假承诺 exactly-once。

### Q5：审批为什么不能一直占着 Provider Turn？

可以在进程内等待，但不能阻塞全局调度，也不能把等待时间算作 Provider 失败。审批必须持久化；callback 丢失后需要安全恢复策略。

### Q6：为什么不限制 Reviewer 只能使用 Read？

角色和工具权限不是静态一一映射。一次审查可能需要运行测试、生成临时文件或调用项目特定工具。更合理的是任务级 permission mode、用户审批和风险策略，而不是硬编码角色工具白名单。

### Q7：Coordinator 是不是单点？

语义路由上是单点，这是当前 Hub-and-Spoke 的明确取舍；可靠执行不依赖它的内存状态，而依赖持久化消息、Decision 和 WakeRequest。未来可以做 Coordinator failover，但不能让多个 Coordinator 并发修改同一任务。

### Q8：如何证明修改后更稳定？

不能只看单次 demo。要看首调成功率、协议修复率、重复错误率、卡死率、重启恢复率，并用历史失败样例、Schema fuzz、Provider contract test 和故障注入持续验证。

### Q9：Prompt 优化还有价值吗？

有，但 Prompt 是最后一层体验优化，不是可靠性边界。我们先缩小 Schema、隐藏元数据、建立校验和状态机，再用 Prompt 清晰表达本轮目标和合法动作。

### Q10：这项工作的最大工程价值是什么？

把一个“偶发的 LLM 调用错误”识别成跨 Prompt、协议、状态机、持久化和 Provider 生命周期的系统问题，并通过可信边界和故障恢复把概率性组件封装在确定性控制面里。

## 14. 面试讲解建议顺序

建议按下面顺序讲，不要一上来罗列所有表和类：

1. 先说具体故障：Reviewer 等审批后整个 Session 永久失败；
2. 说明这不是孤立超时，而是工具契约长期不稳定的缩影；
3. 展示早期万能 JSON；
4. 举三个真实错误：空 proposal、错误 reply ID、非法 state；
5. 说明错误尝试：Prompt 加规则、空串归一、正则 salvage；
6. 给出核心判断：概率性语义与确定性控制边界混乱；
7. 展示分层优化；
8. 说明持久化、幂等和恢复；
9. 主动指出仍有的 P0 风险；
10. 给出下一阶段 ToolCallIntent 和非阻塞 Dispatcher。

这种讲法能够体现：

- 问题定位能力；
- 架构边界意识；
- 对 LLM 局限性的正确理解；
- 状态机和分布式可靠性经验；
- 能承认当前方案边界，而不是过度包装。

## 15. 可用于简历的项目描述

### 精简版

设计并实现多 Agent Control Plane，解决 Claude Code Session 在结构化工具提交、中心路由、权限审批和服务重启中的可靠性问题；通过角色专用动态 Schema、服务端元数据注入、持久化 WakeRequest、幂等状态迁移和协议循环保护，避免错误参数造成错误派遣与任务卡死。

### 详细版

- 将 LLM 自由文本路由改造成任务成员枚举约束的确定性 Coordinator 路由；
- 重构 MCP 工具契约，移除内部 ID、冗余状态和复杂嵌套 Schema；
- 建立 Provider-neutral RuntimeTool 与 Claude Code MCP Adapter，同时保留原生工具能力；
- 实现 task/profile SessionBinding、Session 恢复、契约版本和 Provider Session 账本；
- 设计 WakeRequest lease、幂等提交、协议修复上限和服务重启 reconciliation；
- 实现任务级 Claude permission mode、前端工具审批与 callback 丢失恢复；
- 通过 Fake Provider、真实 MCP smoke、Schema 边界测试和故障回归保障稳定性。

## 16. 最终总结

这个项目最重要的经验是：

> Agent 工具调用稳定性不是靠写一句“请严格按照 JSON 输出”获得的。

真正可靠的系统需要同时做到：

- 模型只处理它擅长的业务语义；
- 程序控制所有可确定的元数据和状态；
- Schema 主动删除非法状态空间；
- 服务端不信任任何模型输入；
- 非法调用绝不推进状态；
- 错误修复有限且可解释；
- Session、派遣、审批和输出全部可恢复；
- 对外部副作用承认不确定性并建立执行账本；
- 用真实失败样例和故障注入，而不是一次成功 demo，证明稳定性。

这也是从“能调用 Agent”走向“能长期运行 Agent 系统”的关键区别。
