# Provider Abstraction (BACKENDS)

> v0.4 重构把 `backends/base.py`（Protocol + BaseBackend + dataclasses）
> 拆成 4 个文件：`types.py` / `provider.py` / `runtime.py` / `claude_provider.py`。
>
> 加新 provider 只需实现 `_get_or_create_client` 风格的 2 个方法。

## 1. 模块分工

```
backends/
├── types.py          # 纯 dataclass — 无业务逻辑
│   ├── PermissionPolicy
│   ├── ProviderCapabilities
│   ├── SessionCreateRequest    (含 profile_id / cwd / task_id / system_instruction / provider_options)
│   ├── ProviderSessionRef      (provider + external_id + profile_id + cwd + metadata)
│   ├── TurnRequest             (prompt + permission_policy + max_turns + provider_options)
│   ├── RuntimeEvent            (type ∈ {text_delta, thinking_delta, tool_started, tool_finished, usage, approval_requested, completed, failed})
│   ├── RuntimeResponse
│   └── ProviderError
│
├── provider.py       # Provider Protocol + registry（get_provider / available_providers / register_provider）
│
├── runtime.py        # AgentRuntimeService — 唯一拥有 session_id ↔ (profile_id, task_id) 映射的地方
│   ├── open_session(request)        → (ProviderSessionRef, resumed: bool)
│   ├── restore_external_session    → ProviderSessionRef  (reviewer 借 writer 用)
│   ├── list_sessions                → list[ProviderSessionRef]  (查自己 DB，不读 ~/.claude/)
│   ├── run_turn                     → AsyncIterator[RuntimeEvent]  (委派给 provider)
│   ├── cancel_turn / close_session  (委派给 provider)
│   └── _persist_session             (private — DB 写)
│
├── claude_provider.py # ClaudeCodeProvider — 当前唯一实现
├── codex.py          # stub
└── opencode.py       # stub
```

## 2. 加新 provider 的最小步骤

假设要加 `GeminiProvider`：

### 2.1 创建文件 `backends/gemini_provider.py`

```python
"""Gemini CLI provider adapter."""

from __future__ import annotations
from collections.abc import AsyncIterator

from agent_panel.backends.types import (
    PermissionPolicy, ProviderCapabilities, ProviderError,
    ProviderSessionRef, RuntimeEvent, SessionCreateRequest, TurnRequest,
)


class GeminiProvider:
    name = "gemini-cli"

    def __init__(self) -> None:
        # 推荐：缓存 client 按 external_id，避免每 wake 都 spawn 子进程
        self._clients: dict[str, "GenAIClient"] = {}

    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            streaming=True, resume=True, cancel=False,
            tool_events=True, interactive_approval=False,
            usage_reporting=True,
        )

    async def health_check(self) -> bool:
        try:
            import google.generativeai  # noqa: F401
            return True
        except ImportError:
            return False

    async def create_session(self, request: SessionCreateRequest) -> ProviderSessionRef:
        # 1. 建 client
        # 2. 跑一个 bootstrap prompt 拿 sid（参考 ClaudeCodeProvider._get_or_create_client 模式）
        # 3. 缓存 + 返回 ProviderSessionRef
        ...

    async def restore_session(self, session: ProviderSessionRef) -> ProviderSessionRef:
        if session.provider != self.name:
            raise ProviderError("session_provider_mismatch", ...)
        return session

    async def run_turn(
        self, session: ProviderSessionRef, request: TurnRequest,
    ) -> AsyncIterator[RuntimeEvent]:
        # 1. 复用缓存 client（不要每 turn 都新建）
        # 2. 调 SDK + 把 SDK 的事件映射成 RuntimeEvent
        ...

    async def cancel_turn(self, session: ProviderSessionRef) -> None:
        raise ProviderError("unsupported_capability", "...")

    async def close_session(self, session: ProviderSessionRef) -> None:
        # pop 缓存 + disconnect
        ...

    async def list_sessions(
        self, *, task_id=None, profile_id=None,
    ) -> list[ProviderSessionRef]:
        return []   # 默认：runtime 层用 DB 查
```

### 2.2 在 `backends/__init__.py` 注册

```python
from .gemini_provider import GeminiProvider

def register_builtin_backends() -> None:
    register_provider("claude-code", ClaudeCodeProvider)
    register_provider("codex", CodexProvider, implemented=False)
    register_provider("opencode", OpenCodeProvider, implemented=False)
    register_provider("gemini-cli", GeminiProvider)   # 新加
```

### 2.3 （可选）让用户能选

`AgentProfile.backend` 字段（字符串）已经能引用任意 provider name，无需 schema 变更。

UI 上 `frontend/src/pages/GroupManager.tsx` 的 backend select 是 hardcoded 三个选项：

```tsx
<option value="claude-code">claude-code</option>
<option value="codex">codex</option>
<option value="opencode">opencode</option>
```

如要把新 provider 暴露到 UI，改为从 `/api/health` 的 `available_backends` 字段动态填充（已在 backend 实现，前端可以读）。

### 2.4 测试

```python
# backend/tests/test_gemini_provider.py
from agent_panel.backends import GeminiProvider
from agent_panel.backends.types import SessionCreateRequest, TurnRequest

async def test_gemini_bootstrap_and_run():
    p = GeminiProvider()
    ref = await p.create_session(SessionCreateRequest(
        profile_id="tester", cwd="/tmp", task_id="T-1",
    ))
    assert ref.provider == "gemini-cli"
    events = [ev async for ev in p.run_turn(ref, TurnRequest(prompt="hi"))]
    assert any(ev.type == "completed" for ev in events)
    await p.close_session(ref)
```

## 3. Provider 必须实现的方法（来自 `AgentProvider` Protocol）

| 方法 | 必须？ | 默认实现 | 说明 |
|------|--------|----------|------|
| `name` (str class attr) | ✅ | — | 注册 key |
| `capabilities()` | ✅ | — | 声明能力（resume/cancel/tool_events/usage_reporting） |
| `health_check()` | ✅ | — | 探测 SDK 是否安装 |
| `create_session(request)` | ✅ | — | 返回 `ProviderSessionRef`；应缓存 client |
| `restore_session(ref)` | ✅ | — | 验证 provider 匹配；通常纯 pass-through |
| `run_turn(ref, request)` | ✅ | — | 异步生成 `RuntimeEvent` 流 |
| `cancel_turn(ref)` | ⚠️ 推荐 | `unsupported_capability` | Claude SDK 不支持 → raise |
| `close_session(ref)` | ⚠️ 推荐 | no-op | 必须 pop 缓存 + disconnect |
| `list_sessions(task_id, profile_id)` | ⚠️ 推荐 | `[]` | runtime 层用 DB 查，这个留空 |

## 4. 数据契约：`RuntimeEvent.type`

| Type | `data` 形状 | 触发 |
|------|------------|------|
| `text_delta` | `str` | SDK 文本片段 |
| `thinking_delta` | `str` | reasoning 块 |
| `tool_started` | `{id, name, input}` | 工具调用开始 |
| `tool_finished` | `{tool_use_id, content, is_error}` | 工具调用完成 |
| `usage` | `{input_tokens, output_tokens, ...}` | per-turn token 计数 |
| `approval_requested` | `{tool_name, args}` | SDK 要求用户审批（未在 claude_provider 实现） |
| `completed` | `{total_cost_usd, duration_ms, session_id, result, ...}` | 正常完成 |
| `failed` | 同上 + `is_error=True` + `errors=[...]` | 出错 |

**`Agent._emit` 必须能识别所有被生产的类型**（否则事件静默丢失）。
当前 `_emit` 处理：`text_delta` / `thinking_delta` / `tool_started` / `tool_finished` / `usage` / `completed` / `failed`。
`approval_requested` 走 `else: return`（不广播，但也不报错）。

## 5. Runtime 层的不变量

由 `AgentRuntimeService` 独家拥有：

- **session 唯一真理来源**：DB `agent_sessions` 表，按 `(profile_id, task_id, is_active=TRUE)` 查
- **不读 `~/.claude/`**：`list_sessions` 只查自己 DB（你之前的「不要读 claude 本地数据」要求）
- **provider failure → 不留泄漏**：如果 `create_session` 成功但 DB commit 失败，调 `provider.close_session(ref)` 兜底
- **per-task 绑定**：session key 含 `task_id`（v0.4 起）。删 task 只置 `is_active=False`，Claude jsonl 不动

```python
async def open_session(self, request: SessionCreateRequest) -> tuple[ProviderSessionRef, bool]:
    # 单 SessionLocal 包整段：SELECT → provider.create_session → AgentRepo.upsert_session → commit
    # 任一异常：log + provider.close_session + re-raise
    ...
```

## 6. Provider 客户端缓存模式（推荐）

参考 `ClaudeCodeProvider._get_or_create_client`：

```python
async def _get_or_create_client(self, *, cache_key, cwd, model, ...):
    if cache_key in self._clients:
        return self._clients[cache_key]
    client = SDKClient(options=...)
    await client.connect()
    self._clients[cache_key] = client
    return client
```

- **cache_key** 用 `external_id`（session 维度）— 跨 wake 复用
- **bootstrap 阶段 sid 未知的处理**：先用 placeholder UUID 缓存，第一次 query 拿到真 sid 后 `rekey`
- **close_session 必须 pop**：否则 memory leak

## 7. 不要做的事

| ❌ | 后果 |
|---|------|
| 在 `Provider` 里 import `agents/` 或 `orchestration/` | 抽象泄漏 + 循环依赖 |
| 在 `_emit` / `run_turn` 里读 `~/.claude/` 或任何本地文件 | 违反用户政策 |
| `run_turn` 里每次都 new client + connect + disconnect | per-wake 子进程 spawn 风暴 |
| 把 `RuntimeEvent.type` 加进 enum 但 `Agent._emit` 不处理 | 事件静默丢失 |
| Provider 抛通用 `Exception` 而非 `ProviderError(code, ...)` | runtime 层无法分类处理 |