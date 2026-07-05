# Prompt Framework

> 多 Agent 协作的 Prompt 模板协议层
>
> 本文档定义**所有 agent 之间的对话、思考、产出**应该用什么 prompt 来驱动。
> 模板不是字符串拼接，而是**协议**。

---

## 1. 设计原则

### 1.1 四层 Prompt 结构

每个 agent 收到的 prompt 由四层组成：

| 层 | 作用 | 变化频率 |
|---|---|---|
| **Role Baseline** | "你是谁、能干什么、原则是什么" | 几乎不变 |
| **Stage Instructions** | "当前在什么阶段、该做什么" | 随 WI 阶段变化 |
| **Context Snapshot** | "当前任务/WI 状态、相关文件、上轮消息" | 每次调用都新生成 |
| **Action Trigger** | "为什么被打扰、要做什么具体动作" | 触发事件决定 |

```
┌────────────────────────────────────────────────────────┐
│ Role Baseline (固定)                                    │
│   └─ "你是 Backend Implementer...你的原则是..."           │
├────────────────────────────────────────────────────────┤
│ Stage Instructions (随阶段)                              │
│   └─ "你现在在 executing 阶段。Writer 抢到 lock 才能..."   │
├────────────────────────────────────────────────────────┤
│ Context Snapshot (每次新)                                │
│   └─ "WI-3 描述: ... 最近 commit: ... 文件 diff: ..."     │
├────────────────────────────────────────────────────────┤
│ Action Trigger (事件决定)                                │
│   └─ "用户 @了你说: '你应该用 PostgreSQL 而不是 SQLite'"   │
└────────────────────────────────────────────────────────┘
```

### 1.2 协议而非临时

- **同一输入产生同一输出**：prompt 渲染必须 deterministic，方便调试和重放
- **所有交互都是消息**：commit / 评论 / 计划 / 总结 / 提问 / 通知都是 `Message` 记录的不同 `type`
- **@mention = 路由 + 唤醒**：被 @ 的 agent 真的会收到新 prompt（不是仅 UI 显示）

### 1.3 用户作为一等 agent

- `user` 是不走 LLM 的特殊 agent
- 拥有所有权限（创建任务、@ 任何人、中断、修改）
- 在 aligning / executing / reviewing 任何阶段都可发消息

---

## 2. Agent 三层体系

```
System Level（永远存在，不属于任何组）
├── user                — 用户本人
└── coordinator         — 协调者，跨场景通用

Group Level（按业务场景分组，可多个并存）
└── software-dev        ← 当前唯一内置组
    ├── architect
    ├── product-owner
    ├── backend-impl / frontend-impl / data-impl / devops-impl
    └── code-reviewer / security-reviewer / test-reviewer / docs-reviewer

Custom Agents（用户自定义，可加入任意组）
└── custom-* （用户在 UI 创建，role="custom"）
```

详细定义见 [§3 Agent 清单](#3-agent-清单) 和 [§4 内置组](#4-内置组软件开发组)。

---

## 3. Agent 清单

### 3.1 系统级 Agent

#### user
| 字段 | 值 |
|---|---|
| id | `user` |
| display | 你 |
| role | `user` |
| backend | `null`（无 LLM，纯人输入） |
| capabilities | `["*"]` |
| git_user_name | 你的名字 |
| git_user_email | 你的邮箱 |
| 可被删除 | ❌ |
| 可被 @ | n/a |
| 可 @ | 任何人 |
| 可发消息类型 | `text / instruction / clarification / approval` |

#### coordinator
| 字段 | 值 |
|---|---|
| id | `coordinator` |
| display | 协调者 |
| role | `facilitator` |
| backend | `claude-code` |
| capabilities | `["facilitation", "synthesis", "progress-tracking", "intervention"]` |
| git_user_name | `Coordinator` |
| git_user_email | `claude@anthropic.com` |
| system_prompt 模板 | `prompts/templates/roles/coordinator.md` |
| 核心职责 | aligning 阶段主持、追问需求、整理共识、推进阶段、提醒挂目标、超时检测、阶段总结归档 |

**关键行为**：
- aligning 阶段开始时主动发问（"你的具体期望是什么？验收标准？约束？"）
- 检测某 agent 长时间没响应 → 主动 @ 它或 ping 用户
- 阶段切换时广播事件 + 简短状态说明
- 阶段结束时自动归档关键决策到 `decision_log`（详情看 PITFALLS / DATA_MODEL）

<!-- TODO: 用户填 coordinator.md 的具体 system prompt -->

### 3.2 内置组 software-dev 的 Agent

#### architect
| 字段 | 值 |
|---|---|
| id | `architect` |
| display | 架构师 |
| role | `planner` |
| capabilities | `["system-design", "tech-selection", "task-decomposition"]` |
| git_user_name | `Architect` |
| git_user_email | `claude@anthropic.com` |
| system_prompt 模板 | `prompts/templates/roles/architect.md` |

**核心职责**：任务对齐后拆解为 WI，决定每个 WI 的 writer role（从当前组里选）。

<!-- TODO: 用户填 architect.md -->

#### product-owner
| 字段 | 值 |
|---|---|
| id | `product-owner` |
| display | 产品 |
| role | `planner` |
| capabilities | `["requirements", "acceptance-criteria", "priority"]` |

<!-- TODO: 用户填 -->

#### backend-impl / frontend-impl / data-impl / devops-impl
4 个 writer，每个都对应一个技术领域。

| id | display | role | 领域 |
|---|---|---|---|
| `backend-impl` | 后端实现 | `writer` | API / 业务逻辑 / 中间件 |
| `frontend-impl` | 前端实现 | `writer` | UI / 状态管理 / 路由 |
| `data-impl` | 数据实现 | `writer` | schema / migration / ORM |
| `devops-impl` | DevOps 实现 | `writer` | CI / 脚本 / 配置 |

每个 writer：
- 抢到 lock 时才能写文件
- commit 时 git author = `Backend Implementer (writer)` 等
- 完成后强制 commit + summary

<!-- TODO: 用户填四个 writer 的 system prompt -->

#### code-reviewer / security-reviewer / test-reviewer / docs-reviewer
4 个 reviewer，每个独立视角。

| id | display | role | 视角 |
|---|---|---|---|
| `code-reviewer` | 代码审查 | `reviewer` | 可读性、复杂度、命名 |
| `security-reviewer` | 安全审查 | `reviewer` | 注入、权限、密钥、依赖漏洞 |
| `test-reviewer` | 测试审查 | `reviewer` | 覆盖、边界、回归、可测性 |
| `docs-reviewer` | 文档审查 | `reviewer` | 注释、API doc、README |

每个 reviewer：
- 不持锁，只读
- 收到 commit 后被触发，输出 verdict + comment
- 可以 @ 任何人要求进一步解释

<!-- TODO: 用户填四个 reviewer 的 system prompt -->

### 3.3 自定义 Agent

用户在 UI 创建。差异：

- `id` 以 `custom-` 开头
- `role` = `"custom"`
- `is_builtin = false`
- `system_prompt` 由用户在 UI 输入（也可选 `Load from file` 从本地 `.md` 文件导入）
- 可删除（从组里移除 + 删除 profile）
- `git_user_email` 用户指定（默认 `claude@anthropic.com`）

**默认不加入任何组** — 用户创建后必须显式 add 到某个组才能被任务用到。

---

## 4. 内置组：软件开发组

### 4.1 元信息

| 字段 | 值 |
|---|---|
| id | `software-dev` |
| name | 软件开发组 |
| scenario | `software-development` |
| icon | 🛠️ |
| description | 拆解需求、写代码、写测试、做审查的完整软件交付流程 |
| is_builtin | true |

### 4.2 默认成员（10 个）

| agent_profile_id | role_in_group | 用途 |
|---|---|---|
| `architect` | `lead` | 拆 WI、定技术方向 |
| `product-owner` | `member` | 细化需求、定义验收标准 |
| `backend-impl` | `member` | 写后端 |
| `frontend-impl` | `member` | 写前端 |
| `data-impl` | `member` | 写数据层 |
| `devops-impl` | `member` | 写脚本、CI、配置 |
| `code-reviewer` | `specialist` | 代码质量 |
| `security-reviewer` | `specialist` | 安全 |
| `test-reviewer` | `specialist` | 测试覆盖 |
| `docs-reviewer` | `specialist` | 文档 |

### 4.3 最小启动集

如果不想用全部 10 个，UI 可裁剪到最小：

```
architect + backend-impl + frontend-impl + code-reviewer + security-reviewer
```

### 4.4 用户编辑

- 添加：选已有 agent profile（预定义或 custom）→ 加入
- 移除：从组里删除（不删除 profile 本身）
- 调整 `role_in_group`：`lead / member / specialist`
- 创建并加入：`+ 新建 custom agent` → 填表 → 自动加入当前组

---

## 5. 阶段定义

每个 Work Item（任务项）有自己的阶段状态机：

```
pending          ← 刚被 architect 拆出
aligning         ← 群聊对齐需求细节（仅第一个 WI；后续 WI 通常不需要）
planned          ← WI 描述清晰，可执行
executing        ← writer 抢到锁，在写
reviewing        ← writer commit，reviewer 投票
summarizing     ← writer 写阶段总结
done             ← 全部完成，进入下一个 WI（或任务结束）
aborted          ← 异常中断
replan           ← 需要 architect 重新拆
```

| 阶段 | 谁主导 | 谁能发消息 | 期望产出 |
|---|---|---|---|
| `aligning` | coordinator | user + coordinator + 任何 agent | alignment consensus |
| `planned` | architect | architect | WI 列表 + 描述 |
| `executing` | writer（持锁） | writer（被问时回） | commit（带 diff） |
| `reviewing` | reviewers | reviewers + writer（解释） | verdict + comments |
| `summarizing` | writer | writer | summary message |

详细状态转换见 `DATA_MODEL.md` 的状态机章节（待重写）。

---

## 6. 触发器

触发器 = "什么事件让 agent 被唤醒、用什么 prompt 模板"。

| trigger_id | 触发时机 | 唤醒谁 | 模板 | 输出 |
|---|---|---|---|---|
| `mentioned` | 消息 `mentions` 包含 agent_id | 被 @ 的 agent | `prompts/templates/triggers/mentioned.md` | 回复消息 / 或操作 |
| `new_message_in_stage` | 当前阶段有新消息 | 阶段所有 agent | `triggers/new_message.md` | （被动接收，不一定回复）|
| `new_commit` | writer 提交 commit | 所有 reviewer + architect | `triggers/new_commit.md` | verdict + comment |
| `wi_started` | WI 进入新阶段 | 进入阶段的主角色 | `triggers/wi_started.md` | 阶段产物 |
| `user_intervention` | 用户发消息 | 被 @ 的 agent + coordinator | `triggers/user_intervention.md` | 响应 + 调整 |
| `idle_reminder` | agent 长时间无响应 | coordinator 自动 @ 该 agent | `triggers/idle_reminder.md` | 回应或说明卡在哪 |
| `quorum_reached` | 投票汇总达成 | writer（通知开始下一轮） | `triggers/quorum_reached.md` | 推进或修改 |
| `session_crashed` | agent subprocess 异常退出 | coordinator | `triggers/session_crashed.md` | 重启或上报 |

<!-- TODO: 每个 trigger 的具体 prompt 模板内容由用户填 -->

### 6.1 触发器实现

```python
# agent_panel/orchestration/triggers.py

class TriggerEngine:
    def __init__(self, prompt_loader: PromptLoader, agent_manager: AgentManager):
        self.loader = prompt_loader
        self.agents = agent_manager

    async def fire(self, trigger: str, context: dict):
        template_path = f"triggers/{trigger}.md"
        target_agents = self._resolve_targets(trigger, context)
        for agent in target_agents:
            prompt = self.loader.render(
                role=agent.profile.id,
                trigger=template_path,
                stage=context.get("stage"),
                snapshot=context.get("snapshot"),
                action=context.get("action"),
            )
            await agent.send(prompt)
```

---

## 7. 模板目录结构

所有 prompt 模板用 **Markdown 文件** 存放（开发期 hot-reload、git diff 友好）：

```
backend/src/agent_panel/prompts/
├── __init__.py
├── loader.py                # PromptLoader 类
│
├── templates/
│   ├── roles/               # 角色 system prompt（启动时 seed 到 DB）
│   │   ├── coordinator.md
│   │   ├── architect.md
│   │   ├── product-owner.md
│   │   ├── backend-impl.md
│   │   ├── frontend-impl.md
│   │   ├── data-impl.md
│   │   ├── devops-impl.md
│   │   ├── code-reviewer.md
│   │   ├── security-reviewer.md
│   │   ├── test-reviewer.md
│   │   ├── docs-reviewer.md
│   │   └── user.md          # 占位，user 不用 LLM
│   │
│   ├── stages/              # 阶段说明（注入到 system prompt 后段）
│   │   ├── aligning.md
│   │   ├── planned.md
│   │   ├── executing.md
│   │   ├── reviewing.md
│   │   └── summarizing.md
│   │
│   ├── triggers/            # 触发器 prompt
│   │   ├── mentioned.md
│   │   ├── new_message.md
│   │   ├── new_commit.md
│   │   ├── wi_started.md
│   │   ├── user_intervention.md
│   │   ├── idle_reminder.md
│   │   ├── quorum_reached.md
│   │   └── session_crashed.md
│   │
│   ├── outputs/             # 期望输出格式（few-shot）
│   │   ├── commit.md
│   │   ├── summary.md
│   │   ├── plan.md
│   │   ├── decision.md      # reviewer verdict
│   │   └── message.md
│   │
│   └── fragments/           # 可复用片段
│       ├── git_workflow.md          # 如何频繁 commit
│       ├── workspace_setup.md      # 工作路径初始化
│       ├── handoff_protocol.md     # agent 间工作交接
│       └── user_message_handling.md  # 如何响应用户插话
│
└── seed.py                  # 启动时把 templates/roles/*.md seed 进 DB
```

### 7.1 加载机制

```python
# agent_panel/prompts/loader.py

class PromptLoader:
    def __init__(self, templates_dir: Path):
        self.dir = templates_dir
        self._cache: dict[str, str] = {}

    def load(self, template_path: str) -> str:
        """加载模板内容（带缓存）。"""
        if template_path not in self._cache:
            full = self.dir / template_path
            self._cache[template_path] = full.read_text(encoding="utf-8")
        return self._cache[template_path]

    def render(self, template: str, **vars) -> str:
        """简单 {{var}} 占位符替换。"""
        result = self.load(template)
        for k, v in vars.items():
            result = result.replace(f"{{{{{k}}}}}", str(v))
        return result

    def build_full_prompt(
        self,
        role_id: str,
        stage: str,
        snapshot: dict,
        action_trigger: str,
    ) -> str:
        """组装四层 prompt。"""
        parts = [
            self.render(f"roles/{role_id}.md", **snapshot),
            self.render(f"stages/{stage}.md", **snapshot),
            self._render_snapshot(snapshot),
            self.render(action_trigger, **snapshot),
        ]
        return "\n\n".join(parts)

    def invalidate_cache(self):
        """开发期调用：重新读所有模板。"""
        self._cache.clear()
```

### 7.2 模板版本管理

每个模板有 SHA256 hash，存到 `prompt_versions` 表。

```sql
CREATE TABLE prompt_versions (
    template_path  TEXT PRIMARY KEY,
    content_hash   TEXT NOT NULL,
    content        TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);
```

启动时检测文件 hash 变了 → 提示用户 "模板 X 已更新，是否重新加载？" 或者自动 reload（看设置）。

---

## 8. 用户作为 Agent 的协议

### 8.1 用户能做什么

| 操作 | API | 备注 |
|---|---|---|
| 发消息 | `POST /api/messages` | type: text / instruction / clarification / approval |
| @ 任意 agent | 在 message body 填 `mentions: [agent_id]` | 自动唤醒 |
| 中断 agent | `POST /api/agents/{id}/interrupt` | 或 `interruption` flag in message |
| 创建任务 | `POST /api/tasks` | 选 group |
| 创建 WI | `POST /api/work_items` | 一般由 architect 拆，但用户可直接加 |
| 跳过阶段 | `POST /api/work_items/{id}/skip_stage` | coordinator 提醒后用户拍板 |
| 中止整个任务 | `POST /api/tasks/{id}/abort` | |
| 创建/编辑 custom agent | `POST /api/agents` / `PATCH /api/agents/{id}` | |
| 编辑组成员 | `POST /api/groups/{id}/members` | |
| 创建自定义组 | `POST /api/groups` | v1 暂不开放 UI（先 ship 一个 software-dev） |

### 8.2 用户消息类型

| type | 含义 | agent 必须如何响应 |
|---|---|---|
| `text` | 普通聊天 / 评论 / 讨论 | 可不响应，被 @ 时响应 |
| `instruction` | 指令 / 修改需求 | 必须响应 + 调整后续工作 |
| `clarification` | 提问 / 澄清 | 必须回答 |
| `approval` | 审批通过 / 拒绝 | 立即推进或回退 |

### 8.3 用户插话流程

```
用户在任意阶段发消息：
   1. 后端创建 Message 记录
   2. WS 广播给所有连接的客户端（所有人都能看到）
   3. 如果 mentions 不空：
      a. 给每个被 @ 的 agent 发新 prompt：
         - 拼入当前 snapshot + 用户消息原文 + 用户消息 type
         - agent 必须立刻响应（interrupt current response）
      b. coordinator 默认被通知（即使没 @）
   4. 如果 type=instruction 且不在 aligning 阶段：
      a. 标记 task/wi 有 pending_user_change
      b. 当前 writer 在下一次 commit 前必须 review 这条指令
      c. coordinator 在阶段切换时确认已 read
```

### 8.4 用户插话不杀进程

**关键原则**：用户插话 ≠ 当前 agent 立刻停。
- 默认：agent 跑完当前 tool call，下一个 turn 看到用户新消息
- 用户可显式 `interrupt: true` 才会立刻停

这避免了"用户一句话让 writer 写到一半崩了"。

---

## 9. 消息路由（@mention 协议）

### 9.1 消息结构

```python
class Message(Base):
    id: str
    work_item_id: str | None         # WI 内消息（执行阶段）
    task_id: str | None             # task 级消息（aligning 阶段）
    author_id: str                  # agent_id 或 "user"
    type: "text" | "instruction" | "clarification" | "approval" \
         | "alignment" | "plan" | "summary" | "commit_ref" | "decision" \
         | "system"
    content: str                    # Markdown
    mentions: list[str]             # 被 @ 的 agent_id 列表
    attachments: list[Attachment]   # 文档/diff 链接
    parent_id: str | None           # 回复链
    thread_root_id: str | None      # thread 顶层
    created_at: str

class Attachment(Base):
    title: str
    url: str
    kind: "doc" | "diff" | "commit" | "external"
    size_hint: int | None
```

### 9.2 路由流程

```python
class MessageRouter:
    async def dispatch(self, msg: Message):
        # 1. 存 DB
        await db.insert_message(msg)

        # 2. 广播到所有 WS
        await ws_hub.broadcast({"type": "message_created", "message": msg})

        # 3. 唤醒被 @ 的 agent
        for agent_id in msg.mentions:
            agent = agent_manager.get(agent_id)
            await agent.notify_new_message(msg)

        # 4. coordinator 默认订阅所有新消息（即使没被 @）
        coordinator = agent_manager.get("coordinator")
        await coordinator.notify_new_message(msg)

        # 5. 如果是 user_intervention 类型，标记 task 有 pending 变更
        if msg.author_id == "user" and msg.type == "instruction":
            await db.mark_pending_user_change(msg.work_item_id or msg.task_id)

        # 6. 记录到 events 表（可重放）
        await db.append_event(type="message.created", payload=msg.to_dict())
```

### 9.3 唤醒 agent 的 prompt 拼装

```python
class Agent.notify_new_message(self, msg: Message):
    # 1. 中断当前响应（如果是 mention-triggered，且 agent 正在输出）
    if self.is_streaming:
        await self.interrupt()

    # 2. 拼 prompt
    prompt = self.prompt_loader.render(
        template="triggers/mentioned.md",
        message=msg.content,
        author=msg.author_id,
        mentions_you=True,
        current_snapshot=self.get_snapshot(),
        thread_context=self.get_thread_context(msg.thread_root_id),
    )

    # 3. 注入新 prompt（用 query 或 SDK 的 send 方法）
    await self.send(prompt)
```

---

## 10. TODO 清单（你接下来要填的内容）

下面这些是占位，需要你写：

- [ ] `templates/roles/coordinator.md`
- [ ] `templates/roles/architect.md`
- [ ] `templates/roles/product-owner.md`
- [ ] `templates/roles/backend-impl.md`
- [ ] `templates/roles/frontend-impl.md`
- [ ] `templates/roles/data-impl.md`
- [ ] `templates/roles/devops-impl.md`
- [ ] `templates/roles/code-reviewer.md`
- [ ] `templates/roles/security-reviewer.md`
- [ ] `templates/roles/test-reviewer.md`
- [ ] `templates/roles/docs-reviewer.md`
- [ ] `templates/stages/aligning.md`
- [ ] `templates/stages/planned.md`
- [ ] `templates/stages/executing.md`
- [ ] `templates/stages/reviewing.md`
- [ ] `templates/stages/summarizing.md`
- [ ] `templates/triggers/mentioned.md`
- [ ] `templates/triggers/new_commit.md`
- [ ] `templates/triggers/user_intervention.md`
- [ ] `templates/triggers/idle_reminder.md`
- [ ] `templates/outputs/commit.md`
- [ ] `templates/outputs/summary.md`
- [ ] `templates/outputs/decision.md`
- [ ] `templates/fragments/git_workflow.md`
- [ ] `templates/fragments/handoff_protocol.md`

---

## 附录 A：跟其他文档的关系

| 本文档定义 | 由谁实现 | 在哪读 |
|---|---|---|
| 角色清单 | `data/agent_profiles` 表 | `DATA_MODEL.md` |
| 组 | `data/agent_groups` + `data/agent_group_memberships` 表 | `DATA_MODEL.md` |
| 阶段状态机 | `data/work_items.status` | `DATA_MODEL.md` |
| 触发器 | `orchestration/triggers.py` | `ARCHITECTURE.md` §编排 |
| 消息路由 | `orchestration/message_router.py` | `ARCHITECTURE.md` §编排 |
| API 端点 | `api/` 路由 | `API.md` |
| 用户作为 agent | `api/messages` + user agent handler | `API.md` §用户 |
| 模板加载 | `prompts/loader.py` | `ARCHITECTURE.md` §模板 |

---

## 附录 B：版本与变更

| 版本 | 日期 | 变更 |
|---|---|---|
| 0.1 | 2026-07-03 | 初稿骨架 |
## 11. Control Plane v1 result contract

A role baseline is injected only when a Provider Session is created. Every subsequent turn receives
a versioned WakeRequest envelope containing one objective, workflow state version and context
references. Agents may use normal Provider tools but cannot wake, resume or interrupt another
Session. Each turn must finish by calling `submit_turn_result` exactly once. Missing submission is
repaired once in the same Session and then becomes `protocol.invalid`.

The tool input contains state, summary, optional status reason and artifacts. Coordinator calls
require one routing proposal; ordinary-role calls require one outbound message. Task/run/request/session identity is injected by the host and is
not accepted from model output. See `agent_panel/A2A_CONTROL_PLANE_DEV.md`.

## Result Tool Contract

`submit_turn_result.state` describes the current WakeRequest, not the overall Task. A role that has produced its requested output or a Coordinator routing proposal uses `completed`. The generated runtime-tool schema is role-specific: Coordinator must provide a non-null `routing_proposal`; ordinary roles must provide a non-empty `outbound_message` and cannot submit a routing proposal. The redundant `final` input is hidden from the tool schema and derived by the Control Plane. Legacy `final` and `in_progress` payloads are accepted and normalized for existing sessions.

Ordinary-role wake envelopes intentionally omit conversation history, full task description, and the group roster. Coordinator alone receives bounded routing history and the member directory. Relevant feedback must be placed in the current routed message or explicit context references.
