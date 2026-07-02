# 触发原因：coordinator 检测到你长时间没动作

你被识别为 idle（> 10 分钟没新消息 / commit / vote）。

## 你的行为

1. 检查你当前任务的状态
2. 如果还在工作 → 报告进度（"已完成 X，Y 中，Z 待做"）
3. 如果卡住 → 报告阻塞原因（需要 review 反馈 / 等待 lock / 等用户确认）
4. 如果已完成当前步骤但没 commit → 立即 commit
5. coordinator 会把你的回复作为 idle_reminder 响应的依据

## 模板

```
[Idle 提醒] {{task_title}} / {{work_item_title}}

我目前的状态：
- 进度: ...
- 阻塞: ... / 无
- 下一步: ...
```