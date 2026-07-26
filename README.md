# Agent Panel

> 多本地 Agent 协作面板 · 单机 · 本地优先

> 当前实现已切换为 Coordinator 中心路由式 A2A Control Plane。完整的现状说明、代码地图、
> 能力边界与开发交接请阅读 [项目总览与交接手册](docs/PROJECT_HANDOFF.md)。

打开浏览器 → 选工作路径 → 跟多个 Claude Code agent 群聊对齐需求 → 协作完成复杂任务。

**架构特点**：
- 一个 Coordinator（永远在线）
- 多个 Writer（独占写权限，互斥锁）
- 多个 Reviewer（独立视角，可 veto）
- 用户作为一等 agent 任意阶段可插话
- 多 SDK 兼容（当前 Claude Code，预留 Codex / OpenCode）
- 完整的 git 集成（每个 agent 自己的 author 身份）

---

## 快速开始

### 1. 启动后端

```bash
cd backend
uv sync                                 # 安装依赖（需要 uv >= 0.11）
cp .env.example .env                     # 可选：改配置
uv run python -m agent_panel.main       # 启动
# → http://127.0.0.1:8765
# → API docs: http://127.0.0.1:8765/docs
```

启动时会自动：
- 创建 SQLite 数据库（`backend/data/panel.db`，WAL 模式）
- 幂等 Seed 默认 agent profiles、groups 和 memberships
- 启动 Coordinator（用本地 Claude Code CLI）

需要在启动服务前单独验证数据库初始化时，可执行：

```bash
cd backend
uv run python -m agent_panel.cli init
```

### 2. 启动前端

```bash
cd frontend
npm install
npm run dev
# → http://localhost:5173
```

打开浏览器就能看到面板。

### 3. CLI 跑通一个 demo

```bash
cd backend
uv run python -m agent_panel.scripts.run_mvp \
    --workspace "D:\\my-project" \
    --task "在 D:\\my-project 创建一个 hello.py 文件" \
    --backend-port 8765
```

## 目录结构

```
.
├── docs/                       # 设计文档
│   ├── ARCHITECTURE.md
│   ├── DATA_MODEL.md
│   ├── API.md
│   ├── PROMPT_FRAMEWORK.md   # 角色 + 模板协议
│   ├── PITFALLS.md
│   ├── ROADMAP.md
│   └── USER_TEST_REPORTS/
│
├── backend/                    # FastAPI 后端
│   ├── pyproject.toml
│   ├── README.md
│   ├── src/agent_panel/
│   │   ├── main.py            # FastAPI app
│   │   ├── config.py
│   │   ├── api/               # REST + WS 路由
│   │   ├── core/              # WriterLock, WSHub
│   │   ├── agents/            # Coordinator / Writer / Reviewer / Architect
│   │   ├── backends/          # ClaudeCode + Codex/OpenCode stub
│   │   ├── prompts/           # 模板加载 + 12 角色 + 5 阶段 + 5 触发器
│   │   ├── orchestration/     # Router + Quorum + Loop
│   │   ├── db/                # Models + WAL session + Repos
│   │   └── scripts/           # CLI demo
│   └── data/                  # SQLite（gitignored）
│
├── frontend/                   # React + Vite 前端
│   ├── package.json
│   ├── vite.config.ts
│   ├── tailwind.config.js
│   ├── src/
│   │   ├── App.tsx
│   │   ├── main.tsx
│   │   ├── pages/
│   │   │   ├── Dashboard.tsx
│   │   │   ├── TaskDetail.tsx
│   │   │   └── GroupManager.tsx
│   │   ├── components/
│   │   ├── stores/            # Zustand
│   │   ├── hooks/
│   │   ├── lib/               # API + WS clients
│   │   └── styles/
│   └── public/
│
└── claude_sdk_docs/            # Claude Agent SDK 官方文档（vendored）
```

## 核心使用流程

### 创建一个任务

1. 打开 http://localhost:5173
2. 点 "+ 新建任务"
3. 填：标题 / 描述 / **工作路径（绝对路径）** / 组（默认 `software-dev`）
4. 提交 → coordinator 自动启动 aligning 阶段，发起开场问询

### 跟 agent 协作

1. 在任务详情页看时间线
2. Coordinator 会问需求细节，你回复
3. Architect 拆出 work items
4. Writer 抢锁开始工作（流式输出）
5. Reviewer 评审（approve / request_changes / block）
6. 多数同意 → Writer 写总结 → 下一个 WI

### 在中间插话

在消息框输入 @agent_name 触发自动补全，发送后该 agent 立刻被唤醒处理你的新要求。

### 创建自定义 Agent

1. 进入 GroupManager（左侧导航）
2. 点 "+ 自定义 Agent"
3. 填：ID、显示名、system prompt、能力标签、git 身份
4. 创建后到组的 "添加 agent" 下拉里选它
5. 下次任务就能用

## 技术栈

- **后端**: Python 3.11+ / FastAPI / SQLAlchemy 2.x async / aiosqlite (WAL) / claude-agent-sdk
- **前端**: React 18 / Vite 5 / TypeScript / Tailwind 3 / Zustand 5 / React Router 6
- **数据库**: SQLite (单文件，WAL 模式)
- **Agent Runtime**: Claude Code CLI（每个 agent 一个独立 session）

## 设计文档

- [ARCHITECTURE.md](docs/ARCHITECTURE.md) — 完整系统架构
- [PROMPT_FRAMEWORK.md](docs/PROMPT_FRAMEWORK.md) — 角色 + 模板协议
- [DATA_MODEL.md](docs/DATA_MODEL.md) — 数据库 schema
- [API.md](docs/API.md) — REST + WS 接口契约
- [PITFALLS.md](docs/PITFALLS.md) — 开发踩坑
- [ROADMAP.md](docs/ROADMAP.md) — 路线图

## 角色清单

| Role | ID | 描述 |
|---|---|---|
| 用户 | `user` | 你自己（不走 LLM） |
| 协调者 | `coordinator` | 永远在线，引导对齐、推进阶段、检测超时 |
| 架构师 | `architect` | 拆解任务、定技术方向 |
| 产品 | `product-owner` | 细化需求 |
| 后端实现 | `backend-impl` | 写后端 |
| 前端实现 | `frontend-impl` | 写前端 |
| 数据实现 | `data-impl` | 写数据层 |
| DevOps 实现 | `devops-impl` | 写脚本、CI |
| 代码审查 | `code-reviewer` | 质量、可读性 |
| 安全审查 | `security-reviewer` | 安全、密钥、权限（veto 权） |
| 测试审查 | `test-reviewer` | 覆盖、边界 |
| 文档审查 | `docs-reviewer` | 注释、文档 |

详细见 [PROMPT_FRAMEWORK.md §3](docs/PROMPT_FRAMEWORK.md#3-agent-清单)。

## License

个人项目，未发布。
