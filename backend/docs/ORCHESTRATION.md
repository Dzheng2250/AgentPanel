# Orchestration (Router + Loop + Quorum)

> 三块：消息路由（router）、每 work item 状态机（loop）、投票汇总（quorum）。
> Agent 行为 / session 生命周期见 [`AGENTS.md`](AGENTS.md) / [`BACKENDS.md`](BACKENDS.md)。

## 1. 模块拓扑

```
orchestration/
├── router.py       # MessageRouter.dispatch —— 任何消息的统一入口
├── loop.py         # OrchestrationLoop —— per-WI 状态机（commit → review → quorum）
└── quorum.py       # evaluate_quorum —— 投票计数 → 决定 WI 下一步状态
```

`MessageRouter` 是 inbound 入口（消息 → wake agent）；
`OrchestrationLoop` 是 outbound driver（commit → reviewer → decision → next）。

## 2. MessageRouter.dispatch 决策图（v0.3.1 + v0.3.2）

```mermaid
flowchart TD
    Start(["POST /api/messages<br/>body: task_id, content, mentions"])
    Start --> SaveDB["Step 1: MessageRepo.create<br/>+ commit"]
    SaveDB --> Broadcast["Step 2: WS broadcast<br/>message_created"]
    Broadcast --> Resolve["Step 3: 反查 task.group<br/>_resolve_group_members"]

    Resolve -->|task 无 / group 找不到| Fallback["无 task_id 路径：<br/>wake 所有 @mention<br/>+ coordinator"]
    Resolve -->|task 存在| GroupScoped["group-scoped 路径"]

    GroupScoped --> Filter["Step 4a: mentions ∩ group<br/>非成员 log warning + 跳过"]
    Filter --> Auto["Step 4b: _pick_auto_wake"]

    Auto --> CheckBusy{"任一 agent<br/>ctx.is_streaming<br/>== True?"}
    CheckBusy -->|Yes| SkipCoord["coordinator auto-wake<br/>跳过<br/>只收集"]
    CheckBusy -->|No| PickCoord["auto-wake = coordinator"]

    SkipCoord --> Continue["累计 wake_set"]
    PickCoord --> PickSingle{"group 恰好 1 个<br/>非 user 成员?"}
    PickSingle -->|Yes| PickSingle2["auto-wake = 它"]
    PickSingle -->|No| PickNone["auto-wake = None"]

    PickCoord --> Continue
    PickSingle2 --> Continue
    PickNone --> Continue

    Continue --> WakeLoop["Step 5: for agent in wake_set:<br/>get_or_create → _wake_agent"]
    Fallback --> WakeLoop
    WakeLoop --> Audit["Step 6: audit event"]

    Audit --> Done(["done"])
```

### 2.1 Group-scoped 规则（v0.3.1）

```python
if group_members is not None:
    member_set = set(group_members)
    # 4a. @mention 过滤：仅 group 内的唤醒
    for agent_id in mentions or []:
        if agent_id in member_set: _add(agent_id)
        else: log.info(f"skip mention {agent_id} - not in group")
    # 4b. auto-wake 候选
    auto = _pick_auto_wake(group_members, seen)
    if auto: _add(auto)
else:
    # 无 task（system 类消息）：fallback 老行为
    for agent_id in mentions or []: _add(agent_id)
    _add("coordinator")
```

**含义**：user 给 task 发消息时，**只有 task.group 的成员**才会被唤醒，
不在 group 里的 `@mention` 被静默忽略并 log warning。

### 2.2 Coordinator busy-gate（v0.3.2）

```python
def _pick_auto_wake(group_members, already_in):
    if "coordinator" in group_members and "coordinator" not in already_in:
        if _any_agent_busy():
            log.info("skip coordinator auto-wake: another agent still streaming")
            # → 返回 None，coordinator 这次不醒
        else:
            return "coordinator"
    non_user = [m for m in group_members if m != "user"]
    if len(non_user) == 1 and non_user[0] not in already_in:
        return non_user[0]
    return None
```

**含义**：若任何 agent（不一定是 coordinator）正在 streaming，
coordinator **这次不醒**，但消息照常落 DB + WS 广播 — coordinator 仅"收集"。

### 2.3 Explicit @mention 不受 busy-gate 影响

`@coordinator` 走 step 4a（mentions 过滤），不走 4b（auto-wake）。
所以用户/agent 显式点名 coordinator 时，无论是否 busy 都会真的 wake。

## 3. OrchestrationLoop 状态机（per work item）

```mermaid
stateDiagram-v2
    [*] --> pending: ArchitectAgent.plan 拆分
    pending --> planned: trigger_planning<br/>(写入 sequence + status=planned)
    planned --> executing: writer claim<br/>work_items.claim
    executing --> reviewing: writer commit<br/>/api/work-items/{id}/commit
    reviewing --> reviewing: reviewer decision<br/>(累计 votes)
    reviewing --> summarizing: quorum.reached<br/>(approve ≥ quorum)
    reviewing --> executing: next_status==writing<br/>(_wake_writer_for_revision)
    summarizing --> done: writer submit_summary
    done --> [*]

    note right of reviewing
      handle_decision 每次都：
      1. INSERT decisions
      2. update WI votes
      3. evaluate_quorum
      4. 决定 next_status
    end note
```

### 3.1 handle_commit 流程（writer commit 后）

```mermaid
sequenceDiagram
    autonumber
    participant API as api/work_items
    participant Loop as OrchestrationLoop
    participant Repo
    participant Router
    participant Reviewer

    API->>Loop: handle_commit(work_item_id, what/why/how, files_changed, commit_sha, session_id, ...)
    
    par 事务段
        Loop->>Repo: get WI + get task
        Loop->>Router: dispatch(commit_ref message, attachments)
        Loop->>Repo: update_status(work_item_id, "reviewing")
        Loop->>Repo: reset_votes(work_item_id)
        Loop->>Repo: append event "commit.created"
        Loop->>Repo: lock.force_release
    end
    
    Loop->>Repo: get task + members<br/>筛选 role=="reviewer"
    
    loop for each reviewer profile
        Loop->>Reviewer: review_commit(<br/>commit, work_item_id, ...,<br/>writer_session_id, ...)
        Note over Reviewer: 借 writer session<br/>唤醒 + 跑 prompt
        Reviewer->>Router: (via wake_with → run_turn → _emit)
    end
```

### 3.2 Quorum 规则（`orchestration/quorum.py:evaluate_quorum`）

```python
@dataclass
class QuorumResult:
    reached: bool           # True if reached decision
    next_status: str        # "summarizing" | "writing" | None
    approve: int
    reject: int
```

| 当前 tally | 结果 |
|-----------|------|
| `approve ≥ required` | `reached=True`, `next_status="summarizing"` |
| `block > 0` (有 reviewer block) | `reached=False`, `next_status="writing"`（强制返工） |
| `reject > 0` | `reached=False`, `next_status="writing"` |
| 其他 | 继续等更多 decision |

`required` 来自 `settings.default_quorum`（CONFIG.md）。

## 4. WriterLock 并发约束

每个 work item 同时只能有一个 writer active。详见 [`core/writer_lock.py`](../../src/agent_panel/core/writer_lock.py)。

```mermaid
sequenceDiagram
    autonumber
    participant API as /work-items/{id}/claim
    participant Lock as WriterLock
    participant Repo

    API->>Lock: acquire(work_item_id, session_id, profile_id, role)
    Lock->>Repo: try SET writer + heartbeat ts
    alt 已有 writer 且未超时
        Lock-->>API: LockHeldError → 409 Conflict
    else 空闲 或 上一个心跳超时
        Lock-->>API: lock_token
    end
    
    Note over API,Lock: writer 跑任务中，每 30s heartbeat
    
    API->>Lock: heartbeat(token) → 续约
    API->>Lock: release(token) → 释放
    
    alt 异常退出没 release
        Lock->>Repo: 定时 watchdog 扫描超时<br/>(watchdog_interval_seconds)
        Lock->>Lock: 强制 force_release
    end
```

## 5. WS 事件总线（`core/ws_hub.py`）

```mermaid
flowchart LR
    subgraph Producers
        Router["MessageRouter._safe_emit"]
        Agent["Agent._emit"]
        API["api endpoints"]
    end

    Hub["WSHub singleton<br/>ConnectionManager"]

    subgraph Consumers
        Browser[Browser tabs<br/>/ws]
    end
    
    Producers --> Hub
    Hub -->|broadcast to all| Browser
```

WSHub 是**单进程内存**广播，多 backend 进程需要外部 pub/sub（当前不实现）。
Event payload shape 见 [`API.md` §3](API.md)。

## 6. 改动 checklist

- 改 `MessageRouter.dispatch` 任何一步：检查 Step 1-7 的不变量（DB 存、WS 广播、group scope、auto-wake 规则、gentle 标记）
- 改 `_pick_auto_wake` / `_any_agent_busy`：不要破坏"explicit @mention 不被 gate 影响"规则
- 改 `OrchestrationLoop.handle_*`：保持 `lock.force_release` 在事务段内
- 改 `evaluate_quorum`：保证 dataclass 字段稳定（API 解析依赖）
- 新增状态转换：先更新本文件 §3 的状态图

## 7. 不要做的事

| ❌ | 后果 |
|---|------|
| `await self.router.dispatch(...)` from inside agent.wake_with | 无限循环 |
| 在 `dispatch` 的 step 5 `await` 唤醒 agent | 阻塞 API 响应；应 `asyncio.create_task(_wake_agent(...))` |
| 让 coordinator auto-wake 不受 busy-gate | 又被 wake_with 里的 interrupt 反复打断 |
| 改 quorum 规则不更新 dataclass 字段 | 前端解析失败 |
| WriterLock release 在事务段外 | DB 写失败但 lock 已放 → 下一 writer 抢到 → 旧 writer 还在跑 |
| 在 WSHub 里 await 慢操作 | 阻塞所有 WS 广播 |