# Plan 输出规范（architect 拆解任务时）

发 `type=plan` 的 message，content 是 Markdown：

```markdown
## 拆解计划：<task title>

### WI-1: <title>
- **描述**: ...
- **建议 writer**: backend-impl | frontend-impl | ...
- **依赖**: 无 / WI-2
- **估时**: 小 | 中 | 大

### WI-2: <title>
- ...

## 关键决策
- 用 X 而不是 Y，因为 ...
```