# 路线图

> 目标：交付一个**端到端可用的本地产品**（含前端）
>
> 每个 milestone 都有用户视角验收 + git commit

---

## 总览

```
M1-M6   Docs aligned with PROMPT_FRAMEWORK            ✓ 完成
M7-M17  Backend：DB + agents + FastAPI + WS           ← 进行中
M18-M25 Frontend：React + Vite + 全流程页面
M26     E2E 用户视角测试 + bug fix
M27-M28 README + final commit + tag v0.1
```

---

## Milestone 详细

### ✅ M1 · git 初始化（5min）

**目标**：干净仓库，token 不入库。

- [x] git init
- [x] .gitignore 写好（`.claude/` 在外，`data/*.db*` 在外）
- [x] commit "W0: initial scaffold"

**用户视角验收**：`git log` 看得到 commit，`cat .claude/settings.json` 不在 git 里。

---

### ✅ M2-M6 · 文档对齐 PROMPT_FRAMEWORK（已完成）

**用户视角验收**：5 个核心文档互相引用一致，状态机、消息流、agent 三层、@mention 协议在所有文档里描述相同。

---

### 🔄 M7 · Backend 项目脚手架

**目标**：`backend/` 目录可用 `uv sync` 一键装依赖。

- [ ] `pyproject.toml`（uv 管理）
- [ ] 依赖：fastapi / uvicorn / sqlalchemy[asyncio] / aiosqlite / pydantic-settings / claude-agent-sdk / structlog / aiofiles
- [ ] 完整目录结构（按 ARCHITECTURE.md §10.1）
- [ ] `.env.example`

**用户视角验收**：
```bash
cd backend
uv sync
uv run python -c "from agent_panel.config import settings; print(settings.workspace_default)"
```
打印成功，不报 ImportError。

---

### M8 · DB 模型 + WAL session

**目标**：所有表可创建，可读写。

- [ ] `db/models.py`（完全照 DATA_MODEL.md §3）
- [ ] `db/session.py`（WAL + busy_timeout）
- [ ] `db/repo/*.py`（task / work_item / message / agent / group / event）
- [ ] `init_db()` 启动建表

**用户视角验收**：
```bash
uv run python -c "
import asyncio
from agent_panel.db import init_db, SessionLocal
from agent_panel.db.repo.task_repo import TaskRepo

async def main():
    await init_db()
    async with SessionLocal() as s:
        repo = TaskRepo(s)
        t = await repo.create(title='test', description='', workspace='/tmp', group_id='x')
        print(t.id)
asyncio.run(main())
"
```
应该打印出一个 UUID。

---

### M9 · Prompt 模板 loader + seed

**目标**：12 个预定义角色的 system prompt 从 `templates/roles/*.md` 加载到 DB。

- [ ] `prompts/loader.py`（PromptLoader 类）
- [ ] `prompts/seed.py`（启动时 seed）
- [ ] 12 个 `templates/roles/*.md` 占位文件（TODO 标记让用户填具体内容）

**用户视角验收**：
```bash
uv run python -c "
import asyncio
from agent_panel.prompts.seed import seed_all
from agent_panel.db import init_db

async def main():
    await init_db()
    n = await seed_all()
    print(f'Seeded {n} agents')
asyncio.run(main())
"
```
打印 12。

---

### M10 · AgentBackend 抽象 + ClaudeBackend

**目标**：backend 可换，v1 只有 ClaudeBackend 可用。

- [ ] `backends/base.py`（Protocol + dataclass）
- [ ] `backends/claude_code.py`（包装 claude-agent-sdk）
- [ ] `backends/codex.py`、`backends/opencode.py`（stub）

**用户视角验收**：
```python
from agent_panel.backends import get_backend
b = get_backend("claude-code")
assert b.name == "claude-code"
```

---

### M11 · WriterLock（心跳 + watchdog）

- [ ] `core/writer_lock.py`（asyncio.Lock + heartbeat + watchdog 后台任务）

**用户视角验收**：
```python
from agent_panel.core.writer_lock import WriterLock
lock = WriterLock(repo)
tok = await lock.acquire(session_id="x", work_item_id="y", agent_role="writer")
await lock.heartbeat(tok)
await lock.release(tok, reason="committed")
```

---

### M12 · Agent 类（coordinator / writer / reviewer / architect）

- [ ] `agents/base.py`（Agent 基类 + lifecycle）
- [ ] `agents/coordinator.py`
- [ ] `agents/writer.py`
- [ ] `agents/reviewer.py`
- [ ] `agents/architect.py`
- [ ] `agents/user_agent.py`（不走 LLM）

**用户视角验收**：每个 agent 类有 `start / send / interrupt / shutdown` 方法，能 mock backend 跑。

---

### M13 · MessageRouter + TriggerEngine

- [ ] `orchestration/router.py`（@mention 路由 + 唤醒）
- [ ] `orchestration/triggers.py`（8 个 trigger）

**用户视角验收**：发一条 @backend-impl 的消息，backend-impl agent 被注入新 prompt（mock 验证）。

---

### M14 · Orchestration loop（阶段流转 + quorum）

- [ ] `orchestration/loop.py`（per-WI 状态机）
- [ ] `orchestration/quorum.py`（投票汇总）
- [ ] `orchestration/watchdog.py`（idle 检测）

**用户视角验收**：mock 一个完整 WI（executing → commit → review → quorum → done），状态机正确推进。

---

### M15 · FastAPI REST 端点

- [ ] `main.py`（FastAPI app + lifespan）
- [ ] 所有 `api/*.py` 路由（按 API.md）

**用户视角验收**：
```bash
curl http://localhost:8765/api/health
# {"status":"ok",...}

curl -X POST http://localhost:8765/api/tasks \
  -H "Content-Type: application/json" \
  -d '{"title":"...","description":"...","workspace_path":"/tmp","group_id":"software-dev"}'
# 201 + task object
```

---

### M16 · WebSocket hub

- [ ] `core/ws_hub.py`（ConnectionManager）
- [ ] `api/ws.py`（/ws 路由 + 消息分发）

**用户视角验收**：
```bash
# 终端 1：连接 WS
websocat ws://localhost:8765/ws

# 终端 2：触发事件
curl -X POST http://localhost:8765/api/messages -d '{...}'

# 终端 1 应该实时收到 message_created 事件
```

---

### M17 · CLI smoke test + 用户视角验证 ⭐

**目标**：从命令行跑通完整 loop。

- [ ] `scripts/run_mvp.py`（创建任务 → 等完成 → 打印总结）
- [ ] `scripts/seed_demo_task.py`（塞示例任务）
- [ ] `docs/USER_TEST_REPORTS/M17-cli-mvp.md`（验证报告）

**用户视角验收**：实际跑一次：
```bash
uv run python -m agent_panel.scripts.run_mvp \
  --workspace /tmp/test-workspace \
  --task "在 /tmp/test-workspace 创建一个 hello.py 文件"
```
观察输出：coordinator 启动 aligning → architect 拆 WI → writer 写代码 → reviewer 评审 → done。

记录实际耗时、token 消耗、出现的问题。

---

### M18 · Frontend 脚手架

- [ ] `frontend/` Vite + React + TS + Tailwind + shadcn/ui
- [ ] 路由骨架（Dashboard / TaskDetail / GroupManager / Settings）
- [ ] Vite 代理到 FastAPI

**用户视角验收**：
```bash
cd frontend
npm install
npm run dev
# 浏览器打开 http://localhost:5173
# 看到 Dashboard 空状态
```

---

### M19 · Frontend API + WS clients

- [ ] `lib/api.ts`（fetch wrapper + 类型）
- [ ] `lib/ws.ts`（自动重连 WS client）
- [ ] `hooks/useWebSocket.ts`

**用户视角验收**：前端 dev tools 看到 WS 连接成功 + 心跳。

---

### M20 · Zustand stores

- [ ] `stores/useTaskStore.ts`
- [ ] `stores/useMessageStore.ts`
- [ ] `stores/useAgentStore.ts`
- [ ] `stores/useUiStore.ts`

**用户视角验收**：刷新页面后状态恢复。

---

### M21 · Dashboard 页面 ⭐ 用户视角

- [ ] `pages/Dashboard.tsx`
- [ ] 任务列表 + 状态筛选
- [ ] 创建任务表单（标题 / 描述 / workspace / group）

**用户视角验收**：
- 打开 http://localhost:5173
- 看到空状态："还没有任务"
- 点"+ 新建任务"，填表，提交
- 回到 Dashboard 看到任务卡片
- 点卡片进入 TaskDetail

---

### M22 · TaskDetail 页面 ⭐ 用户视角（核心）

- [ ] `pages/TaskDetail.tsx`
- [ ] 时间线（消息流）
- [ ] MessageComposer（@mention 自动补全）
- [ ] WorkItem Kanban 列

**用户视角验收**：
- 进入 task 详情页
- 看到消息按时间排列（agent 输出是流式的）
- 在消息框输入"@writer 你好"，自动补全弹出候选
- 发送消息 → UI 立即显示 → writer agent 被唤醒开始响应

---

### M23 · AgentCard 流式输出 ⭐ 用户视角

- [ ] `components/agent/AgentCard.tsx`
- [ ] `components/agent/StreamingText.tsx`（批处理 setState）
- [ ] Writer 卡片显示 🔒 锁标识
- [ ] Reviewer 卡片显示正在评估

**用户视角验收**：
- 任务运行时，每个 agent 一张卡
- Writer 卡片实时打字机效果
- Reviewer 卡片显示"评审中..."
- 阶段切换时卡片状态变色

---

### M24 · Group + Custom agent 管理 ⭐ 用户视角

- [ ] `pages/GroupManager.tsx`
- [ ] 组成员列表 + 添加 / 移除
- [ ] "+ 创建 Custom Agent" 表单

**用户视角验收**：
- 进入 GroupManager
- 看到 software-dev 组 + 10 个默认成员
- 点"+ 添加 agent"，从 12 个预定义里选
- 点"+ 创建自定义"，填表，提交 → 新 agent 出现在列表

---

### M25 · Health / status 侧边栏

- [ ] `components/status/HealthBadge.tsx`
- [ ] `components/status/ProcessMonitor.tsx`（显示 claude.exe 数量）
- [ ] `components/status/CostDisplay.tsx`

**用户视角验收**：侧边栏实时显示：
- 后端健康状态（绿/红）
- 当前 claude.exe 进程数
- 累计 cost

---

### M26 · 完整 E2E 用户视角测试 ⭐⭐

**这是最重要的 milestone**。模拟真实用户走通完整流程：

1. 启动后端 + 前端
2. 打开浏览器，进入 Dashboard
3. 创建一个有意义的真实任务（不是 hello world）
4. 走完 aligning（跟 coordinator 对话）
5. 走完 planned（看 architect 拆解）
6. 走完 executing（看 writer 写代码）
7. 走完 reviewing（看 reviewer 评审，可能被打回）
8. 走完 summarizing
9. 中途插入用户消息（@某个 agent）
10. 中途切换到 GroupManager，加一个 custom agent
11. 检查 git log（应该是 agent 名字的 commit）
12. 看总 cost

**输出**：`docs/USER_TEST_REPORTS/M26-full-e2e.md`，含：
- 完整测试步骤
- 每步的截图或转录
- 发现的 bug 列表
- 修复记录

---

### M27 · README

- [ ] 顶层 `README.md`：项目介绍 + 截图 + 一键启动
- [ ] `backend/README.md`：依赖、env、启动
- [ ] `frontend/README.md`：依赖、启动

**用户视角验收**：新用户按 README 5 分钟内能跑起来。

---

### M28 · Final commit + tag v0.1

- [ ] 清理临时文件
- [ ] 全部 commit
- [ ] git tag v0.1
- [ ] 写 CHANGELOG.md

---

## Anti-Roadmap（明确不做）

- ❌ 移动 App
- ❌ 多用户实时协作
- ❌ 自建 LLM
- ❌ 部署到云
- ❌ 切换其它 LLM provider（你的 MiniMax 已经配好）
- ❌ 复杂 RBAC

---

## MVP 验收（M26 通过后）

- [ ] 能创建真实任务，UI 看到拆解后的 WI
- [ ] Writer 自动抢锁，写代码，commit（用 agent 名字作为 git author）
- [ ] Reviewer 自动触发，给 verdict
- [ ] 多数同意后自动推进
- [ ] 流式输出可见
- [ ] 用户消息能 @ 唤醒 agent
- [ ] WS 断线能重连
- [ ] 能创建 custom agent 并加入组
- [ ] 健康检查显示正常
- [ ] 关 Tauri 窗口，所有 CLI 子进程被清理（v1 用 web，关浏览器后通过 lifespan 清理）

---

## v0.2 之后（不做也行）

- Tauri 桌面打包
- 多任务并行
- Agent 行为分析
- 远程访问
- 多用户
- 任务导入（GitHub / Linear）
