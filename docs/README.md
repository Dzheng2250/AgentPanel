# 文档索引

> **当前实现与开发交接请先读：[PROJECT_HANDOFF.md](./PROJECT_HANDOFF.md)。**
> 它明确区分已实现能力、兼容代码、历史设计和未来计划。
>
> 仓库根目录 [README.md](../README.md) 仍包含部分早期 Writer/Reviewer/WorkItem
> 编排描述，仅适合作为产品与启动入口。

## 核心文档（按"先读哪个"排序）

1. **[PROJECT_HANDOFF.md](./PROJECT_HANDOFF.md)** — 当前实现总览、运行链路、代码地图、交接清单
2. **[agent_panel/A2A_ARCHITECTURE.md](./agent_panel/A2A_ARCHITECTURE.md)** — 当前 A2A 架构专项说明
3. **[agent_panel/A2A_API.md](./agent_panel/A2A_API.md)** — Control Plane 接口与协议
4. **[agent_panel/A2A_DATA_MODEL.md](./agent_panel/A2A_DATA_MODEL.md)** — Control Plane 数据模型
5. **[REQUIREMENTS.md](./REQUIREMENTS.md)** — 产品范围与早期需求依据
6. **[PROMPT_FRAMEWORK.md](./PROMPT_FRAMEWORK.md)** — 角色定义与模板背景

ARCHITECTURE.md、DATA_MODEL.md、API.md 主要描述早期直接编排模型；阅读前应先用
PROJECT_HANDOFF.md 判断内容是否仍适用。

## 运维文档

- **[DEPLOYMENT.md](./DEPLOYMENT.md)** — 部署、环境变量、平台说明、故障排查

## 参考文档

- **[PITFALLS.md](./PITFALLS.md)** — 踩坑清单（SDK、多 agent、Web、本地、用户视角测试）
- **[ROADMAP.md](./ROADMAP.md)** — 28 个 milestone 路线图 + 验收标准

## 测试报告

- **[USER_TEST_REPORTS/M26-full-e2e.md](./USER_TEST_REPORTS/M26-full-e2e.md)** — 端到端用户视角测试报告

## 第三方文档（vendored）

- **[../claude_sdk_docs/](../claude_sdk_docs/)** — Claude Agent SDK 官方文档（python_sdk.md / typescript_sdk.md / overview.md）
