# automation-console Specification Delta

## MODIFIED Requirements

### Requirement: 定时调度配置校验与热重载
系统 SHALL 通过 `PUT /api/site/automations/schedule`（以及 `PUT /api/site/config` 修改 `workflow.schedule_enabled` / `workflow.daily_cron` / `workflow.friday_weekly_enabled` 时）支持运行时热更新定时调度配置，无需重启 `flywheel serve`：
- 修改 `daily_cron` 前 MUST 校验其为合法的 5 段 crontab 表达式；非法表达式 MUST 拒绝并返回 HTTP 400，且不得改写配置文件或破坏现有已注册任务；
- 将 `schedule_enabled` 切为 `false` 时 MUST 立即移除或暂停自动定时任务，关闭后不再自动触发，但手动触发接口仍可正常使用；
- 将 `schedule_enabled` 切为 `true` 或修改 `daily_cron` 时 MUST 立即在运行中的调度器上注册或替换 `daily_flywheel` 任务并刷新 `next_run_at`；
- 非 `serve` 角色进程下修改配置 SHALL 正常校验并落盘，但 MUST NOT 启动后台定时调度线程（遵守背景守护仅在 `serve` 角色运行的护栏）。
- `daily_cron` 的周字段（第 5 段）MUST 按标准 crontab 语义解释：数字 `0` 与 `7` 为周日、`1` 为周一、…、`6` 为周六；支持星期英文名（`sun`…`sat`，大小写不敏感）、逗号列表、区间（如 `1-5`、`5-7`、`mon-fri`）与步长（如 `*/2`、`1-5/2`、`mon-fri/2`）。校验、`next_run_at` 与漏跑补跑判定、实际触发时刻、`describe_cron` 的人类可读描述以及控制台预设（工作日 `1-5`、周五 `5`）MUST 落在同一套星期语义上，不得相差一天；越界或无法解释的周字段值（如 `8`、`5-1`、`fri-mon`、`*/0`）MUST 按非法表达式拒绝。落盘与回显的表达式保持用户输入（仅规整空白）。

#### Scenario: 可视化修改 Cron 实时热生效
- **WHEN** `serve` 角色下通过 `PUT /api/site/automations/schedule` 将 `daily_cron` 从 `0 20 * * *` 修改为 `30 21 * * *`
- **THEN** 返回 HTTP 200、`restart_required` 为假、配置文件已持久化且 `next_run_at` 立即反映次日或当日上海时间 `21:30`

#### Scenario: 非法 Cron 表达式被拒绝
- **WHEN** 客户端向 `PUT /api/site/automations/schedule` 提交非法 Cron（如 `99 99 * * *` 或 `not-a-cron`）
- **THEN** 返回 HTTP 400 且原有 `daily_cron` 与运行中的定时任务保持不变

#### Scenario: 关闭自动调度后仍允许手动触发
- **WHEN** 客户端将 `schedule_enabled` 设为 `false` 后再调用 `POST /api/site/runs`
- **THEN** 调度器状态变为已暂停且无活跃定时任务，但手动触发批次仍按正常流程执行

#### Scenario: 数字周字段按标准 crontab 落在同名星期
- **WHEN** `serve` 角色下通过 `PUT /api/site/automations/schedule` 保存 `0 20 * * 5`（控制台「每周五」预设）
- **THEN** 返回 HTTP 200，`human_schedule` 为「每周五 20:00（上海时间）」，`next_run_at` 与 `preview_next_run_at` 都是上海时间周五 20:00
- **AND** `0` 与 `7` 落在周日、`1-5` 落在周一至周五、`0,6` 落在周六与周日、`*/2` 落在周日、周二、周四、周六

#### Scenario: 越界的周字段值被拒绝且不破坏现有调度
- **WHEN** 客户端向 `PUT /api/site/automations/schedule` 提交 `0 20 * * 8`（或周字段为 `5-1`、`fri-mon`、`*/0` 的表达式）
- **THEN** 返回 HTTP 400 且原有 `daily_cron` 与运行中的定时任务保持不变
