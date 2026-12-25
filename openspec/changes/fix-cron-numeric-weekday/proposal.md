# Change: 修复定时调度 Cron 周字段数字编号错位一天

## Why

1. **数字周字段整体错后一天**：`core/automation.py` 的 `validate_cron()` 直接把 5 段表达式交给 `CronTrigger.from_crontab()`。标准 crontab 以 `0` / `7` 为周日、`1` 为周一；APScheduler 3.x 的 `day_of_week` 以 `0` 为周一（其 `from_crontab` 文档也承认这一历史偏差）。在 2026-12-21（周一）09:00 的实测复现中：
   - `0 20 * * 5`：`describe_cron` 显示「每周五 20:00（上海时间）」，触发器下一次触发却是 2026-12-26 周六 20:00；控制台「每周五」预设保存的正是 `5`；
   - `30 21 * * 1-5`：显示「工作日 21:30」，实际周二至周六触发；
   - `0 20 * * 0`：显示「每周日」，实际周一触发；标准写法 `0 20 * * 7`（周日）被直接拒绝；
   - `*/2`：实际落在周一、周三、周五、周日，而不是周日、周二、周四、周六。
   调度器的漏跑补跑判定同样按触发器的下一次触发时刻计算，因此界面显示、下一次触发与补跑判定互相错位。
2. **星期名区间上的步长被静默忽略**：`mon-fri/2` 这类表达式此前被 APScheduler 的星期名解析静默丢掉 `/2`，按整个区间触发；标准 crontab 中步长应生效。

## What Changes

- **`backend/ai_flywheel/core/automation.py`**：`validate_cron()` 先把周字段按标准 crontab 语义解析为星期集合，再展开成显式星期名交给 `CronTrigger(day_of_week=...)`：
  - 数字 `0` 与 `7` 为周日、`1` 为周一 … `6` 为周六；
  - 支持星期英文名（`sun`…`sat`，大小写不敏感）、逗号列表、区间（如 `1-5`、`5-7`、`mon-fri`）与步长（如 `*/2`、`1-5/2`、`mon-fri/2`）；
  - 越界或无法解释的周字段值（如 `8`、`5-1`、`fri-mon`、`*/0`、`day`）抛 `ValueError`，沿用既有「非法的 Cron 表达式 …」包装，接口返回 HTTP 400 且不改写现有调度；
  - 返回并落盘的表达式仍是用户输入（仅规整空白），`describe_cron()` 与前端预设保持不变。
- **`flywheel.yaml.example`**：在 `workflow.daily_cron` 上注明 5 段表达式按上海时间、周字段按标准 crontab 编号（`0`/`7` = 周日）。

## Capabilities

### Modified Capabilities

- `automation-console`: 定时调度 `daily_cron` 的周字段按标准 crontab 语义校验、生成 `next_run_at` 并实际触发，与 `describe_cron` 描述和控制台预设（工作日 `1-5`、周五 `5`）一致。

## Impact

- 后端：`backend/ai_flywheel/core/automation.py`
- 配置样例：`flywheel.yaml.example`
- 测试：`tests/test_automation_console.py`
