# Testing (layers + fixtures + smoke scripts)

> 用户视角的 E2E 测试报告见 [`../../docs/USER_TEST_REPORTS/`](../../docs/USER_TEST_REPORTS/)。
> 本文讲**开发者测试**：单元 / 集成 / Mock 策略 / 跑测命令。

## 1. 测试分层

```mermaid
flowchart TB
    subgraph L1["L1: Unit"]
        M1["mock repo / provider<br/>assert 内部行为"]
    end
    subgraph L2["L2: Runtime integration"]
        M2["FakeDbSession<br/>FakeProvider<br/>真 runtime + mock SDK"]
    end
    subgraph L3["L3: API integration"]
        M3["TestClient<br/>真 FastAPI app<br/>真 DB（临时文件）"]
    end
    subgraph L4["L4: E2E / CLI smoke"]
        M4["真 backend 进程<br/>真 Claude SDK<br/>run_mvp.py"]
    end
    L1 --> L2 --> L3 --> L4
```

| 层 | 速度 | 依赖真实服务？ | 何时用 |
|---|------|--------------|--------|
| L1 | 极快（< 100ms） | 否 | 算法 / state machine / 边界条件 |
| L2 | 快（< 1s） | 否（fake SDK） | runtime 行为、session 持久化、Provider 接口 |
| L3 | 中（1-5s） | 是（临时 DB） | endpoint + repo + DB 一致性 |
| L4 | 慢（10s+） | 是（真 SDK + 真磁盘） | 用户视角冒烟 |

## 2. 跑测命令

```bash
cd backend

# 全部
PYTHONPATH=src python -m pytest tests/ -v

# 单文件
PYTHONPATH=src python -m pytest tests/test_provider_runtime.py -v

# 匹配 pattern
PYTHONPATH=src python -m pytest tests/ -k "bootstrap" -v

# 带覆盖率
PYTHONPATH=src python -m pytest tests/ --cov=agent_panel --cov-report=term-missing
```

需要 `pip install pytest-asyncio`（首次跑会警告）。

## 3. 现有测试一览

```
backend/tests/
├── test_provider_runtime.py
│   ├── test_runtime_creates_persists_and_aggregates   # open_session + upsert + run_turn_complete
│   ├── test_runtime_restores_existing_session         # resume 路径
│   ├── test_claude_provider_bootstrap_resume_and_events  # mock SDK 看 event 顺序
│   ├── test_claude_rejects_unmapped_permission_policy
│   └── test_registry_only_advertises_implemented_provider
│
└── test_smoke_provider.py
    └── test_live_smoke_contract_without_real_provider  # 不真打 SDK 的契约测试
```

## 4. Mock 模式

### 4.1 FakeDbSession（runtime 测试）

```python
class FakeDbSession:
    def __init__(self, existing=None):
        self.existing = existing
        self.added = []
        self.commits = 0

    async def __aenter__(self): return self
    async def __aexit__(self, *args): return None
    async def execute(self, stmt): return ScalarResult(self.existing)
    def add(self, row): self.added.append(row)
    async def commit(self): self.commits += 1
    async def flush(self): return None   # v0.4.3 起：AgentRepo.upsert_session 需要
```

> 用 `monkeypatch.setattr("agent_panel.backends.runtime.SessionLocal", lambda: session)`
> 注意：每次调用 `SessionLocal()` 都返回**新的** session 对象 — pre-build 一个队列再 pop。

### 4.2 FakeProvider（runtime 测试）

```python
class FakeProvider:
    name = "fake"

    def __init__(self):
        self.created = 0
        self.restored = 0

    async def create_session(self, request):
        self.created += 1
        return ProviderSessionRef("fake", "sid-new", request.profile_id, request.cwd)

    async def restore_session(self, session):
        self.restored += 1
        return session

    async def run_turn(self, session, request):
        yield RuntimeEvent("text_delta", "hello")
        yield RuntimeEvent("completed", {"total_cost_usd": 0.2, "duration_ms": 10})

    async def cancel_turn(self, session): return None
    async def close_session(self, session): return None
    async def list_sessions(self, **kw): return []
```

### 4.3 Mock Claude SDK（provider 测试）

```python
class Options:
    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)
        seen_options.append(kwargs)   # 断言调用参数

class Client:
    def __init__(self, options): self.options = options
    async def connect(self): return None
    async def disconnect(self): return None
    async def query(self, prompt): self.prompt = prompt
    async def receive_response(self):
        yield AssistantMessage([TextBlock("answer")])
        yield ResultMessage()   # session_id="claude-sid"

sdk = SimpleNamespace(
    AssistantMessage=AssistantMessage, ClaudeAgentOptions=Options,
    ClaudeSDKClient=Client, ResultMessage=ResultMessage,
    TextBlock=TextBlock, ToolUseBlock=ToolUseBlock, ToolResultBlock=ToolResultBlock,
)
monkeypatch.setitem(sys.modules, "claude_agent_sdk", sdk)
```

## 5. 测试场景 checklist

加新功能时，至少要写：

| 场景 | 用哪层 |
|------|--------|
| 正常路径（happy path） | L1 + L2 |
| 失败路径（raise + 异常类型） | L1 |
| 并发（asyncio.gather） | L1（用 `pytest.mark.asyncio`）|
| DB 写失败 → provider 资源回收 | L2（mock DB 抛异常） |
| 新加的 RuntimeEvent.type 被 _emit 处理 | L2 + L4 |
| API 端点 Pydantic 校验 | L3（TestClient + 错请求） |
| 用户能跑通完整流程 | L4（run_mvp.py） |

## 6. 写测试的常见坑

| 坑 | 解决 |
|---|---|
| 测试里 import `from agent_panel.main import create_app` 会触发 lifespan 副作用 | 用 `app = create_app()` 后**不**进 TestClient context manager，只调 router |
| `async with SessionLocal()` 在 mock 里忘了实现 `__aenter__/__aexit__` | 加 |
| `monkeypatch.setattr` target 写错（不是 module path） | 必须用 `agent_panel.<sub>.func`，不要 `agent_panel.<sub>.func.attr` |
| `pytest-asyncio` 没装 → async test 全 skip | `pip install pytest-asyncio` |
| FakeDbSession 缺 `flush()` → AgentRepo.upsert_session 报错 | v0.4.3 起 AgentRepo 用 `flush()`，FakeDbSession 必须有 |
| 真 `claude-agent-sdk` 没装 → `provider.health_check` 返回 False | 测试里 mock SDK 注入 |

## 7. CLI 端到端 smoke

```bash
# 1. 启动 backend（独立进程）
cd backend
PYTHONPATH=src python -m agent_panel.main &

# 2. 跑 CLI demo
PYTHONPATH=src python -m agent_panel.scripts.run_mvp \
    --workspace /tmp/test \
    --task "create hello.py"

# 3. 验证（curl）
curl http://localhost:8765/api/health
curl http://localhost:8765/api/tasks

# 4. 清理
kill %1
```

## 8. CI 集成（建议但未启用）

```yaml
# .github/workflows/test.yml
- run: pip install -e ".[dev]"
- run: PYTHONPATH=src pytest tests/ --maxfail=3
```

## 9. 不要做的事

| ❌ | 后果 |
|---|------|
| 单元测试里 `await asyncio.sleep(0.1)` 等真的异步 | 测试慢 + flaky |
| L3 测试改 `data/panel.db` | 破坏 dev 数据 |
| 在测试里创建真 Claude session | 烧钱 + 不可重现 |
| 测试只跑 happy path 不跑异常 | bug 漏到 prod |
| Mock 整个 backend SDK | 测的是 mock 不是真 SDK |