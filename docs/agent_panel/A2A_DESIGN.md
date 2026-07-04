# Agent Panel A2A 设计文档

> 状态：目标态设计（v1.1）

本套文档定义 Agent Panel 从人工 `@mention` 路由迁移到可恢复、可审计的本地 Agent Control Plane 后的目标架构。

内部 Session Contract 借鉴 Linux Foundation A2A 1.0 的概念，但不声明官方 wire-level compatibility。

## 阅读顺序

1. [Control Plane 架构设计](./A2A_ARCHITECTURE.md)  
   系统边界、组件、AgentRun 生命周期、信息流、调度和可靠性。
2. [数据与状态模型](./A2A_DATA_MODEL.md)  
   PanelTask、WorkItem、AgentRun、Message/Part、Artifact、SessionBinding 和 Outbox。
3. [Session Contract、REST 与 WebSocket](./A2A_API.md)  
   内部输入输出契约、多轮交互、用户控制、实时通知和恢复接口。
4. [Linux Foundation A2A 1.0 对齐说明](./LF_A2A_ALIGNMENT.md)  
   概念映射、有意不兼容项和未来标准 Adapter 边界。

## 文档优先级

- 当前代码行为：以代码和 `docs/` 下 v0.3 文档为准；
- Control Plane 目标态：以本目录四份文档为准；
- 官方 A2A 行为：以上游正式规范为准；
- 发生冲突时，不得用内部设计覆盖官方协议语义，也不得用官方 A2A 删除内部可靠调度机制。

## 维护规则

- 术语或状态变更必须同步更新架构、模型、接口和对齐文档；
- Mermaid 是图形事实来源，不维护重复 ASCII 图；
- JSON 示例必须通过相同 Schema；
- 只有 External A2A Adapter 可以声明官方协议兼容；
- 任何兼容声明都必须注明规范版本和测试依据。

## 与旧文档的关系

现有 [REQUIREMENTS.md](../REQUIREMENTS.md)、[ARCHITECTURE.md](../ARCHITECTURE.md)、[DATA_MODEL.md](../DATA_MODEL.md) 和 [API.md](../API.md) 描述 v0.3 实现，仅用于解释迁移前现状。
