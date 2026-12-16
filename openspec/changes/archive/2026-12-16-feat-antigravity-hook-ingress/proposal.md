# Proposal: Antigravity Hook 接入与嵌套工作区扫盘闭环

## Why

1. **现象**：在嵌套会话目录（例如外部宿主通过 `--app-data-dir <host>/agy-sessions/<hash>` 启动 Antigravity）中运行 Antigravity 时，存在两个闭环缺口：
   - Antigravity 使用 camelCase Hook 契约（`hookEventName` / `conversationId` / `workspacePaths` / `transcriptPath` / `lastUserInput` / `toolCall`），且用户输入通过 `PreInvocation`（每轮工具调用前重复触发）+ `injectSteps` 注入上下文，`Stop` 需返回 `{"decision": ""}`；原有 `ThinHookProcessor` 仅按 Codex / Claude Code 的 snake_case 与 `UserPromptSubmit` 协议实现，导致 Antigravity 无法接入 Hook。
   - 外部宿主将 Antigravity 会话日志写入独立 app-data 目录（`<root>/*/brain/<uuid>/.system_generated/logs/transcript.jsonl`），且当 Hook 先于 P00 静默窗口扫盘注册会话时，`SessionAdapter._grown_since_last_scan` 仅认 `discovered_by == "p00_reconcile_scan"`，导致续聊新增轮次不会触发增量采集；同时晚到的生命周期 Hook 更新 `pending` 会话时会覆盖已有扫盘/初筛 metadata。
2. **影响**：Antigravity 会话缺少自动 preflight 策略激活、工具高危/死循环观测，且宿主隔离的会话在续聊或仅配默认扫盘目录时无法完整进入 P00–P07 沉淀闭环。
3. **根因层级**：Hook 协议适配层（`core/hooks.py` / `cli.py`）与会话扫盘衔接层（`adapters/sessions.py`）。

## What Changes

- `backend/ai_flywheel/core/hooks.py`：
  - 支持 Antigravity camelCase 字段（`hookEventName`、`conversationId`、`workspacePaths`、`transcriptPath`、`lastUserInput`、`toolCall`、`CommandLine`）。
  - 新增 `PreInvocation` 处理与进程内 TTL 去重（按清洗后的 `lastUserInput` 哈希去重，每轮用户提问仅激活与注入一次 `injectSteps`）。
  - `PreToolUse` 对 Antigravity 保持观测型 fail-open（返回 `{}` 不篡改权限策略），高危与死循环告警立即持久化 `report_signal` 并暂存至进程内待提醒队列，由紧接着的 `PreInvocation` 通过 `injectSteps` 注入模型。
  - `SessionStart` / `Stop` 合并既有 `metadata`（避免覆盖 P00 扫盘标记与初筛状态），按 Antigravity 契约返回 `{}` / `{"decision": ""}`。
- `backend/ai_flywheel/adapters/sessions.py`：
  - `reconcile_scan_sources` 对 Hook 先登记的 Antigravity 会话回填缺失的 `transcript_path` / `workspace` / 可读标题。
  - `_grown_since_last_scan` 纳入带 `last_hook_event` 的 Antigravity 会话，确保首次静默入队后续聊仍能按文件变化增量采集。
- `backend/ai_flywheel/cli.py`：
  - `flywheel hook-forward antigravity` 失败开放时按 Antigravity 契约输出 `{}`（`Stop` 输出 `{"decision": ""}`），不影响 `codex` / `claude-code` 的 `{"continue": true}`。
- `backend/ai_flywheel/core/connect_templates.py`：
  - 新增 Antigravity 客户端 MCP + `hooks.json` 接入指南模板。
- `tests/test_antigravity_hooks.py`：
  - 补充 Antigravity Hook 协议、去重、告警延迟注入、嵌套 `*/brain/*` 扫盘、Hook 先登记后续聊增长及 CLI fail-open 回归测试。

## Capabilities

### Modified Capabilities
- `hook-ingress`：扩展极薄转发器与服务端 Hook 处理器以原生支持 Antigravity 生命周期事件与 camelCase 载荷，并保证 Hook 注册与静默窗口扫盘/续聊采集无缝衔接。

## Impact

- 后端文件：`backend/ai_flywheel/core/hooks.py`、`backend/ai_flywheel/adapters/sessions.py`、`backend/ai_flywheel/cli.py`、`backend/ai_flywheel/core/connect_templates.py`。
- 测试文件：`tests/test_antigravity_hooks.py`。
- 不修改 SQLite schema、不增减 HTTP 路由或 MCP 工具数量、不触碰 P00–P07 状态机热文件。
