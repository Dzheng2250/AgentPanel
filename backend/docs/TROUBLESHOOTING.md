# Troubleshooting (常见失败 + debug 食谱)

> 用户面向的踩坑清单见 [`../../docs/PITFALLS.md`](../../docs/PITFALLS.md)。
> 本文是**开发者 debug 手册**：怎么开 log、看 DB、抓 trace。

## 1. 开 debug 日志

```bash
LOG_LEVEL=DEBUG PYTHONPATH=src python -m agent_panel.main 2>&1 | tee /tmp/agent-panel.log
```

或在 `config.py` 改默认 `log_level`。

日志落 `data/logs/panel-YYYY-MM-DD.log`（每天滚动）：

```bash
tail -f data/logs/panel-$(date +%Y-%m-%d).log
```

## 2. 常见症状 → 排查

### 2.0 新环境无法初始化数据库

从 `backend/` 执行：

```powershell
uv sync
uv run python -m agent_panel.cli init
```

成功时会打印实际数据库路径，默认是 `backend/data/panel.db`。启动
`uv run python -m agent_panel.main` 也会自动执行建表和 seed。如果失败，先检查：

1. 当前代码是否包含 `src/agent_panel/cli.py`；
2. `AGENT_PANEL_DATA_DIR` 指向的目录是否可写；
3. 是否确实使用 `backend/.venv` 中由 `uv sync` 创建的环境；
4. 旧数据库 schema 是否来自不兼容的原型版本。

### 2.1 启动报 "claude CLI not found"

```
RuntimeError: claude CLI not found in PATH
```

→ `claude` CLI 没装 / 不在 PATH。

```bash
which claude          # 应当返回路径
claude --version       # 应当有输出
```

修：装 `@anthropic-ai/claude-code` 并确认 PATH。

### 2.2 启动报 "aiosqlite not installed"

→ venv 不全。`pip install aiosqlite` 或 `uv sync`。

### 2.3 创建 task 后 agent 不响应

```mermaid
flowchart TD
    Start(["task 创建后 agent 没动"]) --> Q1{"backend log 有<br/>start_new_task: session=...?"}
    Q1 -->|No| A1["看 main.py lifespan：<br/>OrchestrationLoop.start_new_task 是否被调用？<br/>检查 api/tasks.py：asyncio.create_task"]
    Q1 -->|Yes| Q2{"log 有<br/>agent xxx started?"}
    Q2 -->|No| A2["agent.start 失败 → 看 cwd 是否为目录 / Claude SDK 是否装"]
    Q2 -->|Yes| Q3{"用户消息<br/>进 MessageRouter?"}
    Q3 -->|No| A3["看 api/messages.py：<br/>router 是否注入"]
    Q3 -->|Yes| Q4{"wake_set 含目标 agent?"}
    Q4 -->|No| A4["group-scoped 过滤把 mentions 吃了<br/>group 必须包含该 agent_id"]
    Q4 -->|Yes| A5["看 _wake_agent log：<br/>agent.ctx.session 是否 None？<br/>router 应 lazy-start"]
```

### 2.4 task UI 一直 "executing" 但没人响应

`work_item_status` 没收到 `executing` 之外的 WS 事件。
可能性：

1. **WriterLock 没释放** — writer commit 后应 `lock.force_release`
   查 `data/panel.db`：
   ```sql
   SELECT id, status, current_writer_profile_id, current_writer_session_id, locked_at FROM work_items WHERE status='executing';
   ```
   → 看 `locked_at` 多久了；超过 `lock_ttl_seconds` watchdog 应 force_release。

2. **Quorum 永远凑不齐** — 看 `decisions` 表：
   ```sql
   SELECT work_item_id, verdict, severity, created_at FROM decisions ORDER BY created_at DESC LIMIT 10;
   ```

### 2.5 review 一直 "reviewing" 不进入 summarizing

quorum 规则（[`ORCHESTRATION.md` §3.2](ORCHESTRATION.md)）：
- `approve ≥ default_quorum` 才进 summarizing
- 若有 `block` 强制返工

→ 看 reviewer 是不是 block 了一票（`SELECT verdict FROM decisions WHERE work_item_id=?`）。

### 2.6 cost_update WS 事件从来不广播

历史 bug（v0.4.3 修复前）：`_emit` 构造 `cost_update` 后被 `ev.type not in {completed, failed}` guard 挡掉。

修后会在每个 terminal 事件广播。如果还遇到：

1. `_write_event` 是否注入 — 看 `main.py:agent_mgr.attach_event_writer(router_instance._safe_emit)`
2. WS 客户端是否连上 — `ws.onmessage` 有没有别的 `console.log`？

### 2.7 SQLite 锁住

`OperationalError: database is locked`

→ 检查是否有别的进程在用 `data/panel.db`（sqlite browser、pytest 残留）。WAL 模式已开，**读**不阻塞**写**，但**写**串行。

```bash
# 找进程
lsof data/panel.db       # macOS/Linux
# Windows: 用 Process Explorer 找 panel.db 句柄
```

### 2.8 claude 子进程泄漏

启动 N 次 task → 看到 N+ 个 `claude.exe` 残留。

→ 看 `ClaudeCodeProvider._clients` 是否被正确 evict；
看 `Agent.shutdown_all` 是否在 lifespan finally 调到。

```bash
# Windows
tasklist | grep claude.exe
taskkill /F /IM claude.exe    # 紧急清理
```

### 2.9 改完 prompt 模板 agent 行为没变

模板走 `PromptLoader._file_cache` 内存缓存。

→ 改完模板后调 `loader.invalidate_file_cache()`，或在 dev 重启 backend。

## 3. 数据流 trace 食谱

```mermaid
sequenceDiagram
    participant Dev as 开发者
    participant Backend
    participant DB
    participant Claude

    Dev->>Backend: 发消息
    Dev->>Backend: tail -f data/logs/panel-*.log
    Note over Backend: 看 message.created + wake_set
    Dev->>DB: sqlite3 data/panel.db
    Dev->>DB: SELECT * FROM messages ORDER BY created_at DESC LIMIT 5;
    Dev->>DB: SELECT * FROM events ORDER BY created_at DESC LIMIT 10;
    Dev->>Backend: 看 orchestrator 日志
    Note over Backend: start_new_task / handle_commit / handle_decision
    Dev->>Claude: 看 ~/.claude/projects/<hash>/<sid>.jsonl
    Note over Claude: SDK resume 在读这个文件
```

### 关键 SQL

```sql
-- 最近 20 条消息
SELECT id, author_id, author_type, type, substr(content,1,80), created_at
FROM messages ORDER BY created_at DESC LIMIT 20;

-- 最近 20 个事件
SELECT id, type, actor_id, task_id, substr(payload_json,1,200), created_at
FROM events ORDER BY created_at DESC LIMIT 20;

-- 当前所有 active session
SELECT agent_profile_id, session_id, cwd, task_id, is_active, last_active_at
FROM agent_sessions WHERE is_active=1;

-- 当前 work item 状态
SELECT id, sequence, status, current_writer_profile_id, locked_at
FROM work_items ORDER BY sequence;

-- decision 历史
SELECT work_item_id, reviewer_profile_id, verdict, severity, created_at
FROM decisions ORDER BY created_at DESC LIMIT 20;
```

## 4. 看 Claude SDK 在干嘛

⚠️ **不要读 `~/.claude/projects/<hash>/*.jsonl`**（用户政策）

但你可以看 SDK 进程是否在跑：

```bash
# Windows
tasklist | grep claude.exe
# macOS / Linux
ps aux | grep claude | grep -v grep
```

→ 看 `claude.exe` 数量是否合理（每个活跃 agent 一个）。

## 5. Profile 自检

```python
# 一行 import 看 profile / group 是否 seeded
PYTHONPATH=src python -c "
from agent_panel.db.session import init_db, SessionLocal
from agent_panel.db.repo import AgentRepo, GroupRepo
from agent_panel.prompts.seed import seed_all
import asyncio
asyncio.run(init_db())
asyncio.run(seed_all())
async def main():
    async with SessionLocal() as s:
        ps = await AgentRepo(s).list_profiles()
        gs = await GroupRepo(s).list_groups()
        print('profiles:', [p.id for p in ps])
        print('groups:', [(g.id, [m.agent_profile_id for m, _ in await GroupRepo(s).get_members(g.id)]) for g in gs])
asyncio.run(main())
"
```

## 6. Debug 工具箱

| 工具 | 用途 |
|------|------|
| `tail -f data/logs/panel-*.log` | 实时看 log |
| `LOG_LEVEL=DEBUG ...` | 开 verbose |
| `sqlite3 data/panel.db` | 直接查 DB |
| `python -c "..."` | 一行 import 测函数 |
| `pytest backend/tests/ -v` | 跑单元测试 |
| `tasklist \| grep claude.exe` | 看 Claude 子进程 |
| `codegraph_explore` (MCP) | 看代码结构（per user policy） |

## 7. 不要做的事

| ❌ | 后果 |
|---|------|
| `rm data/panel.db` 删库跑路 | 所有 task / message / session 丢 |
| 直接改 SQLite 文件（vim） | 锁冲突 / WAL 损坏 |
| 在生产 log 里打 `print()` | 绕过结构化 log，调试困难 |
| 改完代码不重启 backend | 永远看着旧行为 |
