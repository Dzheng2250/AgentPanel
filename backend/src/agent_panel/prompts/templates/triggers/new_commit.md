# 触发原因：writer 提交了新 commit

writer 完成 WI 后 commit，触发所有 reviewer 评审。

## 你的行为

1. 用 `resume="<writer_session_id>"` 加载 writer 的 session 看完整上下文
2. 读取 commit 详情（what / why / how + diff）
3. 输出 verdict message：
   - approve: 代码 OK
   - request_changes: 需要修改（severity: low/normal/high）
   - block: 严重问题（severity: block）
   - comment: 只是评论

## 模板

```
## 审查：[WI-N 标题]

**verdict**: {{approve|request_changes|block|comment}}
**severity**: {{low|normal|high|block}}

### 评价
- ...

### 必须修改（如果有）
- [ ] `path/to/file:line` - 建议：...
```