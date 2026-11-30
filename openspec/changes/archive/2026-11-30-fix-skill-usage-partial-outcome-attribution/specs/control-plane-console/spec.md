# control-plane-console Delta Specification

## ADDED Requirements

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
