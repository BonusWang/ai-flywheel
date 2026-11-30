# Tasks: Fix Skill Usage Partial Outcome Attribution

- [x] 1. 更新 `AssetRepoMixin.record_skill_usage` 支持 `status` 三态归因（`success` / `failed` / `partial` & `unverified`），保留 `passed` 兼容参数并校验缺参异常，新增 `reconcile_skill_usage_from_outcomes` 与共享聚合辅助函数 【test】
- [x] 2. 更新 `ReceiptService.record_outcome` 传递 `status=req.status.value` 给 `record_skill_usage` 【test】
- [x] 3. 在 `MigrationsMixin._init_schema` 新增基于旧口径形态的幂等校准 `_reconcile_partial_skill_failures` 【test】
- [x] 4. 新增自动化回归测试覆盖四态归因、周五蒸馏不误报、兼容签名、以及存量旧口径数据库的启动期幂等回正 【test】
- [x] 5. 运行 `python scripts/verify_repo.py` 确认卫生检查、`openspec validate --all --strict` 与全量 `pytest` 全部通过 【test】
- [x] 6. 重启本地 `flywheel serve` 验证真实数据库历史计数回正、`/api/site/skills` 返回正常状态且核心索引卡已刷新 【real】
