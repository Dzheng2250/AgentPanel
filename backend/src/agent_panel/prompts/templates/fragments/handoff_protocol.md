<!-- Fragment: agent 间工作交接 -->

# 工作交接片段

## 何时交接

- writer 完成 WI → 交给 reviewer
- reviewer 通过 → 触发下一个 WI
- 用户插话 → @ 相关 agent

## 交接时附什么

- **commit_ref message** + diff：让别人知道改了什么
- **关键决策**：用 X 不是 Y 因为 Z
- **已知风险 / 限制**：调用方需要知道的

## 接收方应该做什么

1. 用 `resume="<handoff_session_id>"` 加载交接方的 session（看完整上下文）
2. 不要只读 commit message，要读 commit 涉及的文件
3. 在自己的输出里**显式确认**读到了交接（"已读 WI-3 commit，决策：用 argon2 确认 OK"）

## 不要做

- 不要假设交接方已经做了 X（除非 commit message 明确写了）
- 不要重复交接方的工作（除非 reviewer 觉得不够）
- 不要在没读过完整上下文时就 verdict