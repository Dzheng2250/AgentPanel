# Linux Foundation A2A 1.0 对齐说明

> 状态：设计参考（v1.1）  
> 上游规范：[Agent2Agent Protocol Specification](https://github.com/a2aproject/A2A/blob/main/docs/specification.md)  
> 结论：**概念对齐，不声明 wire-level compatibility。**

## 1. 为什么借鉴而不直接采用

Linux Foundation A2A 面向独立、可能跨网络部署的黑盒 Agent 系统，提供能力发现、消息交换、有状态 Task、流式更新、Artifact、认证和扩展机制。

Agent Panel 面向本地长期 coding-agent session，额外负责：

- Workflow 和 WorkItem 编排；
- 下一 Agent 的确定性/语义决策；
- Task-scoped SessionBinding；
- 持久化 mailbox/outbox；
- lease、retry、Watchdog 和 crash recovery；
- ContextSnapshot 与 UI 可解释性。

官方 A2A 不规定这些内部机制，因此本项目保留自己的 Control Plane。

## 2. 概念映射

| Linux Foundation A2A | Agent Panel | 说明 |
|---|---|---|
| AgentCard | AgentDescriptor | 本地能力描述；第一阶段不发布标准卡片 |
| AgentSkill | AgentDescriptor skill | 用于派遣能力匹配 |
| AgentCapabilities | Adapter capabilities | streaming/cancel/resume 等 |
| contextId | PanelTask `context_id` | 关联多个 AgentRun 的协作上下文 |
| Task | AgentRun | 分派给一个 Agent 的有状态执行 |
| TaskStatus | AgentRun state + status Message | 状态与可选说明分离 |
| Message | AgentRunMessage | 目标、澄清、状态和用户输入 |
| Part | MessagePart / ArtifactPart | text/data/url/raw + MIME |
| Artifact | Artifact | 代码、diff、计划、评审、报告 |
| TaskStatusUpdateEvent | AgentRun status event | 持久化状态历史 |
| TaskArtifactUpdateEvent | Artifact event | Artifact 创建/更新事件 |
| referenceTaskIds | referenceAgentRunIds | handoff 和相关执行引用 |
| A2A Client | Control Plane / Future Adapter | 当前仅内部 Dispatcher |
| Remote Agent | Session Adapter 后的 Provider Agent | Claude Code/Codex 等 |
| Extension | URI-namespaced extension | 不允许任意顶层字段扩散 |

## 3. 已采用的设计思想

### 3.1 黑盒执行

Control Plane 只依赖 Agent 声明的能力、输入、状态、消息和产物，不读取内部推理、记忆或工具实现。

### 3.2 Context 与 Task 分离

PanelTask context 可以包含多个 AgentRun。一个 AgentRun 是一个有生命周期的执行，不把整个协作项目压缩成单一 Task。

### 3.3 中断态与终态

AgentRun 使用：

- 活动态：`submitted`, `working`
- 中断态：`input_required`, `auth_required`
- 终态：`completed`, `failed`, `canceled`, `rejected`

中断态允许向同一 AgentRun 追加 Message；终态拒绝普通业务消息。

### 3.4 Message 与 Artifact 分离

- Message：请求、澄清、状态、评论；
- Artifact：任务输出。

关键结果不得只存在于聊天文本或流式事件中。

### 3.5 Part 与媒体类型

Message 和 Artifact 都由 Part 组成，支持：

- text；
- structured data；
- URL/file reference；
- raw bytes；
- filename、MIME 和 metadata。

### 3.6 能力发现与校验

AgentDescriptor 声明 skills、input/output modes、streaming、cancel、resume 和 extensions。Planner 在派遣前验证能力，不允许“先调用再猜测是否支持”。

### 3.7 多种更新渠道的可靠性分级

- 数据库状态/Event/Artifact：权威；
- REST 查询：恢复路径；
- WebSocket committed event：实时通知；
- stream.delta：临时展示，可丢失。

### 3.8 扩展机制

扩展使用稳定 URI 标识，metadata 以相同 URI 为 key。required extension 不支持时必须失败，不自动降级。

## 4. 有意不兼容的部分

### 4.1 Wire Protocol

内部 Session Contract 不实现官方：

- JSON-RPC；
- gRPC；
- HTTP+JSON A2A binding；
- SSE task subscription；
- push notification webhook。

### 4.2 Operations

第一阶段不暴露：

- AgentCard discovery；
- `message/send`；
- `tasks/get`；
- `tasks/list`；
- `tasks/cancel`；
- extended AgentCard。

### 4.3 内部控制字段

以下是 Agent Panel 私有控制概念，不应塞入未来标准 A2A 顶层字段：

- DispatchDecision；
- ContextSnapshot；
- WakeRequest lease；
- dedupe key；
- Workflow state version；
- JoinBarrier；
- Coordinator no-op/hop counter。

未来适配时只能放在内部数据库，或通过明确的 URI extension 暴露必要子集。

## 5. 禁止的错误映射

- 禁止把 PanelTask 直接当作官方 A2A Task；
- 禁止把 SessionBinding 当作 AgentCard；
- 禁止把 WakeRequest 当作新的官方 Task；
- 禁止把 Message 文本当作 Artifact；
- 禁止使用 Provider session ID 作为公开 Agent 身份；
- 禁止因为字段名相似就声称规范兼容；
- 禁止把内部状态枚举原样暴露为官方 TaskState。

## 6. 未来 External A2A Adapter

```mermaid
flowchart LR
    ExternalClient[External A2A Client] --> ServerAdapter[A2A Server Adapter]
    ServerAdapter --> App[Agent Panel Application Services]
    App --> Control[Control Plane]
    Control --> ClientAdapter[A2A Client Adapter]
    ClientAdapter --> RemoteAgent[External A2A Agent]

    LocalAdapter[Local Session Adapter] --> Control
    Control --> LocalAdapter
```

### 6.1 Server Adapter

把 Agent Panel 的一个受控能力暴露为标准 Agent，而不是暴露整个内部数据库：

- 生成 AgentCard；
- 接受标准 Message；
- 创建内部 AgentRun；
- 映射 AgentRun 状态和 Artifact；
- 实现 Task 查询、取消和 streaming/push；
- 做认证与授权隔离。

### 6.2 Client Adapter

调用外部标准 Agent：

- 获取并缓存 AgentCard；
- 选择支持的 binding/version；
- 校验 skill、media type、streaming 和 extension；
- 将内部 AgentRun 映射为外部 Task；
- 持久化外部 task/context ID；
- 将状态、Message 和 Artifact 投影回内部 Event Ledger。

### 6.3 映射表

未来增加独立映射实体：

| 内部字段 | 外部字段 |
|---|---|
| AgentRun.id | external taskId |
| PanelTask.context_id | external contextId（若对方接受） |
| AgentRunMessage.id | messageId |
| Artifact.id | artifactId |
| SessionBinding/Adapter | AgentCard interface |

外部 ID 按 opaque string 处理，不依赖其格式。

## 7. 协议演进约束

- 内部 `contract_version` 与官方 `A2A-Version` 独立；
- Event `schema_version` 与 REST `/v1` 独立；
- 上游 A2A 升级不得自动改变内部状态机；
- 只有 External Adapter 宣称支持官方版本；
- 适配层必须通过官方 TCK 后才能标记兼容；
- 不支持的 required extension 或 media type 必须显式报错。

## 8. 安全借鉴

- 查询资源前先校验访问范围，避免泄露资源是否存在；
- 对 Part、Artifact、URL scheme、raw bytes 和请求复杂度设限；
- 外部连接使用 TLS 和明确认证方案；
- 凭据不进入 Message、Artifact、ContextSnapshot 或日志；
- AgentDescriptor 的 capability 声明不能替代运行时授权；
- push notification 若未来实现，必须验证目标、签名和重放。

## 9. 实现阶段

1. 当前：内部模型概念对齐；
2. 下一阶段：完成 Session Contract、AgentRun 和 Artifact；
3. 后续：实现只读 AgentCard/AgentDescriptor 转换实验；
4. 再后续：实现 A2A Client Adapter；
5. 最后：按需求实现受限 A2A Server，并通过官方兼容性测试。
