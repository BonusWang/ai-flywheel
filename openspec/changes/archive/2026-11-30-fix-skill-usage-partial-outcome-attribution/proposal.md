# Proposal: Fix Skill Usage Partial Outcome Attribution

## Why

在控制面「规则与进化 → Skill 与保鲜 → Skill 使用效果」与周五精简（Dream Consolidation）告警中，高频用于任务前置确认的 Skill 会被误标为 `failing`（「需检修」）并置顶提示「建议检修或下线」，即便对应验收台账（`outcomes`）中不存在任何 `failed` 记录。

真实运行证据（本地数据库验收台账核查）：
- 全库 `outcomes` 中 `failed` 为 0 条，其余非 `success` 记录均为阶段性收口的 `partial`；
- 某高频 Skill 在 4 次实测调用中有 1 次 `success`、3 次 `partial`、0 次 `failed`，却被累计为 `fail_count = 3`、`health_state = "failing"`；共有 13 个 Skill 的 `fail_count` 被 `partial` 记录抬高。

根因位于写入归因层（`backend/ai_flywheel/core/receipts.py` 与 `backend/ai_flywheel/storage/db/asset_repo.py`）：
1. `ReceiptService.record_outcome` 将整次任务状态压缩为布尔值 `passed=(req.status == OutcomeStatus.SUCCESS)` 后传给 `record_skill_usage`，把 `partial`（部分完成）和 `unverified`（未验证）一刀切算作失败；
2. `AssetRepoMixin.record_skill_usage` 仅按 `passed: bool` 累加 `fail_count`，累计达 3 次即永久置为 `health_state = "failing"`，导致正常分阶段交付误触发 Skill 故障告警。

## What Changes

1. **区分 `OutcomeStatus` 三态归因**：
   - `AssetRepoMixin.record_skill_usage` 新增 `status: str | None = None` 参数（保留 `passed: bool | None = None` 兼容既有直接调用方）；
   - `status == "success"`：`invoke_count + 1`、`verified_pass_count + 1`、`fail_count + 0`；
   - `status == "failed"`：`invoke_count + 1`、`verified_pass_count + 0`、`fail_count + 1`；
   - `status` 为 `partial` / `unverified`：仅 `invoke_count + 1` 与更新 `last_used_at`，既不计通过也不计失败；
   - `ReceiptService.record_outcome` 改为传递 `status=req.status.value`。
2. **存量历史数据幂等校准**：
   - 在 `AssetRepoMixin` 新增 `reconcile_skill_usage_from_outcomes()`，按不可变 `outcomes` 台账重新核算 `invoke_count`、`verified_pass_count`、`fail_count`、`last_used_at` 与 `health_state`；
   - 在 `MigrationsMixin._init_schema()` 新增幂等校准 `_reconcile_partial_skill_failures(conn)`，仅针对形态完全符合旧口径（`invoke_count == exp_inv`、`verified_pass_count == exp_pass` 且 `fail_count == exp_non_success > exp_fail`）的存量行自动回正 `fail_count` 与 `health_state`，不新增 schema 版本、不污染 `system_settings`、不影响无 `outcomes` 支撑的手工测试记录。

## Capabilities

### Modified Capabilities
- `control-plane-console`: 补齐 Skill 实效账本按 `OutcomeStatus` 归因及存量历史口径校准的行为契约。

## Impact

- 后端：`backend/ai_flywheel/storage/db/asset_repo.py`、`backend/ai_flywheel/storage/db/migrations.py`、`backend/ai_flywheel/core/receipts.py`
- 测试：`tests/test_v3_true_flywheel.py`（或独立回归用例）覆盖 `partial`/`unverified`/`failed`/`success` 归因、兼容签名与启动期幂等存量校准
- 数据库 Schema：无 DDL 变更，保持 SQLite v4 契约不变
- 前端：无接口与类型变更，`AssetsFreshnessTab` 与核心索引卡自动呈现回正后的计数与健康状态
