"""全局配置（pydantic-settings）。"""

from __future__ import annotations

from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# 锚到 backend/ 根（而不是 CWD），无论从哪里启动 daemon，
# DB / 日志都落在 backend/data/ 下。.env 可以覆盖。
_BACKEND_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """从环境变量 / .env 加载。"""

    model_config = SettingsConfigDict(
        env_file=_BACKEND_ROOT / ".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    agent_panel_data_dir: Path = _BACKEND_ROOT / "data"

    # 服务
    host: str = "127.0.0.1"
    port: int = 8765   # 避开常见端口冲突（8000 容易被占）

    # 日志
    log_level: str = "INFO"
    log_json: bool = False

    # 默认协作配置
    default_quorum: int = 2
    default_reviewer_timeout_minutes: int = 30
    default_auto_approve_on_timeout: bool = False
    daily_cost_budget_usd: float = 5.0

    # Writer Lock
    lock_ttl_seconds: int = 300
    heartbeat_interval_seconds: int = 30

    # Watchdog
    watchdog_interval_seconds: int = 60
    claude_exe_warn_threshold: int = 4

    # CORS
    cors_origins: list[str] = ["http://localhost:5173"]

    @field_validator("agent_panel_data_dir", mode="after")
    @classmethod
    def resolve_data_dir(cls, value: Path) -> Path:
        """Resolve relative overrides against backend/, independent of process CWD."""
        return value if value.is_absolute() else (_BACKEND_ROOT / value).resolve()

    @property
    def db_path(self) -> Path:
        return self.agent_panel_data_dir / "panel.db"

    @property
    def log_dir(self) -> Path:
        return self.agent_panel_data_dir / "logs"

    def ensure_dirs(self) -> None:
        self.agent_panel_data_dir.mkdir(parents=True, exist_ok=True)
        self.log_dir.mkdir(parents=True, exist_ok=True)


settings = Settings()
settings.ensure_dirs()
