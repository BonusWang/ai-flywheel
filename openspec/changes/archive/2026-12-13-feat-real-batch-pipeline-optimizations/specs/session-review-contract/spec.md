# session-review-contract Delta Specification

## MODIFIED Requirements

### Requirement: 审查输入与提示词
P02 提示词 SHALL 包含阶段、准入会话（前 `P02_MAX_SESSIONS`（12）个，每段正文按 `runner.api.p02_session_char_limit`（默认 16000，范围 2000..64000）做头尾摘录：未超预算原样传入，超预算时保留开头与结尾（默认各不超过 7800 字符）及中间省略标记，且省略标记计入预算、总长不超过该配置上限）、未处理复盘线索的摘要与既有 Skill 名单，并要求模型只返回 JSON，含审查发现、错题、分歧、重复流程候选四个列表。不值得沉淀的会话 MUST 在审查发现里标记 `worthy` 为假并给出原因。周复盘阶段 MUST 提示模型格外关注跨会话的重复流程、与既有 Skill 重叠的流程，以及反复出现、值得沉淀为 Skill 或规则的问题。

#### Scenario: 提示词带齐审查输入
- **WHEN** 生成 P02 提示词
- **THEN** 提示词包含阶段、会话、未处理复盘线索与既有 Skill，并写明四个列表的 JSON 结构

#### Scenario: 长会话取头尾摘录
- **WHEN** 某段会话正文超过 `runner.api.p02_session_char_limit`（默认 16000 字符）
- **THEN** 提示词里的该段正文保留开头与结尾（默认各不超过 7800 字符）加中间省略标记，且省略标记计入预算、总长不超过配置上限；未超预算的会话原样传入

## ADDED Requirements

### Requirement: P02 批次容量上限与批次相关性观察池召回

系统 SHALL 提高 P02 单批会话上限并按当前批次相关性从最多 300 条 `observing` 候选错题池中排序召回候选键，同时在启动时幂等清理已被活跃规则覆盖的幽灵观察记录。

- `P02_MAX_SESSIONS` MUST 调整为 `12`，使 `workflow.max_sessions_per_run` 与 `max_chars_per_run` 正常生效。
- `MigrationsMixin._init_schema` MUST 幂等将 `status='observing'` 且其 `root_cause_key` 已被非 `retired` 规则覆盖的历史错题更新为 `status='promoted'` 并补齐 `promoted_rule_id`（不修改表结构 DDL）。
- `eligible_promotions` MUST 过滤已存在非 `retired` 规则的 `root_cause_key`。
- `_run_p02_review` MUST 按仓储优先级读取最多 300 条 `observing` 候选观察池，排除已被非 `retired` 规则覆盖的键后，经 `select_relevant_observations` 按当前批次会话相关性排序（保留高优槽位），选取最多 `P02_EXISTING_OBSERVATIONS_LIMIT`（30）条传入 P02 提示词，同时保持既有 4 字段精简隐私白名单不变。

#### Scenario: 幽灵 observing 错题在启动迁移中自动收敛且不再进入晋升列表
- **WHEN** 一条 `status='observing'` 的错题其 `root_cause_key` 已有活跃规则覆盖
- **THEN** `eligible_promotions` 排除该键；重新初始化 `FlywheelDB` 后该行状态自动收敛为 `promoted` 并关联对应 `rule_id`

#### Scenario: 超过 30 条观察池时召回排位靠后但与当前批次相关的错题键
- **WHEN** 观察池包含 60 条 `observing` 错题且第 56 条主题与当前批次会话高度重合
- **THEN** `select_relevant_observations` 返回的 30 条清单包含该批次相关错题的 `root_cause_key`
