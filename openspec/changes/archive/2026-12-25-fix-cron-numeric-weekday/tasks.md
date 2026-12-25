# Tasks: fix-cron-numeric-weekday

- [x] 1. 在 `backend/ai_flywheel/core/automation.py` 新增周字段解析（标准 crontab 数字 `0`–`7`、星期名、列表、区间、步长），`validate_cron()` 改用显式星期名构造 `CronTrigger`；`describe_cron()`、`normalize_cron()` 返回值与落盘表达式不变【test】
- [x] 2. 在 `flywheel.yaml.example` 的 `workflow.daily_cron` 上注明周字段按标准 crontab 编号（`0`/`7` = 周日）【static】
- [x] 3. 在 `tests/test_automation_console.py` 新增回归用例：数字/区间/列表/步长/星期名的触发星期集合、非法周字段拒绝、纯名表达式与修复前触发序列一致、描述与触发星期一致、`PUT /api/site/automations/schedule` 的 `next_run_at`/`preview_next_run_at` 与 400 不改写；当前 main 实测（新增用例已加入、未应用修复时）15 失败 / 73 通过，应用修复后 88 全部通过【test】
- [x] 4. 运行 `openspec validate --all --strict` 与 `scripts/verify_repo.py --frontend` 全量门禁通过（当前 main 实测：openspec 18 项通过 / 0 失败，hygiene 567 个文件干净，全量 pytest 1590 通过，前端构建通过）【test】
- [x] 5. 现役 `flywheel serve` 实机核对：合入并重启后，在控制台保存 `0 20 * * 5` 确认 `next_run_at` 为周五、提交 `0 20 * * 8` 返回 400 且原调度不变（负责人合并重启后在现役 serve 实机核对）【real】
  - 实机证据（2026-12-25，现役 serve 已加载 `b987e09` 并重启于 15:17:29，调度原值 `0 20 * * *`）：`PUT /api/site/automations/schedule {"daily_cron":"0 20 * * 5"}` → 200，`next_run_at=2026-12-25T20:00:00+08:00`（当天为周五）、`human_schedule=每周五 20:00（上海时间）`；`{"daily_cron":"0 20 * * 1"}` → `next_run_at=2026-12-28T20:00:00+08:00`（周一）；`{"daily_cron":"0 20 * * 8"}` → 400（`The weekday value 8 is higher than the maximum value 7`），随后读取调度仍为 `0 20 * * 5` 原值未变；最后恢复 `0 20 * * *` → `next_run_at=2026-12-25T20:00:00+08:00`。【real】
