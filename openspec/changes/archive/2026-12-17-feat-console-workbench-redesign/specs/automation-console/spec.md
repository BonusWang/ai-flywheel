# automation-console Specification (Delta)

## MODIFIED Requirements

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

### Requirement: 前端自动化控制台展示进程启动时间、补跑配置与漏跑状态
Web 控制台的「设置 -> 调度与审批」视图（`frontend/src/types.ts`、`frontend/src/components/connect/SettingsScheduleTab.tsx`）SHALL 与后端 `GET /api/site/automations` 新增的调度可观测字段保持对齐：
- `AutomationsSnapshot.scheduler` 类型 MUST 包含 `started_at`、`misfire_grace_seconds`、`catchup_missed_schedule`、`missed_today`；
- 调度状态区 MUST 展示服务进程启动时间与补跑宽限窗口摘要，并在 `missed_today == true` 时给出醒目的当日漏跑提醒标识。

#### Scenario: 调度与审批视图正确渲染漏跑提醒与进程启动时间
- **WHEN** `GET /api/site/automations` 返回 `scheduler.started_at` 非空且 `scheduler.missed_today = true`
- **THEN** 前端构建通过类型校验，且 `设置 -> 调度与审批` 渲染进程启动时间与当日漏跑提示状态
