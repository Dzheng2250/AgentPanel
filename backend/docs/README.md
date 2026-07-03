# Backend Developer Guide

> 本目录是 **后端开发者的内部指南**（how to extend / maintain）
>
> 用户面向的文档在 `../../docs/`
>
> 架构总览见 [../../docs/ARCHITECTURE.md](../../docs/ARCHITECTURE.md)

## 1. 目录结构

```
backend/
├── pyproject.toml              # uv 包管理 + 依赖
├── .env.example                 # 环境变量模板
├── README.md                    # 用户面向 quick start
├── docs/                        # ← 你在这里（开发者文档）
│
└── src/agent_panel/
    ├── main.py                  # FastAPI app + lifespan
    ├── config.py                # pydantic-settings（所有 env 字段）
    │
    ├── api/                     # REST + WS 路由
    │   ├── tasks.py             # /api/tasks
    │   ├── work_items.py        # /api/work-items/*
    │   ├── messages.py          # /api/messages（统一消息流）
    │   ├── agents.py            # /api/agents/{profiles,groups}
    │   ├── health.py            # /api/health + /api/settings
    │   └── ws.py                # /ws WebSocket 端点
    │
    ├── core/                    # 基础设施
    │   ├── writer_lock.py       # asyncio.Lock + 心跳 + watchdog
    │   ├── ws_hub.py            # ConnectionManager
    │   └── exceptions.py        # 自定义异常
    │
    ├── agents/                  # Agent 类（每个角色一个文件）
    │   ├── base.py              # Agent 基类 + AgentContext
    │   ├── manager.py           # AgentManager（lifecycle）
    │   ├── coordinator.py       # CoordinatorAgent
    │   ├── writer.py            # WriterAgent
    │   ├── reviewer.py          # ReviewerAgent
    │   └── architect.py         # ArchitectAgent
    │
    ├── backends/                # AgentBackend 抽象 + 实现
    │   ├── base.py              # Protocol + dataclass
    │   ├── claude_code.py       # Claude Code SDK 实现
    │   ├── codex.py             # stub
    │   └── opencode.py          # stub
    │
    ├── prompts/                 # Prompt 模板管理
    │   ├── loader.py            # PromptLoader
    │   ├── seed.py              # 启动 seed built-in profiles
    │   └── templates/
    │       ├── roles/           # 12 个角色 system prompt
    │       ├── stages/          # 5 个阶段说明
    │       ├── triggers/        # 8 个触发器 prompt
    │       ├── outputs/         # 4 种输出格式
    │       └── fragments/       # 可复用片段
    │
    ├── orchestration/           # 状态机 + 路由 + 投票
    │   ├── router.py            # MessageRouter（@mention 路由）
    │   ├── quorum.py            # 投票汇总
    │   └── loop.py              # OrchestrationLoop
    │
    ├── db/                      # 数据层
    │   ├── models.py            # SQLAlchemy 模型
    │   ├── session.py           # engine + WAL + SessionLocal
    │   └── repo/                # Repository 模式
    │
    └── scripts/
        └── run_mvp.py           # CLI 端到端 demo
```

---

## 2. 添加新 Agent 角色

### 2.1 内置角色（修改源码）

**步骤**：

1. 在 `src/agent_panel/prompts/templates/roles/` 新建 `<role_id>.md`：

   ```markdown
   # <Role Display Name>
   
   你是 ...
   
   ## 工作流
   ...
   
   ## 准则
   ...
   ```

2. 在 `src/agent_panel/prompts/seed.py` 的 `SOFTWARE_DEV_MEMBERS`（或 `SYSTEM_PROFILES`）里加一条：

   ```python
   {
       "id": "my-new-role",
       "display_name": "My New Role",
       "role": "writer",                # user | facilitator | planner | writer | reviewer | custom
       "git_user_name": "My New Role (writer)",
       "git_user_email": "claude@anthropic.com",
       "is_builtin": True,
       "avatar_emoji": "🆕",
       "color": "#aabbcc",
       "system_prompt_file": "my-new-role.md",
       "capabilities": ["tag1", "tag2"],
       "role_in_group": "member",        # lead | member | specialist
   },
   ```

3. （可选）在 `src/agent_panel/agents/` 新建 `<role_id>.py` 继承 `Agent` 基类，加特定方法（参考 `writer.py`）。

4. 测试：

   ```bash
   uv run python -c "
   from agent_panel.db.session import init_db, SessionLocal
   from agent_panel.prompts.seed import seed_all
   import asyncio
   asyncio.run(init_db())
   print(asyncio.run(seed_all()))
   # 应该看到 'my-new-role' 在 profile 列表
   "
   ```

5. Commit + 写 `prompt_versions` 表里 hash 变化的日志（v0.2+ 会自动做）。

### 2.2 用户自定义角色（运行时）

**无需改代码**。用户通过 UI（`/groups` 页面）或 API：

```http
POST /api/agents/profiles
{
  "id": "custom-data-scientist",
  "display_name": "数据科学 agent",
  "role": "custom",
  "system_prompt": "你是数据科学 agent...",
  "git_user_name": "Data Scientist (custom)",
  "git_user_email": "claude@anthropic.com",
  "capabilities": ["python", "pandas"]
}
```

backend 自动：
1. 存 `agent_profiles` 表（`is_builtin=false`）
2. 任何组都可以添加它（通过 `POST /api/agents/groups/{id}/members`）
3. 下次任务用得到

---

## 3. 添加新 REST 端点

### 3.1 简单端点（CRUD）

参考 `src/agent_panel/api/tasks.py`：

```python
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from agent_panel.db.session import SessionLocal
from agent_panel.db.repo import MyRepo

router = APIRouter()

async def get_session() -> AsyncSession:
    async with SessionLocal() as s:
        yield s

@router.get("")
async def list_items(session: AsyncSession = Depends(get_session)):
    repo = MyRepo(session)
    items = await repo.list()
    return [item.to_dict() for item in items]

@router.post("", status_code=201)
async def create_item(body: MyCreateBody, session: AsyncSession = Depends(get_session)):
    repo = MyRepo(session)
    item = await repo.create(**body.model_dump())
    return item.to_dict()
```

### 3.2 在 main.py 注册

`src/agent_panel/main.py`：

```python
from agent_panel.api import my_resource

app.include_router(my_resource.router, prefix="/api/my-resource", tags=["my-resource"])
```

### 3.3 触发事件

如果端点需要触发 agent 协作（如创建任务后唤醒 coordinator），参考 `tasks.py` 的 `create_task`：

```python
if _loop:
    import asyncio
    asyncio.create_task(_loop.start_new_task(task.id))   # fire-and-forget
```

⚠️ **不要** `await` 长时间操作 — 会阻塞 HTTP 响应。

---

## 4. 添加新 Prompt 模板

### 4.1 模板文件

放 `src/agent_panel/prompts/templates/<category>/<name>.md`：

```markdown
# <Template Name>

<说明给 agent 的指令>

## 你的工作
...

## 输出格式
```
<期望输出>
```
```

**变量占位符**：`{{var_name}}`，运行时由 `PromptLoader._render` 替换。

### 4.2 在 loader 中加载

模板文件通过相对路径加载，例如 `stages/aligning.md`：

```python
prompt = loader.load_file("stages/aligning.md")
```

**角色 system prompt** 不走文件，存 DB `agent_profiles.system_prompt` 字段（启动时 seed）。

### 4.3 在 agent 里使用

```python
from agent_panel.prompts.loader import PromptLoader, SnapshotContext

loader = PromptLoader(Path(__file__).parent / "prompts" / "templates")
snap = SnapshotContext(
    task_id=..., task_title=..., task_description=...,
    workspace_path=..., work_item_id=..., work_item_title=...,
    trigger_reason="mentioned",
    trigger_message={"content": "..."},
)
full_prompt = await loader.build(
    profile_id="backend-impl",
    stage="executing",
    snapshot=snap,
    trigger="mentioned",
)
```

### 4.4 热重载（开发期）

```python
# 文件改动后手动清除缓存
loader.invalidate_file_cache()       # 清全部
loader.invalidate_file_cache("stages/aligning.md")   # 清单个
```

未来会做 hash 变化自动检测（`track_version` 已实现，需要 wire 到 hook）。

---

## 5. 添加新 Backend（多 SDK 支持）

v1 只有 Claude Code 实现。添加新 backend：

1. 在 `src/agent_panel/backends/` 新建 `my_sdk.py`：

   ```python
   from agent_panel.backends.base import AgentBackend, SessionHandle, ...

   class MySDKBackend:
       name = "my-sdk"

       async def start_session(self, *, profile_id, cwd, options):
           ...

       async def stream(self, *, session, prompt, options):
           ...

       # 其他方法...
   ```

2. 在 `__init__.py` 注册：

   ```python
   from .my_sdk import MySDKBackend
   def register_builtin_backends():
       register_backend("claude-code", ClaudeCodeBackend)
       register_backend("my-sdk", MySDKBackend)
   ```

3. （可选）让用户在 `agent_profiles.backend` 字段选 `my-sdk`

4. 测试：

   ```python
   from agent_panel.backends import get_backend
   b = get_backend("my-sdk")
   assert b.name == "my-sdk"
   ```

---

## 6. 修改 DB schema

### 6.1 加表 / 加字段

1. 改 `src/agent_panel/db/models.py`
2. **删除数据库**（v0.1 还没用 alembic，破坏性更新）：
   ```bash
   rm backend/src/data/panel.db*
   ```
3. 启动会自动建新表

### 6.2 加索引

在 `models.py` 的 `__table_args__` 加：

```python
class MyModel(Base):
    __table_args__ = (
        Index("idx_my_field", "my_field"),
    )
```

### 6.3 未来：Alembic migration

v0.2+ 会加 alembic。流程：
1. `alembic revision --autogenerate -m "add my_field"`
2. 检查 `alembic/versions/xxx.py`
3. `alembic upgrade head`

---

## 7. 写测试

### 7.1 单元测试

`tests/test_<module>.py`：

```python
import pytest
from agent_panel.core.writer_lock import WriterLock, LockHeldError

class FakeRepo:
    async def set_writer(self, *a, **k): pass
    async def heartbeat(self, *a, **k): pass
    async def clear_writer(self, *a, **k): pass

@pytest.mark.asyncio
async def test_lock_basic():
    lock = WriterLock(repo=FakeRepo(), ttl_seconds=10)
    await lock.start()
    tok = await lock.acquire(session_id="s", work_item_id="w", profile_id="p", role="writer")
    with pytest.raises(LockHeldError):
        await lock.acquire(session_id="s2", work_item_id="w2", profile_id="p", role="writer", timeout=0.1)
    await lock.release(tok, reason="done")
    await lock.stop()
```

### 7.2 集成测试

用 `TestClient`：

```python
from fastapi.testclient import TestClient
from agent_panel.main import create_app

def test_api_flow():
    app = create_app()
    with TestClient(app) as client:
        # 1. health
        r = client.get("/api/health")
        assert r.status_code == 200
        
        # 2. create task
        r = client.post("/api/tasks", json={...})
        assert r.status_code == 201
        task_id = r.json()["id"]
        
        # 3. send message
        r = client.post("/api/messages", json={...})
        assert r.status_code == 201
```

### 7.3 用户视角 E2E

**用户特别要求**：不要只单元测试，要 **从用户视角跑完整流程**。

参考 `docs/USER_TEST_REPORTS/M26-full-e2e.md` 模板。

**CLI E2E**：

```bash
# 1. 启动后端（独立进程）
cd backend
uv run python -m agent_panel.main &

# 2. 跑 CLI smoke
uv run python -m agent_panel.scripts.run_mvp \
    --workspace /tmp/test \
    --task "create hello.py" --backend-port 8765

# 3. 验证输出

# 4. 杀后端
taskkill /F /IM claude.exe /T   # 清理泄漏
kill %1
```

**Web E2E**（v0.2+）：Playwright / Cypress 跑浏览器。

---

## 8. 调试技巧

### 8.1 启动后端 DEBUG 日志

```bash
LOG_LEVEL=DEBUG uv run python -m agent_panel.main 2>&1 | tee /tmp/agent-panel.log
```

### 8.2 SQLite 实时查

```bash
sqlite3 backend/src/data/panel.db

.tables                                    # 列出所有表
.schema messages                            # messages 表结构
SELECT COUNT(*) FROM messages;             # 消息数
SELECT * FROM events ORDER BY ts DESC LIMIT 10;   # 最近事件
```

### 8.3 看 Claude CLI 在干什么

```bash
# Windows
tasklist | grep claude.exe

# macOS / Linux
ps aux | grep claude

# 看某个 session 的实际 jsonl
tail -f ~/.claude/projects/<project-hash>/<session-id>.jsonl | jq .
```

### 8.4 Prompt 调试

看 `prompt_versions` 表的 hash 变化（模板改了会升 version）：

```sql
SELECT * FROM prompt_versions ORDER BY loaded_at DESC LIMIT 10;
```

---

## 9. 代码风格

- **Python**：用 ruff（`uv run ruff check src/`）
- **类型注解**：尽量写全；strict mode 在 pyproject.toml
- **Docstring**：Google style（参考现有 `agents/base.py`）
- **测试**：每个新模块至少一个 happy path 测试

### 9.1 关键约定

| 约定 | 说明 |
|---|---|
| 所有时间戳 | UTC ISO8601（`_utcnow()` in `db/models.py`） |
| UUID 生成 | `_uuid()` in `db/models.py` |
| 异步上下文 | `async with` 包 SDK / DB session / lock |
| 异常 | 自定义异常（`core/exceptions.py`） |
| 日志 | structlog（`core/logging.py`） |
| 配置 | pydantic-settings（`config.py`） |
| 错误响应 | `{ "error": { "code", "message", "detail" } }` |

---

## 10. 常见任务 Cheatsheet

### 10.1 加新 REST 端点

1. 在 `api/<resource>.py` 加 router
2. 必要时在 `db/repo/` 加 repo 方法
3. 在 `main.py` include_router
4. 写测试

### 10.2 加新表

1. 改 `db/models.py`
2. `rm backend/src/data/panel.db*`
3. 启动会自动建
4. 必要时加 `db/repo/<resource>_repo.py`
5. 写测试

### 10.3 加新 Agent 类型

1. `prompts/templates/roles/<id>.md`
2. `agents/<id>.py`（继承 `Agent`）
3. `prompts/seed.py` 注册
4. `agents/manager.py` 加 `_make_agent` 分支
5. 写测试

### 10.4 改协议（REST + WS 字段）

1. `db/models.py`（DB 字段）
2. `api/<resource>.py`（Pydantic schema + endpoint）
3. `frontend/src/types.ts`（TS 类型）
4. `lib/api.ts`（API client）
5. `lib/ws.ts`（WS handler）
6. 同步更新 `docs/API.md`

### 10.5 性能调优

1. 用 `LOG_LEVEL=DEBUG` 看哪些 query 慢
2. SQLite 加 `EXPLAIN QUERY PLAN` 看是否走索引
3. WAL 模式已开（`db/session.py`）
4. 必要时加 LRU 缓存（`functools.lru_cache`）

---

## 附录：核心数据流

```
HTTP POST /api/messages
  ↓
api/messages.py::create_message
  ↓
orchestration/router.py::MessageRouter.dispatch
  ├→ db/message_repo.py::create     (DB 存)
  ├→ core/ws_hub.py::broadcast       (WS 广播)
  ├→ agents/manager.py::get_or_create  (拿 agent)
  └→ agents/*.py::wake_with           (拼 prompt + 调 backend)
        ↓
        backends/claude_code.py::stream
        ↓
        SDK 调 claude.exe 子进程
        ↓
        BackendEvent 流回
        ↓
        转发给 WS / 存为 message
```

详见 [ARCHITECTURE.md §11](../../docs/ARCHITECTURE.md) 和源码注释。