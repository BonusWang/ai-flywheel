# 编排增量：演示回执不冒充自然验收

## ADDED Requirements

### Requirement: 演示种子回执使用非自然演示标识
演示种子写入的验证回执 SHALL 使用非自然的演示标识（`origin = synthetic` 且检查项证据类型不是 `real`），MUST NOT 再以 `natural` + `real` + `pass` 写入固定字符串。演示回执 MUST NOT 触发规则晋升、规则降级或知识卡保鲜续期；种子数据中关于规则状态的说明文字 MUST 与实际状态一致。

#### Scenario: 演示回执不改变规则状态
- **WHEN** 在空库上执行演示种子
- **THEN** 回执的 `origin` MUST 为 `synthetic`，检查项 `kind` MUST NOT 为 `real`，且演示规则的验证状态 MUST 保持未验证

#### Scenario: 种子说明文字与实际状态一致
- **WHEN** 在空库上执行演示种子后读取演示运行摘要
- **THEN** 摘要 MUST NOT 声称规则已被自然验证晋升

## MODIFIED Requirements

### Requirement: P01 独占准入
P01 SHALL 在单次运行会话数上限与总字符预算内依次准入候选会话（单会话正文截取上限 24000 字符），把准入会话置为 `in_progress`。继续准入将超预算且已有准入会话时 MUST 停止准入。

使用模型执行器（`api` / `cli`）时，单次准入的会话数 MUST 不超过模型审查一次能读完的会话数上限，多出来的会话 MUST 留在 `pending` 等待下一批，不得被准入后跳过审查又按已回顾结算。

#### Scenario: 字符预算截断准入
- **WHEN** 下一个候选会话会使总字符数超过 `max_chars_per_run`，且已有至少一个准入会话
- **THEN** 停止准入，P01 摘要给出准入数量与已用字符数

#### Scenario: 多出来的会话留在队列里
- **WHEN** 待审会话数超过模型审查一次能读完的会话数上限
- **THEN** 本轮只准入上限内的会话，其余仍是 `pending`
