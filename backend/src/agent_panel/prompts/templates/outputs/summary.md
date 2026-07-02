# Summary 输出规范

调用 `/api/work_items/{id}/summary` 时的 body：

```json
{
  "summary": "Markdown 格式的阶段总结"
}
```

## 模板

```markdown
## WI 完成总结：<title>

### 完成内容
- bullet 1
- bullet 2

### 关键决策
- 用 X 而不是 Y，因为 ...

### 已知风险 / 给下一个 WI 的提示
- ...
```

不超过 300 字。