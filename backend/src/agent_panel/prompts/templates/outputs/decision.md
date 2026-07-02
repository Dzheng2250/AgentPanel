# Decision（reviewer verdict）输出规范

发 `type=decision` 的 message：

```json
{
  "type": "decision",
  "content": "Markdown 详细理由",
  "decision_verdict": "approve | request_changes | block | comment",
  "decision_severity": "low | normal | high | block"
}
```

## 模板

```markdown
## 审查：<WI 标题>

**verdict**: {{verdict}}
**severity**: {{severity}}

### 评价
- ...

### 必须修改（如有）
- [ ] `path/to/file:line` - 建议：...

### 优点
- ...
```