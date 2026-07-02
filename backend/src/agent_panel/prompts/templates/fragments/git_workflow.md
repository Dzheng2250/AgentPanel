<!-- Fragment: git 工作流 -->

# Git 工作流片段

## 强制要求

- **每个 WI 期间至少 commit 一次**；建议每完成一个小逻辑就 commit
- commit message 第一行：`WI-N: <一句话标题>`
- 空行后列出：改动 + 决策 + 风险
- 长度 ≤ 72 字符（标题行）

## git identity 设置

工作路径下的 git repo 必须设置：

```bash
git config user.name "{{git_user_name}}"
git config user.email "{{git_user_email}}"
```

例如 backend-impl agent commit 时：
- name: `Backend Implementer (writer)`
- email: `claude@anthropic.com`

## hook 提醒

PostToolUse hook 会在 10 分钟没 commit 时提醒你："⚠️ 已 10 分钟未 commit，建议提交"。