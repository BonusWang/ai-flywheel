# automation-console Specification

## Purpose
TBD - created by archiving change feat-automation-console. Update Purpose after archive.
## Requirements
### Requirement: 定时调度器状态可观测
系统 SHALL 通过 `GET /api/site/automations` 暴露后台定时调度器与守护任务的实时状态，包括：
- 定时调度器是否启用（`schedule_enabled`）、调度线程是否在运行（`scheduler_running`）、当前 `daily_cron` 表达式、人类可读中文时间说明与时区（`Asia/Shanghai`）；
- `friday_weekly_enabled` 开关状态、当前有效审批模式与运行器模式；
- 上次定时或自动执行时间（`last_run_at`）、下一次计划触发时间（`next_run_at`，按 `Asia/Shanghai` 计算）；
- 今日沉淀批计数/状态、待审会话数、待审批批次数与累计定时执行统计；
- 中断批次收割守护（`recovery_watchdog`）与飞书通道守护（`feishu_daemon`）的运行状态；
- 最近自动化/定时执行记录列表。

#### Scenario: 读取自动化任务状态快照
- **WHEN** 客户端请求 `GET /api/site/automations`
- **THEN** 返回 HTTP 200 及完整的调度器状态、`next_run_at`（含 `+08:00` 偏移）、守护巡检状态、KPI 统计与最近执行记录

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

### Requirement: 手动触发中断批次收割巡检
系统 SHALL 提供 `POST /api/site/automations/recover` 接口，允许运维者在自动化任务界面一键立即执行一轮中断批次收割（`recover_interrupted_runs`），更新守护巡检的 `last_pass_at` 与 `last_reaped_count`，并返回本次收割结果与最新自动化状态快照。

#### Scenario: 一键巡检收割陈旧运行批次
- **WHEN** 存在心跳超时的 `RUNNING` 批次时调用 `POST /api/site/automations/recover`
- **THEN** 该批次被收割为 `FAILED`、独占锁释放、会话回到 `pending`，接口返回 `reaped_count >= 1` 与更新后的守护巡检时间戳

### Requirement: 前端自动化任务控制台页面
Web 控制台 SHALL 将自动化调度控制面无损整合至「设置」空间的「调度与审批」页签（路由 `/settings?tab=schedule`，原 `/automations` 与 `/scheduler` 自动重定向至该页签），并包含以下核心分区：
- 定时总开关与实时运行状态条（含上次/下次触发时间、进程启动时间 `started_at`、补跑宽限窗口与当日漏跑提醒 `missed_today`）；
- 可视化触发时间编辑器（预设频率 + 时/分选择 + 5 段 Cron 表达式实时联动与热重载保存）；
- 写入审批分层策略（`approval_mode`、`smart_auto_approve_*`、`split_routine_and_sensitive`、阈值）与运行安全护栏开关；
- 周五定期精简开关与分层蒸馏只读预览/手动执行控制卡；
- 底部紧凑后台守护状态区（异常中断恢复含「清理卡住的批次」按钮、飞书监听状态），不再重复渲染与「沉淀 -> 整理批次」冗余的执行记录表。

#### Scenario: 通过设置页调度与审批页签热修改定时任务
- **WHEN** 用户访问 `/settings?tab=schedule`（或旧路径 `/automations`）并切换自动调度开关或修改触发时间后保存
- **THEN** 页面调用自动化接口完成热重载并实时刷新状态条与下一次触发时间

### Requirement: 定时调度防休眠静默漏跑与可观测补跑
系统 SHALL 避免因宿主机短暂休眠或进程阻塞导致每日定时沉淀静默丢失，并暴露调度漏跑与进程启动时间的可观测信号：
- `WorkflowConfig` MUST 提供 `misfire_grace_seconds`（默认 `14400`，范围 ≥ 60）与 `catchup_missed_schedule`（默认 `true`），并在 `flywheel.yaml.example` 中提供对应注释与默认值；APScheduler 注册 `daily_flywheel` 任务时 MUST 使用 `misfire_grace_seconds` 而非硬编码 300 秒；
- `serve` 角色在启动完成与 `recovery` 周期巡检时 MUST 检查：当 `schedule_enabled = true`、`workflow_enabled = true`、当前上海时间已超过当日 `daily_cron` 最近一次应触发点（且处于 `misfire_grace_seconds` 补跑窗口内）、`today_scheduled_ran = false` 且存在待处理队列/待审会话时，记录一条 `schedule_misfire_detected` 审计事件（每日最多一次）；若 `catchup_missed_schedule = true` 且当前无独占锁占用，MUST 自动触发一次 `trigger = "scheduled"` 补跑；
- 非 `serve` 角色进程下 MUST NOT 执行自动补跑；
- `GET /health` 与 `GET /api/site/automations` MUST 暴露服务进程启动时间 `started_at`（ISO 8601）；`GET /api/site/automations` 的 `scheduler` 段 MUST 暴露 `misfire_grace_seconds`、`catchup_missed_schedule` 与 `missed_today`（当日是否已过应触发点但尚未运行）。

#### Scenario: 宿主机休眠跨过 20:00 后在宽限窗口内自动检测并补跑
- **WHEN** `serve` 角色配置的 `daily_cron = "0 20 * * *"`、`misfire_grace_seconds = 14400`、`catchup_missed_schedule = true`，当前上海时间为当日 `21:15`、`today_scheduled_ran = false` 且存在待处理队列项，巡检执行补跑检查
- **THEN** 系统必须记录一条 `schedule_misfire_detected` 审计事件，并触发一次 `trigger = "scheduled"` 批次
- **AND** 当日后续巡检因 `today_scheduled_ran = true` 不得重复补跑

#### Scenario: 关闭自动补跑时仅记录漏跑告警不自动触发
- **WHEN** `catchup_missed_schedule = false` 且当日已过应触发点尚未运行
- **THEN** `GET /api/site/automations` 必须返回 `scheduler.missed_today = true`，记录 `schedule_misfire_detected` 审计事件，且不得自动启动批次

#### Scenario: 健康检查与自动化快照返回服务启动时间
- **WHEN** 客户端请求 `GET /health` 或 `GET /api/site/automations`
- **THEN** 响应必须包含非空 `started_at` 字段，反映当前运行中服务进程的启动时间戳

### Requirement: 前端自动化控制台展示进程启动时间、补跑配置与漏跑状态
Web 控制台的「设置 -> 调度与审批」视图（`frontend/src/types.ts`、`frontend/src/components/connect/SettingsScheduleTab.tsx`）SHALL 与后端 `GET /api/site/automations` 新增的调度可观测字段保持对齐：
- `AutomationsSnapshot.scheduler` 类型 MUST 包含 `started_at`、`misfire_grace_seconds`、`catchup_missed_schedule`、`missed_today`；
- 调度状态区 MUST 展示服务进程启动时间与补跑宽限窗口摘要，并在 `missed_today == true` 时给出醒目的当日漏跑提醒标识。

#### Scenario: 调度与审批视图正确渲染漏跑提醒与进程启动时间
- **WHEN** `GET /api/site/automations` 返回 `scheduler.started_at` 非空且 `scheduler.missed_today = true`
- **THEN** 前端构建通过类型校验，且 `设置 -> 调度与审批` 渲染进程启动时间与当日漏跑提示状态

