"""日志系统：console + 文件（每日滚动）+ JSON 格式。

详见 docs/DEPLOYMENT.md §10.2。
"""

from __future__ import annotations

import json
import logging
import logging.handlers
import sys
from collections import deque
from datetime import datetime

import structlog

from agent_panel.config import settings


class JsonFormatter(logging.Formatter):
    """单行 JSON formatter（适合日志聚合 / 解析）。"""

    def format(self, record: logging.LogRecord) -> str:
        log_data = {
            "ts": datetime.utcnow().isoformat() + "Z",
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        # 把 structlog 的 extra 字段加进来
        for key, value in record.__dict__.items():
            if key not in (
                "name",
                "msg",
                "args",
                "levelname",
                "levelno",
                "pathname",
                "filename",
                "module",
                "exc_info",
                "exc_text",
                "stack_info",
                "lineno",
                "funcName",
                "created",
                "msecs",
                "relativeCreated",
                "thread",
                "threadName",
                "processName",
                "process",
                "getMessage",
                "message",
                "asctime",
            ):
                log_data[key] = value
        if record.exc_info:
            log_data["exception"] = self.formatException(record.exc_info)
        return json.dumps(log_data, ensure_ascii=False, default=str)


def setup_logging() -> None:
    """初始化日志系统。启动时调用一次。"""
    log_dir = settings.log_dir
    log_dir.mkdir(parents=True, exist_ok=True)

    root = logging.getLogger()
    root.setLevel(getattr(logging, settings.log_level.upper()))

    # 清掉已有 handler（uvicorn + reload 会重复）
    for h in list(root.handlers):
        root.removeHandler(h)

    # --- Console handler (人类可读) ---
    console = logging.StreamHandler(sys.stdout)
    if settings.log_json:
        console.setFormatter(JsonFormatter())
    else:
        console.setFormatter(
            logging.Formatter(
                "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
                datefmt="%Y-%m-%d %H:%M:%S",
            )
        )
    root.addHandler(console)

    # --- File handler (每日滚动，JSON) ---
    log_file = log_dir / f"panel-{datetime.now().strftime('%Y-%m-%d')}.log"
    file_handler = logging.handlers.TimedRotatingFileHandler(
        log_file,
        when="midnight",
        interval=1,
        backupCount=14,  # 保留 14 天
        encoding="utf-8",
        utc=True,
    )
    file_handler.setFormatter(JsonFormatter())
    file_handler.suffix = "%Y-%m-%d.log"  # panel-2026-07-03.log 形式
    root.addHandler(file_handler)

    # --- structlog 配置（让业务代码用 structlog 写，自动转成 stdlib 日志）---
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.StackInfoRenderer(),
            structlog.dev.set_exc_info,
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.dev.ConsoleRenderer(colors=False)
            if not settings.log_json
            else structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(
            getattr(logging, settings.log_level.upper())
        ),
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )


def get_logger(name: str | None = None) -> structlog.stdlib.BoundLogger:
    """获取 logger，业务代码用这个。"""
    return structlog.get_logger(name)


# --- 日志读取工具（给前端 /api/logs 用） ---


def read_recent_logs(max_lines: int = 200) -> list[dict]:
    """Return the newest N entries across all rotated files in chronological order."""
    log_dir = settings.log_dir
    if not log_dir.exists():
        return []

    # Read oldest to newest into a bounded deque. Reading newest files first and
    # slicing the tail drops current logs when older files push them out.
    log_files = sorted(log_dir.glob("panel-*.log"))
    lines: deque[dict] = deque(maxlen=max_lines)
    for log_file in log_files:
        try:
            with log_file.open("r", encoding="utf-8") as handle:
                for raw in handle:
                    raw = raw.strip()
                    if not raw:
                        continue
                    try:
                        lines.append(json.loads(raw))
                    except json.JSONDecodeError:
                        lines.append({"ts": "", "level": "INFO", "logger": "raw", "msg": raw})
        except OSError:
            continue
    return list(lines)


def list_log_files() -> list[dict]:
    """列出所有日志文件。"""
    log_dir = settings.log_dir
    if not log_dir.exists():
        return []
    files = []
    for lf in sorted(log_dir.glob("panel-*.log"), reverse=True):
        try:
            stat = lf.stat()
            files.append(
                {
                    "name": lf.name,
                    "size_bytes": stat.st_size,
                    "modified_at": datetime.fromtimestamp(stat.st_mtime).isoformat() + "Z",
                }
            )
        except Exception:
            continue
    return files
