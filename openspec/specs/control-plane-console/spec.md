# control-plane-console Specification

## Purpose
TBD - created by archiving change feat-control-plane-console-views. Update Purpose after archive.
## Requirements
### Requirement: Skill 实效账本只读查询接口
系统 SHALL 提供 `GET /api/site/skills` 接口，返回已登记 Skill 资产的实效账本（`skills` 列表，包含 `skill_name`、`origin`、`invoke_count`、`verified_pass_count`、`fail_count`、`health_state`、`last_used_at`、`version`）与当前本地探测到的 Skill 总数（`probed_count`），供控制面识别高实效 Skill、连续失败 Skill 与长期零调用的闲置 Skill。

#### Scenario: 查询 Skill 实效账本
- **WHEN** 客户端请求 `GET /api/site/skills`
- **THEN** 返回 HTTP 200 及 `skills` 数组与非负整数 `probed_count`，且不修改任何数据库记录或磁盘文件

### Requirement: 知识文档列表融合新鲜度与助益指标
系统 SHALL 在 `GET /api/site/knowledge` 返回的每篇文档摘要中保留原有字段（`doc_path`、`title`、`size_bytes`、`excerpt`），并合并对应的新鲜度与助益字段（`freshness_tier`、`valid_until`、`freshness_state`、`is_expired`、`surface_count`、`helped_count`），使控制面可直接识别过期待复核的经验卡。

#### Scenario: 知识列表返回过期与保鲜状态
- **WHEN** 某知识文档在 `knowledge_card_metrics` 中已超过 `valid_until` 或状态为 `needs_recheck`，客户端请求 `GET /api/site/knowledge`
- **THEN** 返回 HTTP 200，该文档条目包含 `is_expired: true` 与对应 `freshness_tier`、`valid_until`、`helped_count`

### Requirement: 分层蒸馏只读预览与手动执行接口
系统 SHALL 提供 `GET /api/site/dream` 与 `POST /api/site/dream/run` 接口：
- `GET /api/site/dream` MUST 严格只读，返回最近一次 `dream_completed` 审计记录（如有）与当前只读预览结果（候选休眠规则、超期经验卡、规则合并候选、Skill 实效告警、未决分歧数与 `proposals` 建议清单），不得修改任何规则状态、经验卡状态或写入审计/快照；
- `POST /api/site/dream/run` 接受 `{ "dry_run": boolean }`：当 `dry_run` 为 `true` 时 MUST 执行只读预览且零副作用；当 `dry_run` 为 `false` 时 SHALL 执行 `run_dream_consolidation` 并刷新派生核心索引卡，返回本次蒸馏结果与审计摘要。

#### Scenario: 只读预览蒸馏不产生数据库写入
- **WHEN** 存在满足休眠条件的零命中试运行规则时，客户端调用 `GET /api/site/dream` 或 `POST /api/site/dream/run`（`dry_run: true`）
- **THEN** 返回 HTTP 200 与 `dry_run: true` 及待休眠规则候选清单，但该规则在数据库中的状态仍保持 `unverified_active` 且不新增 `dream_completed` 审计事件

#### Scenario: 手动执行蒸馏落盘并刷新核心索引卡
- **WHEN** 客户端调用 `POST /api/site/dream/run`（`dry_run: false`）
- **THEN** 返回 HTTP 200 与 `dry_run: false`，执行 Tier 1 休眠与过期标记、保存当周指标快照、记录 `dream_completed` 审计事件并刷新核心索引卡

### Requirement: 前端控制面首页与治理资产视图
Web 控制台 SHALL 采用极简 4 空间例外决策台导航骨架，并保持后端接口与核心治理能力零破坏：
- 一级导航为「今日 (`/`) / 沉淀 (`/runs`) / 规则与规矩 (`/rules`) / 设置 (`/settings`)」，侧边栏底部展示主题切换、实时同步状态、版本号与 `/llms.txt` 链接，并对旧路径（`/automations`、`/about`、`/workflows`、`/policies`、`/connect`、`/adapters`）执行无损自动重定向；
- 首页「今日」MUST 以单栏行动台展示统一「待我拍板」例外清单（待审批批次支持原地拉起专注分栏审批抽屉）、由 `/api/site/automations` 提供的实时调度与护栏脉搏、3 项核心健康指标（真实排队数 `queue_summary.by_status.queued`、活跃规则槽位、实测交付率）及最近一次整理结论，不再渲染右侧重复栏与全量笔记列表；
- 「规则与规矩」页面 SHALL 提供 `避坑规则`、`执行规矩`、`待拍板`、`资产保鲜` 四个高信号视图及共享核心索引卡（`FLYWHEEL-CORE.md`）预览重建入口，默认聚焦活跃规则与异常/待拍板项，并支持切换到历史或全量台账；
- 「沉淀」页面队列默认聚焦排队中与异常死信项（已结算/已排除/已撤回收进次级筛选，手工补录与按最新规则重筛收进页头更多菜单），批次展开默认展示结论日报与涉及对话，并将 P00–P07 八节点明细、噪音过滤漏斗、P02/P03 模型调用遥测及审计事件收入可折叠「技术诊断」区；
- 「设置」页面 SHALL 合并定时调度、审批分层、安全护栏、周五分层蒸馏、后台守护状态、目录/模型/通道配置与客户端接入指引为三个清晰视图。

#### Scenario: 四空间控制台与旧路径重定向可用
- **WHEN** 用户访问 `/`、`/runs`、`/rules`、`/settings` 以及历史路径 `/automations`、`/about`、`/policies`
- **THEN** 主导航呈现「今日 / 沉淀 / 规则与规矩 / 设置」四空间，历史路径自动跳转至对应新视图且无 404，核心索引卡与原地审批抽屉正常工作

### Requirement: 前端页面模块化拆分与行为保持
Web 控制台 SHALL 将核心页面拆分为职责单一的展示组件，页面容器只承担数据加载、状态编排与事件处理：
- 「沉淀」页面的审批抽屉、队列详情抽屉、节点诊断详情、手工补录表单、批次状态徽标、噪音过滤漏斗与批次流水线行 MUST 各自成独立组件；
- 「规则与规矩」页面的避坑规则、执行规矩 YAML 工作台、待拍板与资产保鲜以及核心索引卡弹窗 MUST 各自成独立组件；
- 核心索引卡弹窗 MUST 由「今日」与「规则与规矩」共用同一实现；
- 拆分后页面容器 MUST 保持在可读规模内（「沉淀」`RunsPage.tsx` < 400 行、「规则与规矩」`GovernancePage.tsx` < 300 行），且不改变任何后端接口、请求参数或数据契约。

#### Scenario: 精简重构后核心决策链路与容器规模保持
- **WHEN** 用户在「今日」或「沉淀」拉起专注分栏审批抽屉并勾选计划写入，或在「规则与规矩」切换四个页签执行规则状态迁移、待拍板处置、保鲜台账更新与策略 YAML 保存
- **THEN** 所有写入与状态迁移照常调用既有后端接口、保持 `data-testid="feishu-link-status"` 唯一性与 `initCount` 重建语义，且 `RunsPage.tsx` < 400 行、`GovernancePage.tsx` < 300 行

### Requirement: 错题与分歧页按需人工拍板与系统自动处理分层展示
控制面 `/rules` 的「错题与分歧」视图 SHALL 拆分为四个独立子视图：`待我处理`、`错题观察池`、`规则分歧`、`实时异常线索`，并且 Tab 角标 SHALL 仅统计真正需要维护者拍板的 `待我处理` 条目数（`red_silent` 观察中错题 + `occurrence_count >= 3` 待晋升错题 + `open` 规则分歧）。

#### Scenario: 打开错题与分歧默认聚焦待我处理
- **WHEN** 维护者进入 `/rules` 并切换到「错题与分歧」Tab
- **THEN** 页面默认展示 `待我处理` 子视图，Tab 角标仅等于待我处理条目总数，且每条默认展示 1–2 行关键摘要，详细根因与原文可通过点击展开。

#### Scenario: 规则分歧集中展示并可批量收敛
- **WHEN** 后端存在未处理的 `dissent_records` 并请求 `GET /api/site/dissents`
- **THEN** 响应 MUST 附带关联规则标题与状态（`target_title`、`target_status`），前端 `规则分歧` 子视图可直接按单条或批量将其标记为已吸收或忽略。

#### Scenario: 实时异常线索同类聚合与批量清理
- **WHEN** `retro_queue` 中存在多条同类型、同客户端、同摘要的重复未处理信号
- **THEN** 前端 `实时异常线索` 默认隐藏历史已处理项、将重复信号折叠展示重复次数，并支持调用 `POST /api/site/retro/bulk-status` 批量标记处理或忽略。

### Requirement: 全站轨迹与治理列表统一支持创建时间倒序、检索筛选与分页
控制面所有轨迹与治理列表（`/workflows` 批次、`/automations` 执行历史、`/rules` 避坑规则/错题与分歧/Skill 与保鲜/证据台账）SHALL 默认按创建时间倒序排列，提供关键词检索与状态筛选，并默认按每页 10 条分页（支持 10/20/50 切换）。

#### Scenario: 批次轨迹超过 10 条时按每页 10 条分页并支持筛选
- **WHEN** `/workflows` 加载超过 10 个批次记录
- **THEN** 列表默认按创建时间倒序仅展示第 1 页的 10 条记录，并提供翻页控件、状态/触发方式筛选与关键词查询；后端 `GET /api/site/runs` MUST 返回足额历史与 `total` 总数。

### Requirement: Skill 实效账本与经验卡保鲜口径与探测/健康卡一致
`GET /api/site/skills` SHALL 合并数据库实效账本与 `capabilities.skills_dirs` 本地探测到的现役 Skill；`GET /api/site/knowledge` SHALL 合并 `freshness_map` 中的全部过期/受管卡片，使其待复核数与 `growth-metrics.live.expired_card_count` 一致。

#### Scenario: 配置本地 skills_dirs 后即使尚无回执也展示本地 Skill 清单
- **WHEN** `capabilities.skills_dirs` 包含本地 Skill 目录且 `skill_assets` 表为空
- **THEN** `GET /api/site/skills` MUST 返回所有本地探测到的 Skill（标注未实测/本地探测来源与 0 次调用），不再返回空列表。

#### Scenario: 过期经验卡不在最新 100 篇文档内时仍完整计入并展示
- **WHEN** 挂载知识库超过 100 篇文档且存在位于 100 篇之后的过期经验卡
- **THEN** `GET /api/site/knowledge` MUST 包含所有 `is_expired=True` 的卡片，前端「经验卡新鲜度保鲜」待复核计数与顶部健康卡一致。

### Requirement: 周五蒸馏自动归档超期低危单次观察错题
`core/dream.py` 的周五蒸馏 Tier 1 SHALL 自动归档超过 30 天且仅出现 1 次的非高危（`yellow_caught` / `green_minor`）观察中错题，并在只读预览中提前透出候选清单。

#### Scenario: 低危单次错题超 30 天未复发被蒸馏自动归档
- **WHEN** 一条 `yellow_caught` 且 `occurrence_count=1` 的观察中错题更新时间早于 30 天前，执行 `run_dream_consolidation`
- **THEN** 该错题状态变为 `archived` 并写入审计事件，而 `red_silent` 错题 MUST 保持 `observing` 不被自动归档。

### Requirement: 知识保鲜台账同步 Wiki 归档状态并尊重人工/自动归档边界
系统 SHALL 在 `sync_fts_index` 扫描挂载知识库时同步文档 frontmatter 中的 `status` 与 `last_verified` 到 `knowledge_card_metrics` 台账：
- 当源文档 frontmatter 的 `status` 为 `archived` 或 `superseded` 时，系统 MUST 将对应台账记录的 `freshness_state` 同步为相同终态，使其自动退出「待复核」清单；
- 当某篇文档在飞轮台账中已处于 `archived` 或 `superseded` 时，常规 FTS 同步 MUST 保持其归档状态不变，仅当源文档 frontmatter 出现严格更新的 `last_verified` 日期（且 `status` 非归档态）时才自动重新激活为 `fresh`。

#### Scenario: Wiki 源文件标记 status archived 后同步退出待复核
- **WHEN** 某篇过期笔记的 Markdown frontmatter 被更新为 `status: archived` 并触发 `sync_fts_index()`
- **THEN** `knowledge_card_metrics` 中该文档的 `freshness_state` 必须更新为 `archived`
- **AND** `GET /api/site/knowledge` 中该文档的 `is_expired` 必须为 `false`，不再计入 `expired_total`

#### Scenario: 已在飞轮台账归档的笔记在源文件未更新时保持归档，源文件更新后自动重新激活
- **WHEN** 某篇笔记在飞轮台账被标为 `archived`，其源文件 `last_verified` 未变化时执行 `sync_fts_index()`
- **THEN** 该笔记在台账中必须保持 `archived` 不被覆盖回 `fresh`
- **AND** 当源文件 `last_verified` 更新为更晚日期后再次同步，该笔记必须重新激活为 `fresh` 并重算 `valid_until`

### Requirement: 周五蒸馏 Tier 1 自动退场超期零助益知识笔记（仅改台账）
`core/dream.py` 的周五蒸馏 Tier 1 SHALL 自动将超过 `valid_until` 满 `stale_card_grace_days`（默认 30 天）且 `helped_count == 0` 的知识卡片在飞轮台账 `knowledge_card_metrics` 中标记为 `archived` 并写入审计事件，同时绝不修改或删除知识库磁盘文件；只读预览 `preview_dream_consolidation` MUST 透出 `auto_archived_cards` 候选清单且零写入。

#### Scenario: 超期满 30 天且零助益的卡片在蒸馏时自动退场，有助益卡片保留待复核
- **WHEN** 存在卡片 A（`valid_until` 早于今天 40 天且 `helped_count = 0`）与卡片 B（`valid_until` 早于今天 40 天但 `helped_count = 2`），先调用 `preview_dream_consolidation` 再调用 `run_dream_consolidation`
- **THEN** 只读预览必须在 `auto_archived_cards` 中列出卡片 A、不包含卡片 B，且不修改数据库
- **AND** 执行蒸馏后，卡片 A 的台账 `freshness_state` 变为 `archived` 并写入审计事件，卡片 B 保持 `needs_recheck`，且两篇磁盘源文件字节内容零变化

### Requirement: 控制台知识保鲜纯台账兜底复核接口与弹窗交互
系统 SHALL 提供 `POST /api/site/knowledge/freshness` 接口与阅读弹窗操作栏，支持维护者在控制台对知识笔记保鲜台账执行兜底操作（`verify` 顺延有效、`archive` 移出待复核、`restore` 恢复跟踪、`set_tier` 调整 30/90/180 天档位），所有操作 MUST 仅更新 SQLite 台账与审计事件并刷新核心索引卡，绝不修改知识库源文件。

#### Scenario: 维护者在控制台弹窗确认有效或归档仅更新台账
- **WHEN** 客户端调用 `POST /api/site/knowledge/freshness` 对一篇过期卡片执行 `action="verify"` 或 `action="archive"`
- **THEN** 接口返回 HTTP 200 及更新后的新鲜度记录与 `expired_total`，对应审计事件入库；`verify` 刷新 `last_verified_at`/`valid_until` 并置 `fresh`，`archive` 置 `archived` 退出待复核
- **AND** 挂载知识库中对应的 `.md` 源文件保持零写入

### Requirement: 实时异常线索透出队列结算归属与转入错题观察池闭环
系统 SHALL 消除「实时异常线索」视图中“建议留存”与“已处理”的语义冲突，并提供真实的线索转错题沉淀闭环：
- `GET /api/site/retro` MUST 为每条线索附带 `has_queued_session`（布尔值，指示其 `session_key` 当前是否存在 `queued` 或 `processing` 的队列项）与 `settlement_mode`（`auto_next_batch` 或 `manual_only`）；
- `advise_retro_item` 对 `verdict = "keep"` 的高价值实证/复发线索 MUST 返回 `recommended_action = "promote"`，不得引导维护者误点仅结案的 `resolved`；
- 系统 MUST 提供 `POST /api/site/retro/promote` 接口，接受 `retro_ids` 列表，将其聚合转换为 `mistake_observations` 观察错题记录（按 `root_cause_key` 幂等去重）、将对应线索状态更新为 `resolved`、写入 `audit_events` 并刷新核心索引卡；
- 前端 `CluesObservationsTab` 的「实时异常线索」视图 SHALL 展示「随下次沉淀自动结算」或「无关联待审会话」徽标，并清晰区分「转入错题观察池」「已人工处理（不再送入下次沉淀）」「忽略」三类操作。

#### Scenario: 将高价值实时异常线索一键转入错题观察池并结案
- **WHEN** 存在一条 `status = "open"` 的 `missing_evidence` 或 `rule_recurrence` 实时异常线索，客户端调用 `POST /api/site/retro/promote`
- **THEN** 后端必须在 `mistake_observations` 中创建或更新对应观察错题记录，将该线索状态更新为 `resolved`，写入 `retro_promoted_to_observation` 审计事件并返回 HTTP 200 与错题对象

#### Scenario: 线索列表准确区分随下次沉淀自动结算与无关联待审会话
- **WHEN** 线索 A 的 `session_key` 当前在 `distill_queue` 中处于 `queued` 状态，线索 B 的 `session_key` 不在活跃队列中，客户端请求 `GET /api/site/retro`
- **THEN** 线索 A 必须返回 `has_queued_session: true` 与 `settlement_mode: "auto_next_batch"`，线索 B 必须返回 `has_queued_session: false` 与 `settlement_mode: "manual_only"`

### Requirement: Skill 使用实效仅将显式失败计入失败次数
系统 SHALL 在记录任务验收结果（`record_outcome`）向 `skill_assets` 归因时按 `OutcomeStatus` 区分三类结果：
- 当 `status` 为 `success` 时，系统 MUST 为本次 `used_skills` 中的每个 Skill 增加 `invoke_count` 与 `verified_pass_count` 各 1，且不增加 `fail_count`；
- 当 `status` 为 `failed` 时，系统 MUST 为本次 `used_skills` 中的每个 Skill 增加 `invoke_count` 与 `fail_count` 各 1，且当 `fail_count >= 3` 时将 `health_state` 置为 `failing`；
- 当 `status` 为 `partial` 或 `unverified` 时，系统 MUST 仅增加 `invoke_count` 1 并刷新 `last_used_at`，MUST NOT 增加 `fail_count` 或 `verified_pass_count`，且 MUST NOT 仅因 `partial` / `unverified` 触发 `failing` 状态；
- 当数据库启动检测到既有 `skill_assets` 行的计数与不可变 `outcomes` 台账相比完全符合旧口径（`partial` / `unverified` 被误计入 `fail_count`）时，系统 SHALL 幂等地按 `outcomes` 台账回正其 `fail_count` 与 `health_state`，且 MUST NOT 篡改无 `outcomes` 支撑的手工记录。

#### Scenario: partial 与 unverified 验收不增加 Skill 失败次数
- **WHEN** 同一 Skill 连续参与 3 次 `status = "partial"` 与 1 次 `status = "unverified"` 的验收记录
- **THEN** 该 Skill 的 `invoke_count` 为 4、`verified_pass_count` 为 0、`fail_count` 为 0、`health_state` 保持 `active`，且控制面与周五蒸馏均不将其标为 `failing`

#### Scenario: 显式 failed 验收累计 3 次触发 failing 状态
- **WHEN** 同一 Skill 累计参与 3 次 `status = "failed"` 的验收记录
- **THEN** 该 Skill 的 `invoke_count` 为 3、`fail_count` 为 3、`health_state` 变为 `failing`

#### Scenario: 存量被 partial 抬高的 fail_count 在启动时幂等回正
- **WHEN** 存量数据库中某 Skill 对应 1 条 `success` 与 3 条 `partial` 验收记录，且其 `skill_assets` 仍保留旧口径写出的 `invoke_count = 4`、`verified_pass_count = 1`、`fail_count = 3`、`health_state = "failing"`，随后重新初始化 `FlywheelDB`
- **THEN** 该 Skill 自动回正为 `invoke_count = 4`、`verified_pass_count = 1`、`fail_count = 0`、`health_state = "active"`，再次初始化时不产生额外变更；同期未关联 `outcomes` 的手工记录保持原状

### Requirement: 规则晋升触发词净化与客观根因
系统 SHALL 在错题观察晋升为试运行规则时提取完整短语触发词，并在实时异常线索转观察时记录客观根因待查描述，防止机械切片碎片与界面导流文案污染规则库。

#### Scenario: 连续中文标题不产生定宽碎片触发词
- **WHEN** `promote_observation` 晋升一条标题为连续中文的错题观察
- **THEN** 生成的规则 `triggers` 只包含语义短语或技术标识符，不出现定宽切片产生的残缺中文词，且标题不重复拼接 `避坑规则：`

#### Scenario: 实时线索转观察不抄入界面导流文案
- **WHEN** `promote_retro_to_observation` 将一条实时异常线索转入错题观察池
- **THEN** 写入的 `thinking_root_cause` 为客观待核查描述，不包含界面点击操作引导提示

### Requirement: 会话级增量预检注入与执行模式去噪
系统 SHALL 仅在显式请求或命中执行关键词时进入 `execution` 模式，并在同一会话后续轮次跳过已注入的偏好段、已覆盖策略段与已展示规则；当 `lean_context.enabled` 为真时，`compact_context` 中的策略卡与偏好卡 SHALL 归并为单一策略块渲染。

- 归并后的策略块 MUST 只有一个块级标题，块内保留 `[协作对象]` / `[表达偏好]` / `[思考判断]` / `[协作红线]` 等既有段落标题；偏好段与反偷懒段仍各自按"内容是否变化 / 模式是否已覆盖"决定是否输出；
- 回执 MUST 记录整块内容哈希 `policy_block_hash` 与当前模式反偷懒卡的内容哈希 `policy_card_hash`，续轮去重以整块哈希 `policy_block_hash` 为准：会话最新回执的整块哈希与当前不同时，偏好段按 `user_preferences_hash` 补发，反偷懒段按该模式最新回执的 `policy_card_hash` 比较补发（两段都变则输出完整策略块，两段都未变则沿用"模式升级才补发"逻辑）；会话最新回执缺少 `policy_block_hash`（旧回执）时 MUST 按"未知"处理，该会话下一轮输出一次完整策略块，之后恢复按哈希去重；既有偏好哈希字段 MUST 保持不变，以维持偏好变更补发契约；
- 响应体中的 `policy_card` 与 `user_preferences_card` 字段 MUST 保持既有语义，归并只影响 `compact_context` 的渲染；
- 当 `lean_context.enabled` 为假时，MUST 沿用变更前的两张独立卡片渲染与去重方式，MUST NOT 应用上述哈希去重。

#### Scenario: 长文本普通提问不强制升为执行模式
- **WHEN** 用户发送超过 80 字但未命中执行触发词的讨论类提示
- **THEN** `determine_anti_laziness_mode` 返回 `baseline` 而非 `execution`

#### Scenario: 同会话续轮仅增量注入新增内容
- **WHEN** 同一 `session_id` 在同一模式下再次调用 `preflight_activate`
- **THEN** `compact_context` 中只有一个策略块，块内不重复输出未变化的偏好段、反偷懒段与前序轮次已展示的相同规则，并在回执载荷记录去重标记与 `policy_block_hash`；当 `session_id` 为空时仍输出完整策略块

#### Scenario: 归并后偏好变更仍补发
- **WHEN** 同一会话第二轮预检前偏好策略内容发生变化
- **THEN** 策略块内重新输出最新偏好段，且回执 `policy_block_hash` 与该会话上一轮回执不同；未变化的反偷懒段不重复输出

#### Scenario: 反偷懒策略变更后补发一次并在稳定后重新去重
- **WHEN** 同一会话第二轮预检前反偷懒策略（如 `anti_laziness` 的 baseline 规则）内容发生变化，第三轮内容不再变化
- **THEN** 第二轮 `compact_context` 重新输出变化后的反偷懒段且不重复未变化的偏好段，回执 `policy_block_hash` 与上一轮不同；第三轮 `compact_context` 不再输出策略块

#### Scenario: 旧回执缺少策略块哈希时输出一次完整策略块
- **WHEN** 会话最新回执的载荷没有 `policy_block_hash`
- **THEN** 该会话下一轮 `compact_context` 输出完整策略块（反偷懒段与偏好段），该轮回执写入哈希；再下一轮内容未变化时策略块被去重

#### Scenario: 开关关闭时沿用既有去重
- **WHEN** `lean_context.enabled` 为假，同一会话续轮前反偷懒策略内容发生变化
- **THEN** `compact_context` 不出现 `[协作策略]` 归并块，并按变更前的模式覆盖与偏好哈希规则去重（已覆盖的模式不因内容变化重新输出）

### Requirement: 硬门禁良性豁免边界与命令类高危限定
系统 SHALL 将浏览器只读观测与轮询工具豁免于重试循环告警，限制短词白名单采用边界匹配，并仅对命令执行类工具执行高危模式观察（且优先级高于重试豁免）。

#### Scenario: 浏览器观测工具重复调用不触发重试告警
- **WHEN** 同一轮连续 3 次以上调用 `browser_snapshot` 或 `browser_wait_for`
- **THEN** Hook 不产生 `retry_loop` 异常线索

#### Scenario: 纯文本工具含高危字面文本不触发高危观察
- **WHEN** `StructuredOutput` 或文档编辑工具参数包含 `rm -rf` 或 `DELETE FROM`
- **THEN** Hook 不产生 `high_risk_tool` 信号

#### Scenario: 短词白名单不误匹配无关命令且不屏蔽高危观察
- **WHEN** 私有配置将短词 `Read` 放入 `ignore_tools`，或将某命令工具放入 `ignore_tools`
- **THEN** `thread_exec_command` 不被判定为良性工具，且命令工具携带高危模式时仍触发 `high_risk_tool` 观察

### Requirement: 开放分歧幂等去重
系统 SHALL 在记录 `open` 状态分歧时按 `(target_type, target_id)` 与标准化声明文本去重，防止重复反例反复堆叠。

#### Scenario: 同一目标的重复开放分歧复用既有记录
- **WHEN** 对同一 `(target_type, target_id)` 再次写入空白或标点差异的相同开放分歧声明
- **THEN** 系统复用既有 `dissent_id` 而不新增重复行；若原分歧已关闭，则允许新建

### Requirement: 台账归档或替代的知识卡片退出全文检索召回
系统 SHALL 确保在 `knowledge_card_metrics` 台账中处于 `archived` 或 `superseded` 状态的知识卡片立即退出全文检索与预检召回：
- `search_knowledge_fts` 与 `_search_knowledge_like` MUST 过滤掉 `knowledge_card_metrics.freshness_state IN ('archived', 'superseded')` 的文档，使周五蒸馏自动归档与控制台手动归档在下次全量重建索引前即刻生效；
- `sync_fts_index` MUST 在构建 `knowledge_fts` 前读取既有台账状态，排除仍保持 `archived` / `superseded`（且源文档 `last_verified` 未严格晚于台账记录）的卡片；
- 当卡片通过控制台 `restore` 或源文档 `last_verified` 严格更新恢复为 `fresh` 时，系统 MUST 恢复其全文检索召回。

#### Scenario: 周五蒸馏或控制台归档后立即退出检索，恢复后立即可召回
- **WHEN** 一篇活跃知识卡片被台账归档（手动 `archive` 或周五蒸馏 `auto_archive_stale_zero_help_cards`）
- **THEN** 即使尚未执行 `sync_fts_index`，`search_knowledge_fts` 与 `preflight_activate` MUST 不再返回该卡片
- **AND** 执行 `sync_fts_index` 后 `knowledge_fts` 中不再保留该卡片记录；若随后在台账 `restore` 或磁盘 `last_verified` 严格更新并重同步，该卡片 MUST 恢复可检索

### Requirement: 同轮重试线索按归一化摘要去重且豁免良性编排工具
`core/receipts.py` 的 `report_signal` SHALL 在计算 `dedupe_key` 时使用 `normalize_retro_summary(summary)` 消除动态尝试次数差异，使同一会话同一轮同一工具的连续重试告警折叠为单条 `retro_queue` 记录（客户端 Hook 每次仍正常返回提示）。`core/retro_advisory.py` 的 `BENIGN_TOOL_PATTERNS` SHALL 涵盖目标跟踪、子代理等待与工具检索类良性工具（`update_goal`、`wait_agent`、`listagents`、`toolsearch`）。

#### Scenario: 同一轮连续第 3/4/5 次 Bash 重试折叠为单条复盘线索
- **WHEN** `PreToolUse` 在同一会话同一轮收到 5 次相同 `Bash` 输入
- **THEN** 第 3/4/5 次调用均向客户端返回死循环提示，但 `retro_queue` 中 MUST 仅产生 1 条对应记录

#### Scenario: 良性编排工具不触发死循环告警
- **WHEN** `PreToolUse` 在同一轮连续收到 4 次 `update_goal`、`multi_agent_v1wait_agent`、`ListAgents` 或 `ToolSearch` 调用
- **THEN** Hook MUST 直接放行且 `retro_queue` 保持为空

### Requirement: 预检自动知识召回执行短闲聊静音门与相关性门控
系统 SHALL 将自动预检知识召回（`preflight_activate`）与直调搜索解耦，通过 `search_knowledge_fts(..., preflight_mode=True)` 执行门控：
- **短闲聊静音门**：对纯确认词、数字编号回复及不含有效技术实体的口语提示词，`extract_preflight_signal_terms` MUST 返回空列表，预检直接跳过 FTS 查询并返回 0 篇卡片，同时在回执载荷记录 `knowledge_retrieval_silenced: true`；
- **相关性门控**：使用过滤高频口语停用词后的信号词检索，并结合元数据（`title`/`description`/`tags`）命中、技术 ASCII 标识符命中与按语料规模 `log(N)` 缩放的 BM25 阈值过滤低相关正文偶发命中（小语料库 `< 20` 篇不强卡 BM25 绝对值，保持单测与冷启动兼容）；
- **项目范围前置过滤**：当 `lean_context.enabled` 为真时，预检检索 MUST 在排序前只保留 `project_id` 等于当前项目或 `generic` 的文档；`project_id` 为空的文档归为 `legacy-unscoped`，MUST NOT 进入预检结果；系统 SHALL 提供只读方式列出 `legacy-unscoped` 文档供迁移，MUST NOT 自动回填 `project_id`；
- **零帮助高曝光卡禁入**：当 `lean_context.enabled` 为真时，`knowledge_card_metrics` 中 `surface_count >= lean_context.zero_help_surface_threshold`（默认 15）且 `helped_count == 0`、`cited_count == 0` 的卡片 MUST NOT 进入预检结果，取代原"至少 2 个非通用特征词元数据命中"的放宽门槛；
- **数量上限**：`limit` 是上限而非目标，结果数 MUST 等于通过全部门控的文档数，MUST NOT 为凑数放宽门槛；
- **回执记账**：回执载荷 MUST 记录 `knowledge_scope`（`enabled`、`project`、`cross_project_excluded`、`unscoped_excluded`、`zero_help_excluded`、`retrieved`、`returned`）：`retrieved` 为通过检索门控、预算裁剪前的命中数，`returned` 为预算裁剪后实际注入 `compact_context` 的指针数；
- **向后兼容**：`search_knowledge_fts(query, limit=...)` 默认 `preflight_mode=False` MUST 保持原有直调检索行为不变，包括不应用项目范围过滤与零帮助禁入。

#### Scenario: 短闲聊、确认句与离题提问在预检中静音不注入卡片
- **WHEN** `preflight_activate` 收到“好的 谢谢”“继续”“1.授权 2.继续开第三步”“今天天气怎么样”等短闲聊或离题提问
- **THEN** `knowledge_hits` MUST 为空列表，`compact_context` MUST 不包含 `[关联知识指针]`

#### Scenario: 长短技术提问在预检中准确召回关联知识卡片
- **WHEN** `preflight_activate` 收到完整技术排查句或短技术词（如“SQLite 写锁”“verify_repo”“飞书审批卡片”）
- **THEN** 对应主题知识卡片 MUST 出现在 Top-4 `knowledge_hits` 中，且不包含已归档卡片

#### Scenario: 跨项目与无项目文档不进入预检
- **WHEN** 当前项目为 `proj-a`，索引中另有两篇分别为 `proj-b` 与空 `project_id` 的文档，且两篇都命中信号词
- **THEN** 预检 `knowledge_hits` MUST 不包含这两篇，回执 `knowledge_scope.cross_project_excluded` 与 `unscoped_excluded` 各不少于 1
- **AND** 直调 `search_knowledge_fts(query, preflight_mode=False)` 仍能返回这两篇

#### Scenario: 高曝光零帮助卡被预检禁入
- **WHEN** 一张卡片 `surface_count` 为 20、`helped_count` 与 `cited_count` 均为 0，且命中信号词
- **THEN** 开关开启时该卡片 MUST 不进入 `knowledge_hits`，`knowledge_scope.zero_help_excluded` 加 1
- **AND** 开关关闭时沿用变更前门槛

#### Scenario: 预算裁剪后的回执、曝光计数与已展示状态只记实际注入的指针
- **WHEN** 检索命中若干知识指针，但分层上限或总量预算把其中部分或全部裁掉
- **THEN** 回执 `knowledge_pointers` 与 `knowledge_shadow` 只包含保留的指针，`knowledge_scope.retrieved` 为裁剪前命中数，`knowledge_scope.returned` 为实际注入数，`record_knowledge_surfaces` 只为保留的指针累加曝光计数
- **AND** 被裁掉的指针不进入该会话的已展示状态，下一轮预算允许时仍可再次注入；响应体 `knowledge_hits` 仍返回检索结果

### Requirement: 控制台统一工作台层级、抽屉预览与增强纯 YAML 策略工作台
Web 控制台 SHALL 遵循统一的工作台交互规范（浅/深双主题一致）：
- 四大顶级空间（「今日」「沉淀」「规则与规矩」「设置」）及其所有子页签 MUST 共用统一版心容器（`PageShell`，基于 `--page-max-wide` 与一致的纵向间距），保证跨空间切换时页头标题坐标与内容边缘零偏移；
- 各页面一级子视图统一采用下划线标签栏（`UnderlineTabs`）；在多个面板之间切换的二级控件采用轻分段控件（`SegmentedControl`）；仅做状态筛选的分段控件 MUST 采用 `SegmentedFilterGroup`（`role="group"` 容器与带 `aria-pressed` 的按钮），消除多层胶囊嵌套；
- 所有切换面板的标签栏（含 `UnderlineTabs`、切换型 `SegmentedControl` 与其承载的面板）MUST 实现 WAI-ARIA Tabs 模式：容器 `role="tablist"`、每个标签 `role="tab"` 并带 `aria-selected` 与 `aria-controls`、每个面板 `role="tabpanel"` 并以 `aria-labelledby` 指回所属标签；标签与面板的 `id` MUST 由同一处规则成对派生；选中标签 `tabindex=0`、其余 `-1`（roving tabindex）；`←`/`→` 循环移动焦点并同步选中、`Home`/`End` 跳到首尾标签，鼠标点击同样切换；同一时刻 MUST 只挂载当前选中的面板，未选中的面板 MUST NOT 留在 DOM 中；
- 因切换标签而卸载面板前，用户尚未保存的输入 MUST 提升到页面级状态（或等价的跨挂载保留机制），使离开并返回该标签后草稿仍然存在；纯视图选择（当前选中客户端、筛选条件、子视图）不需要跨挂载保留；
- 沉淀队列、避坑规则、待拍板与资产保鲜统一采用紧凑列表与右侧详情抽屉（`SlideOverDrawer`，移动端自动切为底部浮层），支持 `↑`/`↓` 或 `J`/`K` 连续切条、共享滚动锁与 LIFO `Esc` 栈（含 IME 与非文本复选框保护）；
- 「执行规矩」升级为 60/40 且右侧预览可收起的纯 YAML 工作台，提供语法着色、默认开启中文软换行、同步行号对齐及基于 `editable_fields` 的可改/只读行号边条提示。

#### Scenario: 在执行规矩工作台以软换行与语法着色编辑 YAML
- **WHEN** 用户切换到「规则与规矩」的「执行规矩」页签并切换收起/显示右侧预览
- **THEN** 左侧 YAML 编辑器具备语法着色、软换行与可改/只读行标提示，行号与文本行保持同步对齐

#### Scenario: 标签栏可用键盘切换且只挂载当前面板
- **WHEN** 用户聚焦任一标签栏（一级页签、二级切换型分段控件或运行详情技术诊断页签）并按 `←`/`→`/`Home`/`End` 或点击另一个标签
- **THEN** 焦点与选中态同步移动，选中标签 `tabindex=0` 且带 `aria-selected="true"`，其 `aria-controls` 指向的面板存在并带 `role="tabpanel"` 与回指该标签的 `aria-labelledby`，其余标签 `tabindex=-1`，之前选中的面板已从 DOM 卸载

#### Scenario: 仅筛选分段控件使用按钮组语义
- **WHEN** 用户查看规则状态筛选、错题子视图筛选或资产保鲜筛选等只改变列表过滤条件的控件
- **THEN** 控件容器为 `role="group"`，按钮以 `aria-pressed` 表达按下状态，不出现 `role="tablist"` 或 `role="tab"`

#### Scenario: 切换标签后未保存草稿保留
- **WHEN** 用户在避坑规则新建表单、执行规矩 YAML 编辑器、设置「调度与审批」阈值或设置「目录、模型与通道」覆盖目录中输入内容，切换到其他页签后再切回
- **THEN** 刚才输入但未保存的草稿内容仍在，未被重置为服务端快照

### Requirement: 可核验的效果统计

系统 SHALL 区分自然交付与测试，提供消费和复发观察数据，按主交付去重，标出证据缺口。

#### Scenario: 复发机会和证据不足

- **WHEN** 任务不适用或观察到的证据不足
- **THEN** 排除不适用任务，证据不足单列未知，不计作避免复发

### Requirement: 门户 API 拒绝未知请求体键与未知查询参数

控制面 `/api/site/*` 接口 SHALL 对发送方传入的未知请求体键与未知查询参数显式报错（HTTP 422），MUST NOT 返回 200 并静默丢弃。

- 门户请求体模型（列表过滤、排程更新、知识保鲜、批量状态、启动批次、审批 / 拒绝、队列操作、分歧、规则迁移、策略预览与保存、蒸馏、飞书自检）MUST 设置 `extra="forbid"`，OpenAPI 对应组件 schema MUST 体现 `additionalProperties: false`；未知请求体键 MUST 返回 422 且 `detail` 指明该键；
- `/api/site/*` 路由 MUST 校验查询参数：未知查询参数返回 422，`detail` 包含 `message`、`unknown` 列表与 `allowed` 列表；已声明的查询参数照常生效；
- 非 `/api/site/` 前缀的公开接口（如 `/health`）与 MCP 工具和门户共用的请求模型（`RegisterSessionRequest`、`PreflightRequest`、`CreateRuleRequest`、`ReportSignalRequest`、`RecordOutcomeRequest`）MUST 保持原有开放语义（`extra="ignore"`），新增字段不得成为破坏性变更。

#### Scenario: 未知请求体键返回 422

- **WHEN** 客户端向任一门户请求体端点提交包含未知键（如 `unknown_filter`）的 JSON
- **THEN** 返回 HTTP 422，响应 `detail` 指明该未知键，且对应 OpenAPI 请求体 schema 标记 `additionalProperties: false`

#### Scenario: 未知查询参数返回 422 并列出允许值

- **WHEN** 客户端请求 `GET /api/site/queue?proejct=alpha`（拼错筛选键）
- **THEN** 返回 HTTP 422，`detail.unknown` 包含 `proejct`，`detail.allowed` 包含已声明的 `project`；以 `?project=alpha` 请求照常返回 HTTP 200

#### Scenario: 声明过的查询参数与公开接口不受影响

- **WHEN** 客户端用已声明查询参数请求门户端点，或请求 `/health` 时附带任意查询参数
- **THEN** 照常返回 HTTP 200

#### Scenario: MCP 共用请求模型保持开放

- **WHEN** 检查 MCP 工具与门户共用的请求模型配置
- **THEN** 其 `extra` 保持 `ignore`，新增字段不会因未知而被拒绝

### Requirement: 配置热更新拒绝未知顶层配置段与非映射段

`update_runtime_config` SHALL 在合并前校验补丁的顶层结构：补丁中出现当前配置不存在的顶层段、把非映射配置段作为补丁传入、或补丁段的取值不是映射时 MUST 抛出 `ValueError`，`PUT /api/site/config` 相应返回 HTTP 400 且不修改配置；已声明的顶层段与合法取值 MUST 照常更新并返回 HTTP 200。

#### Scenario: 未知配置段返回 400 而非静默 200

- **WHEN** 客户端向 `PUT /api/site/config` 提交 `{"no_such_section": {"enabled": true}}` 或把 `workflow` 赋为字符串
- **THEN** 返回 HTTP 400 且 `detail` 指明未知段或非映射段；提交 `{"workflow": {"approval_mode": "smart"}}` 照常返回 HTTP 200

### Requirement: 预检上下文分层预算与总量裁剪
系统 SHALL 对 `compact_context` 按分层预算组装，并在总量超过 `lean_context.context_budget.total_chars` 时按固定优先级裁剪，同时把预算记账与耗时写入回执：

- 分层为 `policy`（归并后的策略块）、`rules`、`skills`、`knowledge`、`reminder` 五层，各层上限由 `lean_context.context_budget.<layer>_chars` 给出；
- 任一层超过其上限时 MUST 先在该层内按固定顺序裁剪：知识指针（从相关性最低处起裁）→ Skill 描述（保留名称）→ 规则（至少保留得分最高的 1 条）→ 偏好细节段（`[思考判断]`、`[表达偏好]`）→ 策略卡非核心行；
- `[协作红线]` 段、硬门禁与反偷懒契约核心行、execution 模式的收尾提醒 MUST NOT 被裁剪；若不可裁剪内容本身已超过总预算，系统 MUST 输出全部不可裁剪内容并在回执记录 `over_budget_core: true`；
- 回执载荷 MUST 记录 `context_budget`（`total_chars`、`used_chars`、`estimated_tokens`、各层字符数 `blocks`、`trimmed` 列表、`over_budget_core`）与 `elapsed_ms`（本次 `preflight_activate` 耗时）；`estimated_tokens` MUST 在回执中标注为按字符数估算，MUST NOT 冒充真实 Token 计数；
- 裁剪完成后，回执、曝光计数与会话"已展示"状态 MUST 以最终进入 `compact_context` 的内容为准：`injected_rules` 只含实际渲染的规则（检查项与禁用路线与渲染行一致，`matched_rule_ids` 保持命中语义），`knowledge_pointers` / `knowledge_shadow` / `knowledge_scope.returned` / `record_knowledge_surfaces` 只含实际保留的指针，被裁掉的指针与规则 MUST NOT 记为已展示、后续轮次可再次注入；Skill 描述被裁剪时 `suggested_skills` 仍与上下文渲染的名称一致；
- `lean_context.enabled` 为假时 MUST 不做裁剪，但仍 MUST 记录 `used_chars` 与 `elapsed_ms`。

#### Scenario: 超预算时按固定优先级裁剪并记账
- **WHEN** 各层合计超过 `total_chars`
- **THEN** 裁剪严格按"知识指针 → Skill 描述 → 规则（保留 1 条）→ 偏好细节 → 策略非核心行"的顺序进行，直到不超预算或只剩不可裁剪内容
- **AND** 回执 `context_budget.trimmed` 按裁剪顺序列出被裁项，`used_chars` 不大于 `total_chars`（除非 `over_budget_core` 为 true）

#### Scenario: 协作红线与收尾提醒永不被裁剪
- **WHEN** 预算极小导致必须裁到偏好与策略层
- **THEN** `compact_context` 仍完整包含 `[协作红线]` 段与应收尾提醒

#### Scenario: 开关关闭时只记账不裁剪
- **WHEN** `lean_context.enabled` 为假且各层合计超过 `total_chars`
- **THEN** `compact_context` 与变更前渲染一致（以既有测试为准），回执 `context_budget.trimmed` 为空但仍含 `used_chars` 与 `elapsed_ms`

#### Scenario: 被预算裁掉的规则与指针不记为已注入
- **WHEN** 预算把某条命中规则或某个知识指针从 `compact_context` 裁掉
- **THEN** 回执 `injected_rules` 不含被裁掉的规则（`matched_rule_ids` 仍保留该规则），`knowledge_pointers` 不含被裁掉的指针，`knowledge_scope.returned` 只计保留数
- **AND** 该会话的已展示规则 / 已展示知识与曝光计数都不包含被裁掉的项，下一轮预算允许时可再次注入；保留规则的 `injected_rules` 检查项与禁用路线与实际渲染的行一致

### Requirement: 空知识根目录不覆盖既有知识索引

`sync_fts_index` 在本次同步决定全量重建时，MUST 先统计知识根目录下的候选文件数。候选文件数为 0 且 `knowledge_fts` 现有行数大于 0 时，系统 MUST 跳过本次重建：

- `knowledge_fts` 的每一行与 `knowledge_card_metrics` 台账 MUST 保持不变，`sync_fts_index` MUST 返回保留的行数；
- 系统 MUST 记录一条 WARNING 级日志，内容 MUST 同时包含知识根路径、保留的行数和放行办法（恢复根目录，或打开 `knowledge_sink.allow_empty_root_rebuild`）；
- 跳过 MUST NOT 留下「已同步」的快照：根目录恢复后，下一次 `sync_fts_index` MUST 照常按磁盘内容重建。

候选文件数大于 0，或表本来为空（首次运行）时，全量重建与增量同步的行为 MUST 与本变更之前完全一致。

#### Scenario: 知识根工作树被删后重启保留索引并告警
- **WHEN** 知识索引已有 N 篇文档，知识根目录被整个删除或被清空，随后进程重启并执行启动同步
- **THEN** 不发生整表重建，`knowledge_fts` 仍为 N 行且逐行内容不变，`sync_fts_index` 返回 N
- **AND** 记录一条 WARNING，包含知识根路径、保留的 N 行与放行开关名 `knowledge_sink.allow_empty_root_rebuild`

#### Scenario: 告警出现在未配置日志的启动输出里
- **WHEN** 进程启动时的首次同步命中上述情况，且进程没有配置任何日志处理器
- **THEN** 该 WARNING 出现在进程的标准错误输出中

#### Scenario: 根目录恢复后照常重建
- **WHEN** 上述跳过发生后，知识根目录的文档被恢复，再次执行 `sync_fts_index`
- **THEN** 索引按磁盘内容重新建立，原有文档恢复可检索

#### Scenario: 放行开关打开时照常重建为空
- **WHEN** `knowledge_sink.allow_empty_root_rebuild` 为真，候选文件数为 0 且表内有 N 行
- **THEN** 全量重建照常执行，`knowledge_fts` 变为 0 行，`sync_fts_index` 返回 0，且不记录上述 WARNING

#### Scenario: 首次运行空表空目录
- **WHEN** `knowledge_fts` 为空表，知识根目录没有任何候选文件
- **THEN** `sync_fts_index` 不报错、返回 0，行为与变更前一致，且不记录上述 WARNING

#### Scenario: 根目录仍有候选文件时不受影响
- **WHEN** 表内有 N 行，本次同步决定全量重建且根目录下仍有候选文件
- **THEN** 重建照常进行，索引等于本次从磁盘读出的结果，不记录上述 WARNING

#### Scenario: 进程内增量同步不受影响
- **WHEN** 同一进程内已同步 N 篇，随后没有 schema 的知识库下文档被全部删除（Wiki schema 签名未变），再次执行 `sync_fts_index`
- **THEN** 仍按增量同步移除对应行，行为与变更前一致，不记录上述 WARNING

### Requirement: 空根目录重建放行开关

`KnowledgeSinkConfig` MUST 提供 `knowledge_sink.allow_empty_root_rebuild: bool = False`，并同步写入 `flywheel.yaml.example` 的默认值与注释；`flywheel config explain` MUST 报告该键的现行取值与来源。

#### Scenario: 开关默认关闭并可在示例配置中找到
- **WHEN** 以默认值构造配置，并读取 `flywheel.yaml.example`
- **THEN** `knowledge_sink.allow_empty_root_rebuild` 默认为 `false`，示例配置给出同名键与 `false`
- **AND** `flywheel config explain --json` 的条目里包含该键，值为 `false`、来源为 `default`

#### Scenario: 配置文件打开开关后如实报告
- **WHEN** `flywheel.yaml` 写有 `knowledge_sink.allow_empty_root_rebuild: true`
- **THEN** `flywheel config explain --json` 对该键报告 `true`，来源为 `yaml`

### Requirement: 控制台按空间路由懒加载与框架运行时拆包
Web 控制台 SHALL 按路由拆分四个空间（「今日」`/`、「沉淀」`/runs`、「规则与规矩」`/rules`、「设置」`/settings`）的页面代码，使首屏只加载当前空间：
- 四个空间页面 MUST 通过路由级动态导入（`React.lazy`）加载，未访问空间的页面代码 MUST NOT 进入首屏加载的 JavaScript 包；
- 路由切换的加载回退 MUST 由位于页面框架内的单一 `Suspense` 边界承载，侧边栏、导航与主题外壳在加载期间保持挂载；
- Vite 构建 MUST 把 React 框架运行时拆分为独立 chunk；MUST NOT 通过提高 `chunkSizeWarningLimit` 掩盖体积告警，构建输出 MUST NOT 出现超过 500 kB 的 chunk 体积告警；
- 用户直接刷新 `/`、`/runs`、`/rules`、`/settings` 时，服务端 MUST 返回 SPA 文档，前端路由器 MUST 落到对应空间；
- 前端构建转换的模块数 MUST 继续满足 `verify_repo.py` 前端检查的 1500 下限。

#### Scenario: 首屏只加载当前空间代码
- **WHEN** 用户打开 `/` 并完成页面加载
- **THEN** 首屏加载的 JavaScript 只包含框架运行时与应用外壳、今日空间，不包含沉淀、规则与规矩、设置空间的页面 chunk；这些空间的 chunk 在首次导航到对应路径时才被请求

#### Scenario: 直达刷新四个空间均可打开
- **WHEN** 用户在浏览器直接刷新 `/`、`/runs`、`/rules` 或 `/settings`
- **THEN** 服务端返回同一份 SPA 入口文档，前端路由渲染对应空间，不出现 404 或白屏

#### Scenario: 构建无超大 chunk 告警且模块数达标
- **WHEN** 在 `frontend/` 执行 `npm run build`
- **THEN** Vite 构建成功且输出中不含 `Some chunks are larger than 500 kB after minification` 告警，`N modules transformed` 的 `N` 不低于 1500

