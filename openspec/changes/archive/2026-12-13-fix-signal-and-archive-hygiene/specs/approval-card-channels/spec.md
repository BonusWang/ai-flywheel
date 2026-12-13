# 审批卡片监听器审计去噪增量规格

## ADDED Requirements

### Requirement: 点击监听器退避重试循环不重复刷屏审计表
`FeishuClickListener` SHALL 在退避重试循环中保持实时内存 `state` 与 `on_state` 回调如实反映每次探活和退避，同时 MUST 抑制以下无信息量的 `listener_state` 审计写入：
- 从 `backoff` 进入 `starting` 的重试探活 MUST NOT 追加 `listener_state` 审计事件；
- 在未恢复 `ready` 或 `stopped` 前，连续以相同失败类别（如连续 `occupied` 或连续 `transient`）再次进入 `backoff` 时 MUST NOT 重复追加 `listener_state` 审计事件；
- 首次进入退避、退避失败类别变化、恢复为 `ready` 或转入 `stopped` 时 MUST 正常记录 `listener_state` 审计事件并重置抑制标记。

#### Scenario: 连续多次 occupied 重试只写一次退避审计，失败类别切换与恢复均正常审计
- **WHEN** 点击监听器启动后连续 3 次因 `occupied` 进入退避，第 4 次因 `transient` 进入退避，第 5 次成功恢复为 `ready`
- **THEN** 实时状态回调记录全部 4 次退避，但 `listener_state` 审计事件 MUST 仅有 4 条：`stopped -> starting`、首次 `occupied` 退避、切换为 `transient` 退避、以及恢复 `starting -> ready`
