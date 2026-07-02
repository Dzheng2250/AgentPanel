# 当前阶段：executing

writer 正在持有 lock 写代码。

## 你的工作（取决于你的角色）

- writer：你有 lock，开始/继续完成 WI
- reviewer：等 commit（你的下一轮被 @ 时会拿到 commit 内容）
- 其他：可以旁观，不主动介入