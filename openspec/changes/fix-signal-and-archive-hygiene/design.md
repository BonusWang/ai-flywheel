# Design: Fix Signal and Archive Hygiene

## 1. 台账归档卡片退出 FTS 召回

- **备选方案 A**：仅在 `sync_fts_index()` 过滤台账归档文档。缺点：周五蒸馏自动归档或维护者在控制台点归档后，在下次全量重建索引之前仍会持续被 `preflight_activate` 召回。
- **备选方案 B（采用）**：双层一致收敛。
  1. 查询层：`storage/db/knowledge_repo.py` 的 `search_knowledge_fts` 与 `_search_knowledge_like` 增加 `AND doc_path NOT IN (SELECT doc_path FROM knowledge_card_metrics WHERE freshness_state IN ('archived', 'superseded'))`，复用已有索引 `idx_knowledge_freshness`，不改动 SQLite 表结构，归档与恢复均即时生效。
  2. 索引层：`adapters/knowledge.py` 的 `sync_fts_index` 提前读取 `existing_map`，在写入 `knowledge_fts` 前排除台账已归档且未被磁盘更新 `last_verified` 激活的卡片，保持 FTS 表本身干净。

## 2. 飞书点击监听器 `listener_state` 审计去噪

- **备选方案 A**：彻底移除 `listener_state` 审计。缺点：丢失首次异常、故障类别变化和恢复时间点，排查困难。
- **备选方案 B（采用）**：在 `FeishuClickListener` 中维护 `_backoff_audit_kind: str | None`。`backoff -> starting` 重试探活与相同 `backoff_kind` 的重复退避只写 `logger.debug`，不污染 `audit_events`；进入 `ready` / `stopped` 时清空 `_backoff_audit_kind` 并正常记审计。实时 `state` 与 `_on_state` 回调保持原样，不影响控制台看门狗与交互卡片降级逻辑。

## 3. 复盘线索去重与良性工具白名单

- `core/receipts.py` 复用 `core/retro_advisory.py` 既有的 `normalize_retro_summary()` 归一化 `dedupe_key` 中的 `summary`，不改表结构、不改 `hooks.py` 警告频次，只消除同轮第 4+ 次重复入队。
- `core/retro_advisory.py` 的 `BENIGN_TOOL_PATTERNS` 增补 `update_goal`、`wait_agent`、`listagents`、`toolsearch`。

## 验证方式

- 自动测试：覆盖归档即时退出 FTS / 重同步清除 / `restore` 与 `last_verified` 恢复、监听器重复 `occupied` 审计去重与恢复、同轮 3/4/5 次重试折叠及良性工具豁免，以及全量 `python scripts/verify_repo.py --frontend`。
- 真实验证：在只读 SQLite 副本上验证过滤查询可直接排除当前库中 30 篇已归档卡片；生产库不直接手工改表，待下次 `flywheel serve` 重启后自然生效。
