# control-plane-console Specification

## Purpose
TBD - created by archiving change feat-control-plane-console-views. Update Purpose after archive.
## Requirements
### Requirement: 知识文档列表融合新鲜度与助益指标
系统 SHALL 在 `GET /api/site/knowledge` 返回的每篇文档摘要中保留原有字段（`doc_path`、`title`、`size_bytes`、`excerpt`），并合并对应的新鲜度与助益字段（`freshness_tier`、`valid_until`、`freshness_state`、`is_expired`、`surface_count`、`helped_count`），使控制面可直接识别过期待复核的经验卡。

#### Scenario: 知识列表返回过期与保鲜状态
- **WHEN** 某知识文档在 `knowledge_card_metrics` 中已超过 `valid_until` 或状态为 `needs_recheck`，客户端请求 `GET /api/site/knowledge`
- **THEN** 返回 HTTP 200，该文档条目包含 `is_expired: true` 与对应 `freshness_tier`、`valid_until`、`helped_count`

### Requirement: 分层蒸馏只读预览与手动执行接口
系统 SHALL 提供 `GET /api/site/dream` 与 `POST /api/site/dream/run` 接口：
- `GET /api/site/dream` MUST 严格只读，返回最近一次 `dream_completed` 审计记录（如有）与当前只读预览结果（候选休眠规则、超期经验卡、规则合并候选、未决分歧数与 `proposals` 建议清单），不得修改任何规则状态、经验卡状态或写入审计/快照；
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
- 首页「今日」MUST 是两栏「今日行动台」：左栏「待我处理」只收纳等待人工介入的工作项（待审批、运行失败、阻塞/等待人工确认、可重试、等待补充信息），右栏「运行脉搏」回答系统是否健康；首页 MUST NOT 再以单栏卡片堆叠治理线索、核心健康指标条或大图表；
- 「规则与规矩」页面 SHALL 提供 `避坑规则`、`执行规矩`、`待拍板`、`知识保鲜` 四个高信号视图及共享核心索引卡（`FLYWHEEL-CORE.md`）预览重建入口，默认聚焦活跃规则与异常/待拍板项，并支持切换到历史或全量台账；
- 「沉淀」页面队列默认聚焦排队中与异常死信项（已结算/已排除/已撤回收进次级筛选，手工补录与按最新规则重筛收进页头更多菜单），批次展开默认展示结论日报与涉及对话，并将 P00–P07 八节点明细、噪音过滤漏斗、P02/P03 模型调用遥测及审计事件收入可折叠「技术诊断」区；
- 「设置」页面 SHALL 合并定时调度、审批分层、安全护栏、周五分层蒸馏、后台守护状态、目录/模型/通道配置与客户端接入指引为三个清晰视图。

#### Scenario: 四空间控制台与旧路径重定向可用
- **WHEN** 用户访问 `/`、`/runs`、`/rules`、`/settings` 以及历史路径 `/automations`、`/about`、`/policies`
- **THEN** 主导航呈现「今日 / 沉淀 / 规则与规矩 / 设置」四空间，历史路径自动跳转至对应新视图且无 404，核心索引卡与原地审批抽屉正常工作

#### Scenario: 今日页是两栏行动台
- **WHEN** 用户打开 `/` 且首页数据加载成功
- **THEN** 页面在共享页面框架内呈现左「待我处理」、右「运行脉搏」两栏；左栏列出待处理项或「当前无需介入」，右栏展示总体状态、定时调度、当前运行、队列水位与最近一次运行；首页不出现核心健康指标条、治理线索列表或完整日志

### Requirement: 前端页面模块化拆分与行为保持
Web 控制台 SHALL 将核心页面拆分为职责单一的展示组件，页面容器只承担数据加载、状态编排与事件处理：
- 「沉淀」页面的审批抽屉、队列详情抽屉、节点诊断详情、手工补录表单、批次状态徽标、噪音过滤漏斗与批次流水线行 MUST 各自成独立组件；
- 「规则与规矩」页面的避坑规则、执行规矩 YAML 工作台、待拍板与知识保鲜以及核心索引卡弹窗 MUST 各自成独立组件；
- 核心索引卡弹窗 MUST 由「规则与规矩」页面承载；「今日」页面 MUST NOT 再渲染核心索引卡入口；
- 「今日」页面的加载与数据状态（`homeLoad.ts` / `useHomeData.ts` / `HomeStateViews.tsx`）、待处理项投影与类型注册表（`projectPending.ts` / `pendingKinds.ts`）、运行脉搏（`pulseModel.ts`）、两栏布局（`ActionDesk.tsx` / `PendingList.tsx` / `RunPulse.tsx`）与详情抽屉（`PendingDrawer.tsx` / `drawerModel.ts`）MUST 各自成独立模块，投影与健康推导 MUST 是可在浏览器外单测的纯函数；
- 拆分后页面容器 MUST 保持在可读规模内（「沉淀」`RunsPage.tsx` < 400 行、「规则与规矩」`GovernancePage.tsx` < 300 行、「今日」`HomePage.tsx` < 300 行），且不改变任何后端接口、请求参数或数据契约。

#### Scenario: 精简重构后核心决策链路与容器规模保持
- **WHEN** 用户在「今日」打开待处理项详情抽屉并批准、驳回或重试，或在「沉淀」拉起专注分栏审批抽屉并勾选计划写入，或在「规则与规矩」切换四个页签执行规则状态迁移、待拍板处置、保鲜台账更新与策略 YAML 保存
- **THEN** 所有写入与状态迁移照常调用既有后端接口、保持 `data-testid="feishu-link-status"` 唯一性与 `initCount` 重建语义，且 `RunsPage.tsx` < 400 行、`GovernancePage.tsx` < 300 行、`HomePage.tsx` < 300 行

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
控制面所有轨迹与治理列表（`/workflows` 批次、`/automations` 执行历史、`/rules` 避坑规则/错题与分歧/知识保鲜/证据台账）SHALL 默认按创建时间倒序排列，提供关键词检索与状态筛选，并默认按每页 10 条分页（支持 10/20/50 切换）。

#### Scenario: 批次轨迹超过 10 条时按每页 10 条分页并支持筛选
- **WHEN** `/workflows` 加载超过 10 个批次记录
- **THEN** 列表默认按创建时间倒序仅展示第 1 页的 10 条记录，并提供翻页控件、状态/触发方式筛选与关键词查询；后端 `GET /api/site/runs` MUST 返回足额历史与 `total` 总数。

### Requirement: 周五蒸馏自动归档超期低危单次观察错题
`core/dream.py` 的周五蒸馏 Tier 1 SHALL 自动归档超过 30 天且仅出现 1 次的非高危（`yellow_caught` / `green_minor`）观察中错题，并在只读预览中提前透出候选清单。

#### Scenario: 低危单次错题超 30 天未复发被蒸馏自动归档
- **WHEN** 一条 `yellow_caught` 且 `occurrence_count=1` 的观察中错题更新时间早于 30 天前，执行 `run_dream_consolidation`
- **THEN** 该错题状态变为 `archived` 并写入审计事件，而 `red_silent` 错题 MUST 保持 `observing` 不被自动归档。

### Requirement: 知识保鲜台账同步 Wiki 归档状态并尊重人工/自动归档边界
系统 SHALL 在 `sync_fts_index` 扫描挂载知识库时同步文档 frontmatter 中的 `status` 与 `last_verified` 到 `knowledge_card_metrics` 台账。文档状态到台账状态的映射 MUST 来自同一份共享常量（`adapters/knowledge_types.py` 的 `TERMINAL_STATUS_LEDGER`），同步的索引排除、台账同步与写入路径的初始状态 MUST 共用它：
- 终态文档状态折叠为台账终态：`archived` 记为 `archived`，`superseded` 记为 `superseded`，`retired`、`deprecated` 与 `placeholder` 均记为 `archived`；台账状态词表不变（仍为 `fresh` / `needs_recheck` / `superseded` / `archived`），MUST NOT 为它们新增台账状态，既有以 `archived` / `superseded` 判定的消费点（过期判定、控制台分桶、核心卡、Dream、回执）MUST 继续按这两个台账终态工作；
- `snapshot` 与 `process_data` MUST NOT 折叠为台账终态：它们不写入台账终态，台账中已有的行 MUST 保持同步前的状态；
- 当源文档 frontmatter 的 `status` 属于上述终态文档状态时，系统 MUST 将对应台账记录的 `freshness_state` 同步为映射后的台账终态，使其自动退出「待复核」清单并计入已归档；
- 当某篇文档在飞轮台账中已处于 `archived` 或 `superseded` 时，常规 FTS 同步 MUST 保持其归档状态不变，仅当源文档 frontmatter 出现严格更新的 `last_verified` 日期（且 `status` 映射出的台账终态为空，即不是终态文档状态）时才自动重新激活为 `fresh`。

#### Scenario: Wiki 源文件标记 status archived 后同步退出待复核
- **WHEN** 某篇过期笔记的 Markdown frontmatter 被更新为 `status: archived` 并触发 `sync_fts_index()`
- **THEN** `knowledge_card_metrics` 中该文档的 `freshness_state` 必须更新为 `archived`
- **AND** `GET /api/site/knowledge` 中该文档的 `is_expired` 必须为 `false`，不再计入 `expired_total`

#### Scenario: 已在飞轮台账归档的笔记在源文件未更新时保持归档，源文件更新后自动重新激活
- **WHEN** 某篇笔记在飞轮台账被标为 `archived`，其源文件 `last_verified` 未变化时执行 `sync_fts_index()`
- **THEN** 该笔记在台账中必须保持 `archived` 不被覆盖回 `fresh`
- **AND** 当源文件 `last_verified` 更新为更晚日期后再次同步，该笔记必须重新激活为 `fresh` 并重算 `valid_until`

#### Scenario: retired / deprecated / placeholder 页同步后折叠为 archived 并进入已归档
- **WHEN** 某篇台账为 `fresh` 或无台账行的文档 frontmatter 为 `status: retired`（或 `deprecated`、`placeholder`）并触发 `sync_fts_index()`
- **THEN** `knowledge_card_metrics` 中该文档的 `freshness_state` 必须为 `archived`，`is_expired` 为 `false`
- **AND** 它 MUST NOT 进入 `GET /api/site/knowledge` 的待复核桶，而 MUST 出现在已归档桶中
- **AND** 当源文档随后改为 `status: active` 且 `last_verified` 严格晚于台账记录时，再次同步后该行 MUST 变为 `fresh`

#### Scenario: snapshot 与 process_data 不折叠为台账终态
- **WHEN** 文档 frontmatter 为 `status: snapshot` 或 `status: process_data`，台账中该文档的行同步前为 `fresh`，执行 `sync_fts_index()`
- **THEN** 该文档的台账 `freshness_state` 保持 `fresh` 不变，不被改写为 `archived` 或 `superseded`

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
系统 SHALL 确保在 `knowledge_card_metrics` 台账中处于 `archived` 或 `superseded` 状态的知识卡片，以及 frontmatter `status` 为终态文档状态（`archived` / `superseded` / `retired` / `deprecated` / `placeholder`，即 `TERMINAL_STATUS_LEDGER` 映射到台账终态的文档状态）的知识卡片，立即退出全文检索与预检召回：
- `search_knowledge_fts` 与 `_search_knowledge_like` MUST 过滤掉 `knowledge_card_metrics.freshness_state IN ('archived', 'superseded')` 的文档，使周五蒸馏自动归档与控制台手动归档在下次全量重建索引前即刻生效；
- `sync_fts_index` MUST 在构建 `knowledge_fts` 前读取既有台账状态，排除仍保持 `archived` / `superseded`（且源文档 `last_verified` 未严格晚于台账记录）的卡片，以及 frontmatter `status` 映射为台账终态的文档（无论知识根是否挂了 Wiki schema）；
- 当卡片通过控制台 `restore` 或源文档 `last_verified` 严格更新恢复为 `fresh` 时，系统 MUST 恢复其全文检索召回。

#### Scenario: 周五蒸馏或控制台归档后立即退出检索，恢复后立即可召回
- **WHEN** 一篇活跃知识卡片被台账归档（手动 `archive` 或周五蒸馏 `auto_archive_stale_zero_help_cards`）
- **THEN** 即使尚未执行 `sync_fts_index`，`search_knowledge_fts` 与 `preflight_activate` MUST 不再返回该卡片
- **AND** 执行 `sync_fts_index` 后 `knowledge_fts` 中不再保留该卡片记录；若随后在台账 `restore` 或磁盘 `last_verified` 严格更新并重同步，该卡片 MUST 恢复可检索

#### Scenario: frontmatter 为 retired / deprecated / placeholder 的文档不进入全文检索
- **WHEN** 一篇 `status: retired`（或 `deprecated`、`placeholder`）的文档触发 `sync_fts_index()`
- **THEN** `knowledge_fts` 中 MUST NOT 出现该文档，无论知识根是否挂了 Wiki schema
- **AND** 当源文档改为 `status: active` 且 `last_verified` 严格晚于台账记录后再次同步，该文档恢复可检索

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
- 沉淀队列、避坑规则与待拍板统一采用紧凑列表与右侧详情抽屉（`SlideOverDrawer`，移动端自动切为底部浮层），支持 `↑`/`↓` 或 `J`/`K` 连续切条、共享滚动锁与 LIFO `Esc` 栈（含 IME 与非文本复选框保护）；知识保鲜的知识笔记列表 MUST 采用紧凑列表，点击笔记 MUST 以阅读弹窗（`role="dialog"`）打开全文并沿用共享滚动锁与 LIFO `Esc` 栈，MUST NOT 渲染 Skill 详情抽屉；
- 「执行规矩」升级为 60/40 且右侧预览可收起的纯 YAML 工作台，提供语法着色、默认开启中文软换行、同步行号对齐及基于 `editable_fields` 的可改/只读行号边条提示；
- 「今日」页 MUST 在 `PageShell` 的统一版心内以桌面宽屏两栏布局呈现（只做桌面宽屏，不做窄屏适配），继续使用现有主题令牌并保持浅色、深色与跟随系统主题切换可用；状态色语义固定为绿色表示正常、琥珀色表示需要关注、红色表示失败或阻塞、蓝色表示可操作；首页 MUST 去掉装饰性渐变、无意义徽标与大图表，以列表而非时间线呈现待处理项。

#### Scenario: 在执行规矩工作台以软换行与语法着色编辑 YAML
- **WHEN** 用户切换到「规则与规矩」的「执行规矩」页签并切换收起/显示右侧预览
- **THEN** 左侧 YAML 编辑器具备语法着色、软换行与可改/只读行标提示，行号与文本行保持同步对齐

#### Scenario: 标签栏可用键盘切换且只挂载当前面板
- **WHEN** 用户聚焦任一标签栏（一级页签、二级切换型分段控件或运行详情技术诊断页签）并按 `←`/`→`/`Home`/`End` 或点击另一个标签
- **THEN** 焦点与选中态同步移动，选中标签 `tabindex=0` 且带 `aria-selected="true"`，其 `aria-controls` 指向的面板存在并带 `role="tabpanel"` 与回指该标签的 `aria-labelledby`，其余标签 `tabindex=-1`，之前选中的面板已从 DOM 卸载

#### Scenario: 仅筛选分段控件使用按钮组语义
- **WHEN** 用户查看规则状态筛选、错题子视图筛选或知识保鲜筛选等只改变列表过滤条件的控件
- **THEN** 控件容器为 `role="group"`，按钮以 `aria-pressed` 表达按下状态，不出现 `role="tablist"` 或 `role="tab"`

#### Scenario: 切换标签后未保存草稿保留
- **WHEN** 用户在避坑规则新建表单、执行规矩 YAML 编辑器、设置「调度与审批」阈值或设置「目录、模型与通道」覆盖目录中输入内容，切换到其他页签后再切回
- **THEN** 刚才输入但未保存的草稿内容仍在，未被重置为服务端快照

#### Scenario: 今日页在统一版心内两栏呈现且跟随主题
- **WHEN** 用户在桌面宽屏打开 `/` 并在浅色、深色、跟随系统之间切换主题
- **THEN** 今日页内容位于与其他三个空间相同的版心内，两栏横向排列，浅色与深色配色随主题切换，状态色继续保持绿/琥珀/红/蓝四类语义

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

`sync_fts_index` 在本次同步决定全量重建时，MUST 在读取任何页面之前判定知识根目录是否为空。「空」指根目录下没有候选文件，或候选文件全部为 0 字节；该判定 MUST 只依据文件 `stat` 的结果，MUST NOT 为了判定而读取页面内容。判定为空、`knowledge_fts` 现有行数大于 0 时，系统 MUST 跳过本次重建：

- `knowledge_fts` 的每一行与 `knowledge_card_metrics` 台账 MUST 保持不变，`sync_fts_index` MUST 返回保留的行数；
- 系统 MUST 记录一条 WARNING 级日志，内容 MUST 同时包含知识根路径、保留的行数、候选文件数和放行办法（恢复根目录后再次同步，或打开 `knowledge_sink.allow_empty_root_rebuild`）；其中候选文件数 MUST 能让读者分清「根目录下没有候选文件」与「候选文件都在但全部为 0 字节」；
- 跳过 MUST NOT 留下「已同步」的快照：根目录恢复后，下一次 `sync_fts_index` MUST 照常按磁盘内容重建。

知识根目录为空（没有候选文件，或候选文件全部为 0 字节）且放行开关 `knowledge_sink.allow_empty_root_rebuild` 关闭时，`knowledge_card_metrics` 台账 MUST 同样保持不变：即使 `knowledge_fts` 为空表（守卫因为没有可保留的行而放行），系统 MUST NOT 清理台账行，也 MUST NOT 记录上述 WARNING。

只在全量重建真正执行、且知识根目录可用（候选文件里至少有一个不是 0 字节，或放行开关打开）时，系统 MUST 在全量重建分支把 `knowledge_card_metrics` 台账收敛到候选面（候选面与非私密的定义见「知识保鲜台账只为候选面上的非私密文档保留行」）：

- 台账面即候选面：`doc_path` 不在本次同步候选文件集合里的台账行 MUST 全部删除——无论文件是否仍在磁盘上（文件已删除的、根目录核心文件、`raw-原始素材/` 等被排除路径下的文件同样删除）；
- 候选文件中 frontmatter 为私密凭据页（`core/privacy.py` 的 `is_sensitive_frontmatter`：`sensitivity: private_sensitive`，或 `contains_credentials` 为真）的台账行 MUST 删除：私密凭据页不持有台账行；
- 其余候选文件的台账行 MUST 保留，含终态折叠行与 `snapshot` / `process_data` 页的既有行；
- 这次收敛 MUST 只发生在全量重建分支；进程内增量同步 MUST NOT 清理不在候选面的行（它们在下一次全量重建时清理），候选页在磁盘上变为私密页时的删行按「知识保鲜台账只为候选面上的非私密文档保留行」执行。

候选文件里只要有一个不是 0 字节，或表本来为空（首次运行）时，全量重建与增量同步对 `knowledge_fts` 的行为 MUST 与没有该防护时完全一致。

#### Scenario: 知识根工作树被删后重启保留索引并告警
- **WHEN** 知识索引已有 N 篇文档，知识根目录被整个删除或被清空，随后进程重启并执行启动同步
- **THEN** 不发生整表重建，`knowledge_fts` 仍为 N 行且逐行内容不变，`sync_fts_index` 返回 N
- **AND** 记录一条 WARNING，包含知识根路径、保留的 N 行与放行开关名 `knowledge_sink.allow_empty_root_rebuild`

#### Scenario: 候选文件全部为零字节时重启保留索引并告警
- **WHEN** 知识索引已有 N 篇文档，知识根目录下的候选文件都还在但全部变成 0 字节，随后进程重启并执行启动同步
- **THEN** 不发生整表重建，`knowledge_fts` 仍为 N 行且逐行内容不变，`sync_fts_index` 返回 N，原有文档仍可检索
- **AND** 记录一条 WARNING，包含知识根路径、保留的 N 行、候选文件数 N（「没有候选文件」时该数为 0）与放行开关名 `knowledge_sink.allow_empty_root_rebuild`

#### Scenario: 告警出现在未配置日志的启动输出里
- **WHEN** 进程启动时的首次同步命中上述情况，且进程没有配置任何日志处理器
- **THEN** 该 WARNING 出现在进程的标准错误输出中

#### Scenario: 根目录恢复后照常重建
- **WHEN** 上述跳过发生后，知识根目录的文档被恢复，再次执行 `sync_fts_index`
- **THEN** 索引按磁盘内容重新建立，原有文档恢复可检索

#### Scenario: 放行开关打开时照常重建为空
- **WHEN** `knowledge_sink.allow_empty_root_rebuild` 为真，候选文件数为 0 且表内有 N 行
- **THEN** 全量重建照常执行，`knowledge_fts` 变为 0 行，`sync_fts_index` 返回 0，且不记录上述 WARNING
- **AND** 台账中不在候选文件集合里的行（含文件已不存在的行）按全量重建的收敛规则被清理

#### Scenario: 首次运行空表空目录
- **WHEN** `knowledge_fts` 为空表，知识根目录没有任何候选文件
- **THEN** `sync_fts_index` 不报错、返回 0，行为与变更前一致，且不记录上述 WARNING

#### Scenario: 零字节形态下放行开关打开时照常重建
- **WHEN** `knowledge_sink.allow_empty_root_rebuild` 为真，表内有 N 行，知识根目录下的候选文件全部为 0 字节
- **THEN** 全量重建照常执行，索引等于本次从磁盘读出的结果，`sync_fts_index` 返回本次重建写入的行数，且不记录上述 WARNING

#### Scenario: 首次运行空表遇到零字节文件
- **WHEN** `knowledge_fts` 为空表，知识根目录下的候选文件全部为 0 字节
- **THEN** `sync_fts_index` 不报错，重建照常执行，结果与没有该防护时一致，且不记录上述 WARNING

#### Scenario: 候选文件里只要有一个不是零字节时不受影响
- **WHEN** 表内有 N 行，本次同步决定全量重建，且根目录下至少有一个候选文件不是 0 字节（其余候选文件可以是 0 字节）
- **THEN** 重建照常进行，索引等于本次从磁盘读出的结果，不记录上述 WARNING

#### Scenario: 进程内增量同步不受影响
- **WHEN** 同一进程内已同步 N 篇，随后没有 schema 的知识库下文档被全部删除（Wiki schema 签名未变），再次执行 `sync_fts_index`
- **THEN** 仍按增量同步移除对应行，行为与变更前一致，不记录上述 WARNING

#### Scenario: 空根守卫触发时台账不被清理
- **WHEN** 台账中有文件已不存在的孤儿行，知识根目录被整个删除或清空（或候选文件全部为 0 字节），新运行时执行全量同步命中守卫
- **THEN** `knowledge_card_metrics` 的行数与逐行内容保持不变，孤儿行不被删除
- **AND** 正向对照：根目录恢复后下一次全量同步真正执行，文件已不存在的孤儿行被删除

#### Scenario: 空表遇到空根时重建照常但不清理台账
- **WHEN** `knowledge_fts` 为空表、知识根目录没有任何带内容的候选文件、放行开关关闭，而台账中仍有行
- **THEN** 全量重建照常执行并返回 0，不记录上述 WARNING
- **AND** `knowledge_card_metrics` 的行数与逐行内容保持不变

#### Scenario: 真实重建把台账收敛到候选面并保留候选文件的行
- **WHEN** 知识根目录可用（至少一个候选文件带内容），台账中既有文件已删除的行，也有文件仍存在但不在候选面内的行（如根目录核心文件或 `raw-原始素材/` 下的文件），还有一篇 frontmatter 为私密凭据页的候选文件的台账行，以及活跃候选文件的行，执行全量同步
- **THEN** 文件已不存在的行、不在候选面内但文件仍在的行、私密凭据页的行 MUST 全部从 `knowledge_card_metrics` 删除
- **AND** 活跃候选文件的台账行 MUST 保留且逐行不变
- **AND** 把已删除的文件写回后再次全量同步，该路径的台账行重新建立为 `fresh`；私密凭据页改回非私密后再次全量同步，该路径的台账行按其 freshness 日期重新登记

#### Scenario: 进程内增量同步不清理孤儿台账行
- **WHEN** 同一进程内已同步，随后删掉一篇带台账行的文档并再次执行 `sync_fts_index`
- **THEN** 全文索引按增量同步移除该文档的行，该路径的台账行保持原样到下一次全量重建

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

### Requirement: 控制台首页数据状态的加载、暂无数据与加载失败三态
Web 控制台「今日」页 SHALL 用单一判别联合值表达数据加载状态（`loading` 骨架、`ready` 就绪、`empty` 暂无数据、`failed` 加载失败），MUST NOT 用多个布尔值组合表达：
- 加载期间 MUST 显示骨架占位（带可读的状态语义），不得显示空白页或陈旧数据；
- 首页数据由 `overview`、`automations` 与死信队列三项只读请求组成，任一请求失败 MUST 使整次加载进入 `failed`（`reason: error`）；单次加载 MUST 受一个统一超时常量约束（初始值 10 秒），到期 MUST 进入 `failed`（`reason: timeout`）；
- 已显示数据后再次刷新失败时，MUST 清空旧数据并进入错误页，MUST NOT 保留陈旧数字；本次会话内最近一次成功加载的时间 MUST 被记住，并在错误页上显示（首次成功前不显示）；
- 错误页 MUST 位于页面框架内，标题为「今日状态加载失败」，主动作是「重试」（重新发起加载并回到加载中），次动作是「查看最近运行」（进入沉淀空间）；错误详情 MUST 默认折叠，展开后可看到失败原因、错误信息、失败时间并可复制；
- 从失败页重试成功后 MUST 回到正常行动台；引擎尚无任何运行记录时 MUST 显示「暂无数据」空态，并给出「立即整理一轮」与「查看待整理队列」两个下一步入口。

#### Scenario: 请求失败清空旧数据并显示错误页
- **WHEN** 首页已成功加载过一次，随后某次刷新中总览、自动化或死信队列任一请求失败
- **THEN** 旧数据从页面移除，页面框架内显示「今日状态加载失败」错误页，显示上次成功加载时间，错误详情默认折叠；点击「重试」后页面回到骨架并重新发起请求

#### Scenario: 加载超过统一超时进入超时失败
- **WHEN** 首页加载请求超过 10 秒仍未完成
- **THEN** 加载状态变为失败且原因为超时，错误页写明请求超时；本次会话尚无成功加载时不显示上次成功加载时间

#### Scenario: 引擎没有任何运行记录时显示暂无数据
- **WHEN** 首页加载成功但 `latest_run` 为空
- **THEN** 页面显示「暂无数据」而不是「当前无需介入」，并提供「立即整理一轮」与「查看待整理队列」入口

### Requirement: 控制台首页待处理项投影、类型标签、严重程度与排序
Web 控制台「今日」页左栏 SHALL 展示由纯投影函数从现有接口载荷映射得到的统一待处理列表：
- 每个待处理项 MUST 带有稳定的投影字段：标识、类型、严重程度、人类可读标题、状态标签、发生时间、影响范围（可空）、最新原因或事件（可空）、可用动作、关联运行/批次/审批标识（可空）、完整详情链接与类型化详情；
- 类型与严重程度 MUST 是两个独立字段：类型标签固定为「待审批」「运行失败」「阻塞/等待人工确认」「可重试」「等待补充信息」，严重程度固定为「阻塞」「失败」「待人工决定」「普通关注」四档；每种类型的默认严重程度、默认动作与状态标签 MUST 集中在一张注册表里，不得散落在条件分支中；
- 排序 MUST 只有一个比较器：先按严重程度（阻塞 > 失败 > 待人工决定 > 普通关注），同级按发生或更新时间早者优先；同级且时间相同 MUST 以标识稳定排序；
- 首页左栏 MUST 最多直接展示 5 条，超出部分（含服务端总数多于已取条数时）经「查看全部（N）」进入运行空间对应列表；
- 运行中的批次 MUST 只出现在运行脉搏，MUST NOT 进入待处理列表；待审批 MUST 优先于运行中的事项；
- 引擎当前没有读接口的类型（「等待补充信息」对应的决策卡）MUST NOT 被伪造进列表；投影 MUST 只对最近一次运行与死信队列项产生待处理项。

#### Scenario: 待审批、失败运行与死信统一排序并区分类型与严重程度
- **WHEN** 最近一次运行等待审批、存在一段死信队列项，或最近一次运行失败并伴随更早的死信队列项
- **THEN** 列表按「阻塞 > 失败 > 待人工决定」排序，同一严重程度内较早发生的在前；每行同时显示类型标签与严重程度文字（例如「可重试」与「失败」同时出现，而不是把可重试当作普通关注），并显示状态、时间、影响范围、最新事件与主动作

#### Scenario: 超过五条折叠到查看全部
- **WHEN** 待处理项多于 5 条（例如 9 条死信队列项）
- **THEN** 首页左栏只列出前 5 条，显示「还有 N 项未在此展开」，点击「查看全部（9）」跳转到运行空间的对应列表

#### Scenario: 运行中的批次只进运行脉搏
- **WHEN** 最近一次运行处于进行中且执行器心跳正常
- **THEN** 待处理列表中不出现该运行（无待处理项时显示「当前无需介入」），运行脉搏的「当前运行」显示运行中的批次、当前环节与数量

### Requirement: 控制台首页运行脉搏与当前无需介入状态
Web 控制台「今日」页右栏「运行脉搏」SHALL 在不展示完整日志的前提下回答系统是否健康：
- 运行脉搏 MUST 展示总体状态（正常 / 需要关注 / 存在异常）、定时调度状态、当前运行数与队列水位（排队、处理中、死信）、最近一次运行结果与时间，以及忽略的次要关注因子；
- 系统健康 MUST 由系统自身因子独立推导：最近一轮运行结果、失联的进行中运行、死信数量、定时调度（无法解析、已暂停、今日待补跑、当前进程未启用调度）、运行环境（安全阀关闭、恢复线程报错、演练模式运行器）；等待审批与审批被驳回属于正常流程，不使系统变为异常；
- 运行脉搏的每一项 MUST 能点进各自详情（调度 → 设置调度页签、当前运行 → 运行详情或运行列表、队列 → 队列视图、最近一次运行 → 对应运行详情、总体状态 → 首个使其不健康的因子详情或运行列表）；
- 队列水位中的死信数量 MUST 与实际死信总数一致，存在死信时运行脉搏 MUST 提供直达死信队列的入口；队列水位不得为估算显示为真实数据；
- 左栏没有任何待处理项时 MUST 显示「当前无需介入」，同时给出最近一次成功运行及其时间、下一次计划运行（有则显示；调度器未在当前进程运行时以 cron 预览时间代替并标为需要关注）、系统健康与调度状态，以及进入最近运行的入口。

#### Scenario: 健康的一天给出确定的当前无需介入答复
- **WHEN** 最近一次运行通过、没有死信、调度已启用且最近成功运行存在
- **THEN** 左栏显示「当前无需介入」、最近成功运行（批次与时间，可点进详情）、下次计划运行、系统健康（运行正常）与调度状态，以及「查看最近运行」入口；右栏总体状态为正常并列出调度、当前运行空闲、队列水位与最近一次运行通过

#### Scenario: 失败运行与失联运行让系统显示存在异常
- **WHEN** 最近一次运行失败，或最近一次运行标记为进行中但工作流锁缺失、属于其他运行、心跳为空或心跳超过失联阈值未更新
- **THEN** 运行脉搏总体状态显示「存在异常」，并写明首个异常因子（例如最近一轮运行失败、运行卡住：执行器已失联）；若失联，左栏同时出现「阻塞」待处理项

#### Scenario: 调度与运行环境问题进入需要关注
- **WHEN** 定时计划无法解析、定时调度已暂停、今日计划待补跑、当前进程未启用调度、安全阀关闭、恢复线程报错或运行器为演练模式
- **THEN** 运行脉搏总体状态至少为「需要关注」（无法解析的定时计划为「存在异常」），并列出对应因子；总体状态入口指向对应设置页签

### Requirement: 控制台首页详情抽屉、时间线与回执证据
Web 控制台「今日」页 SHALL 为待处理项提供两级处理深度：简单事项在当前页的详情抽屉内处理，复杂事项经抽屉内入口进入完整详情页：
- 抽屉 MUST 复用共享抽屉（`SlideOverDrawer`）与遮罩、滚动锁定、Esc 栈行为；顶部 MUST 是标题、类型标签、严重程度、状态与时间；中部 MUST 依次给出影响范围、原因或最新进展、类型化详情、可展开的关联对象与标识（运行 ID、批次 ID、队列项与会话键可复制，并可跳到完整详情）、时间线与回执证据；底部 MUST 是固定的动作区；
- 时间线 MUST 默认显示最近 3 条事件（新的在前），更早的事件 MUST 折叠并可通过「展开更早的 N 条」查看；运行类事项读取该运行的事件，死信队列项读取该队列项的事件；
- 回执证据 MUST 只列出属于该事项的会话回执（运行类按准入会话键、死信项按自身会话键）；抽屉内只列紧凑摘要，完整回执（逐项核验、产物、应用规则、使用技能、引用知识）、运行摘要、原始错误与全部事件 MUST 通过单独的「查看完整回执与日志」弹窗查看，MUST NOT 把原始长日志铺在抽屉正文里；
- 审批抽屉 MUST 先展示摘要，再在可展开区域中给出计划写入数量、目标范围、涉及路径、逐项摘要、暂停原因与确定性风险提示（敏感写入数量、覆盖或删除数量、附带索引更新数量）以及批次/运行链接；失败运行抽屉 MUST 在重试动作之前展示失败环节、失败时间、影响范围、原因与最近事件；
- 引擎当前载荷不提供的字段（如语义重复提示、独立审批编号）MUST 按缺省不渲染，MUST NOT 用占位数据伪造。

#### Scenario: 打开待审批抽屉先看摘要再按需展开明细
- **WHEN** 用户在待处理列表点击待审批项的主动作打开抽屉
- **THEN** 抽屉显示标题、类型标签「待审批」、严重程度「待人工决定」、状态与时间，正文先显示审批摘要；展开「计划写入明细与风险提示」后可见计划写入数量、目标范围、逐项标题与目标类型、敏感写入标记、暂停原因与风险提示；此过程不发出任何状态变更请求

#### Scenario: 时间线默认三条并可展开更早事件
- **WHEN** 某个待处理项有 5 条事件
- **THEN** 时间线默认显示最近 3 条（第 5、4、3 条，新的在前），显示「展开更早的 2 条」按钮；点击后显示全部 5 条并可收起

#### Scenario: 完整回执与日志在单独弹窗中查看
- **WHEN** 用户在失败运行抽屉点击「查看完整回执与日志」
- **THEN** 弹窗列出该运行准入会话的完整回执（含逐项核验结果、产物、应用规则、使用技能与引用知识）、运行摘要、原始错误、产物路径与全部事件；抽屉正文不包含原始错误的完整堆栈

### Requirement: 控制台首页动作确认与结果反馈
Web 控制台「今日」页的详情抽屉 SHALL 让每个改变状态的动作先展示影响并要求确认，查看类动作不确认：
- 批准 MUST 在发出请求前展示计划写入数量、目标范围与敏感写入提示并要求确认（可取消）；确认后 MUST 调用现有审批接口提交该运行全部计划写入序号（后台执行）；
- 驳回 MUST 要求填写非空原因：空白或仅空格的原因 MUST 被拒绝并提示「请填写驳回原因」，不得发出请求；确认后 MUST 以去除首尾空白的原因调用现有驳回接口；
- 重试 MUST 先展示目标并说明实际动作：失败运行的重试对象是原批次，实际动作是发起同一整理阶段的新一轮整理且不重放本批失败的计划写入；死信队列项的重试对象是该队列项（含分片），实际动作是重新加入待整理队列；确认后才发出请求，可取消；
- 阻塞运行与审批不提供重试；查看类动作（打开抽屉、展开明细、打开完整详情页、展开时间线）MUST NOT 弹出确认；
- 动作成功后 MUST 在界面上给出结果提示、关闭抽屉并刷新待处理列表，使已处理的事项离开列表；动作失败时 MUST 显示错误、保留抽屉与确认面板，不得报告完成；
- 动作接口 MUST NOT 在首页打开抽屉或浏览明细时被调用。

#### Scenario: 批准先确认再发出请求
- **WHEN** 用户在待审批抽屉点击「批准」
- **THEN** 请求尚未发出，动作区出现确认面板，写明计划写入数量（如 3 项）与目标范围（如「知识笔记 1 篇、避坑规则 1 条、Skill 1 个」）；点击「取消」关闭确认面板且不调用审批接口；点击「确认批准」后以该运行 id 与全部计划写入序号调用审批接口，成功后关闭抽屉并刷新列表

#### Scenario: 驳回拒绝空原因
- **WHEN** 用户在驳回确认面板未填写原因或只输入空格后点击「确认驳回」
- **THEN** 界面提示「请填写驳回原因」，不调用驳回接口；填写有效原因后确认，以去除首尾空白的原因调用驳回接口，成功后关闭抽屉并刷新列表

#### Scenario: 重试先确认目标再发起
- **WHEN** 用户在失败运行抽屉或死信队列项抽屉点击「重试」
- **THEN** 请求尚未发出，确认面板显示目标批次或队列项标题，并写明实际动作（失败运行：发起新一轮整理且不重放失败计划；死信项：重新加入待整理队列）；点击「确认重试」后才发出对应请求，成功后关闭抽屉并刷新列表

### Requirement: 控制台首页三个维度互不合并
Web 控制台首页 SHALL 将系统健康、工作项状态与数据加载状态作为三个独立维度分别建模，MUST NOT 由其中一个推导另一个，也 MUST NOT 合成一个总分：
- 数据加载状态只有 `loading`/`ready`/`empty`/`failed` 四个取值；失败状态不携带任何健康或待处理数据，系统健康推导只在加载成功后基于数据运行；
- 系统健康只由调度、队列、失败与运行环境因子推导；单个待处理项的严重程度不影响系统健康等级，反之亦然（例如待审批项是「待人工决定」而系统健康为正常；死信项是「失败」而系统健康只到「需要关注」）；
- 工作项状态由待处理项自身给出（待处理、失败、已阻塞等），与数据加载状态和系统健康等级分别存储、分别渲染。

#### Scenario: 待审批项等待人工决定而系统仍然健康
- **WHEN** 最近一次运行处于等待审批且没有其他异常因子
- **THEN** 数据状态为就绪，待处理项的严重程度为「待人工决定」，运行脉搏的总体状态为「运行正常」，且「当前运行」为空闲而不是运行中

#### Scenario: 死信是失败工作项而非系统失败
- **WHEN** 队列中存在死信项且最近一次运行通过
- **THEN** 死信待处理项的严重程度为「失败」，运行脉搏总体状态为「需要关注」而不是「存在异常」

#### Scenario: 加载失败时不存在陈旧的健康结论
- **WHEN** 首页数据加载失败
- **THEN** 页面只显示错误页与重试入口，不显示任何系统健康或待处理数据，也不把失败显示为健康的一天

### Requirement: 知识保鲜台账只为候选面上的非私密文档保留行

`knowledge_card_metrics` 的每一行 SHALL 对应候选面上的一个非私密文档。「候选面」由 `KnowledgeIndexMixin._iter_candidate_files` 定义：挂了 Wiki schema 时为 `formal_active` 范围声明的分区内的 Markdown 文件；未挂 schema 时为知识根下除 `raw` / `raw-原始素材` / `.wiki-tmp` / `.wiki-agent-memory` / `archive-*` 路径段外的全部 Markdown 文件。「非私密」指 frontmatter 不满足 `core/privacy.py` 的 `is_sensitive_frontmatter`（`sensitivity: private_sensitive`，或 `contains_credentials` 为真）。根目录核心文件（如 `README.md`、`AGENTS.md`）与 `raw-原始素材/` 下的文件不在候选面内，MUST NOT 持有台账行。

- 全量重建真正执行时，按「空知识根目录不覆盖既有知识索引」的收敛规则删除不在候选面的行与候选私密页的行；空根守卫触发、或空根且放行开关关闭时，台账 MUST 保持不变；
- 进程内增量同步遇到候选文件在磁盘上变为私密页（frontmatter 出现 `sensitivity: private_sensitive` 或 `contains_credentials` 为真）时，该路径若已有台账行 MUST 删除该行；增量同步 MUST NOT 删除不在候选面的行，也不为新建的私密页建行；
- 私密页改回非私密后按既有建行规则重新登记：带 freshness 日期字段的候选页由同步建行，无日期的候选页在进入 `knowledge_fts` 后由归因建行；
- 无 schema 的宽松知识根下，根级文件仍是候选：同步与归因都保留或更新它的既有行；Wiki schema 出现后根级文件退出候选面，下一次全量重建删除其行。

#### Scenario: 增量同步删除刚变为私密页的候选行
- **WHEN** 一篇带台账行的候选页经增量同步索引后，磁盘上的 frontmatter 被改为 `sensitivity: private_sensitive`（或 `contains_credentials: true`），同一进程内再次执行 `sync_fts_index`
- **THEN** 该路径的台账行 MUST 不存在，`knowledge_fts` 也不含该文档
- **AND** 同一根下其他候选页的台账行不变

#### Scenario: 新建或手工放入的私密页没有台账行
- **WHEN** 知识根下新增一篇 frontmatter 为私密凭据页的候选文件，执行全量或增量同步
- **THEN** `knowledge_fts` 与 `knowledge_card_metrics` 都不含该路径

#### Scenario: 私密页改回非私密后按日期重新登记
- **WHEN** 一篇刚被删去台账行的私密页改回非私密，再次执行 `sync_fts_index`
- **THEN** 带 freshness 日期字段的页面重新获得 `fresh` 台账行并回到 `knowledge_fts`；无日期的页面回到 `knowledge_fts` 但没有台账行，直到归属它的归因写入被调用

#### Scenario: 无 schema 的宽松根下根级文件仍是候选
- **WHEN** 知识根没有 Wiki schema，根目录下的 `README.md` 已有台账行（由带日期的同步或归因建立），执行同步
- **THEN** 该行 MUST 保留并照常更新，根级文件与其他文件一样进入 `knowledge_fts`

#### Scenario: schema 出现后根级文件的台账行在下一次全量重建被删除
- **WHEN** 无 schema 的宽松根下根级文件持有台账行，随后知识根挂上 Wiki schema（`formal_active` 分区存在），新运行时或 schema 签名变化后执行全量重建
- **THEN** 根级文件退出候选面：其台账行 MUST 被删除，`knowledge_fts` 也不含该文档；候选分区内页面的行不受影响

### Requirement: 归因写入只为已进入全文索引的文档建立台账行

知识台账的三个归因写入点——`record_knowledge_surfaces`（预检注入面计数）、`record_knowledge_usage`（调用与引用计数）、`refresh_knowledge_freshness`（自然结果后的时效续期）——SHALL 共用一个建行判定（`storage/db/knowledge_repo.py` 的 `_attribution_targets`）：写入时先查既有台账行，对没有行的路径再查 `knowledge_fts` 是否持有该文档。

- 已有台账行的路径 MUST 照常更新：`record_knowledge_surfaces` / `record_knowledge_usage` 累加计数并写时间戳，`refresh_knowledge_freshness` 更新 `last_verified_at` / `valid_until` 并置为 `fresh`（`archived` / `superseded` 的既有行仍按既有规则跳过）；无论该文档当时是否在 `knowledge_fts` 里；
- 没有台账行的路径只有在文档当前在 `knowledge_fts` 里时才 MUST 建立新行：`record_knowledge_surfaces` 建 `surface_count = 1` 的行，`record_knowledge_usage` 建 `helped_count = 1` 的行，`refresh_knowledge_freshness` 建带日期的 `fresh` 行并把该路径计入返回值；
- 没有台账行且不在 `knowledge_fts` 里的路径 MUST NOT 建立台账行：离面路径（根目录核心文件、`raw-原始素材/` 等）、私密凭据页、磁盘上不存在的路径都被静默跳过，`refresh_knowledge_freshness` 的返回值 MUST NOT 包含它们；
- 同步的建行规则不变：带 freshness 日期字段的候选页由同步建行，无日期的候选页进入 `knowledge_fts` 后由归因建行；
- 控制台 `update_knowledge_freshness_action` 不在这个判定内（仍可为任意路径建行，见 design 的 Open Question）；这类行在下一次真实全量重建时被收敛规则删除。

#### Scenario: 在索引且无行的无日期候选页，三个归因写入点各自建行
- **WHEN** 一篇无 freshness 日期字段的候选页已在 `knowledge_fts` 里且没有台账行，分别调用 `record_knowledge_surfaces`、`record_knowledge_usage`、`refresh_knowledge_freshness`
- **THEN** `record_knowledge_surfaces` 建出 `surface_count = 1` 的行，`record_knowledge_usage` 建出 `helped_count = 1` 的行（被引用的路径 `cited_count = 1`），`refresh_knowledge_freshness` 建出带 `last_verified_at` / `valid_until` 的 `fresh` 行并把该路径列入返回值

#### Scenario: 不在索引且无行的路径，三个归因写入点都不建行
- **WHEN** 对没有台账行、也不在 `knowledge_fts` 里的路径（根目录核心文件等离面路径、私密凭据页、磁盘上不存在的路径）分别调用三个归因写入点
- **THEN** `knowledge_card_metrics` 行数不变，这些路径都没有台账行，`refresh_knowledge_freshness` 的返回值不含它们

#### Scenario: 已有行的路径不论是否在索引都照常更新
- **WHEN** 对已有台账行的路径（包括不在 `knowledge_fts` 里的离面路径）分别调用三个归因写入点
- **THEN** `record_knowledge_surfaces` / `record_knowledge_usage` 的计数照常加一，`refresh_knowledge_freshness` 照常更新日期并置为 `fresh` 且把路径列入返回值
- **AND** 已有终态（`archived` / `superseded`）的行仍按既有规则在 `refresh_knowledge_freshness` 中被跳过

#### Scenario: 台账收敛后核心卡不再列出台账外的离面路径
- **WHEN** 核心卡渲染前，台账里有一条属于根目录核心文件（离面）的记录，随后一次全量重建把台账收敛到候选面
- **THEN** 渲染出的核心卡不再列出该路径，候选面上活跃卡片的列出不受影响

### Requirement: 控制台知识保鲜视图与 Skill 使用监控退役
`/rules` 的第四个页签 SHALL 更名为「知识保鲜」，页签键与深链 `?tab=assets` 保留：
- 面板 MUST 只包含「知识笔记保鲜期」单栏并占满整行，MUST NOT 渲染「Skill 使用效果」栏、Skill 计数、Skill 状态筛选、Skill 详情抽屉或顶部 Skill 摘要；
- 页签数字 MUST 等于待复核（`is_expired` 且未归档）知识笔记数；页签未加载时的提示点 MUST 只在 `growth-metrics.live.expired_card_count > 0` 时出现，其说明 MUST 只提及待复核笔记；
- `/rules` 深链 MUST 支持 `tab` 与 `doc` 查询参数；前端 MUST NOT 生成或消费 `skill` 查询参数，旧链接中的 `skill=` 被忽略；
- 周五蒸馏卡片 MUST NOT 显示「Skill 提醒」计数，说明文案 MUST NOT 提及 Skill 使用监控。

#### Scenario: 知识保鲜页签只有知识笔记一栏且计数只算待复核笔记
- **WHEN** 维护者打开 `/rules` 并切换到「知识保鲜」页签，待复核知识笔记为 2 篇
- **THEN** 页签名为「知识保鲜」且数字为 2，面板只有「知识笔记保鲜期」一栏，不出现「Skill 使用效果」栏、Skill 状态筛选或 Skill 的「调用 / 成功回执 / 失败」计数，标题右侧的「待复核 2 / N」与页签数字一致

#### Scenario: 旧 Skill 台账行不再影响页签计数与提示点
- **WHEN** 知识库没有待复核笔记，而 `skill_assets` 仍有 `failing` 或 `stale` 行
- **THEN** 页签数字为 0，未加载时的提示点不出现，面板显示没有待复核项

#### Scenario: skill 查询参数退役而 doc 参数继续生效
- **WHEN** 用户访问 `/rules?tab=assets&doc=expired&skill=stale`
- **THEN** 页面打开「知识保鲜」并应用 `doc=expired` 筛选，`skill` 参数被忽略；导航后生成的 URL 不再包含 `skill=`，仍可包含 `tab` 与 `doc`

### Requirement: 控制面 Skill 使用监控接口与周五蒸馏输出退役
控制面 SHALL 退役 Skill 使用监控的读取与输出路径，同时保留 Skill 的登记与生命周期：
- `GET /api/site/skills` MUST 退役并不再注册；`GET /api/site/skills/{skill_name}/preview` 保留；
- `GET /api/site/growth-metrics` 的 `live` MUST NOT 包含 `stale_skill_count`；同一响应的快照行（`latest_snapshot` 与 `history` 各项）以及 `POST /api/site/dream/run`（`dry_run: false`）结果中的 `snapshot` MUST NOT 包含该键。`flywheel_metrics_snapshots` 表的该列保留：新写入的快照 MUST 存 0，存量行的值 MUST NOT 被修复；
- `GET /api/site/dream` 的只读预览与 `POST /api/site/dream/run` 的结果 MUST NOT 包含 `skill_alerts`、`skill_health_sync`，`proposals` MUST NOT 含以「Skill 清理/检修建议」开头的条目；`dream_completed` 审计事件摘要与 payload MUST NOT 含 Skill 健康态统计；
- 周五蒸馏（预览与执行）MUST NOT 改写 `skill_assets` 的 `health_state` 或计数；`capabilities.skills_dirs` 的本地探测、登记与 `retired` / 恢复生命周期保持。

#### Scenario: Skill 列表接口退役而预览接口保留
- **WHEN** 客户端请求 `GET /api/site/skills`
- **THEN** 返回 404；请求 `GET /api/site/skills/{skill_name}/preview` 仍按既有契约返回 Skill 正文预览（不存在时为 404）

#### Scenario: 增长指标不再输出 Skill 闲置数
- **WHEN** 客户端请求 `GET /api/site/growth-metrics`
- **THEN** `live` 含 `expired_card_count` 等既有字段，MUST NOT 含 `stale_skill_count`

#### Scenario: 存量快照行不再输出 Skill 闲置数且不被修复
- **WHEN** 数据库中某条 `flywheel_metrics_snapshots` 行的 `stale_skill_count` 仍留有退役前的非零值，客户端请求 `GET /api/site/growth-metrics`
- **THEN** `latest_snapshot` 与 `history` 中该行的其余字段照常返回，但 MUST NOT 含 `stale_skill_count` 键；数据库中该行的值保持不变，此后新写入的快照在该列存 0

#### Scenario: 周五蒸馏不输出也不改写 Skill 监控字段
- **WHEN** 存在 `health_state = 'failing'` 或长期零调用的 `skill_assets` 行，客户端调用 `GET /api/site/dream` 或 `POST /api/site/dream/run`
- **THEN** 返回体不含 `skill_alerts` 与 `skill_health_sync`，`proposals` 无 Skill 清理/检修建议，执行后这些 `skill_assets` 行的计数与 `health_state` 保持原样

#### Scenario: 本地 Skill 探测与退役生命周期不受影响
- **WHEN** `capabilities.skills_dirs` 中的某个本地 Skill 目录被移除后再恢复，并重新初始化运行时
- **THEN** 该 Skill 的 `skill_assets` 行先变为 `retired`，目录恢复后回到 `active`；探测到的 Skill 仍可由预览接口读取

### Requirement: 回执 Skill 归因停记与存量计数冻结
系统 SHALL 在 `record_outcome` 中继续接受并在 outcome 记录与回执载荷中保存 `used_skills`，但 MUST NOT 据此写入 `skill_assets`：
- `record_outcome` MUST NOT 增减任何 `skill_assets` 行的 `invoke_count`、`verified_pass_count`、`fail_count`、`last_used_at` 或 `health_state`，也 MUST NOT 为 `used_skills` 中未登记的 Skill 新建行；
- 既有 `skill_assets` 行的计数与 `health_state` MUST 原样冻结（不做数据修复）；`upsert_skill_asset` 只同步登记元数据并处理「本地目录回来且 `source_dir` 非空 → `active`」的生命周期回退，不再以 `fail_count` 为条件；
- 既有 v5 一次性启动修复 MUST 保持：对与不可变 `outcomes` 台账相比完全符合旧口径（`partial` / `unverified` 被计入 `fail_count`）的 `skill_assets` 行幂等回正 `fail_count` 与 `health_state`，MUST NOT 篡改无 `outcomes` 支撑的手工记录。

#### Scenario: 带 used_skills 的回执不再改写 Skill 台账
- **WHEN** 客户端以 `used_skills = ["demo-skill"]` 提交 `status` 为 `success`、`failed`、`partial` 或 `unverified` 的验收结果，且 `demo-skill` 已登记
- **THEN** outcome 记录与回执载荷保留 `used_skills`，而 `demo-skill` 的 `invoke_count`、`verified_pass_count`、`fail_count`、`last_used_at` 与 `health_state` 全部保持不变

#### Scenario: 未知 Skill 不再因回执自动建档
- **WHEN** 客户端用从未登记、也没有本地 `source_dir` 的 Skill 名提交 `record_outcome`
- **THEN** `skill_assets` 不新增该 Skill 的行

#### Scenario: 存量旧口径计数在启动时仍幂等回正
- **WHEN** 存量数据库中某 Skill 对应 1 条 `success` 与 3 条 `partial` 验收记录，且其 `skill_assets` 仍保留旧口径写出的 `invoke_count = 4`、`verified_pass_count = 1`、`fail_count = 3`、`health_state = "failing"`，随后重新初始化 `FlywheelDB`
- **THEN** 该 Skill 自动回正为 `invoke_count = 4`、`verified_pass_count = 1`、`fail_count = 0`、`health_state = "active"`，再次初始化时不产生额外变更；同期未关联 `outcomes` 的手工记录保持原状

### Requirement: 经验卡保鲜口径与探测/健康卡一致
`GET /api/site/knowledge` SHALL 合并 `freshness_map` 中的全部过期/受管卡片，使其待复核数与 `growth-metrics.live.expired_card_count` 一致。

#### Scenario: 过期经验卡不在最新 100 篇文档内时仍完整计入并展示
- **WHEN** 挂载知识库超过 100 篇文档且存在位于 100 篇之后的过期经验卡
- **THEN** `GET /api/site/knowledge` MUST 包含所有 `is_expired=True` 的卡片，控制台「知识保鲜」页签的待复核计数与 `growth-metrics.live.expired_card_count` 一致

### Requirement: 规则与规矩页精简文案且交互语义不变
Web 控制台「规则与规矩」页 SHALL 以精简文案呈现页头、执行规矩工作台与注入预览的解释、状态、空态、错误与提示信息，并保持全部既有交互行为与契约不变：
- 页面标题、四个一级页签名称、策略名、预览模式标签、字段名、`policy_id`、结构键、后端状态值与按钮文案 MUST 保持不变；来源标签与保存状态等可见文案只缩短措辞并保留原意（如 `profile_override` 来源标签「个人配置覆盖」→「个人覆盖」、保存状态「与服务器一致」→「一致」），逐条映射见 `mapping.md`；
- 保存成功/失败、重置成功/失败、放弃修改、校验问题数、保存状态、加载与空态、覆盖路径/字段/计数、工具提示、拒绝与覆盖未生效提示、预览复制/失败/等待提示 MUST 全部保留，只缩短措辞；
- 预览面板 MUST 继续展示服务端返回的注入原文，模式切换、底部路由说明、空态与校验失败提示保持原有条件与触发时机；
- 页面与组件的交互事件、API 调用、状态迁移、可访问名称与响应式布局 MUST NOT 因文案精简改变；
- 以变更目录 `evidence/count_copy.py` 的固定口径统计，前端计数字符串（`evidence/frontend_*.json`）总字符数 MUST 为 346 字（基线 655 字），且 MUST NOT 通过把文案移入未计数位置规避。

#### Scenario: 执行规矩工作台文案精简后功能提示完整
- **WHEN** 用户打开「规则与规矩」的「执行规矩」页签，且策略加载成功或失败
- **THEN** 页头、页签、来源/覆盖信息、保存状态与工具按钮仍以精简后的文案呈现，保存、重置、放弃、切换预览、复制原文等控件与可访问名称保持可用

#### Scenario: 错误与空态仍按原条件出现
- **WHEN** 预览请求失败、YAML 校验失败、保存被后端拒绝、重置失败或策略列表为空
- **THEN** 页面仍显示对应的错误或空态提示（措辞精简但保留原因与后果），且不改变任何请求、状态处理或提示的触发条件

#### Scenario: 注入预览文本与后端渲染一致
- **WHEN** 用户在预览面板切换反偷懒模式或修改草稿触发重新预览
- **THEN** 面板展示服务端 `preview_policy_yaml` 返回的同一注入文本，底部路由说明、空态与失败提示的显示条件不变

#### Scenario: 固定口径统计不超过基线
- **WHEN** 对变更目录 `evidence/frontend_after.json` 运行 `evidence/count_copy.py`
- **THEN** 68 条计数字符串总长度 MUST 为 346 字（基线 655 字），前后使用同一脚本与同一组清单 id

