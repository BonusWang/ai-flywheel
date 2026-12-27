# 验证证据：fix-knowledge-freshness-ledger

> 证据分级：**test**（自动测试 / openspec / 仓库门禁）、**static**（代码与规范核对）、**real**（隔离沙箱里的真实组件与真实进程，不是现役服务）。
> 本轮约束：不触碰现役配置、运行库与挂载知识库，不重启现役 `serve`，不触发真实批次。所有回放都在仓库之外的临时目录里进行，各用一套临时配置、临时 SQLite 库与临时知识根目录（由探索阶段的运行库与知识根副本复制而来）；现役生效证据由维护者合入后补做。

## 1. 改动前基线（test：仓库门禁，HEAD `024630b`）

在改动前的干净工作树上运行 `python scripts/verify_repo.py --frontend`（pytest 行末耗时括注从略；本 worktree 的 `frontend/node_modules` 以目录联接指向本机主检出已安装的依赖，不入库）：

```
[PASS] guardrails: 132 positive control(s) / root guard(s) held
[PASS] hygiene: 681 file(s) clean
[PASS] openspec: - Validating... (scanned: 19 | hits: 0)
[PASS] pytest: 1863 passed in 378.71s (0:06:18)
[FAIL] frontend: `npm test` exited with code 1 — 'vitest' is not recognized (node_modules 缺失)
```

建立依赖联接后在同一棵干净树上单独补跑前端：`npm test` → `Test Files 14 passed (14)`、`Tests 92 passed (92)`；`npm run build` → `✓ built in 2.47s`。运行前 import 核对：`ai_flywheel.__file__` 指向本 worktree 的 `backend/ai_flywheel/__init__.py`（`PYTHONPATH=<worktree>/backend;<worktree>/tests`，`PYTHONDONTWRITEBYTECODE=1`）。

## 2. 修复前隔离回放（real：隔离沙箱，真实组件）

回放脚本在仓库之外的临时目录里运行（`replay.py`，四个场景，每个场景各用一份新的知识根与运行库副本）。每个场景用新的 `KnowledgeSinkAdapter` 与 `FlywheelDB` 实例（模拟进程重启后的首次全量同步），`PYTHONPATH` 指向被测代码树；所有断言都核对沙箱路径在临时目录内。改动前的结果：

| 场景 | 操作 | 改动前的观察 |
|---|---|---|
| `fold` | 台账中 frontmatter 为 `retired` 的行同步前全为 `fresh`；另写 4 篇合成实体页（`retired` / `deprecated` / `placeholder` / `snapshot`，各带一条 `fresh` 台账行）后执行全量同步 | 同步后台账状态一行未变：`retired` 行仍全为 `fresh`，合成的 `deprecated` / `placeholder` 仍为 `fresh`；它们都不在 FTS，也不带重放标记 |
| `fold`（控制台桶） | 用真实 `GovernanceService.list_enriched_knowledge` 列控制台知识列表 | 一部分 `retired` 行出现在列表里且不算已归档（`as 已归档=0`）；它们 `valid_until` 尚未到期，当天 `过期总数为 0`，在更晚的日期上统计过期数时这些行会被计入 |
| `fold`（重新激活） | 把一条 `retired` 的 `fresh` 行对应页面改成 `active` 并更新 `last_verified` | 同步后仍为 `fresh`、进入 FTS（改动前它本来就没有归档过） |
| `orphan` | 台账有文件已不存在的孤儿行（与 8 条离面行）时执行新运行时全量同步 | 孤儿行数不变，离面行 8 条逐行不变，FTS 行数不变 |
| `orphan`（删除与写回） | 删掉一篇带 `fresh` 台账行的活跃文档 → 新运行时同步；再把文件写回 → 再起新运行时同步 | 删后台账行仍为 `fresh`（`in_fts=False`）；写回后行仍为 `fresh`，`last_verified_at` 为原值 |
| `orphan`（增量） | 同一进程内再删一篇文档后增量同步 | 台账行仍为 `fresh` |
| `empty-root` | 空根（根目录移走、新建空目录）→ 同步；随后把全部候选文件截断为 0 字节 → 新运行时同步 | 两次都输出 `knowledge_fts rebuild skipped` WARNING，`sync` 返回保留的行数（等于表行数），FTS 与台账行数都不变 |
| `empty-root`（开关打开） | 空根 + `allow_empty_root_rebuild=True` → 新运行时同步 | `knowledge_fts` 变为 0 行，台账行数不变（不清理） |
| `write-rollback` | 在最小 schema 知识根上经 `write_document_verified(..., sync_fts=False)` 写 6 个状态的轻记卡；再写一篇新建卡进延迟回滚队列后 `rollback_deferred_writes` | 写入 `active` / `retired` / `deprecated` / `placeholder` / `snapshot` 的初始状态都是 `fresh`（`superseded` 为 `superseded`）；全量同步后 `retired` / `deprecated` / `placeholder` 仍为 `fresh`；回滚删除新建文件后文件已不存在，回滚结果无 `freshness_ledger`，台账行仍为 `fresh` |

## 3. 实现与测试（apply：test / static）

### 3.1 改动内容

- `backend/ai_flywheel/adapters/knowledge_types.py`：新增 `TERMINAL_STATUS_LEDGER`（`archived → archived`、`superseded → superseded`、`retired / deprecated / placeholder → archived`、`snapshot / process_data → None`）。
- `backend/ai_flywheel/adapters/knowledge_index.py`：`EXCLUDED_STATUSES = frozenset(TERMINAL_STATUS_LEDGER)`；`RETIRED_DOC_STATUSES` 更名为 `RETIRED_LEDGER_STATES`（映射值里非空的两个台账状态）；`_retired_file_fields` 返回映射后的台账状态；`_should_index_in_fts` 与 `_sync_freshness_entry` 按 `TERMINAL_STATUS_LEDGER` 判断文档状态、按 `RETIRED_LEDGER_STATES` 判断台账 `prev` 状态。新增 `_root_rebuild_usable(current_files)` 与守卫 `_kept_rows_for_an_empty_root` 共用；新增 `_ledger_rows_for_missing_files`（不在 `current_files` 且根下 `stat` 报 `FileNotFoundError` 的行）；全量重建分支在重建与台账同步之后、且 `_root_rebuild_usable` 为真时调用 `delete_knowledge_card_metrics(gone)`；增量分支不清理。`sync_fts_index` 与 `_retired_file_fields` 的 docstring 同步说明。
- `backend/ai_flywheel/adapters/knowledge_write.py`：`initial_state = TERMINAL_STATUS_LEDGER.get(doc_status) or "fresh"`；`rollback_deferred_writes` 对 `preimage_bytes is None` 的条目调用 `_clear_ledger_row_after_rollback`（只在 `deleted_new_file` 时删行并返回 `{"state": "deleted", "rows": n}`；文件还在时 `{"state": "kept", "reason": ...}`；删行异常时 `{"state": "error", "error": ...}`，不抛出）。
- `backend/ai_flywheel/core/dream.py`：删除 `restore_misarchived_canonical_cards` 与 `__all__` 条目；其余函数与导入仍在用（`_resolve_knowledge_root` 仍被 `scan_wiki_compaction_proposals` 使用）。
- `tests/test_wiki_controlplane_fixes.py`：模块说明去掉该函数；用例改名为 `test_dream_protects_canonical_pages_and_caps_compaction_proposals`，删除其恢复 / 孤儿 / 私密行断言与只为它们准备的私密页夹具；规范项 5 的其余断言（canonical 保护、压缩提案上限与只读）保留。
- `tests/test_knowledge_freshness_ledger.py`：新增 19 项用例（见 §3.2）。

### 3.2 用例表（`tests/test_knowledge_freshness_ledger.py`，19 项）

| 用例 | 钉住的行为 |
|---|---|
| `test_the_shared_mapping_feeds_the_index_and_ledger_vocabularies` | 映射表内容、`EXCLUDED_STATUSES == frozenset(映射)`、`RETIRED_LEDGER_STATES == {archived, superseded}` |
| `test_terminal_statuses_fold_into_archived_and_leave_the_index` | 宽松根：`retired` / `deprecated` / `placeholder` 折为 `archived`、不过期、不进 FTS；`superseded` 为 `superseded` 且不进 FTS；`active` / `snapshot` / `process_data` 为 `fresh` 且在索引中 |
| `test_schema_governed_root_folds_terminal_statuses_and_keeps_snapshot_ledger_row` | 挂了 schema：`retired` / `deprecated` / `placeholder` 折为 `archived`；`snapshot` / `process_data` 的既有 `fresh` 台账行不被折叠；只有 `active` 进 FTS |
| `test_a_folded_status_reactivates_only_with_a_strictly_later_last_verified` | 折叠后改回 `active` 但仍未更晚核验 → 保持 `archived` 且不在索引；`last_verified` 严格更晚 → `fresh` 并回到 FTS |
| `test_a_deleted_file_loses_its_ledger_row_on_the_next_full_sync_and_rebuilds_when_written_back` | 删文件后新运行时全量同步：该行删除、其余行保留、FTS 无该文档；文件写回后新运行时同步：行重建为 `fresh`、回到 FTS |
| `test_orphan_cleanup_keeps_rows_of_files_outside_the_candidate_surface` | 挂了 schema 时，文件不存在的孤儿行被删；文件仍在但不在候选面的根目录 `README.md` 与 `raw-原始素材/` 行保留且计数不变；`notes/live.md` 为 `fresh` |
| `test_an_incremental_sync_removes_the_index_row_but_keeps_the_ledger_row` | 同进程增量删除：FTS 行移除、台账行保留到下一次全量重建（新运行时）才删 |
| `test_an_empty_root_guard_keeps_the_ledger_untouched_and_the_next_real_rebuild_cleans_it` | 空根命中守卫：FTS 与台账逐行不变（含孤儿行）、一条 WARNING；正向对照：根恢复后全量重建删除孤儿行且无新告警 |
| `test_an_all_zero_byte_root_keeps_the_ledger_untouched` | 全零字节根命中守卫：FTS 与台账逐行不变（含孤儿行） |
| `test_an_empty_table_with_an_empty_root_rebuilds_without_cleaning_the_ledger` | 空表 + 空根 + 开关关闭：重建照常返回 0、无 WARNING、台账（含文件不存在的行）不变 |
| `test_the_switch_cleans_missing_rows_on_an_empty_root_rebuild` | 空根 + 开关打开：FTS 重建为空，文件都不存在的台账行被清理 |
| `test_a_zero_byte_root_with_the_switch_on_keeps_rows_whose_files_remain` | 全零字节根 + 开关打开：重建照常；文件仍在的 0 字节页台账行保留，文件不存在的行被清理 |
| `test_console_buckets_put_a_folded_retired_page_in_archived_not_needs_recheck` | 真实 `GET /api/site/knowledge`：`retired` 页 `freshness_state == "archived"`、`is_expired` 为假、进已归档桶；过期的 `active` 页进待复核桶；`expired_total == 1` |
| `test_restore_misarchived_canonical_cards_is_gone` | `dream` 模块无该函数且不在 `__all__` |
| `test_write_initial_state_follows_the_shared_status_mapping` | 挂了 schema 经 `write_document_verified(..., sync_fts=False)` 写入 7 个状态：初始状态按映射（`retired` / `deprecated` / `placeholder` → `archived`，`superseded` → `superseded`，`active` / `snapshot` / `process_data` → `fresh`）；全量同步后状态不变且只有 `active` 在 FTS |
| `test_rollback_deletes_the_ledger_row_of_a_new_file` | 批内新建文档（`defer_postflight`）→ `rollback_deferred_writes`：文件删除、台账行删除、条目 `freshness_ledger == {"state": "deleted", "rows": 1}` |
| `test_rollback_of_an_existing_file_keeps_its_ledger_row` | 更新已有文档再回滚：文件恢复 preimage、条目无 `freshness_ledger`、台账行保留 |
| `test_rollback_keeps_the_ledger_row_when_the_new_file_is_not_deleted` | `_rollback` 报 `rollback_failed`：条目 `freshness_ledger == {"state": "kept", "reason": "rollback_failed"}`，台账行保留 |
| `test_a_ledger_cleanup_error_does_not_mask_the_rollback` | 删台账行抛异常：条目 `freshness_ledger.state == "error"`，回滚结果本身仍是 `deleted_new_file`、文件已删、台账行仍在 |

### 3.3 反证（test）

把四个后端文件临时换回改动前（`git checkout HEAD --` 的版本，改动另行备份），用最终版 `tests/test_knowledge_freshness_ledger.py` 跑：

```
16 failed, 3 passed
```

失败的 16 项是钉住新行为的用例：映射表、宽松根与 schema 根的终态折叠与重新激活、删文件后全量同步删行与写回重建、离面行保留、增量不清理、空根守卫正向对照、开关打开时清理、控制台分桶、函数已退役、写入初始状态、回滚删行 / 保留 / 错误记录。通过项 3 项都是「两侧都应成立」的对照：`test_an_all_zero_byte_root_keeps_the_ledger_untouched`、`test_an_empty_table_with_an_empty_root_rebuilds_without_cleaning_the_ledger`（守卫不变量，改动前也没有任何清理）、`test_rollback_of_an_existing_file_keeps_its_ledger_row`（既有更新回滚不删行，钉住「不误删」一侧）。

恢复实现后同一用例集与 `tests/test_wiki_controlplane_fixes.py` 一起跑：`40 passed`。相关 6 个内核套件（`test_preflight_cache_and_llm_perf.py`、`test_knowledge_index_empty_root_guard.py`、`test_console_governance_ux.py`、`plugins/test_wiki_gate_and_metrics.py`、`test_arch_invariants.py`、`test_governance_hygiene_and_core_card.py`）：`229 passed`。

### 3.4 相关套件与全量门禁（test）

待填。

## 4. 验证（verify：real / test / static）

待填。
