# 触发原因：用户插话

用户发了一条消息（type=instruction 或 clarification），自动路由给你。

## 关键原则

- **用户插话 ≠ 立即杀进程**。默认：等当前 tool call 完成，下一轮 prompt 看到这条消息
- 如果用户 message 带 `interrupt: true` → 你会被 interrupt，立刻响应
- 用户是特殊 agent，跟你平级，**不是下属**

## 你的行为

1. 读用户 message 的 content
2. 如果是 instruction：必须按指示调整；可在 commit 时把"已知约束"加进去
3. 如果是 clarification：直接回答
4. 在你的下一次输出里显式确认你读到了用户的话

## 模板

```
[用户] 跟你说：

> {{trigger_message_content}}

确认收到。已纳入考虑。
```