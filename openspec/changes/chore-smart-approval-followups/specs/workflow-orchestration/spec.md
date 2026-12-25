# workflow-orchestration Delta Specification

## MODIFIED Requirements

### Requirement: 同批常规与敏感情项分流执行
当生效审批模式为 `smart` 且 `workflow.split_routine_and_sensitive` 为真时，系统 SHALL 在 P03 完成计划与敏感度规范化后对混合批次执行常规项与敏感情项分流：

- 系统 MUST 使用 `models.is_sensitive_write(..., allow_auto_incidents=..., allow_auto_project_config=...)` 将 `planned_writes` 划分为常规项列表 `routine_writes` 与敏感情项列表 `sensitive_writes`；
- 仅当 `routine_writes` 与 `sensitive_writes` 均非空，且 `len(routine_writes) <= workflow.high_write_count_threshold` 时触发分流；其余情况（全常规、全敏感或常规项数已超阈值）保持原整批审批门逻辑；
- 分流触发后，主运行 MUST 将 `run.planned_writes` 收敛为 `routine_writes`，记录 `approval_split_routine_pass` 审计事件并持久化，随后通过审批门自动放行并执行 P04–P07（落盘常规项、写入错题与分歧、正常结算准入会话并释放独占锁）；
- 仅当主运行最终状态为 `PASS` 时，系统 MUST 派生一条独立后续运行用于敏感情项审批：
  - 为子运行申请独占锁并创建 `WorkflowRunRecord`：`trigger = "approval_split"`、`phase = "daily"`、`runner_mode` 与 `approval_mode` 继承主运行、`admitted_sessions = []`、`planned_writes = sensitive_writes`；
  - 将子运行的 P00–P03 节点直接置为 `PASS`，且 P02 节点的 `mistake_candidates` 与 `dissent_candidates` MUST 为空（避免在子运行 P04 重复写入已由主运行落库的错题观察与分歧记录），P03 节点载荷 MUST 记录 `parent_run_id` 指向主运行；
  - 调用审批门使子运行进入 `AWAITING_APPROVAL`，创建仅含 `sensitive_writes` 的决策卡与外部审批通道投递，并在主运行上追加引用子运行 ID 的 `approval_split_followup_created` 审计事件；
- 若主运行执行失败（非 `PASS`），系统 MUST NOT 派生敏感情项子运行；
- 批准子运行 SHALL 仅将 `sensitive_writes` 写入并推进至 `PASS`；拒绝子运行 SHALL 使子运行终态为 `CANCELLED`、零写入副作用，且因 `admitted_sessions` 为空 MUST NOT 回退主运行已结算为 `processed` / `archived` 的会话。

#### Scenario: 混合批次先自动落盘常规项并派生敏感情项审批子运行
- **WHEN** `approval_mode = "smart"`、`split_routine_and_sensitive = True`，且 P03 计划同时包含 1 篇常规实战笔记与 1 项 Skill 封装（常规项数不超过阈值）
- **THEN** 主运行仅保留该常规笔记并自动完成 P04–P07 达到 `PASS`，准入会话正常结算，且记录 `approval_split_routine_pass` 与 `approval_split_followup_created` 审计事件
- **AND** 系统派生一条 `trigger = "approval_split"` 的子运行，状态为 `AWAITING_APPROVAL`，其 `planned_writes` 仅含该 Skill 项、`admitted_sessions` 为空、P03 载荷含 `parent_run_id`

#### Scenario: 批准分流子运行仅写入敏感情项且不重复落库错题
- **WHEN** 维护者批准上述 `trigger = "approval_split"` 子运行
- **THEN** 子运行执行 P04–P07 仅写入该 Skill 项并以 `PASS` 结束，错题观察池与分歧表不会因主运行与子运行被重复累加

#### Scenario: 拒绝分流子运行不回退主运行已结算会话
- **WHEN** 维护者拒绝上述 `trigger = "approval_split"` 子运行
- **THEN** 子运行终态为 `CANCELLED`、Skill 文件未被写入，且主运行已结算为 `processed` 的准入会话状态保持不变

#### Scenario: 常规项数超过阈值时不触发分流
- **WHEN** `split_routine_and_sensitive = True`，但 `routine_writes` 数量大于 `high_write_count_threshold`
- **THEN** 不触发分流，整批保持原逻辑在审批门挂起等待维护者确认
