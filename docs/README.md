# Agent Panel

> 多本地 Claude Code Agent 协作面板
>
> 单机 · 个人工具 · 本地优先

---

## 这是什么

一个本地运行的控制面板，让多个 Claude Code Agent session 扮演不同角色（Planner / Writer / Reviewer）协同完成复杂任务。任意时刻只有一个 Writer 有写权限，其余 agent 处于只读 / 评论状态。

```
┌──────────────────────────────────────────────────────────┐
│  浏览器面板 (React)                                       │
│  Planner | Writer 🔒 | Reviewer-A | Reviewer-B           │
└────────┬─────────────────────────────────────────────────┘
         │ WebSocket + REST
         ▼
┌──────────────────────────────────────────────────────────┐
│  FastAPI 后端                                            │
│  · AgentManager · WriterLock · SQLite (WAL)             │
└────────┬─────────────────────────────────────────────────┘
         │ spawn subprocess
         ▼
┌──────────────────────────────────────────────────────────┐
│  Claude Code CLI (claude.exe)                            │
│  4 个 session，每个角色一个                               │
└──────────────────────────────────────────────────────────┘
```

---

## 文档

| 文档 | 内容 |
|---|---|
| [ARCHITECTURE.md](./ARCHITECTURE.md) | 系统架构、模块划分、协作 Loop |
| [DATA_MODEL.md](./DATA_MODEL.md) | SQLite schema、SQLAlchemy 模型、状态机 |
| [API.md](./API.md) | REST + WebSocket 接口契约、TypeScript 类型 |
| [PITFALLS.md](./PITFALLS.md) | 开发踩坑清单（SDK / 多 agent / Web / 本地） |
| [ROADMAP.md](./ROADMAP.md) | 4 周 MVP 路线图 + 验收标准 |

---

## 技术栈

- **后端**：Python 3.11+ / FastAPI / SQLAlchemy 2.x async / aiosqlite
- **Agent**：claude-agent-sdk（包装本地 Claude Code CLI）
- **前端**：React 18 + Vite + TypeScript + Tailwind + shadcn/ui
- **DB**：SQLite (WAL mode)
- **桌面壳（可选）**：Tauri 2

---

## 当前状态

W0-W1 阶段：

- [x] Claude Agent SDK 探索（`sdk_demo.py`）
- [x] Session 管理探索（`session_demo.py`）
- [x] 架构设计文档
- [ ] W1：CLI MVP（4 个 agent + SQLite + writer lock）
- [ ] W2：FastAPI 后端
- [ ] W3：React 前端
- [ ] W4：Tauri 打包

---

## 快速开始（开发）

```bash
# 后端
cd backend
uv sync
uv run python -m agent_panel.main
# → http://localhost:8000

# 前端
cd frontend
pnpm install
pnpm dev
# → http://localhost:5173
```

---

## License

个人项目，未发布。