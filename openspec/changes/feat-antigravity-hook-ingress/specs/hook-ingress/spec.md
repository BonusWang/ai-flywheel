# hook-ingress Delta Specification

## ADDED Requirements

### Requirement: Antigravity Hook 协议原生适配与按轮去重
服务端 `POST /api/hooks/antigravity` SHALL 解析 Antigravity 的 camelCase 载荷（`hookEventName`、`conversationId`、`workspacePaths`、`transcriptPath`、`lastUserInput`、`toolCall` 及命令参数 `CommandLine`），并按 Antigravity 契约输出响应：`PreInvocation` 注入上下文时返回 `{"injectSteps": [{"systemMessage": {"systemMessage": "..."}}]}`、无注入时返回 `{}`；`SessionStart` 与 `PreToolUse` 返回 `{}`；`Stop` 返回 `{"decision": ""}`。`PreInvocation` MUST 按清洗包装标签后的用户输入在进程内按会话去重，确保同一用户轮次的多次模型调用仅激活与注入一次策略上下文。

#### Scenario: 同一用户轮次多次触发 PreInvocation 仅激活与注入一次
- **WHEN** `antigravity` 客户端对同一 `conversationId` 连续提交相同 `lastUserInput`（即使附带不同时间戳 `<ADDITIONAL_METADATA>`）的两次 `PreInvocation`
- **THEN** 第一次调用生成 1 条 `preflight_receipts` 并返回带 `injectSteps` 的策略上下文，第二次调用直接返回 `{}` 且不新增回执

#### Scenario: Antigravity PreToolUse 命中高危或死循环不覆盖权限决策并在下一步注入告警
- **WHEN** `antigravity` 客户端的 `PreToolUse` 通过 `toolCall.name="run_command"` 与 `toolCall.args.CommandLine` 触发高危模式或达到死循环阈值
- **THEN** `PreToolUse` 立即持久化 `report_signal` 并返回 `{}`（不返回 `allow`/`deny`/`ask` 覆盖客户端权限策略），紧接着的 `PreInvocation` 通过 `injectSteps` 注入该告警并消费清空

#### Scenario: hook-forward 对 Antigravity 失败开放输出合法契约
- **WHEN** 服务端不可达时执行 `flywheel hook-forward antigravity`
- **THEN** 普通事件输出 `{}`、`Stop` 事件输出 `{"decision": ""}`、`PreToolUse` 输出空 stdout（0 字节，避免被 Antigravity 误判为 `deny`）且退出码为 0，同时 `codex` 与 `claude-code` 保持输出 `{"continue": true}`

### Requirement: 非主会话 Hook 入口分级旁路与子代理降级
服务端 `POST /api/hooks/<client>` MUST 在入口对非主会话实施两级分流：
- **后台工作区旁路（Tier 1）**：当工作区命中工具/宿主内部后台目录（`.orca/bots`、`.codex/memories`、`windowsapps/openai.codex` 或 `sessions.triage.exclude_workspace_patterns`）时，所有 Hook 事件 SHALL 零数据库写入直接返回客户端合法空响应。
- **子代理降级（Tier 2）**：当载荷携带子代理字段（`is_subagent` / `isSubagent` / `isSidechain` / `parent_*` / `agent_id` / `agentId` / `source.subagent`）或提示词命中 `sessions.triage.exclude_content_prefixes` 或外部编排派发标记（`Task ID` + `Dispatch ID`）时，`UserPromptSubmit` / `PreInvocation` MUST 跳过 preflight 激活与上下文注入，`SessionStart` / `SessionEnd` / `Stop` MUST 跳过独立会话登记，仅在 Codex / Claude Code 的 `PreToolUse` 上保留纯内存态高危与死循环守卫。

#### Scenario: 后台定时 Bot 与内部记忆线程全量旁路
- **WHEN** 来自 `.orca/bots/*`、`.codex/memories*` 或 `WindowsApps/OpenAI.Codex` 的会话触发任意 Hook 事件
- **THEN** 服务端零 SQLite 写入直接返回合法空响应，不新增 `sessions`、`preflight_receipts` 或 `retro_queue` 记录

#### Scenario: 子代理与派发 Worker 跳过注入与登记但保留 PreToolUse 守卫
- **WHEN** 携带子代理标识或命中 `exclude_content_prefixes` 的会话依次触发提示词、工具调用与结束 Hook
- **THEN** 不生成 `preflight_receipts` 与独立 `sessions` 记录，而 Codex / Claude Code 的 `PreToolUse` 命中高危命令时仍正常返回告警与记录信号

### Requirement: Hook 先登记的 Antigravity 会话与静默窗口扫盘无缝衔接
当 `antigravity` 会话由 `SessionStart` 或 `Stop` Hook 先于 P00 扫盘登记，或在 `pending` 阶段收到晚到的生命周期 Hook 时，系统 MUST 保留既有扫盘与初筛 metadata；后续 P00 扫盘命中同一静态 `transcript.jsonl`（含 `*/brain/*/.system_generated/logs/transcript.jsonl` 嵌套目录布局）时 SHALL 回填缺失的 `transcript_path` / `workspace` / 标题，并在续聊文件增长且再次静默后按增量轮次重新入队。

#### Scenario: Hook 先登记会话在静默扫盘与续聊增长后完成增量入队
- **WHEN** `antigravity` 会话先经 `SessionStart`/`Stop` Hook 登记，待 transcript 静默后完成首次扫盘、初筛、入队与消费，随后同一 transcript 追加新对话并再次静默
- **THEN** 首次扫盘记录 `scanned_mtime`/`scanned_size` 且不丢失 metadata，续聊静默后 `reconcile_scan_sources` 识别 `regrown=1` 并由桥接将新增轮次以修订 2 入队
