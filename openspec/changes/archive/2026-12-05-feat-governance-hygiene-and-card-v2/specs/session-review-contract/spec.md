# session-review-contract Delta Specification

## ADDED Requirements

### Requirement: P02 只读规则回溯验证与 P04 自动结算
系统 SHALL 在 P02 只读审查时向审查执行器注入本批会话命中过的活跃先例规则清单以产出 `rule_evaluations` 候选，并在审批通过后的 P04 结算自然通过或复发降级。

#### Scenario: P02 评估通过后在 P04 推进试运行规则生效
- **WHEN** 某试运行规则曾在非源会话的 `preflight_receipts` 中命中，P02 给出带证据的 `passed` 候选且批次审批通过
- **THEN** P04 将该规则 `natural_pass_count` 加一、状态晋升为 `verified_active` 并写审计记录；未命中或缺少证据时不改动规则状态

#### Scenario: P02 评估违背规则时在 P04 降级修订
- **WHEN** P02 对会话命中规则给出 `violated` 候选且批次审批通过
- **THEN** P04 将该规则标记为 `needs_revision` 并累加 `recurrence_count`

#### Scenario: 兼容不接受新参数的旧版执行器
- **WHEN** 编排使用的执行器 `review_sessions` 未声明 `preflight_rules` 参数
- **THEN** P02 按原签名正常调用且不报错

### Requirement: 停录轻微自纠错题与拦截孤儿规则分歧
系统 SHALL 不再将 `green_minor` 级别的一次性自纠小错写入 `mistake_observations`，并在 P04 拦截指向不存在规则 ID 的 `target_type="rule"` 分歧。

#### Scenario: 轻微自纠候选不入错题观察池
- **WHEN** P02 候选包含 `severity_grade="green_minor"` 的错题记录
- **THEN** P04 跳过落库，仅持久化 `red_silent` 与 `yellow_caught` 观察记录；且 P02 提示词全局包含停录 `green_minor` 约束（`preflight_rules=[]` 与省略参数保持逐字节一致，但相对引入停录约束前的旧版提示词存在预期缓存刷新）

#### Scenario: 孤儿规则分歧被 P04 拒绝并审计
- **WHEN** P04 收到 `target_type="rule"` 且 `target_id` 不存在于 `rules` 表的分歧候选
- **THEN** 系统跳过写入 `dissent_records` 并记录审计告警
