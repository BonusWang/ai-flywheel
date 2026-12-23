# distill-queue-pipeline Specification

## Purpose
TBD - created by archiving change feat-distill-queue-and-inventory. Update Purpose after archive.
## Requirements
### Requirement: 统一队列入队状态机与三级闸门
系统 SHALL 通过 `DistillQueueService` 统一处理 `EXPLICIT_ENQUEUE`、`ARCHIVE`、`WITHDRAW`、`OPT_OUT` 四类队列事件，并在入队时按严格优先级执行三级闸门，所有状态变迁 MUST 写入通用轨迹表 `audit_events`。

#### Scenario: 显式不沉淀标记一票否决
- **WHEN** 会话主档已标记 `opt_out = 1`，或归档文本/标签包含显式不沉淀标记（如 `#no-flywheel` 或 `本会话不沉淀`），随后触发 `ARCHIVE` 入队事件
- **THEN** 系统必须将该次入队记录置为 `excluded` 且 `exclude_reason_code = "USER_OPT_OUT"`，不得进入 `queued`
- **AND** `audit_events` 必须记录一条 `entity_type = "queue_item"`、`to_status = "excluded"`、`reason_code = "USER_OPT_OUT"` 的轨迹

#### Scenario: 手工与 MCP 显式声明直通高优排队
- **WHEN** 用户在控制台手工补录或通过 MCP `flywheel_session_intent(action="enqueue")` 提交沉淀
- **THEN** 即使对话较短或位于灰名单工作区，系统也必须绕过噪音过滤，将其以 `P0_CORE` 优先级直接写入 `queued`

### Requirement: 撤回再输入与增量水位线
系统 SHALL 支持对话在归档后被撤回、继续输入并再次归档的完整闭环，不得丢失已回顾结算的历史或重复生成冗余排队项。队列状态 `processed` 表示该区间已被回顾并完成队列结算，MUST NOT 表述为已经生成沉淀产物；是否生成文档以 P04 写入记录为准。

#### Scenario: 未消费项撤回后再次归档不产生重复排队
- **WHEN** 某会话归档进入 `queued`（`rev 1`）后触发 `WITHDRAW`，随后追加新对话再次触发 `ARCHIVE`
- **THEN** 原 `rev 1` 必须保持 `withdrawn` 状态不被消费，新归档必须以 `rev 2` 进入 `queued`

#### Scenario: 已回顾结算的会话续聊后再归档仅针对增量入队
- **WHEN** 某会话 `rev 1` 已完成回顾结算（`status = "processed"`）并记录消费水位线，随后会话新增多轮对话再次归档
- **THEN** 系统必须保留 `rev 1` 的 `processed` 记录与批次归属，并为新增区间生成 `rev 2`（`consumed_from_turn` 接续上次水位线）进入 `queued`
- **AND** 若内容哈希相比已消费水位线无任何变化，则不得重复入队

### Requirement: 超大上下文结构化瘦身与分片（不静默丢尾）
系统 SHALL 在入队前对超大上下文执行 0-token 确定性瘦身，瘦身后仍超过 `queue_max_item_chars` 阈值时按轮次边界自动拆分为有序分片 `chunk 1/N .. N/N` 入队，确保后半段结论与根因不被静默截断。

#### Scenario: 超大上下文自动拆分为多片并可逐片读取
- **WHEN** 一条超过单条字数上限的长对话触发 `ARCHIVE` 入队
- **THEN** 系统必须生成 `chunk_total > 1` 且 `is_oversized = 1` 的连续分片队列项（`chunk_index = 1..N`）
- **AND** 按分片加载文本时，尾部分片必须包含原对话末尾的关键结论内容

### Requirement: Codex 严格归档制与 Claude Code exit 触发制
系统 SHALL 对 Codex 执行严格归档制（仅同步 `codex_archive_sources` 归档目录与 MCP 声明，不自动入队活跃会话），并对 Claude Code 执行 `SessionEnd` 退出触发制（`Stop` 不再触发入队，`SessionStart(resume)` 或同会话新提示自动撤回未消费排队项）。

#### Scenario: Codex 归档目录出现、移除与增长同步
- **WHEN** 一个 `.jsonl` 文件进入配置的 Codex `archived_sessions` 目录并运行对账
- **THEN** 系统必须按规则闸门生成对应的 `codex_archive` 队列项
- **AND** 当该文件在消费前从 `archived_sessions` 移除后再次对账，其 `queued` 项必须自动转为 `withdrawn`

#### Scenario: Claude Code 退出触发入队与 resume 自动撤回
- **WHEN** Claude Code Hook 依次发送 `Stop`、`SessionEnd`、`SessionStart(source="resume")`
- **THEN** `Stop` 不得创建队列项；`SessionEnd` 必须触发 `claude_exit` 入队；随后的 `SessionStart(source="resume")` 必须将尚未消费的 `queued` 项转为 `withdrawn`

#### Scenario: UserPromptSubmit 透传真实 session_key 并支持 MCP 对齐控制
- **WHEN** `UserPromptSubmit` Hook 收到带 `session_id` 的请求
- **THEN** 返回的 `additionalContext` 头部必须包含规范 `session=<client>:<session_id>` 标识
- **AND** 模型随后调用 MCP `flywheel_session_intent(action="opt_out", session_key=...)` 必须精准命中该同一会话

### Requirement: 队列失败重试与死信隔离（DLQ）
系统 SHALL 为每条队列项独立维护 `retry_count` 与 `max_retries`，防止毒丸会话无限阻断后续批次。

#### Scenario: 连续失败达到重试上限后自动隔离进死信
- **WHEN** 某条 `queued` 队列项被批次认领后连续执行失败达到 `max_retries` 次
- **THEN** 该队列项状态必须转为 `dead_letter` 并记录 `last_error`，后续自动批次不再认领它
- **AND** 维护者可通过队列接口执行 `requeue` 重置 `retry_count` 并重新入队

### Requirement: 队列控制面 API 与 Workflows 库存双 Tab 看板
系统 SHALL 暴露完整的队列库存查询、单条/批量干预、归档同步与规则重筛预览接口，并在 Web 控制台 `Workflows` 页面展示顶部常驻库存条及「沉淀队列（库存）」与「执行流水线（P00–P07）」双 Tab。

#### Scenario: 查询队列库存汇总与按条件筛选分页
- **WHEN** 前端或客户端调用 `GET /api/site/queue`
- **THEN** 必须返回包含 6 态计数、按 `client` 分片计数及 `estimated_batches` 的 `summary`，以及支持 `status / client / ingress_channel / q` 筛选与分页的 `items`

#### Scenario: 规则重筛支持只读预览与实际应用
- **WHEN** 调用 `POST /api/site/queue/re-triage` 且 `dry_run = true`
- **THEN** 接口必须返回预计受影响的条目清单与变化计数，且不得修改数据库中的任何队列状态

### Requirement: 会话身份归一化、可读标题提取与 JSONL 噪音剥离
系统 SHALL 在读取本地 JSONL 会话文件时提取结构化元数据与人类可读标题，并剥离工具输出与推理块噪音：
- Codex 扫描与归档同步 MUST 从 JSONL `session_meta.payload.id`（或文件名中的规范 UUID）归一化 `session_id` 为 `codex:<uuid>`，使其与 MCP / Hook 共享同一 `session_key` 去重边界；
- 标题生成优先级 MUST 为：`显式标题 / Claude Code custom-title` → `首条有效用户对话摘录（剥离系统样板与角色前缀）` → `工作区目录名 + 客户端 + 会话尾段标识`，不得把 `rollout-YYYY-MM-...` 截断为同名碰撞前缀；
- JSONL 文本提取 MUST 跳过 `tool_result`、`tool_use`、`function_call`、`function_call_output`、`thinking` 与 `reasoning` 记录或内容块，且超大上下文分片 MUST 在达到单会话分片上限（`MAX_CHUNKS_PER_SESSION`）时同时保留开篇上下文与结尾结论。

#### Scenario: Codex 磁盘扫描与 MCP 入队同一主会话时自动去重
- **WHEN** 某 Codex 主会话先通过 MCP 以 `codex:<uuid>` 入队，随后包含相同 `session_meta.payload.id = <uuid>` 的 `rollout-<timestamp>-<uuid>.jsonl` 进入归档同步或扫描
- **THEN** 系统必须将其识别为同一 `codex:<uuid>` 会话，不得再生成第二条 `codex:rollout-...` 重复队列项

#### Scenario: 从 JSONL 自动提取可读标题且不发生前缀截断撞名
- **WHEN** 归档或扫描读取到未显式传标题的 Claude Code（含 `custom-title`）或 Codex `rollout-2026-11-...` 文件
- **THEN** Claude Code 会话优先使用 `customTitle`；无自定义标题的会话优先使用首条有效用户消息精简摘录；即使正文为空，兜底标题也不得为多个文件共享的 `rollout-YYYY-MM-` 截断前缀

### Requirement: 父子会话归属模型与子代理自动认领隔离
系统 SHALL 识别并持久化子代理会话与其主会话的父子归属关系：
- 当 Codex `session_meta` 携带 `parent_thread_id` / `thread_source = "subagent"`（或 `source.subagent.thread_spawn.parent_thread_id`），或 Claude Code JSONL 标记 `isSidechain = true` 时，入队记录 MUST 写入 `parent_session_key` 与 `is_subagent = true`，并在 `payload` 中保留子代理角色或昵称（如有）；
- 带有效 `parent_session_key` 的子代理记录在自动批次认领（`list_queued_items_prioritized`）时 MUST 默认被跳过，仅认领主会话及其分片；
- 当维护者显式传入 `queue_ids` 触发整理时，系统 SHALL 允许认领被显式选中的子代理记录。

#### Scenario: 子代理记录归属主会话且不进入默认自动批次
- **WHEN** 一个主会话 `codex:<parent-uuid>` 与其派生的子代理 `codex:<child-uuid>`（`parent_thread_id = <parent-uuid>`）均处于 `queued` 状态，随后触发常规自动批次
- **THEN** 子代理队列项必须记录 `parent_session_key = "codex:<parent-uuid>"` 与 `is_subagent = true`
- **AND** 自动批次只认领主会话队列项，子代理项保持 `queued` 等待按需手动勾选
- **AND** 若维护者以 `queue_ids = [<child-queue-id>]` 显式触发批次，系统必须正常认领该子代理项

### Requirement: 可配置无头脚本过滤与重筛存量清洗
系统 SHALL 支持在 `SessionTriageConfig` 中配置 `exclude_content_prefixes`（默认空列表，与 `flywheel.yaml.example` 对齐）拦截无父会话 ID 的外部无头批处理调用，并结合通用无交互/禁用工具单轮特征将其归入 `excluded (SUBAGENT_FRAGMENT)`；`re_triage_queue` SHALL 在干跑预览保持零写入的前提下，于实际应用时对未消费队列项回读原 JSONL 刷新可读标题、工作区与父子归属，并将与规范主会话重复的旧 `codex:rollout-...` 条目标记为 `SUPERSEDED`。

#### Scenario: 命中内容排除前缀或无交互禁用工具特征的无头脚本被移出队列
- **WHEN** 一个无父会话 ID 的会话正文以配置的 `exclude_content_prefixes` 开头，或满足单轮无交互禁用工具批处理特征
- **THEN** 入队或重筛必须将其置为 `excluded` 且 `exclude_reason_code = "SUBAGENT_FRAGMENT"`
- **AND** 维护者仍可在控制台看到该移出原因并按需执行 `requeue` 恢复

#### Scenario: 重筛预览零写入，确认应用后清洗存量旧标题与重复 Codex rollout 项
- **WHEN** 队列中存在旧占位标题（如 `codex session rollout-2026-11-`）或与规范 `codex:<uuid>` 重复的旧 `codex:rollout-...` 排队项，先调用 `re_triage_queue(dry_run=True)` 再调用 `re_triage_queue(dry_run=False)`
- **THEN** `dry_run=True` 必须返回预计移出/刷新摘要且不修改任何数据库行
- **AND** `dry_run=False` 必须刷新未消费条目的可读标题、工作区与父子归属，并将重复的旧 `codex:rollout-...` 项置为 `excluded (SUPERSEDED)`

### Requirement: 队列看板展示工作区来源并按主会话树形折叠分片与子代理
Web 控制台「沉淀与审批 → 待提炼对话」队列看板 SHALL 在每条主记录上直接展示精简工作区来源（悬停显示完整路径），并将同一根会话（`parent_session_key || session_key`）的多个分片与所属子代理折叠归组在主会话行下，支持展开查看与单独勾选/插队。

#### Scenario: 同一主会话的多分片与子代理在队列列表折叠为一组
- **WHEN** 队列数据包含同一主会话的多个分片（`chunk_total > 1`）或挂载在同一 `parent_session_key` 下的多个子代理记录
- **THEN** 列表主视图必须将其折叠为一条根会话组，展示工作区短名、分片数与子代理数徽标；展开后可逐条查看分片序号、子代理角色/昵称并按需单选插队或移出

### Requirement: 手工已沉淀会话的双轨防重意图（hand_distilled）
系统 SHALL 在 MCP 工具 `flywheel_session_intent` 与 `DistillQueueService.handle_session_intent` 中支持 `action = "hand_distilled"`（可选参数 `wiki_paths: list[str]`、`governance_only: bool = True`），以打通“客户端即时手工写文档”与“飞轮后台治理提炼”双轨协同：
- 调用 `hand_distilled` 且 `governance_only = true` 时，系统 MUST 将该会话以 `P0_CORE` 优先级入队（若已有同会话未消费 `queued` 项则幂等替换为最新修订），并在队列项 `payload` 与会话 `metadata` 中持久化 `distill_mode = "governance_only"` 及脱敏后的 `hand_distilled_paths`；
- 调用 `hand_distilled` 且 `governance_only = false` 时，系统 MUST 将未消费的同会话排队项置为 `excluded`（`exclude_reason_code = "HAND_DISTILLED_SKIP"`）并留审计轨迹，不再触发后续任何分析；
- 已被标记 `distill_mode = "governance_only"` 的会话，后续若再收到相同内容哈希或未新增实质轮次的被动归档事件（`ARCHIVE`），系统 MUST 保留 `governance_only` 标记，不得将其降级回普通写卡模式或生成重复队列项；
- 所有 `hand_distilled` 状态变更 MUST 写入 `audit_events`（`entity_type = "queue_item"`），载荷包含 `distill_mode` 与 `hand_distilled_paths`。

#### Scenario: 手工沉淀后回调 hand_distilled 进入治理专属队列
- **WHEN** 客户端在手工完成知识文档写入后，调用 `flywheel_session_intent(action="hand_distilled", session_key="codex:s-101", wiki_paths=["projects/demo/note.md"], governance_only=True)`
- **THEN** 系统必须生成（或替换）一条 `P0_CORE`、`status = "queued"` 的队列项，其 `payload.distill_mode == "governance_only"` 且 `payload.hand_distilled_paths == ["projects/demo/note.md"]`
- **AND** `audit_events` 必须记录该次状态变迁

#### Scenario: 被动归档同步不覆盖已登记的 hand_distilled 模式
- **WHEN** 会话 `codex:s-101` 已通过 `hand_distilled` 登记 `governance_only = true`，随后本地归档目录对该同一会话触发 `ARCHIVE` 对账且内容未发生实质增量
- **THEN** 系统不得生成第二条普通模式 `queued` 项，原有 `governance_only` 标记必须保持不变

### Requirement: 主动入队携带可选结构化证据摘要
系统 SHALL 在 `flywheel_ingest_session` 与 `DistillQueueService.on_explicit_enqueue` 中支持可选参数 `structured_brief: dict | None`（可包含 `facts`、`domain_entities`、`decisions`、`incidents` 等结构化字段），经隐私脱敏后持久化到队列项 `payload.structured_brief`，并计入内容哈希以支持幂等更新；未传该参数时行为与现状完全一致。

#### Scenario: 通过 MCP 传入结构化摘要随队列项持久化
- **WHEN** 客户端调用 `flywheel_ingest_session` 并传入非空 `structured_brief`
- **THEN** 队列项 `payload.structured_brief` 必须保存脱敏后的结构化字典
- **AND** 若其中含命中密钥规则的片段，入队前必须经过 `redact_text` 脱敏

### Requirement: 拦截受控写入子代理碎片并支持存量清洗
系统 SHALL 在会话初筛与队列重筛中识别并拦截执行受控知识库写入的子代理派单会话（包括标记 `is_subagent = true` 或首轮指令命中受控写入派单特征且无独立业务问题上下文的会话），默认归入 `excluded`（`exclude_reason_code = "SUBAGENT_FRAGMENT"`），避免自动批次对“写文档过程”产生元递归沉淀。

#### Scenario: 存量受控写入子代理排队项在重筛后移出队列
- **WHEN** 队列中存在 `is_subagent = true` 且首轮内容为受控写入派单的 `queued` 条目，调用 `re_triage_queue(dry_run=False)`
- **THEN** 该条目必须转为 `excluded` 且 `exclude_reason_code = "SUBAGENT_FRAGMENT"`，不再进入自动批次认领

### Requirement: Antigravity 会话 JSONL 原生解析与静默窗口采集
系统 SHALL 原生支持解析 Antigravity 客户端生成的 `transcript.jsonl` 文件并纳入会话扫盘与队列读取：
- 提取文本时 MUST 仅保留人类与模型主对话步骤（`type == "USER_INPUT"` 归一化为 `[user]`，`type == "PLANNER_RESPONSE"` 归一化为 `[assistant]`），并跳过 `GENERIC`、`CHECKPOINT`、`SYSTEM` 等工具输出或状态记录，防止原始工具日志造成数倍文本膨胀；
- 元数据提取 MUST 能从 `brain/<uuid>/.system_generated/logs/transcript.jsonl` 路径归一化规范 `session_id = <uuid>`（即 `session_key = antigravity:<uuid>`），并剥离 `<USER_REQUEST>` / `<ADDITIONAL_METADATA>` 包装标签后提取首条有效用户输入作为人类可读标题；
- 被动扫盘对 `antigravity` 源 MUST 遵守可配置静默窗口（默认 `900` 秒）：末次修改时间距当前不足静默窗口的活跃会话不得入队，避免在对话进行中半途截断沉淀。

#### Scenario: Antigravity transcript 剥离 GENERIC 工具块并提取规范身份与标题
- **WHEN** 扫盘或队列读取器加载一个包含 `USER_INPUT`、`PLANNER_RESPONSE` 与多条大体积 `GENERIC` 工具输出的 `brain/<uuid>/.system_generated/logs/transcript.jsonl`
- **THEN** 提取出的对话文本必须只包含 `[user]` 与 `[assistant]` 轮次，不得包含 `GENERIC` 工具转储内容
- **AND** 会话键必须归一化为 `antigravity:<uuid>`，可读标题必须剥离 `<USER_REQUEST>` 标签并反映首条真实用户请求

#### Scenario: 正在活跃写入的 Antigravity 会话在静默窗口内不被被动扫盘采集
- **WHEN** 一个 Antigravity `transcript.jsonl` 文件的修改时间距当前仅 60 秒（小于静默窗口 900 秒）
- **THEN** 被动扫盘对账必须跳过该活跃会话，不将其登记入队

### Requirement: 配置化工作区项目映射与外部覆写加载
系统 SHALL 支持通过 `sessions.triage.workspace_project_rules` 与外部 `profile.override_dir/project_mappings.yaml` 映射工作区路径到具体项目名，同时保持公开仓库默认配置零私有业务泄露。

#### Scenario: 外部项目映射准确归类多仓库会话
- **WHEN** `profile.override_dir/project_mappings.yaml` 声明了项目路径匹配规则，扫描器或 Hook 收到对应子仓库工作区路径
- **THEN** 会话被准确归类为目标项目名而非回落到 `generic`

#### Scenario: 缺失或损坏的外部映射文件安全回退
- **WHEN** `project_mappings.yaml` 不存在或格式无效
- **THEN** 配置加载不崩溃并保持默认分诊行为

### Requirement: 派单只读审核子会话前缀排除
系统 SHALL 在分诊阶段结合配置与外部映射中的 `exclude_content_prefixes` 排除派单只读子会话，不占用日均沉淀配额。

#### Scenario: 命中派单只读审核前缀的会话被排除
- **WHEN** 会话首条消息或标题命中配置的 `exclude_content_prefixes`
- **THEN** 分诊返回排除决定并映射为 `SUBAGENT_FRAGMENT` 原因码，不进入待处理队列

### Requirement: WAL 同步级别与归档对账零写快路径

系统 SHALL 在 WAL 模式下为每条 SQLite 连接启用 `PRAGMA synchronous=NORMAL`，并为未变更的归档文件提供零写库、零全文读取的幂等快路径，同时确保 P00 汇报真实待审总量。

- `FlywheelDB._open_connection()` MUST 为每条连接执行 `PRAGMA synchronous=NORMAL;`。
- `reconcile_codex_archives()` MUST 将预解析元数据透传给 `on_archive(..., pre_parsed_meta=...)`，避免对同一 JSONL 重复解析。
- `_on_archive_locked()` 在文件 `(path, mtime_ns, size)` 与已记录快照一致且 `_is_unchanged()` 为真时，MUST 直接返回 `unchanged`，不执行 `upsert_session` 也不读取完整会话文本；当文件被改写或队列项被撤回时快路径 MUST 自动失效。
- `P00_PREPARE` 的摘要与 payload MUST 汇报真实的 `queued_total`，不被 `limit=50` 截断。

#### Scenario: 未变更归档文件在二次对账时命中零写快路径
- **WHEN** 同一归档 JSONL 文件完成首次入队后未发生修改，再次执行 `reconcile_codex_archives()`
- **THEN** 返回 `unchanged=1`，且 `upsert_session` 与 `_session_text` 调用次数均为 0；撤回或追加内容后再次对账正常重新入队

#### Scenario: 队列积压超过 50 条时 P00 报告真实待审数量
- **WHEN** 队列中存在 55 条 `queued` 项并启动批次
- **THEN** `P00_PREPARE` payload 中 `queued_total == 55`，摘要显示真实待审查数量而非截断值 50

### Requirement: Open Retro 会话极短碎片硬底线

系统 SHALL 为带 `has_open_retro=True` 的会话施加最低有效长度底线，防止不足 150 字符的空洞碎片绕过初筛挤占高优批次名额。

- 当 `char_len < min(150, cfg.min_chars)` 时，即使 `has_open_retro=True`，`triage_session` MUST 拒绝准入并返回 `too_short_or_empty`。
- 长度在 `[150, cfg.min_chars)` 之间且带 `has_open_retro=True` 的实质复盘会话仍 MUST 允许准入。

#### Scenario: 极短 open retro 碎片被初筛拦截
- **WHEN** 一条不足 150 字符的极短会话带有未关闭的 retro 项进入 `triage_session`
- **THEN** 返回 `admit=False` 且原因为 `too_short_or_empty`；长度达到 150 字符以上的实质复盘会话仍返回 `admit=True`

### Requirement: 在原顺序旁观察风险和用户纠偏

系统 SHALL 可区分高风险、用户纠偏与纯操作重试，按父任务聚合证据并在影子比较时保护风险优先级。

#### Scenario: 仅有操作重试

- **WHEN** 纯重试与纠偏信号同时存在
- **THEN** 可以对照新旧名次和原因，真实认领顺序沿用原有实现

