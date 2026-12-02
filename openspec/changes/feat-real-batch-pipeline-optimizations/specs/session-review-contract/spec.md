# session-review-contract Delta Specification

## ADDED Requirements

### Requirement: P02 批次容量上限与批次相关性观察池召回

系统 SHALL 提高 P02 单批会话上限并按当前批次相关性从全量 `observing` 错题池中排序召回候选键，同时在启动时幂等清理已被活跃规则覆盖的幽灵观察记录。

- `P02_MAX_SESSIONS` MUST 调整为 `12`，使 `workflow.max_sessions_per_run` 与 `max_chars_per_run` 正常生效。
- `MigrationsMixin._init_schema` MUST 幂等将 `status='observing'` 且其 `root_cause_key` 已被非 `retired` 规则覆盖的历史错题更新为 `status='promoted'` 并补齐 `promoted_rule_id`（不修改表结构 DDL）。
- `eligible_promotions` MUST 过滤已存在非 `retired` 规则的 `root_cause_key`。
- `_run_p02_review` MUST 读取全量 `observing` 观察池并按当前批次会话相关性排序（保留高优槽位），选取最多 `P02_EXISTING_OBSERVATIONS_LIMIT`（30）条传入 P02 提示词，同时保持既有 4 字段精简隐私白名单不变。

#### Scenario: 幽灵 observing 错题在启动迁移中自动收敛且不再进入晋升列表
- **WHEN** 一条 `status='observing'` 的错题其 `root_cause_key` 已有活跃规则覆盖
- **THEN** `eligible_promotions` 排除该键；重新初始化 `FlywheelDB` 后该行状态自动收敛为 `promoted` 并关联对应 `rule_id`

#### Scenario: 超过 30 条观察池时召回排位靠后但与当前批次相关的错题键
- **WHEN** 观察池包含 60 条 `observing` 错题且第 56 条主题与当前批次会话高度重合
- **THEN** `select_relevant_observations` 返回的 30 条清单包含该批次相关错题的 `root_cause_key`
