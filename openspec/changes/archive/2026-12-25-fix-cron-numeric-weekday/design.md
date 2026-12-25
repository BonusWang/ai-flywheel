# Design: 修复定时调度 Cron 周字段数字编号错位一天

## 1. 决策与取舍

- **在 `validate_cron()` 构造触发器时翻译周字段，不改 `describe_cron` 与控制台预设**：
  - 备选方案：把 `describe_cron` 的 `_DOW_LABELS` 与前端 `parseCronToVisual` / `buildCronFromVisual` 改成 APScheduler 的「0 = 周一」语义。
  - 放弃原因：控制台预设（工作日 `1-5`、周五 `5`）、`describe_cron`（`0,6` 读作周末）与 `flywheel.yaml.example` 都按标准 crontab 书写；APScheduler 自己的 `from_crontab` 文档也把数字差异称为 3.x 无法修正的历史错误。错误集中在触发器构造处，在这一处转换即可让校验、`next_run_at`、漏跑补跑判定与实际触发统一，用户输入、落盘值与展示全部不动。
- **把周字段展开为显式星期名，而不是把数字平移一位**：
  - 备选方案：`day_of_week` 仍传数字，只把标准数字换算成 APScheduler 数字（如 `5` → `4`）。
  - 放弃原因：平移对单值成立，但会破坏区间、列表与步长：`5-7`（周五至周日）、`0,6`（周末）、`*/2`、`1/2` 必须先在标准编号下展开成星期集合再映射，映射完展开成名字最直接，也能顺手把 `7` 合法化（APScheduler 数字范围只到 6，`7` 此前被拒）。
- **星期名沿用既有读取方向**：一个纯星期名表达式（`mon-fri`、`sat-sun`、`fri`、`sat,sun`）的触发时刻与修复前完全一致，回归测试直接对比 `CronTrigger.from_crontab` 钉住；`sat-sun` 仍为周末，`sun-sat` 仍被拒。
- **星期名上的步长按标准生效**：`mon-fri/2`、`fri/2` 此前被 APScheduler 的星期名正则静默丢掉步长，按整段触发；现在分别落在周一、周三、周五和周五、周日（标准 crontab 中单值加步长同样延伸到周末）。
- **错误口径不变**：解析失败仍抛 `ValueError`，由 `validate_cron` 包成既有「非法的 Cron 表达式 …」文案，路由层映射为 HTTP 400。
- **返回值不变**：`validate_cron` 仍返回 `(cleaned, trigger)`，`cleaned` 是仅规整空白的用户输入，`runtime.py` 写回配置与前端回读都不受影响。

## 2. 真实验证方式

1. 回归测试（【test】）：`tests/test_automation_console.py`
   - 参数化周字段：`0`/`7`→周日、`1`→周一、`5`→周五、`6`→周六、`1-5`、`0,6`、`5-7`、`0-6`、`*/2`、`1-5/2`、`1/2`，以及星期名 `fri`、`SAT,SUN`、`mon-fri`、`sat-sun`、`mon-fri/2`、`fri/2`、`*`，逐项核对一周内触发日的 `weekday()` 集合；
   - 非法值 `8`、`21`、`5-1`、`fri-mon`、`*/0`、`day`、`1-` 抛 `ValueError`；
   - 纯星期名表达式与 `CronTrigger.from_crontab` 的触发序列逐项相等；
   - `describe_cron` 的星期描述与触发星期一致；`PUT /api/site/automations/schedule` 对 `0 20 * * 5` 返回的 `human_schedule`、`next_run_at`、`preview_next_run_at` 落在周五，`0 20 * * 8` 返回 400 且不改写原调度；
   - 当前 main 实测：修复前同一组用例 15 项失败 / 73 项通过，修复后 88 项全部通过。
2. 全量门禁（【test】）：`openspec validate --all --strict` 与 `python scripts/verify_repo.py --frontend` 通过（含全量 pytest 与前端构建）。
3. 现役服务实机（【real】，待负责人合并重启后在现役 serve 实机核对）：合入并重启后，在控制台保存一次 `0 20 * * 5` 核对页面显示、`next_run_at` 为周五，再提交 `0 20 * * 8` 核对 HTTP 400 且原调度不变。本次不修改现役调度配置。
