# Agent Panel — Backend

FastAPI 后端。Python 要求见 `pyproject.toml`，依赖和虚拟环境由 `uv` 管理。

## 快速开始

以下命令都从 `backend/` 目录执行：

```powershell
cd backend
uv sync
Copy-Item .env.example .env   # 可选；默认配置即可启动

# 可选：单独初始化数据库并写入默认角色/组
uv run python -m agent_panel.cli init

# 启动服务；即使没有先执行 init，也会自动建表并 seed
uv run python -m agent_panel.main
```

服务地址：

- API：`http://127.0.0.1:8765`
- OpenAPI：`http://127.0.0.1:8765/docs`
- SQLite：默认写入 `backend/data/panel.db`
- 日志：默认写入 `backend/data/logs/`

macOS/Linux 复制配置可使用 `cp .env.example .env`。

## 数据库初始化

推荐使用显式命令验证新环境：

```powershell
uv run python -m agent_panel.cli init
```

该命令会：

1. 创建数据目录；
2. 使用 SQLAlchemy `create_all()` 幂等创建全部业务表和 Control Plane 表；
3. 幂等写入默认 profiles、groups 和 memberships；
4. 输出实际数据库路径和 seed 数量。

如只需建表：

```powershell
uv run python -m agent_panel.cli init --no-seed
```

也可以直接启动后端，应用 lifespan 会执行相同的建表和 seed 流程。项目目前没有 Alembic；`create_all()` 只会创建缺失表，不是完整的历史 schema 迁移器。

需要使用其他数据目录时，在 `backend/.env` 中设置绝对路径或相对于 `backend/` 的路径：

```ini
AGENT_PANEL_DATA_DIR=D:/agent-panel-data
```

## 开发检查

```powershell
uv run ruff check src/ tests/
uv run mypy src/
uv run pytest
```

Provider、Control Plane 和 API 的详细设计见 [`../docs/agent_panel/`](../docs/agent_panel/)；后端内部文档索引见 [`docs/README.md`](docs/README.md)。
