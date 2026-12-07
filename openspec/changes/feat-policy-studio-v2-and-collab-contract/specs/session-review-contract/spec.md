# 审查契约增量：先例规则检查的证据纪律

## ADDED Requirements

### Requirement: 先例规则检查如实说明证据来源与证据充分性
当 P02 提示词携带 `preflight_rules` 时，系统 SHALL 如实说明这些先例来自**当次批次的预检回执**（哪些会话被展示了哪些规则），并 SHALL 要求审查者只在会话证据充分时给出 `passed` 或 `violated`：只有观察到明确的合规动作或违例、并能引用会话证据时才可判定；仅回执命中、规则版本不明、摘录不全会话 MUST 记为 `not_applicable` 并在 `evidence` 中写明证据不足。提示词 MUST NOT 声称先例是在会话运行前"注入"的现行规则内容。

#### Scenario: 提示词说明先例来自预检回执
- **WHEN** 批次携带非空的 `preflight_rules` 构造 P02 提示词
- **THEN** 提示词 MUST 包含"预检回执"的来源说明、证据充分性要求，以及证据不足时使用 `not_applicable`

#### Scenario: 未携带先例时提示词不变
- **WHEN** 调用方不传 `preflight_rules` 或传入空列表
- **THEN** 提示词 MUST 不包含先例规则检查段落与 `rule_evaluations` 输出

### Requirement: P04 只依据有证据的违反判定降级规则
`_settle_rule_evaluations` SHALL 只在 `violated` 条目带有非空 `evidence` 时把规则降级为待修订；`violated` 条目证据为空时 MUST 保持规则状态不变，并 MUST 留下 `skipped_violation_without_evidence` 效果记录。`passed` 条目仍然要求非空证据。

#### Scenario: 无证据的违反不降级规则
- **WHEN** 审查返回 `{"verdict": "violated", "evidence": ""}`
- **THEN** 规则状态、复发计数与自然通过计数 MUST 保持不变，效果列表 MUST 包含 `skipped_violation_without_evidence`

#### Scenario: 有证据的违反仍然降级
- **WHEN** 审查返回 `{"verdict": "violated", "evidence": "会话跳过了失效键核对"}`
- **THEN** 规则 MUST 被降级为待修订，并留下违反审计事件
