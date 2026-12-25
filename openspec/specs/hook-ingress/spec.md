# hook-ingress Specification

## Purpose
AI 客户端 Hook 的接入契约：`flywheel hook-forward` 是只依赖标准库的极薄转发器，先于完整 CLI 解析器分派，任何转发失败（连接拒绝、超时、非 2xx、响应不可读）一律输出 `{"continue": true}` 失败开放；转发超时低于客户端 Hook 预算并由守护线程执行硬墙钟上限；服务端 Hook 入口经线程池执行，普通 `PreToolUse` 不抢 SQLite 写锁，策略 YAML 按文件元信息缓存，归档对账不因同 `canonical_id` 多文件而膨胀。
## Requirements
### Requirement: 极薄且失败开放的转发器
`flywheel hook-forward <client> [--url <base>]` 是客户端 Hook 的同步转发入口，系统 SHALL 从 stdin 读取原始 JSON 并 POST 到 `<base>/api/hooks/<client>`，把响应体原样写入 stdout。转发器模块的导入 MUST NOT 加载 `uvicorn`、`fastapi`、`ai_flywheel.app`、`ai_flywheel.runtime`、`ai_flywheel.mcp_server`、`ai_flywheel.config` 或 `ai_flywheel.core.onboarding`；`hook-forward` 分派 MUST 在构建完整 CLI 解析器之前完成。任何转发失败（连接拒绝、超时、非 2xx、响应不可读）MUST 输出 `{"continue": true}` 并以退出码 0 结束，MUST NOT 阻断用户的工具调用。

#### Scenario: 导入转发器不加载服务栈
- **WHEN** 在全新解释器中执行 `import ai_flywheel.cli`
- **THEN** `sys.modules` 中不出现 `uvicorn`、`fastapi`、`ai_flywheel.app`、`ai_flywheel.runtime`、`ai_flywheel.mcp_server` 与 `ai_flywheel.config`

#### Scenario: 服务不可达时失败开放
- **WHEN** 转发目标无监听进程或返回错误
- **THEN** 命令输出 `{"continue": true}` 且退出码为 0

#### Scenario: 前置全局参数仍走快速通道
- **WHEN** 以 `flywheel --base-dir <dir> hook-forward codex` 调用
- **THEN** 不构建完整 CLI 解析器，也不导入 `ai_flywheel.core.onboarding`

### Requirement: 转发超时低于客户端 Hook 预算
转发器对 `/api/hooks/<client>` 的请求超时 MUST 小于最紧的客户端 Hook 预算（Codex PreToolUse 4s），当前固定为 `HOOK_FORWARD_TIMEOUT_SECONDS = 2.5` 秒，并由守护线程执行硬墙钟上限。服务挂起时，转发器 MUST 在客户端杀进程之前失败开放。

#### Scenario: 超时常量低于客户端预算
- **WHEN** 读取 `HOOK_FORWARD_TIMEOUT_SECONDS`
- **THEN** 其值大于 0 且小于 4.0

#### Scenario: 服务挂起不触发客户端超时
- **WHEN** 目标端口接受连接但迟迟不返回响应，或分阶段耗时超过硬墙钟上限
- **THEN** 转发器在 `HOOK_FORWARD_TIMEOUT_SECONDS` 到期后立即输出 `{"continue": true}` 并以退出码 0 结束

### Requirement: 服务端 Hook 热路径非阻塞且零写锁竞争
服务端 `POST /api/hooks/<client>` MUST 通过线程池执行同步 Hook 逻辑，不得阻塞 ASGI 事件循环。`PreToolUse` 的普通工具调用重试计数 MUST 在进程内线程安全缓存中完成，不得在每次正常工具调用时抢占 SQLite 写锁；仅在命中高危或死循环告警时持久化信号。策略 YAML 读取 MUST 按文件元信息缓存，避免热路径重复全量解析。

#### Scenario: 正常 PreToolUse 不写 SQLite retry_counters
- **WHEN** 客户端提交未触发告警的 `PreToolUse` 工具调用（如 `apply_patch` 或非只读命令）
- **THEN** 死循环计数在内存递增并在达到阈值时发出警告，且 SQLite `retry_counters` 表不产生热路径写入

#### Scenario: 归档对账遇到同 canonical_id 多文件不产生 ping-pong 膨胀
- **WHEN** 同一归档源下存在多个指向同一 `canonical_session_id` 的不同快照文件并连续执行多轮 `reconcile_codex_archives()`
- **THEN** 每轮仅以最完整文件对账一次，后续轮次全部判定 `unchanged`，不再新增重复 `distill_queue` 记录

#### Scenario: 覆盖文件消失或原样重归档不漏蒸馏
- **WHEN** 活跃归档文件被删除而同 `canonical_session_id` 的幸存副本仍在，或文件被移出撤回后原样移回归档目录
- **THEN** 对账撤回失效活跃项并重新入队幸存或移回的文件，不得被历史快照误判为 `unchanged`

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

### Requirement: 同轮重试和跳过可观测

系统 SHALL 对同一会话本轮同一工具的完整输入归一化计数，首次达到阈值提醒一次，并按原因可观测地统计旁路。

#### Scenario: 长前缀且参数不同

- **WHEN** 多次调用只在长前缀后有差别
- **THEN** 各自计数，高风险动作继续按原规则观察

#### Scenario: 同轮多次重复

- **WHEN** 同一输入连续出现超过提醒阈值
- **THEN** 该轮针对这一输入最多提醒一次，新轮次重新计数

### Requirement: 确认回执与只读复审减少无关资料

预检 SHALL 仅从合法确认信封提取选择，用新的用户文字和选择决定检索，只读差异复审默认按需提供可选资料，保留显式技能、明确查阅及治理规则。

#### Scenario: 题干含无关候选

- **WHEN** 用户选择简短确认且题干列出多个领域
- **THEN** 题干不参与触发技能或资料

#### Scenario: 定向复审与明示检索

- **WHEN** 用户指定只读复审且明确请求先例
- **THEN** 仍提供相关先例，并保留适用的硬约束

#### Scenario: 复审命中较长规则

- **WHEN** 只读复审命中多条必检与禁止路径
- **THEN** 注入和回执均完整保留本次命中的硬约束

#### Scenario: 上下文压缩恢复

- **WHEN** 主会话发出压缩恢复事件
- **THEN** 提醒按原始指令核实最新范围、授权、停止条件与未决项

### Requirement: 可复核的推荐对照

系统 SHALL 支持比较当前推荐和候选排序，保留明确请求及风险约束，避免把失效经验视为有效依据。

#### Scenario: 历史候选与目标范围相似但适用条件不同

- **WHEN** 预检生成候选排序对照
- **THEN** 可以回读原排名和排序依据，试点观察期间客户端沿用原有推荐顺序

