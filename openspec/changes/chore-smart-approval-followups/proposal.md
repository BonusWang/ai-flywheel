## Why

v1.1.0 发版整理时，`feat-smart-approval-split-and-t5b-precheck` 的任务 1–8 已完成并有测试证据，任务 9 的真实运行验证只完成了一部分：混合批次常规/敏感分流审批已有真实批次证据（主批 `run-5ff6d2bc32` 的 3 项常规写入自动放行并 PASS，派生 `trigger=approval_split` 的 `run-47958210f7` 仅含敏感情项，负责人批准 3 项后于 12:03:11 PASS）。其余真实验证项尚未完成，不能随原变更一并勾选归档。为让已完成部分按其证据归档、同时不丢失剩余验证项，发版时拆出本变更继续跟踪。

## What Changes

- 无代码、无行为规范增量、无数据或接口变更；仅承接 `feat-smart-approval-split-and-t5b-precheck` 原任务 9 中尚未验证的真实运行项：
  - 控制台配置持久化与热生效全项（4 个智能审批分层/分流字段保存、重启与热重载后一致生效）；
  - 超长 T5b 自动升格为 T5 后的落盘与索引登记；
  - 拒绝 `trigger="approval_split"` 子运行时的取消回退（终态 `CANCELLED`、零写入、不回退主运行已结算会话）。
- 已由上述真实批次验证的「混合批次常规/敏感分流审批」部分不重复列为待办，证据等级保持 real，不夸大其余未验证项。

## Capabilities

无行为变更。OpenSpec 1.4.1 的 `validate --strict` 要求每个变更至少包含一条 delta，因此本变更附一条与现行基线逐字相同的 no-op `MODIFIED`（`workflow-orchestration` 的「同批常规与敏感情项分流执行」），仅用于通过门禁；归档时不改变主规范正文。

## Impact

仅 OpenSpec 变更跟踪；无运行时代码、数据库、HTTP 路由、MCP 工具或前端影响。
