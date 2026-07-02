# 开发注意事项 & 踩坑清单

> 来自 Claude Agent SDK 实测、FastAPI / SQLite / React 经验
>
> 按风险等级排序：⚠️ 致命 → ❗ 严重 → 💡 重要 → 📝 提示

---

## A. Claude Agent SDK 相关

### ⚠️ A1. CLI 子进程会泄漏，必须干净退出

**症状**：`claude.exe` 在后台残留，下次启动报 `Session ID already in use`，调试时偶发锁死。

**根因**：FastAPI 异常路径没触发 `disconnect()`，CLI 子进程被 OS 当 orphan 留着。

**修复**：
```python
# ❌ 错误
async def bad_handler():
    client = ClaudeSDKClient(options=opts)
    await client.query(task.prompt)
    async for msg in client.receive_response():
        if some_condition(msg):
            raise RuntimeError("oops")
    # 异常路径：client 没 disconnect → 子进程泄漏

# ✅ 正确：用 async with
async def good_handler():
    async with ClaudeSDKClient(options=opts) as client:
        await client.query(task.prompt)
        async for msg in client.receive_response():
            if some_condition(msg):
                raise RuntimeError("oops")
    # __aexit__ 保证 disconnect

# ✅ 或者 try/finally
async def also_good():
    client = ClaudeSDKClient(options=opts)
    try:
        await client.connect()
        await client.query(task.prompt)
        ...
    finally:
        await client.disconnect()
```

**监控代码**（启动时 + 定期跑）：
```python
import subprocess
def count_claude() -> int:
    out = subprocess.check_output(
        'tasklist /FI "IMAGENAME eq claude.exe"',
        shell=True, text=True,
    )
    # 减去表头 + IDE 自身的 2 个
    return max(0, out.count("claude.exe") - 2)

# 健康检查
if count_claude() > 4:
    logger.warning("疑似子进程泄漏，强制清理")
    # 谨慎：只杀明显是 SDK 启动的（PID + 启动时间）
```

---

### ⚠️ A2. Session 文件锁是 OS 进程级

**症状**：
```
Error: Session ID abc-123 is already in use.
```
即使：
- 上一个 writer 已经 commit 完成
- 在完全不同的 Python 进程里
- 间隔了几秒甚至几分钟

**根因**：Claude Code 用 OS 文件锁保护 session JSONL，防止并发写入。SDK 在 Python 进程退出时**不会主动通知 CLI 释放**——只有 CLI 进程自然死亡才会解锁。

**修复**：
```python
# commit 完先 disconnect，再睡 200ms 释放锁
async def commit_and_release(work_item_id: str):
    commit = await save_commit_to_db(work_item_id)
    await ws.broadcast({"type": "commit_created", "commit": commit})
    await client.disconnect()        # 显式断开
    await asyncio.sleep(0.2)         # 给 OS 时间回收文件锁
    await release_writer_lock()
    await trigger_reviewers(commit)  # reviewer 用 resume= 重新打开
```

---

### ❗ A3. Session 是按 cwd 划分的

**症状**：用户在 UI 上"切换到目录 A 然后回到目录 B"，发现之前在 A 的会话没了。

**根因**：session 文件存在
`~/.claude/projects/<project-key-hash>/<session-id>.jsonl`
其中 `<project-key-hash>` = `cwd` 的归一化 hash。**切换 cwd = 切换 session 域。**

**修复**：
- UI 上把当前 `workspace_path` 钉死，禁止中途改
- 如果要"移动会话到新目录"，需要手动 `cp` 文件 + 修改 hash
- 数据库里冗余存 `workspace_path` 用于交叉检查

---

### ❗ A4. Session 文件无限增长

**症状**：跑 100+ 轮后，单个 session jsonl 文件可能 50MB+，重启时 CLI 加载慢。

**修复**：
- SDK 内置 `InMemorySessionStore()`：每次 flush 都清理已写出的 transcript
- 或定期调 `fold_session_summary(session_id)` 把旧消息折叠成摘要
- 触发时机：commit 完 / WI 完成 / session 超过 1MB

```python
options = ClaudeAgentOptions(
    session_store=InMemorySessionStore(),  # 不写磁盘
    # 或自定义 store，写到压缩文件
)
```

---

### ❗ A5. 非官方端点（MiniMax 等）不发 content_block_delta

**症状**：用 `include_partial_messages=True` 后，UI 上看不到"打字机"效果，只看到一段段完整文本蹦出来。

**根因**：Claude Code SDK 期待 Anthropic API 发的 `event.type=content_block_delta`。MiniMax / 一些国内代理不实现这个事件，直接发完整 `text` block。

**前端兼容写法**：
```typescript
// 收到 agent_stream 消息时
const msg = parseWsMessage(raw);
if (msg.type === "agent_stream" && msg.delta_type === "text") {
    if (looksLikeFullSentence(msg.delta)) {
        // 非流式：直接显示完整文本
        replaceAgentText(msg.session_id, msg.delta);
    } else {
        // 真流式：追加
        appendAgentText(msg.session_id, msg.delta);
    }
}

function looksLikeFullSentence(s: string): boolean {
    // MiniMax 一次发整段，端点有标点；流式则是片段
    return s.length > 20 && /[。.!?]/.test(s.slice(-3));
}
```

或后端兜底：累积 N 毫秒没收到下一个 delta 就 flush。

---

### 💡 A6. AgentDefinition 字段是 camelCase

**症状**：用 `AgentDefinition(disallowed_tools=[...])` 报 `TypeError: unexpected keyword argument`。

**修复**：
```python
# ❌ 错误
AgentDefinition(disallowed_tools=["Bash"], max_turns=5, permission_mode="plan")
# ✅ 正确
AgentDefinition(
    disallowedTools=["Bash"],   # camelCase
    maxTurns=5,
    permissionMode="plan",
    initialPrompt="先读 README",
)
```

只有 `AgentDefinition` 字段是 camelCase；`ClaudeAgentOptions` 字段是 snake_case。

---

### 💡 A7. Hook 返回值用 `continue_` 不是 `continue`

```python
# ❌
async def my_hook(input, tool_use_id, ctx):
    return {"continue": True}   # Python 关键字

# ✅
async def my_hook(input, tool_use_id, ctx):
    return {"continue_": True}  # SDK 自动转换
```

`async` 同理 → `async_`。

---

### 💡 A8. Hook 回调是并发派发

**症状**：注册了 `PreToolUse` 的 [HookMatcher A, HookMatcher B]，A 完成前 B 不会等。

**修复**：
- 各 hook 必须独立
- 不要让 hook1 的输出喂给 hook2
- 需要顺序时合并到一个 hook 里

---

### 💡 A9. Hook 超时要显式设

```python
HookMatcher(
    matcher="Bash",
    hooks=[my_validator],
    timeout=120,   # ← 默认 60s，复杂 bash 验证可能不够
)
```

否则 hook 超时 = 工具调用整体失败。

---

### 💡 A10. 不存在的 permission_mode: "auto"

```python
# ❌ TypeError
ClaudeAgentOptions(permission_mode="auto")

# ✅ 有效值（来自官方 Literal）
PermissionMode = "default" | "acceptEdits" | "plan" | "dontAsk" | "bypassPermissions"
```

---

## B. 多 Agent 协调相关

### ⚠️ B1. 死锁：writer 等 review，review 等 writer

**场景**：
```
Writer 持有 lock，commit 后等 reviewer 投票
Reviewer 收到 commit，看 commit 内容，但 commit 里有指向 writer 的 pointer
Writer 想继续做下个 WI，要等"全部 approve"才推进
Reviewer 想发表意见，但 lock 还被 Writer 占着
```

**修复**：
- commit 后 Writer **必须**立即释放 lock（不要等 reviewer）
- Reviewer 加载 writer session 用 `resume="<sid>"`，**不持 lock**
- Reviewer 只读不写，不可能 deadlock

```python
# ❌ 错误：commit 后还想占着 lock
async def writer_loop():
    await claim_lock(wi_id)
    await do_work()
    await commit(wi_id)
    await wait_for_approval()        # ← 阻塞
    release_lock(wi_id)             # 太晚了

# ✅ 正确：commit → 立即释放 → 等异步通知
async def writer_loop():
    await claim_lock(wi_id)
    await do_work()
    await commit(wi_id)
    release_lock(wi_id)             # 立刻释放
    # 评审结果通过 ws 推回来，不阻塞 writer
```

---

### ❗ B2. Reviewer 看到的是过期快照

**场景**：Reviewer A `resume=` writer session 加载历史；writer 紧接着改了第二轮；A 看到的还是第一轮的 commit。

**修复**：commit 数据库里存 `commit_snapshot`（commit 内容 + session_id + ts），Reviewer 评论**基于 commit id**，不直接读 session。

```python
# 评论时绑定 commit_id
Comment(
    work_item_id=wi_id,
    commit_id=commit.id,    # ← 锚定到具体 commit
    text="password 字段...",
    verdict="request_changes",
)
```

---

### ❗ B3. Token 成本失控

**场景**：4 个 agent × 200k context × 100 轮 = 80M tokens，$400+ 一夜。

**修复**：
```python
class CostGuard:
    def __init__(self, daily_budget_usd: float = 5.0):
        self.daily_budget = daily_budget_usd
        self.today_spent = 0.0

    async def check_before_query(self, agent_role: str, prompt: str):
        if self.today_spent >= self.daily_budget:
            raise CostBudgetExceeded()

    def record(self, session_id: str, cost_usd: float):
        self.today_spent += cost_usd
        db.execute("UPDATE agent_sessions SET total_cost_usd = total_cost_usd + ? WHERE session_id = ?",
                   cost_usd, session_id)
```

---

### ❗ B4. Quorum 定义模糊

**场景**：3 个 reviewer，1 approve、1 reject、1 超时未投。算通过还是拒绝？

**修复**：明确策略（在 settings 里配置）：
```python
@dataclass
class QuorumPolicy:
    required_approves: int = 2              # 至少 N 个 approve
    max_rejects: int = 1                    # 超过 N 个 reject 则拒
    on_timeout: Literal["approve", "reject", "escalate"] = "escalate"
    veto_roles: list[str] = ["reviewer-security"]  # 这些角色的 block 立即否决
```

---

### 💡 B5. 角色分配硬编码会让流程死板

**错误**：固定 "backend-engineer 永远写 WI-2"。

**正确**：Planner 在拆解时**指定建议的 writer role**，但允许用户 / Watchdog 改：
```python
class WorkItem(Base):
    suggested_writer_role: Mapped[str | None]  # Planner 建议，不强制
```

---

## C. Web 应用相关（React + FastAPI）

### ⚠️ C1. WebSocket 必然断

**触发**：浏览器切后台、网络抖动、IDE 重启、FastAPI 重载。

**修复**：
```typescript
// 前端 useWebSocket.ts
function useWebSocket(url: string) {
  const wsRef = useRef<WebSocket | null>(null);
  const reconnect = useRef(0);

  const connect = () => {
    const ws = new WebSocket(url);
    ws.onopen = () => {
      reconnect.current = 0;
      ws.send(JSON.stringify({ type: "subscribe_all" }));
    };
    ws.onclose = () => {
      const delay = Math.min(30000, 1000 * Math.pow(2, reconnect.current));
      reconnect.current += 1;
      setTimeout(connect, delay + Math.random() * 1000);
    };
    ws.onerror = (e) => console.error("WS error", e);
    wsRef.current = ws;
  };

  useEffect(() => { connect(); return () => wsRef.current?.close(); }, []);
}
```

**后端**：消息发不出去立即从 hub 移除，不要等超时：
```python
async def broadcast(self, msg: dict):
    dead = []
    for ws in self.active:
        try:
            await ws.send_json(msg)
        except (WebSocketDisconnect, RuntimeError):
            dead.append(ws)
    for ws in dead:
        self.active.discard(ws)
```

---

### ❗ C2. SQLite 高并发写锁

**症状**：WebSocket 推 4 个 agent 流时频繁报 `database is locked`。

**修复**：开 WAL + busy_timeout：
```python
PRAGMA journal_mode = WAL;        # 读不阻塞写
PRAGMA busy_timeout = 5000;       # 写等 5s
PRAGMA synchronous = NORMAL;      # 不强制 fsync
```

每个请求**用独立的 session**，不要在 WebSocket handler 里复用：
```python
@app.post("/api/work_items/{id}/commit")
async def commit(id: str, body: CommitBody):
    async with SessionLocal() as session:    # ← 新连接
        async with session.begin():
            # 写 commit + 更新 WI 状态
            ...
```

---

### ❗ C3. React 频繁 setState 卡顿

**症状**：流式输出时浏览器卡。

**修复**：用 `useRef` 攒批，每 100ms flush 一次：
```typescript
function AgentStream({ sessionId }: Props) {
  const buffer = useRef("");
  const flushTimer = useRef<NodeJS.Timeout>();

  const onDelta = (delta: string) => {
    buffer.current += delta;
    if (!flushTimer.current) {
      flushTimer.current = setTimeout(() => {
        setText(t => t + buffer.current);  // ← 批量更新
        buffer.current = "";
        flushTimer.current = null;
      }, 100);
    }
  };
}
```

或用 `react-window` 虚拟滚动长消息列表。

---

### 💡 C4. CORS 在开发时是麻烦

**修复**：
```python
# main.py
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
```
Tauri 打包后改 `allow_origins=["tauri://localhost"]` 或完全去掉（CORS 是浏览器限制）。

---

### 💡 C5. Vite 代理 WebSocket

`vite.config.ts`：
```ts
export default defineConfig({
  server: {
    proxy: {
      "/api": "http://localhost:8000",
      "/ws": { target: "ws://localhost:8000", ws: true },
    },
  },
});
```

否则浏览器会因 mixed content / 跨域失败。

---

## D. 本地部署相关

### ⚠️ D1. 端口冲突

**症状**：8000 / 5173 被占用，启动失败。

**修复**：启动时探测 + 自动 +1：
```python
def find_free_port(start: int) -> int:
    import socket
    for p in range(start, start + 100):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
    raise RuntimeError("No free port")
```

---

### 💡 D2. 路径硬编码

**错误**：
```python
WORKSPACE = "D:\\my-project"
DB_PATH = "/home/me/panel.db"
```

**正确**：
```python
import os
from pathlib import Path

DATA_DIR = Path(os.environ.get("AGENT_PANEL_DATA_DIR",
                                 Path.home() / ".agent-panel"))
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "panel.db"
WORKSPACE = Path(os.environ.get("WORKSPACE", Path.cwd()))
```

---

### 💡 D3. 启动顺序（Tauri 模式）

**问题**：前端启动时 FastAPI 还没起，fetch 失败白屏。

**修复**：
```typescript
// 前端 main.tsx
async function bootstrap() {
  for (let i = 0; i < 60; i++) {
    try {
      const r = await fetch("/api/health");
      if (r.ok) break;
    } catch {}
    await new Promise(r => setTimeout(r, 500));
  }
  ReactDOM.createRoot(...).render(<App />);
}
bootstrap();
```

**Tauri Rust 端**：
```rust
// 启动 FastAPI 作为子进程
tauri::Builder::default()
    .setup(|app| {
        std::process::Command::new("./agent-panel-backend")
            .spawn()?;
        Ok(())
    })
```

---

### 💡 D4. 关窗时清理子进程

**问题**：用户关 Tauri 窗口，FastAPI 死了，但 CLI 子进程还活着。

**修复**（FastAPI lifespan）：
```python
from contextlib import asynccontextmanager

@asynccontextmanager
async def lifespan(app: FastAPI):
    await startup()
    try:
        yield
    finally:
        await shutdown()   # 关所有 agent client

async def shutdown():
    logger.info("Shutting down, disconnecting all agents...")
    for client in agent_manager.all_clients():
        try:
            await asyncio.wait_for(client.disconnect(), timeout=3.0)
        except (asyncio.TimeoutError, Exception) as e:
            logger.warning(f"disconnect failed: {e}")
    # 最后兜底：kill 残留
    import subprocess
    subprocess.run(["taskkill", "/F", "/IM", "claude.exe", "/T"],
                   capture_output=True)
```

---

## E. 可观测性 / 调试

### 💡 E1. 关键事件必须埋点

| 事件 | 应该记录什么 |
|---|---|
| `lock.acquired` | session_id, work_item_id, agent_role |
| `lock.released` | 原因（committed / aborted / timeout） |
| `commit.created` | work_item_id, files_changed 数, cost_usd |
| `comment.created` | author_role, verdict, severity |
| `wi.status_changed` | from → to |
| `agent.crashed` | session_id, error, 最近 10 条消息 |

存到 `events` 表（append-only），既能审计又能重放。

---

### 💡 E2. CLI stderr 必须捕获

```python
opts = ClaudeAgentOptions(
    stderr=lambda s: logger.warning(f"[claude stderr] {s}"),
)
```

否则 Claude 报的错你看不到。

---

### 💡 E3. 给 SDK 加心跳

CLI 可能因为网络问题卡住。设超时：
```python
async with asyncio.timeout(120):   # Python 3.11+
    async for msg in client.receive_response():
        ...
```

或：
```python
async for msg in client.receive_response():
    if time.time() - last_msg_ts > 60:
        logger.error("60s 没消息，疑似卡死")
        await client.interrupt()
        break
```

---

### 💡 E4. 日志用 structlog

```python
import structlog
log = structlog.get_logger()

log.info("writer_committed",
         work_item_id=wi.id,
         files_changed=len(commit.files_changed),
         cost_usd=commit.cost_usd)
```

JSON 输出便于后期 grep / 聚合。

---

## F. 一页速查清单

| 任务 | 关键配置 / 代码 |
|---|---|
| 启动 ClaudeSDKClient | `async with` 包，try/finally 兜底 |
| 续接已有 session | `resume="<sid>"`，**不是** `session_id=` |
| 让 reviewer 旁观 | `resume="<writer-sid>"` + `tools=[]` |
| 换模型 | `ClaudeAgentOptions(model="...")` 或运行时 `client.set_model(...)` |
| 触发 thinking | `ClaudeAgentOptions(thinking={"type":"adaptive"})` |
| 流式输出 | `include_partial_messages=True` + 兼容非流端点 |
| 捕获 stderr | `ClaudeAgentOptions(stderr=callback)` |
| 加 hook | `ClaudeAgentOptions(hooks={"PreToolUse":[HookMatcher(...)]})` |
| 限制 cost | `max_budget_usd=5.0` |
| 退出清理 | `await client.disconnect()` |
| 检查泄漏 | `tasklist /FI "IMAGENAME eq claude.exe"` |