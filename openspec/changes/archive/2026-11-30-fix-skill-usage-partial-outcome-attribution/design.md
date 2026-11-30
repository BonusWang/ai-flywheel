# Design: Fix Skill Usage Partial Outcome Attribution

## Context

`ReceiptService.record_outcome` 在保存不可变 `outcomes` 记录后，将 `used_skills` 归因至 `skill_assets`。原实现把 `OutcomeStatus` 四个枚举值（`success`、`partial`、`failed`、`unverified`）二值化为 `passed=(req.status == OutcomeStatus.SUCCESS)`，导致阶段性收口（`partial`）和未核验（`unverified`）均使 `fail_count + 1`，累计 3 次即触发 `health_state = "failing"`、列表置顶与周五蒸馏下线建议。

## Decisions

### 1. `record_skill_usage` 扩展为显式 `status` 语义并保持向后兼容
- **方案**：在 `AssetRepoMixin.record_skill_usage` 签名改为：
  `record_skill_usage(self, skill_names: list[str], *, passed: bool | None = None, status: str | None = None, at: str | None = None) -> None`
  - 当传入 `status` 时：`"success"` 计为通过，`"failed"` 计为失败，其余（`"partial"` / `"unverified"`）仅计调用次数与 `last_used_at`；
  - 当未传 `status` 但传入 `passed` 时：保留既有布尔兼容语义，避免破坏直接调用仓储层的测试或外部调用；
  - 两者均未传时抛出 `ValueError`，防止静默漏传。
- **备选方案与取舍**：
  - *备选 A*：新增 `partial_count` 列并升级 SQLite schema 到 v5。取舍：需要改 `docs/schema.sql`、前端 `types.ts` 与所有视图，改动面大且当前界面 `调用 / 通过 / 失败` 已能清晰表达 `调用 >= 通过 + 失败`；暂不引入 DDL 变更，保持 v4 契约稳定。
  - *备选 B*：完全删除 `passed` 参数。取舍：会破坏既有仓储层单测的直接调用签名，向后兼容的 `status` 优先设计更稳妥。

### 2. 基于数据形态的幂等存量校准（无标志位、无 DDL 变更）
- **方案**：
  - 在 `asset_repo.py` 提供共享聚合辅助函数 `_aggregate_skill_usage_from_outcomes(conn)` 与公开方法 `reconcile_skill_usage_from_outcomes()`；
  - 在 `MigrationsMixin._init_schema()` 调用 `_reconcile_partial_skill_failures(conn)`：对 `outcomes` 中出现过的每个 Skill，核算 `inv`（总调用）、`pass`（`success` 数）、`fail`（`failed` 数）与 `non_success`（非 `success` 数）。仅当 `skill_assets` 现存记录满足 `invoke_count == inv`、`verified_pass_count == pass` 且 `fail_count == non_success > fail` 时，才回正 `fail_count = fail` 与 `health_state = "failing" if fail >= 3 else "active"`。
- **备选方案与取舍**：
  - *备选 A*：在 `system_settings` 写一次性迁移标记。取舍：与仓库既有 `_ensure_outbox_columns` 的「按行形态识别而非标志位」惯例不符，且会在 `/api/site/overview` 暴露内部迁移键。
  - *备选 B*：每次启动无条件按 `outcomes` 覆盖整个 `skill_assets`。取舍：会误清空不经 `outcomes` 直接调用 `record_skill_usage` 的单元测试或手工记录。按旧口径形态精准匹配则既能 100% 修复受影响的历史数据，又完全幂等、零误伤。

## Verification Plan
- **自动化测试（`test`）**：覆盖 `record_outcome` 传入 `success` / `partial` / `unverified` / `failed` 时的 `skill_assets` 计数、`health_state` 与周五蒸馏告警，覆盖 `record_skill_usage` 兼容签名及缺参报错，覆盖模拟旧口径数据库重启后的幂等自动回正与非关联手工记录保护。
- **仓库门禁（`test` + `static`）**：运行 `python scripts/verify_repo.py`（卫生检查 + `openspec validate --all --strict` + 全量 `pytest`）。
- **真实运行验证（`real`）**：重启本地 `flywheel serve`，核查本地 `data/flywheel.db` 中受影响的 13 个 Skill 均自动回正、`/api/site/skills` 不再出现误报 `failing`、`FLYWHEEL-CORE.md` 核心索引卡已刷新去除过期告警。
