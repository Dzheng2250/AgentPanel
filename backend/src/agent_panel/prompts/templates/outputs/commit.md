# Commit 输出规范

调用 `/api/work_items/{id}/commit` 时的 body：

```json
{
  "what": "<一句话做了什么>",
  "why": "<为什么这么做>",
  "how": "<关键决策 + 怎么做的>",
  "files_changed": [
    {
      "path": "相对路径",
      "action": "created | modified | deleted",
      "diff": "unified diff 文本"
    }
  ],
  "commit_sha": "git commit 的 sha（如果有 git commit）",
  "cost_usd": 0.12,
  "duration_ms": 45000
}
```

## 规则

- `what`: 50 字以内，不超过一行
- `why`: 业务/技术动机，不超过 100 字
- `how`: 关键决策、库选型、算法取舍，不超过 200 字
- `files_changed`: 实际改的所有文件都要列；diff 可以是 unified format 或 null
- `commit_sha`: 如果已经 git commit，填 sha；否则 null（系统会自动 commit）