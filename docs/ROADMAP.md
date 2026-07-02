# 路线图

> 4 周 MVP + 后续
>
> 每周末有可演示的产物

---

## 总览

```
W1 ──────────► W2 ──────────► W3 ──────────► W4 ──────────► W5+
CLI 跑通       FastAPI 后端     React 前端     打磨+Tauri     多任务并行
loop          + WebSocket      + 看板         监控+重放      agent 模板
```

| 阶段 | 周期 | 目标 | 产物 |
|---|---|---|---|
| W0 | 0.5 天 | 项目脚手架 + uv/pnpm 初始化 | 可运行的目录结构 |
| W1 | 4-5 天 | CLI 跑通完整 loop | 4 个 agent session + SQLite + writer lock + reviewer + commit/评审 |
| W2 | 5 天 | FastAPI + WebSocket 后端 | REST API + 事件流 |
| W3 | 5-7 天 | React 前端 | 任务看板 + agent 卡片 + 评论审批 |
| W4 | 3-4 天 | 打磨 + Tauri 打包 | 错误恢复、监控、可重放、桌面安装包 |
| 后续 | — | 多任务并行、agent 模板、cost 预算 | — |

---

## W0 · 项目脚手架（半天）

**目标**：建好仓库结构，跑通"hello world"。

```bash
mkdir agent-panel && cd agent-panel
mkdir backend frontend docs data

# 后端
cd backend
uv init
uv add fastapi uvicorn[standard] sqlalchemy[asyncio] aiosqlite pydantic-settings
uv add claude-agent-sdk structlog
uv run python -c "from claude_agent_sdk import query; print('OK')"

# 前端
cd ../frontend
pnpm create vite . --template react-ts
pnpm add zustand
pnpm add -D tailwindcss postcss autoprefixer
pnpm dlx tailwindcss init -p
pnpm add class-variance-authority clsx tailwind-merge
pnpm dlx shadcn@latest init

# Git
cd ..
git init
echo ".venv/" > .gitignore
echo "node_modules/" >> .gitignore
echo "data/*.db*" >> .gitignore
git add . && git commit -m "W0: scaffold"
```

**验收**：两个目录都跑通 `print("hello")`。

---

## W1 · CLI MVP（4-5 天）

**目标**：纯命令行、不带 UI，跑通"创建任务 → Planner 拆解 → Writer 写 → Reviewer 评 → 推进"的完整 loop。

### W1.1 数据层（Day 1）

- 建 SQLite 表（[DATA_MODEL.md](./DATA_MODEL.md)）
- SQLAlchemy 2.x async session
- `Base.metadata.create_all()`
- 简单的 Repository：`TaskRepo.create`、`WorkItemRepo.claim`、`CommitRepo.add`

**验收**：
```python
async with SessionLocal() as s:
    task = await task_repo.create(title="test", workspace="/tmp", description="...")
    assert task.id is not None
```

### W1.2 Writer Lock + 4 个 Agent（Day 2-3）

- `WriterLock`（asyncio.Lock + 心跳）
- `WriterAgent.start()` 启 ClaudeSDKClient
- `ReviewerAgent.review()` 用 `query()` + `resume=`
- `PlannerAgent.plan()` 用 `query()` + `output_format={"type":"json_schema"}`
- **测试场景**：手动跑一个 3-WI 任务，看 commit/评审/推进

**验收**：
```bash
python scripts/run_mvp.py --task "实现 hello world"
# 输出：
#   Planner: 拆出 2 个 WI
#   Writer → WI-1 → commit
#   Reviewer A: approve
#   Reviewer B: approve
#   ✓ WI-1 done
#   Writer → WI-2 → commit
#   Reviewer A: request_changes (high)
#   ✗ WI-2 回到 writing
#   Writer 据此修改 → commit v2
#   ✓ WI-2 done
#   ✓ 任务 done
```

### W1.3 异常处理（Day 4）

- Writer 进程崩溃检测（subprocess `poll()` + timeout）
- Watchdog 每 60s 扫一次
- 异常 Writer → lock 强制释放 + WI 标记 `aborted`

**验收**：手动 kill `claude.exe`，30s 内 lock 被 watchdog 释放。

### W1.4 命令行 demo（Day 5）

```bash
# scripts/run_mvp.py
python scripts/run_mvp.py "在 D:\my-project 实现用户登录"

# 实时输出：
# [Planner] 拆解中...
# [Planner] → 3 个 WI
# 
# [Writer] 抢锁 → WI-1 (DB 表)
# [Writer] Reading schema... Creating migration...
# [Writer] commit: "创建 users 表..."
# [Lock] 释放
# 
# [Reviewer-security] 加载 writer session...
# [Reviewer-security] approve
# [Reviewer-tech] request_changes (high): "缺少 unique 约束"
# 
# [Writer] 抢锁 → WI-1 (再次)
# [Writer] 修改 migration...
# [Writer] commit v2
# 
# ... (继续)
```

---

## W2 · FastAPI 后端（5 天）

**目标**：把 W1 的脚本包成 HTTP + WebSocket 服务。

### W2.1 REST API 骨架（Day 1）

- FastAPI app + lifespan
- `tasks.py` / `work_items.py` / `comments.py` / `agents.py` 路由
- Pydantic models 校验
- 错误处理中间件

**验收**：
```bash
curl -X POST http://localhost:8000/api/tasks \
  -H "Content-Type: application/json" \
  -d '{"title":"...","description":"...","workspace_path":"..."}'
# 201 + task id

curl http://localhost:8000/api/tasks
# 200 + tasks list
```

### W2.2 Agent Manager 改造（Day 2）

- 把 W1 的"全局单例 agent"改成"按 task 动态启停"
- `AgentManager` 注册/注销 agent session
- 暴露 `/api/agents` 查看状态

### W2.3 WebSocket Hub（Day 3）

- `/ws` 端点 + ConnectionManager
- 订阅 / 取消订阅
- 转发所有 agent 事件

**验收**：浏览器连 `ws://localhost:8000/ws`，用 websocat 发 `{"type":"subscribe_all"}`，能看到所有 commit/评论事件。

### W2.4 Orchestration Loop（Day 4）

- `orchestration/loop.py` 跑主循环
- `quorum.py` 投票汇总策略
- commit 完自动触发 reviewer
- reviewer 投票达 quorum 自动推进

### W2.5 集成测试（Day 5）

- `pytest` 跑端到端：创建 task → 跑完 → 断言最终 status

---

## W3 · React 前端（5-7 天）

**目标**：一个可看的面板，跑完一个 task 后能回看完整历史。

### W3.1 项目搭建（Day 1）

- Vite + React + TS + Tailwind + shadcn/ui
- Vite 代理到 FastAPI
- WebSocket 自动重连 hook
- Zustand stores 雏形

### W3.2 任务看板（Day 2）

- 主页：左侧任务列表 + 右侧任务详情
- 创建任务表单
- shadcn `Card` / `Button` / `Form`

### W3.3 Agent 卡片（Day 3）

- 4 张卡片：Planner / Writer / Reviewer A / Reviewer B
- Writer 卡片有"🔒 writing"角标
- 流式输出打字机效果
- 文件 diff 折叠

### W3.4 评论 / 审批（Day 4）

- Comment 列表（按 verdict 颜色编码）
- approve / request_changes 按钮（即使非 reviewer 也能发评论）
- 实时投票统计

### W3.5 WorkItem Kanban（Day 5）

- 任务详情页：每个 WI 一张卡
- 按 status 分列：pending / writing / review / done
- 拖拽不实现（V1 太花时间）

### W3.6 历史回看（Day 6）

- 完成的任务可以展开看 timeline
- commit → 评论 → 修改 → 再 commit 的完整对话

### W3.7 联调 + 修 bug（Day 7）

- 跑真实场景 5 次，找 bug
- 流式输出兼容性（M3 不发 delta）
- WebSocket 断线重连

**验收**：录一个 3 分钟的 demo 视频，发给朋友看，朋友能看懂。

---

## W4 · 打磨 + Tauri 打包（3-4 天）

### W4.1 监控（Day 1）

- `/api/health` 完整
- structlog 日志写到 `~/.agent-panel/logs/`
- 健康检查告警（cost 超阈值 / 子进程泄漏）

### W4.2 可重放（Day 2）

- 把 task 的所有 event dump 成 `.jsonl`
- 加载 `.jsonl` 重放：UI 上重演整个流程

### W4.3 Tauri 壳（Day 3）

- `pnpm tauri init`
- 配 `tauri.conf.json`
- Rust 端启动 FastAPI 子进程

### W4.4 打包 + 自测（Day 4）

- `pnpm tauri build`
- 生成 `.exe`（Windows）/ `.dmg`（macOS）
- 装到干净机器跑通

---

## 后续（W5+）

### 优先级 P0（你一定会要）
- **多任务并行**：当前实现 1 个 task 串行；要做成 N 个 task 同时跑
- **Agent 模板**：用户自定义角色 system prompt、tools、permission
- **Cost 预算**：单 task / 单日上限，超了自动暂停

### 优先级 P1
- **语音输入**：对着麦克风说"开始 WI-2"，自动转文字 → 触发
- **任务导入**：从 GitHub issue / Linear / Jira 拉任务
- **导出报告**：完成的任务生成 Markdown 报告（commit 摘要 + diff 链接）
- **重试策略**：reviewer 反复打回 3 次 → 自动升级为"人工决策"

### 优先级 P2
- **远程访问**：局域网内其他机器也能访问面板
- **多用户**：加 auth + per-user workspace
- **Agent 行为分析**：统计哪个 reviewer 最严格 / 哪个 writer 最高效

---

## 不做（Anti-Roadmap）

明确**不**做的事，避免范围蔓延：

- ❌ 移动 App（Web 够用）
- ❌ 多用户实时协作（单机单用户场景）
- ❌ 自建 LLM（用现有的 Claude Code）
- ❌ 把 agent 部署到云（本地优先）
- ❌ 支持其它 LLM provider 切换（你的 MiniMax 已经配好）
- ❌ 复杂的 RBAC 权限（一两个 reviewer 不需要）

---

## 验收 checklist（MVP 完成）

W4 结束时应满足：

- [ ] 能创建任务，UI 上看到拆解后的 WI
- [ ] Writer 自动抢锁，能写代码、生成 commit
- [ ] Reviewer 自动被触发，给出评论
- [ ] 多数同意后 WI 自动进入 done
- [ ] 任一 reviewer 标 block → WI 强制回退
- [ ] 流式输出可见（虽然 MiniMax 是非真流式）
- [ ] WebSocket 断线后能重连
- [ ] `/api/health` 显示一切正常
- [ ] SQLite 文件 < 50 MB（跑完 1 个中等任务）
- [ ] Tauri 打包后 `.exe` 能装到干净 Windows 跑
- [ ] 关 Tauri 窗口，所有 CLI 子进程被清理
- [ ] README 写清楚怎么从零启动