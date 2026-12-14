# Design: Antigravity Hook 接入与嵌套工作区扫盘闭环

## 架构决策与取舍

### 1. PreInvocation 进程内按轮去重
- **备选方案 A**：在 SQLite 查询最近一条 `preflight_receipts` 判断是否重复。
- **备选方案 B（采用）**：在 `ThinHookProcessor` 内新增有界 TTL 字典 `_prompt_dedup`（复用 `_retry_lock`），key 为 `client:session_id`，value 为 `(canonical_hash(cleaned_prompt), monotonic_ts)`。
- **取舍理由**：Antigravity 的 `PreInvocation` 会在每次工具执行后再次触发，属高频热路径；进程内 TTL 缓存零 SQLite I/O，复用 `strip_antigravity_wrappers` 消除 `<ADDITIONAL_METADATA>` 时间戳漂移导致的误判。

### 2. PreToolUse 观测型告警通过下一步 PreInvocation 注入
- **备选方案 A**：在 `PreToolUse` 返回 `{"decision": "allow", "reason": ...}` 或 `{"decision": "ask", "reason": ...}`。
- **备选方案 B（采用）**：`PreToolUse` 永远返回 `{}`（不覆盖 Antigravity 原生权限决策），命中高危或死循环时立即持久化 `report_signal` 并将警告文本存入 `_pending_warnings[session_key]`，由紧随其后的 `PreInvocation` 弹出并通过 `injectSteps` 注入给模型。
- **取舍理由**：返回 `allow` 会在交互模式下绕过用户安全审批，返回 `ask` 会在无头/ACP 模式下阻塞执行；采用 `{}` + 延迟 `injectSteps` 既与 Codex/Claude Code 的观测型告警语义一致，又能确保模型 100% 收到警告。

### 3. Hook 注册与静默窗口扫盘的双向兼容
- `_handle_session_lifecycle` 在 `register_session` 前读取现有 `session.metadata` 并做浅合并（保留 `discovered_by`、`scanned_mtime`、`scanned_size`、`triage_*`），避免 `pending` 状态下的晚到 Hook 清空扫盘标记。
- `SessionAdapter.reconcile_scan_sources` 对带 `last_hook_event` 的 Antigravity 会话回填缺失的 `transcript_path`、`workspace` 和可读标题；`_grown_since_last_scan` 将 `bool(meta.get("last_hook_event"))` 纳入与 `discovered_by == "p00_reconcile_scan"` 同等的受管范围，确保首次静默消费后续聊仍可按增量入队。

### 4. 真实验证方式
1. 自动化单测：`pytest tests/test_antigravity_hooks.py tests/test_cli_hook_forward.py tests/test_agy_sessions.py tests/test_arch_invariants.py -q` 与 `python scripts/verify_repo.py`。
2. 真实服务与链路验证：重启 `flywheel serve`，使用本机转发脚本向 `http://127.0.0.1:8765/api/hooks/antigravity` 真实投递 `SessionStart` / `PreInvocation`（二次去重）/ `PreToolUse` / `Stop` 载荷，核验响应 JSON、SQLite `preflight_receipts` / `sessions` 落库与嵌套 `*/brain/*` 扫盘发现结果。
