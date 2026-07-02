# Agent Panel — Backend

FastAPI 后端，参考 [`../docs/ARCHITECTURE.md`](../docs/ARCHITECTURE.md)。

## 快速开始

```bash
# 安装依赖（需要 uv >= 0.11）
uv sync

# 复制环境变量
cp .env.example .env

# 初始化数据库 + seed agent profiles
uv run python -m agent_panel.cli init

# 启动服务
uv run python -m agent_panel.main
# → http://127.0.0.1:8000
```

## 开发

```bash
# Lint
uv run ruff check src/

# 类型检查
uv run mypy src/

# 测试（单元测试 + 用户视角）
uv run pytest tests/
uv run python scripts/run_mvp.py --task "..."
```

## 目录

```
src/agent_panel/
├── api/           FastAPI 路由
├── core/          基础设施（lock, event_bus, ws_hub）
├── agents/        Agent 实现（coordinator / writer / reviewer / architect）
├── backends/      AgentBackend 抽象 + Claude Code / Codex / OpenCode
├── prompts/       Prompt 模板加载 + seed
├── orchestration/ 状态机、消息路由、投票汇总
├── git_ops/       Git 集成（identity / commit / hooks）
├── db/            SQLAlchemy 模型 + repo
└── prompts/templates/  Markdown 模板（roles / stages / triggers / outputs）
```

详见 [ARCHITECTURE.md §10](../docs/ARCHITECTURE.md#10-模块划分)。