# 精简预检上下文加载：控制台预检契约增量规格

## MODIFIED Requirements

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

## ADDED Requirements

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
