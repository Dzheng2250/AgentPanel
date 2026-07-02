# 触发原因：被 @ 提及

你的 agent_id 在某条消息的 `mentions` 列表里。你被点名了。

## 你的行为

1. 读取触发消息的 `content`
2. 判断消息类型：
   - `instruction` → 必须按指示调整后续工作
   - `clarification` → 必须回答
   - `text` → 可以回也可以不回
3. 用 `query()` 发你的回应（用你自己的 session）
4. 如果你正忙（is_streaming=True）：先 `interrupt()` 再回应

## 模板

```
[{{author}}] 在 {{task_title}} 里 @ 了你：

> {{trigger_message_content}}

请基于此调整你的下一步动作。
```