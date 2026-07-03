# 开发注意事项 & 踩坑清单

> 按风险等级排序：⚠️ 致命 → ❗ 严重 → 💡 重要 → 📝 提示
>
> 来自 Claude Agent SDK 实测、Claude Code 子进程经验、SQLite/React/FastAPI 经验
>
> **本文档已对齐 [`PROMPT_FRAMEWORK.md`](./PROMPT_FRAMEWORK.md)**

---

## A. Claude Agent SDK 相关

### ⚠️ A1. CLI 子进程会泄漏，必须干净退出

**症状**：`claude.exe` 在后台残留，下次启动报 `Session ID already in use`，调试时偶发锁死。

**根因**：FastAPI 异常路径没触发 `disconnect()`，CLI 子进程被 OS 当 orphan 留着。

**修复**：
```python
# ✅ 正确：用 async with
async with ClaudeSDKClient(options=opts) as client:
    await client.query(task.prompt)
    async for msg in client.receive_response():
        ...
# __aexit__ 保证 disconnect

# ✅ 或 try/finally
async def also_good():
    client = ClaudeSDKClient(options=opts)
    try:
        await client.connect()
        await client.query(task.prompt)
        ...
    finally:
        await client.disconnect()
```

**监控代码**：
```python
def count_claude() -> int:
    out = subprocess.check_output(
        'tasklist /FI "IMAGENAME eq claude.exe"', shell=True, text=True,
    )
    return max(0, out.count("claude.exe") - 2)   # 减去 IDE 自己 + 表头

# 健康检查：> 4 报警
```

### ⚠️ A2. Session 文件锁是 OS 进程级

**症状**：
```
Error: Session ID abc-123 is already in use.
```
即使：
- 上一个 writer 已经 commit 完成
- 在完全不同的 Python 进程里
- 间隔了几秒甚至几分钟

**根因**：Claude Code 用 OS 文件锁保护 session JSONL。SDK 在 Python 进程退出时不会主动通知 CLI 释放——只有 CLI 进程自然死亡才会解锁。

**修复**：
```python
async def commit_and_release(work_item_id: str):
    commit = await save_commit_to_db(work_item_id)
    await ws_hub.broadcast({"type": "commit_created", "commit": commit})
    await client.disconnect()        # 显式断开
    await asyncio.sleep(0.2)         # 给 OS 时间回收文件锁
    await release_writer_lock()
    await trigger_reviewers(commit)
```

### ❗ A3. Session 是按 cwd 划分的

**症状**：用户在 UI 切换 workspace，发现之前会话没了。

**根因**：session 文件存在 `~/.claude/projects/<project-key-hash>/<session-id>.jsonl`，`<project-key-hash>` = cwd 的归一化 hash。

**修复**：
- UI 上钉死当前 `workspace_path`，中途禁止改
- DB 里冗余存 `workspace_path` 用于交叉检查

### ❗ A4. Session 文件无限增长

**症状**：跑 100+ 轮后，单个 session jsonl 可能 50MB+，重启时 CLI 加载慢。

**修复**：
- `session_store=InMemorySessionStore()`：不写磁盘
- 或定期 `fold_session_summary(session_id)` 折叠旧消息

### ❗ A5. 非官方端点不发 content_block_delta

**症状**：`include_partial_messages=True` 后，UI 看不到打字机效果。

**根因**：Claude Code SDK 期待 Anthropic API 发的 `event.type=content_block_delta`。MiniMax / 一些国内代理不实现。

**前端兼容写法**：
```typescript
if (msg.type === "agent_stream" && msg.delta_type === "text") {
    if (looksLikeFullSentence(msg.delta)) {
        replaceAgentText(msg.agent_profile_id, msg.delta);
    } else {
        appendAgentText(msg.agent_profile_id, msg.delta);
    }
}
```

或后端兜底：累积 N 毫秒没收到下一个 delta 就 flush。

### 💡 A6. AgentDefinition 字段是 camelCase

```python
# ❌ TypeError
AgentDefinition(disallowed_tools=["Bash"], max_turns=5)
# ✅
AgentDefinition(disallowedTools=["Bash"], maxTurns=5)
```
只有 `AgentDefinition` 是 camelCase；`ClaudeAgentOptions` 是 snake_case。

### 💡 A7. Hook 返回值用 `continue_` 不是 `continue`

```python
return {"continue_": True}   # 不是 "continue"
# async 同理 → async_
```

### 💡 A8. Hook 回调是并发派发

```python
# ❌ 不要依赖 hook1 完成后才跑 hook2
# ✅ 各 hook 必须独立；需要顺序时合并
```

### 💡 A9. Hook 超时要显式设

```python
HookMatcher(matcher="Bash", hooks=[v], timeout=120)
```

### 💡 A10. permission_mode 没有 "auto"

```python
PermissionMode = "default" | "acceptEdits" | "plan" | "dontAsk" | "bypassPermissions"
```

---

## B. Prompt 模板管理

### ⚠️ B1. Prompt 是协议不是字符串

**症状**：每个 agent 收到的 prompt 是临时拼的，每次都不一样 → 行为不可预测，调试噩梦。

**修复**：
- **强制走四层结构**：role baseline / stage / snapshot / action
- 模板存 Markdown 文件（git diff 友好）
- 启动 seed 进 DB，每次内容 hash 变 → `prompt_versions.version++`
- dev 期间 hot-reload，prod 用 DB 内容

### ❗ B2. 角色 system prompt 改了要 reload

**症状**：改了 `coordinator.md`，但 agent 行为没变。

**修复**：
```python
# agent_panel/prompts/loader.py
class PromptLoader:
    def reload_if_changed(self, template_path: str):
        new_hash = sha256(self.dir / template_path)
        if new_hash != self.repo.get_hash(template_path):
            self.invalidate_file_cache(template_path)
            self.repo.upsert_version(template_path, new_hash, ...)
            logger.warning(f"Template {template_path} reloaded")
```

UI 提示"模板已更新，正在运行中的 agent 是否重启？"。

### ❗ B3. Snapshot 太长会爆 token

**症状**：把整个 commit log 塞进 prompt，模型 context 不够用。

**修复**：
- snapshot 限制在 2-4K token
- 长历史用 RAG 检索（v1 简单版：只给最近 N 条 + 摘要）

### 💡 B4. 模板要避免硬编码常量

**错误**：模板里写"你的任务是处理 50 个以内的文件" — 实际任务可能是 5 个。

**修复**：用 `{{max_files}}` 变量，运行时注入。

### 💡 B5. 模板里别嵌示例代码

**错误**：system prompt 里贴 100 行代码示例 → 占 token，干扰注意力。

**修复**：few-shot 单独放 `templates/outputs/*.md`，按需注入。

---

## C. 多 Agent 协调

### ⚠️ C1. 用户插话 ≠ 立即杀进程

**症状**：用户一句话让 writer 写到一半崩了。

**修复**：
- 默认：agent 跑完当前 tool call，下个 turn 看到新消息
- 用户可显式 `interrupt: true` 才会立刻停
- 详见 PROMPT_FRAMEWORK §8.4

### ❗ C2. Coordinator 不被 @ 也得订阅

**症状**：用户直接 @writer 改了需求，coordinator 不知道 → 阶段切换时漏掉上下文。

**修复**：
```python
# MessageRouter.dispatch
coord = agent_manager.get("coordinator")
if coord and "coordinator" not in msg.mentions:
    await coord.wake_with(msg, interrupt=False)   # 不强插
```

### ❗ C3. Reviewer 用 resume= 看不到最新 commit

**症状**：writer commit → reviewer `resume=` → 看到的是 commit 前的状态。

**修复**：reviewer 的 prompt 显式注入"最新 commit 内容 + diff"，不要让 reviewer 自己 fetch。

### ❗ C4. Quorum 配置要支持覆盖

**场景**：不同 task 需要不同严格度。

**修复**：quorum 放在 `task.config_json` 里，不是全局固定。

```python
DEFAULT_QUORUM = 2
# task.config_json 里的 quorum 覆盖默认
```

### 💡 C5. agent 之间对话需要 thread 概念

**症状**：用户问 A 一句话，B 也回了，但用户看不到 A 给 B 的回复。

**修复**：所有回复必须带 `parent_id` 和 `thread_root_id`，UI 默认折叠非顶层消息。

---

## D. Git 集成

### ⚠️ D1. 没设置 git identity 会用全局配置

**症状**：writer commit 用了你全局的 GitHub 邮箱，不是 agent 邮箱。

**修复**：commit 前显式 set：
```python
await git_ops.set_identity(workspace, profile.git_user_name, profile.git_user_email)
# + 设置 commit author env vars（保险）
env["GIT_AUTHOR_NAME"] = profile.git_user_name
env["GIT_AUTHOR_EMAIL"] = profile.git_user_email
```

### ⚠️ D2. Workspace 不是 git repo 时怎么办

**症状**：用户给的路径是空目录，commit 失败。

**修复**：
- writer 启动时检查 `git status`，如果不是 repo → 自动 `git init`
- 在 panel 上提示用户"已自动初始化 git 仓库"

### ❗ D3. 多个 agent 共享一个 workspace 会互相覆盖

**症状**：writer A 写到一半，writer B 也开始写同一个文件 → 冲突。

**修复**：
- Writer Lock 设计就是为这个
- 同一 workspace 内同一时刻只有一个 writer
- 跨 workspace 互不影响

### ❗ D4. Hook 提醒 commit 太频繁会烦

**症状**：PostToolUse hook 每 30 秒提示"该 commit 了"，agent 被刷屏。

**修复**：
- 阈值 ≥ 10 分钟
- 只在 idle 状态提醒（不在等回复时）
- 用 session-level state 记录"上次 commit 时间"，不每次查 git

### 💡 D5. diff 文件大时 commit message 怎么写

**错误**：commit message 是"update" — 没意义。

**修复**：模板里规定：
```
WI-N: <一句话标题>

- 改了 X
- 修复了 Y
- 决策：用 Z 因为 W
```

writer 提交时强制按这个格式。

### 💡 D6. 跨平台的 git path 处理

Windows 用 `\\`，Unix 用 `/`。Python 的 `pathlib.Path` 处理；如果调 git 命令，用 list 传 args 不要拼字符串。

---

## E. 多 SDK 兼容

### ⚠️ E1. Backend 抽象要足够通用

**症状**：v1 写死了 Claude SDK 用法，换 Codex 时发现 80% 要重写。

**修复**：
- `AgentBackend` Protocol 只暴露最小接口（query / stream / resume / interrupt / list_sessions）
- ClaudeBackend 包 Claude SDK；CodexBackend stub 现在不实现，标 `NotImplementedError`

### ❗ E2. Session ID 格式不同

**症状**：Claude SDK session_id 是 UUID；Codex 可能是别的格式。

**修复**：
- DB 里 `session_id` 用 TEXT，不假设 UUID
- 启动时 SDK 调用方负责格式转换
- 前端不解析 session_id 结构（只当 opaque string）

### 💡 E3. 流式输出语义差异

**症状**：Claude SDK 发 `content_block_delta`；Codex 可能发完整文本或别的。

**修复**：
- Backend 在 stream 里 yield 自己的 `BackendEvent`
- 上层（Agent）统一处理 `BackendEvent`，不直接碰 SDK 类型

---

## F. 用户作为 Agent

### ⚠️ F1. 用户消息被插队到 agent 正在生成的 prompt 里

**症状**：用户发消息时 agent 正在 stream，新的 prompt 拼接导致输出混乱。

**修复**：
- 用户消息**先存 DB + 广播**
- 只有在 agent 完成当前 response（或 interrupt=true 时）才注入
- 不要并发往同一个 client session 写两个 query

### ❗ F2. coordinator 不知道用户的存在

**症状**：用户在群聊里插话，coordinator 不知道，阶段推进时漏掉需求变更。

**修复**：
- MessageRouter 默认唤醒 coordinator（即使没被 @）
- coordinator 的 prompt 包含"最近 N 条 user message"作为必读

### 💡 F3. 用户连续发消息要合并

**症状**：用户连发 5 条短消息，agent 被唤醒 5 次。

**修复**：
- 短期（5s 内）的连续 user message 合并为一条 batch
- agent 收到的是"用户在 X 秒内连续说：\n1. ...\n2. ...\n3. ..."

---

## G. Web App（React + FastAPI）

### ⚠️ G1. WebSocket 必然断

**修复**（前端）：
```typescript
function useWebSocket(url: string) {
    const wsRef = useRef<WebSocket | null>(null);
    const retry = useRef(0);

    const connect = () => {
        const ws = new WebSocket(url);
        ws.onopen = () => { retry.current = 0; ws.send(JSON.stringify({type:"subscribe_all"})); };
        ws.onclose = () => {
            const delay = Math.min(30000, 1000 * Math.pow(2, retry.current));
            retry.current++;
            setTimeout(connect, delay + Math.random() * 1000);
        };
        wsRef.current = ws;
    };
    useEffect(() => { connect(); }, []);
}
```

**后端**：广播时立即踢掉死连接。

### ❗ G2. SQLite 高并发写锁

**修复**：WAL + busy_timeout（见 DATA_MODEL.md）+ 每个请求独立 session。

### ❗ G3. React 频繁 setState 卡顿

**修复**：用 `useRef` 攒批，每 100ms flush 一次 setState。

### 💡 G4. Vite 代理 WebSocket

```ts
// vite.config.ts
server: { proxy: { "/ws": { target: "ws://localhost:8765", ws: true } } }
```

### 💡 G5. CORS

开发时 `allow_origins=["http://localhost:5173"]`；Tauri 模式 `["tauri://localhost"]`。

---

## H. 本地部署

### ⚠️ H1. 端口冲突

**修复**：启动探测 + 自动 +1。

### 💡 H2. 路径硬编码

```python
DATA_DIR = Path(os.environ.get("AGENT_PANEL_DATA_DIR", Path.home() / ".agent-panel"))
```

### 💡 H3. 启动顺序（Tauri 模式）

前端 wait_for_backend → 然后 render；Tauri Rust spawn backend 子进程。

### 💡 H4. 关窗时清理

```python
@asynccontextmanager
async def lifespan(app):
    yield
    await shutdown_all_agents()
    # 兜底
    subprocess.run(["taskkill","/F","/IM","claude.exe","/T"], capture_output=True)
```

---

## I. 可观测性

### 💡 I1. 关键事件必须埋点

存到 `events` 表：
- `lock.acquired / released`
- `commit.created`
- `decision.recorded`
- `wi.status_changed`
- `agent.crashed`
- `message.created`（抽样）

### 💡 I2. CLI stderr 必须捕获

```python
ClaudeAgentOptions(stderr=lambda s: logger.warning(f"[claude stderr] {s}"))
```

### 💡 I3. 给 SDK 调用加超时

```python
async with asyncio.timeout(120):
    async for msg in client.receive_response():
        if time.time() - last_ts > 60:
            await client.interrupt()
            break
```

### 💡 I4. 日志用 structlog + JSON 输出

便于聚合 / grep。

---

## J. 用户视角测试（不是单元测试）

> 用户指示："中间开发过程你需要多多的从用户视角使用产品进行测试，而不是简单的单元测试之类"

### ⚠️ J1. 不要只跑 pytest

**症状**：100% 单元测试通过，但用户打开产品发现流程跑不通。

**修复**：每个 milestone 必须跑**用户视角验证**：

1. **CLI 阶段**：把后端跑起来，模拟用户走一遍完整流程：
   ```bash
   # 启动后端
   uv run python -m agent_panel.main
   
   # 用户视角操作：创建任务 → 等 writer → 看 commit → 看 review → 看 done
   curl -X POST http://localhost:8765/api/tasks -d '{...}'
   ```
   观察输出、错误、UX 流畅度。

2. **后端阶段**：用 curl + websocat 模拟前端：
   ```bash
   # 模拟前端
   curl http://localhost:8765/api/health
   curl -X POST http://localhost:8765/api/messages -d '{...}'
   websocat ws://localhost:8765/ws
   ```
   验证 WS 实时事件、@mention 唤醒、阶段切换。

3. **前端阶段**：在浏览器里**实际打开**面板：
   - 创建任务
   - 看 agent 卡片的流式输出
   - 在消息框输入 @xxx 触发自动补全
   - 切换 group、添加 custom agent
   - 检查 console 报错、UI 卡顿、视觉问题

### ❗ J2. 测试报告要存档

**修复**：每个 milestone 写一份 `docs/USER_TEST_REPORTS/M{N}-<feature>.md`：
- 测试场景（用户视角）
- 实际跑通的步骤
- 发现的 bug
- 修复记录
- 截图（如有）

### 💡 J3. 用户视角测试 ≠ 集成测试

- 集成测试：自动验证 API 契约、DB schema、性能
- 用户视角测试：**手动跑完整流程**，像最终用户一样点来点去

---

## K. 一页速查

| 任务 | 关键配置 / 代码 |
|---|---|
| 启动 ClaudeSDKClient | `async with` 包，try/finally 兜底 |
| 续接已有 session | `resume="<sid>"`，**不是** `session_id=` |
| 让 reviewer 旁观 | `resume="<writer-sid>"` + `tools=[]` |
| 换模型 | `ClaudeAgentOptions(model="...")` |
| 触发 thinking | `ClaudeAgentOptions(thinking={"type":"adaptive"})` |
| 流式输出 | `include_partial_messages=True` + 兼容非流端点 |
| 捕获 stderr | `ClaudeAgentOptions(stderr=callback)` |
| 加 hook | `hooks={"PreToolUse":[HookMatcher(...)]}` |
| 限制 cost | `max_budget_usd=5.0` |
| 退出清理 | `await client.disconnect()` |
| 检查泄漏 | `tasklist /FI "IMAGENAME eq claude.exe"` |
| 触发 commit 提醒 | PostToolUse hook + 距上次 commit > 10min |
| git identity 切换 | `GIT_AUTHOR_NAME/EMAIL` env vars |