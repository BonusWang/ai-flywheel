# 精简预检上下文加载：工作流预检派发契约增量规格

## MODIFIED Requirements

### Requirement: Preflight 会话级卡片去重与低价值卡噪音抑制

系统 SHALL 在单次会话的多轮 `preflight_activate` 调用间排除已曝光卡片，并对低行动价值页与高曝光零帮助卡施加更严格的门槛，同时支持 Hook 从工作目录推断项目归属。

- `preflight_activate` MUST 查询当前 `session_key` 已曝光的知识卡路径并作为 `exclude_paths` 传入 FTS 检索，避免同一会话反复推送同一卡片；已曝光状态 MUST 以预算裁剪后实际注入 `compact_context` 的指针为准，被预算裁掉的指针不记为已曝光、后续轮次仍可再次注入（契约见 control-plane-console）。
- Preflight FTS 检索 MUST 对通用技术 ASCII 词禁止触发单字阈值减半、采用词边界匹配，并对 `source` / `session-crystallization` 等低行动价值页要求至少 2 个非通用特征词元数据命中。
- 高曝光零帮助卡（`surface_count >= 15` 且 `helped_count == 0`、`cited_count == 0`）：当 `lean_context.enabled` 为真时 MUST 被预检排除（契约见 control-plane-console）；为假时 MUST 沿用"至少 2 个非通用特征词元数据命中"的门槛。
- Hook 入口在调用方未显式传项目或传 `generic` 时，MUST 从 `cwd`/`workspace` 末段目录推断项目名。

#### Scenario: 同一会话第二轮 preflight 不再重复推送已曝光卡片
- **WHEN** 同一 `session_key` 连续两轮触发相同高相关技术查询
- **THEN** 第一轮命中的知识卡在第二轮被 `exclude_paths` 过滤，不再重复刷屏

#### Scenario: 被预算裁掉的知识卡不算已曝光，下一轮仍可注入
- **WHEN** 第一轮预检命中若干知识卡但预算把其中部分或全部从 `compact_context` 裁掉
- **THEN** 回执 `knowledge_pointers` 与曝光计数只含保留的卡片，被裁掉的卡片不进入该会话的已曝光状态
- **AND** 下一轮预算允许时这些卡片 MUST 再次进入检索结果并可被注入

#### Scenario: 高曝光零帮助的原始素材卡不再因通用词被频繁唤醒
- **WHEN** 一张 `type: source` 且累计曝光 20 次、帮助与引用均为 0 的卡片仅在正文中包含通用技术词
- **THEN** `lean_context.enabled` 为真时该卡片被预检排除；为假时 Preflight 检索按既有门槛将其抑制；Hook 携带工作目录路径时自动解析目录末段为项目名

## ADDED Requirements

### Requirement: Skill 派发资格、上限与回执观测

`ActivationEngine` SHALL 按任务文本为每个已扫描 Skill 打分：rule-bound 命中与名称 token 命中记为主要命中，描述词 token 命中只计入排序分（封顶 12），通用词记 1 分。当 `lean_context.enabled` 为真时：

- Skill MUST 至少有一个主要命中（rule-bound 或名称）才具备派发资格，描述词 token MUST NOT 单独构成资格；
- `fast` 与非 `fast` 模式 MUST 统一按得分降序截取至多 `lean_context.skill_max_per_turn`（默认 3）条；
- 回执载荷 MUST 记录 `skills_considered`（参与打分的 Skill 数），`suggested_skills` 字段保持既有语义。

当 `lean_context.enabled` 为假时 MUST 沿用变更前行为：`fast` 模式 `min_score=15` 且全部返回达线者，非 `fast` 模式 `min_score=3` 取前 3。

#### Scenario: 仅凭描述词命中的 Skill 不具备派发资格
- **WHEN** 任务文本只命中某 Skill 描述中的词，未命中其名称且无 rule-bound 绑定
- **THEN** 开关开启时该 Skill MUST 不出现在 `suggested_skills`
- **AND** 开关关闭时按变更前打分规则处理

#### Scenario: fast 模式也受每轮上限约束
- **WHEN** `fast` 模式下有 5 个 Skill 具备资格且得分达线
- **THEN** `suggested_skills` 只包含得分最高的 `lean_context.skill_max_per_turn` 条，回执 `skills_considered` 为参与打分的 Skill 总数

### Requirement: 先例规则派发的作用域优先与 generic 阈值

`match_rules` SHALL 只取 `verified_active` / `unverified_active` 规则，按 `projects` 含当前项目或 `generic` 过滤，trigger 命中每条 +10、无 trigger 时标题 token 命中不少于 2 个才每条 +3、verified +2。当 `lean_context.enabled` 为真时：

- `projects` 含当前项目的规则 MUST 排在全部 generic 规则之前；
- generic 规则 MUST 至少有 `lean_context.rule_generic_min_hits`（默认 2）个信号命中（trigger 或标题 token）才具备注入资格；
- 每轮最多注入 5 条的既有上限不变；回执 MUST 记录被 generic 阈值排除的规则数 `rules_generic_excluded`；
- 规则被分层或总量预算从 `compact_context` 裁掉时 MUST NOT 记为已注入：回执 `injected_rules` 只含实际渲染的规则（检查项与禁用路线与实际渲染的行一致，`matched_rule_ids` 保持命中语义），该规则后续轮次仍可再次注入。

当 `lean_context.enabled` 为假时 MUST 沿用变更前行为。

#### Scenario: 项目作用域规则优先于 generic 规则
- **WHEN** 当前项目为 `proj-a`，一条 `proj-a` 作用域规则与一条 generic 规则都只命中 1 个 trigger
- **THEN** 注入顺序中 `proj-a` 规则在前；generic 规则因只有 1 个信号命中被排除，`rules_generic_excluded` 为 1

#### Scenario: generic 规则多个信号命中时照常注入
- **WHEN** 一条 generic 规则命中 2 个 trigger
- **THEN** 该规则具备注入资格

#### Scenario: 被预算裁掉的规则不记为已展示，下一轮可再次注入
- **WHEN** 命中两条规则但预算把其中一条从 `compact_context` 裁掉
- **THEN** 回执 `injected_rules` 只包含实际渲染的那条规则，`matched_rule_ids` 仍包含两条
- **AND** 下一轮预算允许时被裁掉的规则 MUST 再次注入
