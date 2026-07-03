# 部署与环境配置

> 本文档是产品运行的完整环境需求、配置、部署指南
>
> 配合 [README.md](../README.md) 的 quick start 使用
>
> 详细架构见 [ARCHITECTURE.md](./ARCHITECTURE.md)

## 1. 系统要求

### 1.1 操作系统

| OS | 状态 | 备注 |
|---|---|---|
| **Windows 10/11** | ✅ 主测 | Claude Code CLI 装在 WSL 或原生 Windows |
| **macOS 12+** | ✅ | Apple Silicon / Intel 都支持 |
| **Linux (Ubuntu 20.04+)** | ✅ | 推荐生产用 |

### 1.2 硬件最低配置

| 资源 | 最低 | 推荐 |
|---|---|---|
| CPU | 2 核 | 4+ 核（多 agent 并行） |
| 内存 | 4 GB | 8+ GB |
| 磁盘 | 2 GB（不含工作项目） | SSD 10+ GB |
| 网络 | 稳定 | 调用 LLM endpoint |

### 1.3 软件依赖

| 软件 | 最低版本 | 用途 | 验证 |
|---|---|---|---|
| **Python** | 3.11+ | 后端运行时 | `python --version` |
| **uv** | 0.11+ | Python 包管理（比 pip 快 10-100x） | `uv --version` |
| **Node.js** | 18+ | 前端构建 | `node --version` |
| **npm** 或 **pnpm** | npm 9+ / pnpm 8+ | 前端包管理 | `pnpm --version` |
| **Claude Code CLI** | 最新版 | Agent runtime | `claude --version` |
| **Git** | 2.30+ | Workspace 版本管理 | `git --version` |
| **SQLite** | 3.40+ | 后端数据库（Python 自带 aiosqlite） | 内置 |

### 1.4 Claude Code CLI 安装

```bash
# macOS / Linux / WSL
curl -fsSL https://claude.ai/install.sh | sh

# Windows (PowerShell)
irm https://claude.ai/install.ps1 | iex

# 验证
claude --version
# 应该显示 2.0+

# 登录（OAuth）
claude login
```

如果用第三方 endpoint（如 MiniMax），在 `~/.claude/settings.json` 里配置：
```json
{
  "env": {
    "ANTHROPIC_BASE_URL": "https://api.your-provider.com/anthropic",
    "ANTHROPIC_AUTH_TOKEN": "your-token-here"
  }
}
```

---

## 2. 网络与端口

### 2.1 默认端口

| 服务 | 端口 | 占用者 | 可改？ |
|---|---|---|---|
| **后端 REST + WS** | `8765` | Agent Panel backend | ✅ `PORT` env |
| **前端 dev server** | `5173` | Vite | ✅ `vite.config.ts` |
| **前端 prod** | 任意（自起 HTTP server） | 用户自配 | ✅ |

> ⚠️ **不要用 8000** — 跟 macOS AirPlay Receiver 冲突。
> 详见 [`backend/src/agent_panel/config.py`](../backend/src/agent_panel/config.py) 注释。

### 2.2 防火墙

- **后端 (8765)**：默认只监听 `127.0.0.1`（loopback），不暴露给局域网
- **前端 (5173)**：开发时通常也只 loopback
- **Tauri 模式**：用 `tauri://localhost`，**不需要**开放端口

### 2.3 出站网络

后端需要出站到 LLM endpoint：

| Endpoint | URL |
|---|---|
| Anthropic 官方 | `https://api.anthropic.com` |
| MiniMax | `https://api.minimaxi.com/anthropic` |
| 其他代理 | 自配 |

确保防火墙放行。

---

## 3. 环境变量

### 3.1 后端（[`backend/.env.example`](../backend/.env.example)）

复制 `backend/.env.example` → `backend/.env`，按需修改：

| 变量 | 默认 | 说明 |
|---|---|---|
| `AGENT_PANEL_DATA_DIR` | `./data` | SQLite + 日志目录 |
| `HOST` | `127.0.0.1` | 后端绑定地址 |
| `PORT` | `8765` | 后端端口 |
| `LOG_LEVEL` | `INFO` | DEBUG / INFO / WARNING / ERROR |
| `LOG_JSON` | `false` | 是否输出 JSON 格式日志 |
| `DEFAULT_QUORUM` | `2` | 投票多数同意阈值 |
| `DEFAULT_REVIEWER_TIMEOUT_MINUTES` | `30` | reviewer 超时 |
| `DEFAULT_AUTO_APPROVE_ON_TIMEOUT` | `false` | 超时是否自动通过 |
| `DAILY_COST_BUDGET_USD` | `5.0` | 当日成本上限（提示用） |
| `LOCK_TTL_SECONDS` | `300` | writer lock 过期时间 |
| `HEARTBEAT_INTERVAL_SECONDS` | `30` | writer 心跳间隔 |
| `WATCHDOG_INTERVAL_SECONDS` | `60` | watchdog 检查间隔 |
| `CLAUDE_EXE_WARN_THRESHOLD` | `4` | claude.exe 数量告警阈值 |
| `CORS_ORIGINS` | `["http://localhost:5173"]` | CORS 白名单（JSON 数组字符串） |

**优先级**：env 变量 > `.env` 文件 > 代码默认值。

### 3.2 Claude SDK 环境变量（`~/.claude/settings.json`）

```json
{
  "env": {
    "ANTHROPIC_BASE_URL": "https://api.anthropic.com",
    "ANTHROPIC_AUTH_TOKEN": "sk-ant-..."
  }
}
```

或用 `ANTHROPIC_API_KEY` 替代 `ANTHROPIC_AUTH_TOKEN`（两者等价）。

### 3.3 前端

| 变量 | 用途 |
|---|---|
| `VITE_API_BASE` | 覆盖 API base URL（默认 `/api`，走 Vite 代理） |
| `VITE_WS_URL` | 覆盖 WebSocket URL（默认 `ws://<host>/ws`） |

---

## 4. 文件路径

### 4.1 项目目录

```
~/.agent-panel/                  # 默认（可改 AGENT_PANEL_DATA_DIR）
├── panel.db                     # SQLite 主数据库
├── panel.db-wal                 # WAL 模式附加文件
├── panel.db-shm                 # shared memory
├── logs/
│   └── panel-2026-07-03.log
└── .git/                        # 项目本身的 git（不是 workspace 的）
```

### 4.2 Claude Code session 文件

```
~/.claude/
├── settings.json                # 全局配置
├── projects/                    # session 存储（按 cwd hash 分目录）
│   └── d--Desktop-logo-github-myprojects-EditBoard/
│       └── <session-id>.jsonl
├── plugins/                     # Claude Code 插件
└── daemon/                      # Claude Code 后台进程
```

**关键认知**：session 是**按 cwd 划分的**。切到新 workspace = 切到新 session 域。详见 [PITFALLS.md A3](./PITFALLS.md#-a3-session-是按-cwd-划分的)。

### 4.3 Workspace 目录（用户指定）

用户给的任务工作路径，比如 `D:\my-project`。Agent 在此目录下：

- 读 / 写文件
- 跑 Bash 命令
- 用 `git init` 初始化（如需）
- 用 `git commit` 记录改动（**作者 = agent 名字 + 角色**）

---

## 5. 本地开发部署

### 5.1 首次安装

```bash
# 1. 克隆 / 进入项目目录
cd D:\Desktop_logo\github\myprojects\EditBoard

# 2. 后端
cd backend
uv sync                             # 安装 Python 依赖
cp .env.example .env                 # 可选：改配置

# 3. 前端
cd ../frontend
pnpm install                         # 或 npm install
```

### 5.2 日常启动

```bash
# 终端 1：后端
cd backend
uv run python -m agent_panel.main
# → http://127.0.0.1:8765
# → API docs: http://127.0.0.1:8765/docs

# 终端 2：前端
cd frontend
pnpm dev
# → http://localhost:5173

# 终端 3（可选）：CLI demo
cd backend
uv run python -m agent_panel.scripts.run_mvp \
    --workspace "D:\my-project" \
    --task "在 D:\my-project 创建一个 hello.py" \
    --backend-port 8765
```

### 5.3 健康检查

```bash
# 后端
curl http://127.0.0.1:8765/api/health
# {"status":"ok","version":"0.1.0","writer_lock_held":false,...}

# 前端
# 浏览器打开 http://localhost:5173
# 应该看到 Dashboard 空状态
```

---

## 6. 生产部署

### 6.1 后端（systemd service）

```ini
# /etc/systemd/system/agent-panel.service
[Unit]
Description=Agent Panel Backend
After=network.target

[Service]
Type=simple
User=agent-panel
WorkingDirectory=/opt/agent-panel/backend
Environment="PATH=/opt/agent-panel/backend/.venv/bin:/usr/bin"
EnvironmentFile=/opt/agent-panel/backend/.env
ExecStart=/opt/agent-panel/backend/.venv/bin/python -m agent_panel.main
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now agent-panel
sudo systemctl status agent-panel
```

### 6.2 前端（nginx 反代）

```nginx
# /etc/nginx/sites-available/agent-panel
server {
    listen 80;
    server_name agent-panel.local;
    root /opt/agent-panel/frontend/dist;
    index index.html;

    # SPA fallback
    location / {
        try_files $uri $uri/ /index.html;
    }

    # 反代后端
    location /api/ {
        proxy_pass http://127.0.0.1:8765/api/;
        proxy_set_header Host $host;
    }
    location /ws {
        proxy_pass http://127.0.0.1:8765/ws;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
    }
}
```

```bash
sudo ln -s /etc/nginx/sites-available/agent-panel /etc/nginx/sites-enabled/
sudo nginx -t && sudo systemctl reload nginx
```

### 6.3 数据备份

```bash
# SQLite 在线备份（不锁表）
sqlite3 /opt/agent-panel/backend/src/data/panel.db \
    ".backup '/backup/panel-$(date +%Y%m%d).db'"

# 或用 Python
python -c "
import shutil, datetime
src = '/opt/agent-panel/backend/src/data/panel.db'
dst = f'/backup/panel-{datetime.date.today()}.db'
shutil.copy2(src, dst)
"
```

**建议**：cron 每天备份，保留 7 天。

```bash
# /etc/cron.daily/agent-panel-backup
sqlite3 /opt/agent-panel/backend/src/data/panel.db \
    ".backup '/backup/panel-$(date +\%Y\%m\%d).db'"
find /backup -name 'panel-*.db' -mtime +7 -delete
```

---

## 7. Tauri 桌面打包（v0.2+，未实现）

```bash
# 1. 安装 Tauri
cd frontend
pnpm install -D @tauri-apps/cli @tauri-apps/api
pnpm tauri init

# 2. 配置 tauri.conf.json
# - productName: "Agent Panel"
# - beforeDevCommand: "pnpm dev"
# - beforeBuildCommand: "pnpm build"
# - mainBinaryName: "agent-panel"

# 3. 打包
pnpm tauri build
# → frontend/src-tauri/target/release/agent-panel.exe
```

**优势**：
- 单个 .exe 安装包
- 不需要用户装 Python / Node
- 后端作为子进程自动启动
- Tauri 协议 `tauri://localhost` 避免 CORS

---

## 8. 平台特定说明

### 8.1 Windows

```powershell
# PowerShell 推荐
$env:PYTHONIOENCODING = "utf-8"   # 避免 Windows GBK 编码问题

# 杀残留 claude.exe
taskkill /F /IM claude.exe /T

# 路径用 \\ 或 /
# 都行，但 Python 推荐 pathlib
```

**已知坑**：
- Windows console 默认 GBK 编码 → emoji / 中文会爆
- → `PYTHONIOENCODING=utf-8`
- 详见 [PITFALLS.md J 系列](./PITFALLS.md)

### 8.2 macOS

```bash
# Xcode Command Line Tools（部分依赖需要）
xcode-select --install

# 如果 8000 被占（AirPlay）
sudo lsof -i :8000

# 杀残留
pkill -f claude
```

### 8.3 Linux

```bash
# 装 build tools（uv 需要）
sudo apt install build-essential python3-dev

# 如果用 sandbox（Linux 专属）
sudo apt install bubblewrap socat
```

---

## 9. 安全建议

### 9.1 默认（个人本地用）

- 后端只监听 `127.0.0.1`
- 不需要 auth（单机单用户）
- API base + token 都在本地

### 9.2 团队 / 远程访问

**当前 MVP 不支持**，要加：
- JWT bearer token（FastAPI Depends）
- 限制允许的 origin（CORS）
- HTTPS（nginx + certbot）
- 速率限制（slowapi）
- 审计日志全开

### 9.3 Workspace 安全

- Agent 持有写权限 → workspace 目录别放生产密钥
- 建议每个 task 用专用 workspace（git worktree）
- Hook 提醒 commit 时不要 commit 真密钥

---

## 10. 监控与日志

### 10.1 健康检查端点

```bash
curl http://127.0.0.1:8765/api/health | jq
```

返回：
```json
{
  "status": "ok",
  "version": "0.1.0",
  "writer_lock_held": false,
  "active_agents": 4,
  "available_backends": ["claude-code", "codex", "opencode"],
  "claude_exe_count": 4,
  "total_cost_usd": 0.1234
}
```

**告警阈值**（`CLAUDE_EXE_WARN_THRESHOLD=4`）：
- `claude_exe_count > 4` → 进程泄漏
- `writer_lock_held=true` 持续 > 5min → 卡死
- `total_cost_usd > DAILY_COST_BUDGET_USD` → 超预算

### 10.2 日志位置

```
~/.agent-panel/logs/panel-YYYY-MM-DD.log
```

日志格式：JSON（`LOG_JSON=true`）或文本（默认）。

### 10.3 关键事件

`events` 表是 append-only 审计日志，包含：
- `message.created` / `commit.created` / `decision.recorded`
- `quorum.reached` / `wi.status_changed` / `lock.acquired`
- `agent.crashed` / `session.crashed`

可以用 SQL 检索历史：
```sql
SELECT * FROM events
WHERE type = 'agent.crashed'
  AND ts > datetime('now', '-7 days');
```

---

## 11. 故障排查

### 11.1 后端起不来

```bash
# 1. 检查端口
lsof -i :8765        # macOS / Linux
netstat -an | grep 8765   # Windows

# 2. 看 stderr
uv run python -m agent_panel.main 2>&1 | head -50

# 3. 常见原因
# - Python 3.11+ 没装
# - uv sync 没跑
# - .env 文件格式错
# - 8765 端口被占
```

### 11.2 claude.exe 泄漏

```bash
# Windows
tasklist | grep claude.exe
taskkill /F /IM claude.exe /T

# macOS / Linux
pgrep -f claude | xargs kill -9
```

详细：见 [PITFALLS.md A1](./PITFALLS.md#-a1-cli-子进程会泄漏必须干净退出)

### 11.3 Session ID already in use

```bash
# 等 CLI 自然死亡后重试
# 或清空对应 session
rm -rf ~/.claude/projects/<project-hash>/<session-id>.jsonl
```

### 11.4 SQLite 锁等待

日志里看到 `database is locked`：
```bash
# 检查是否有遗留的连接
lsof backend/src/data/panel.db    # macOS / Linux
# 或
ps aux | grep -i "panel.db"
```

### 11.5 前端 WS 连不上

1. 打开浏览器 DevTools → Network → WS
2. 看 `/ws` 连接是否建立
3. 后端 `LOG_LEVEL=DEBUG` 重启，看连接日志
4. 检查 Vite proxy 配置（`frontend/vite.config.ts`）

---

## 12. 升级与迁移

### 12.1 升级

```bash
# 1. 拉新代码
git pull

# 2. 装新依赖
cd backend && uv sync
cd ../frontend && pnpm install

# 3. 跑 DB migration（v0.1 还没做 alembic，目前是 Base.metadata.create_all）
# W2+ 会加 alembic

# 4. 重启
sudo systemctl restart agent-panel
```

### 12.2 备份 / 恢复

```bash
# 备份
cp backend/src/data/panel.db backup-$(date +%Y%m%d).db
cp -r backend/src/data/panel.db-* backup/

# 恢复
cp backup-20260703.db backend/src/data/panel.db
sudo systemctl restart agent-panel
```

### 12.3 重置（清空所有数据）

```bash
# ⚠️ 危险操作：会删除所有 task / message / agent 配置
systemctl stop agent-panel
rm -f backend/src/data/panel.db*
# 首次启动会重新 seed 12 个预定义 agent
systemctl start agent-panel
```

---

## 附录 A：目录速查

```
agent-panel/
├── README.md
├── docs/
│   ├── ARCHITECTURE.md       架构
│   ├── PROMPT_FRAMEWORK.md   角色 + 模板
│   ├── DATA_MODEL.md         DB schema
│   ├── API.md                 REST + WS 契约
│   ├── DEPLOYMENT.md          ← 本文件
│   ├── PITFALLS.md            踩坑清单
│   ├── ROADMAP.md             路线图
│   └── USER_TEST_REPORTS/
│
├── backend/                    FastAPI 后端
│   ├── .env.example
│   ├── pyproject.toml
│   └── src/agent_panel/
│
├── frontend/                   React + Vite
│   ├── package.json
│   ├── vite.config.ts
│   └── src/
│
└── claude_sdk_docs/            Claude Agent SDK 官方文档（vendored）
```

## 附录 B：检查清单（部署前）

- [ ] Python 3.11+ 安装
- [ ] uv 安装（`uv --version`）
- [ ] Node.js 18+ 安装
- [ ] pnpm / npm 安装
- [ ] Claude Code CLI 安装（`claude --version`）
- [ ] Claude Code 登录（`claude login` 或 `~/.claude/settings.json` 配 token）
- [ ] 端口 8765 / 5173 未被占
- [ ] 8765（后端）能出站到 LLM endpoint
- [ ] `backend/.env` 创建（从 .env.example 复制）
- [ ] `uv sync` 装后端依赖
- [ ] `pnpm install` 装前端依赖
- [ ] `curl /api/health` 返回 ok
- [ ] 浏览器打开 5173 看到 Dashboard

---

## 附录 C：常用命令速查

```bash
# 后端
cd backend
uv sync                                                # 装依赖
uv run python -m agent_panel.main                      # 启动
uv run python -m agent_panel.scripts.run_mvp --help    # CLI demo 帮助
uv run pytest                                          # 跑测试
uv run ruff check src/                                 # lint

# 前端
cd frontend
pnpm dev                                                # dev server
pnpm build                                              # 生产 build
pnpm preview                                            # 预览 prod build
npx tsc --noEmit                                        # 类型检查

# 数据库
sqlite3 backend/src/data/panel.db                       # CLI 客户端
sqlite3 backend/src/data/panel.db ".schema"             # 看 schema
sqlite3 backend/src/data/panel.db "SELECT * FROM events LIMIT 5"  # 查事件

# 调试
tasklist | grep claude.exe                               # Windows 看 claude 进程
lsof -i :8765                                           # 看端口占用
tail -f ~/.agent-panel/logs/panel-*.log                 # 跟日志

# Git
git log --oneline | head -20                            # 看历史
git tag                                                 # 看版本
git checkout v0.1                                      # 切到 v0.1
```