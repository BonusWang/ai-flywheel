# 经验复盘与验收归因

## ADDED Requirements

### Requirement: 可验证的经验候选

系统 SHALL 在只读审查中区分执行偏差、主动变化和已验证成功方法，按来源、根因或方法及适用范围去重。经验内容须有适用与排除条件、正反例、推荐动作和可核验依据，仅通过既有审批和受控写入路径沉淀。

#### Scenario: 新要求与成功证据不足

- **WHEN** 用户新增需求或交付缺少可核验的成功证据
- **THEN** 不误记为执行偏差或成功经验，拒绝审批时不进入正式知识

#### Scenario: 经验写入由引擎绑定候选快照

- **WHEN** 写入计划项带 `experience_id` 声明承载某个经验候选，且该候选属于本次审查、候选的 `session_key` 列在该项的 `source_session_keys` 中
- **THEN** 引擎把该候选的完整结构化快照（`experience_id`、`session_key`、`kind`、`root_cause_key`、`scope`、`exclusions`、`positive_examples`、`negative_examples`、`recommended_action`、`verification_method`、`source`、`recurrence_condition`；`success` 另含 `acceptance_evidence`、`verification_kind`，候选已有 `first_acceptance` / `confirmation` 时一并带上）绑定到该项的 `PlannedWrite.experience` 并随计划持久化；不要求模型在 `content_preview` 或 `rule_payload` 中逐字抄写候选字段，模型自带的 `experience` 字段一律被剥离或覆盖

#### Scenario: 写入声明承载经验候选但不成立

- **WHEN** 写入计划项带 `experience_id`，但该候选不属于本次审查（`EXPERIENCE_UNKNOWN`），或候选的 `session_key` 不在该项的 `source_session_keys` 中（`EXPERIENCE_SOURCE_MISMATCH`）
- **THEN** 只去掉该项的 `experience_id`，该项作为普通写入保留在计划中并沿用同一审批与受控写入门禁，不计为经验写入；被去掉的声明连同原因码写入 P03 计划诊断、P03 节点摘要，并追加 `experience_binding_dropped` 审计事件，批次不因此失败
- **AND** 未带 `experience_id` 的普通写入（同一会话的经验卡、规则或 Skill）原样通过，不被要求携带经验字段

### Requirement: 单项知识消费和验证

系统 SHALL 保留旧回执读取，区分推荐、送达、阅读、采用、执行与有效验证。仅对关联到实际使用知识且有真实通过证据的检查项续期。

#### Scenario: 多篇知识只有一篇经过验证

- **WHEN** 两篇知识均被采用而真实检查只证明其中一篇有效
- **THEN** 只有该篇可续期，重放同一版本不重复计数
