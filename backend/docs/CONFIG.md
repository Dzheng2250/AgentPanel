# Configuration (Settings + env + CORS)

> 用户面向的部署文档见 [`../../docs/DEPLOYMENT.md`](../../docs/DEPLOYMENT.md)。
> 本文聚焦**配置层**：所有 env 字段、默认值、`.env` 模板、CORS 策略。

## 1. Settings 字段清单

[backend/src/agent_panel/config.py](../src/agent_panel/config.py) 用 `pydantic-settings`：

```python
class Settings(BaseSettings):
    # 数据目录
    agent_panel_data_dir: Path = BACKEND_ROOT / "data"

    # 服务
    host: str = "127.0.0.1"
    port: int = 8765

    # 日志
    log_level: str = "INFO"
    log_json: bool = False

    # 协作默认
    default_quorum: int = 2
    default_reviewer_timeout_minutes: int = 30
    default_auto_approve_on_timeout: bool = False
    daily_cost_budget_usd: float = 5.0

    # Writer Lock
    lock_ttl_seconds: int = 300
    heartbeat_interval_seconds: int = 30

    # Watchdog
    watchdog_interval_seconds: int = 60

    # CORS
    cors_origins: list[str] = ["http://localhost:5173"]
```

`db_path` = `data_dir / "panel.db"`，`log_dir` = `data_dir / "logs"`。

## 2. `.env.example` 模板

```ini
# backend/.env.example — committed，不含真值

# 数据目录（绝对或相对 backend/）
# 留空时使用 backend/data；相对覆盖值也按 backend/ 解析
# AGENT_PANEL_DATA_DIR=./data

# 服务
HOST=127.0.0.1
PORT=8765

# 日志
LOG_LEVEL=INFO
LOG_JSON=false

# 协作
DEFAULT_QUORUM=2
DEFAULT_REVIEWER_TIMEOUT_MINUTES=30
DEFAULT_AUTO_APPROVE_ON_TIMEOUT=false
DAILY_COST_BUDGET_USD=5.0

# Writer Lock
LOCK_TTL_SECONDS=300
HEARTBEAT_INTERVAL_SECONDS=30

# Watchdog
WATCHDOG_INTERVAL_SECONDS=60

# CORS
CORS_ORIGINS=["http://localhost:5173"]
```

## 3. 加载顺序

```
1. defaults (from Settings class)
2. `backend/.env` file (if exists) — case-insensitive，启动 CWD 无关
3. process env vars (override .env)
```

读 config 的代码：

```python
from agent_panel.config import settings

print(settings.db_path)        # <repo>/backend/data/panel.db
print(settings.log_dir)        # <repo>/backend/data/logs
```

→ **不要** 在代码里 `os.getenv("FOO")` — 绕过 Settings，破坏单点配置。

## 4. CORS

`main.py:130-137` 加默认 origin：

```python
allow_origins=settings.cors_origins + [
    "http://localhost:5173", "http://127.0.0.1:5173",
    "tauri://localhost", "http://tauri.localhost",
]
```

→ **不要** `allow_origins=["*"]`（即使 dev）— 浏览器对 credentials 不允许 `*`。

新加 origin：

```ini
# .env
CORS_ORIGINS=["http://localhost:5173", "https://my-tauri-app.com"]
```

## 5. 启动前 checklist

- [ ] `data/` 目录可写（backend 启动时 `settings.ensure_dirs()` 会 mkdir）
- [ ] `claude` CLI 在 PATH（v0.4 ClaudeCodeProvider 用 `shutil.which("claude")` 间接依赖）
- [ ] 端口 `8765` 没被占
- [ ] 若用真 Claude：环境 `ANTHROPIC_*` 配置齐全
- [ ] SQLite WAL 模式自动启用（`db/session.py`），不需要手动开

## 6. 加新配置字段 checklist

1. 在 `Settings` 加字段（带合理默认值）
2. 在 `.env.example` 加一行（dummy 值）
3. 在 [本文件 §1] 更新字段表
4. 若有运行时副作用（如 `data_dir` 触发 mkdir），确保 `ensure_dirs` 覆盖

## 7. 不要做的事

| ❌ | 后果 |
|---|------|
| `os.environ.get("FOO")` 散在代码里 | 绕过 Settings，配置不集中 |
| 把真 API key 写进 `.env.example` | 进 git = 泄漏 |
| `cors_origins = ["*"]` + `allow_credentials=True` | 浏览器拒绝 + 安全问题 |
| 改默认值不更新文档 / `.env.example` | 用户翻车 |
| 在 `Settings.__init__` 里做副作用（读盘 / 网络） | 导入即卡 |
