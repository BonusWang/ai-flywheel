# Tasks: 知识新鲜度台账收敛终态词表与孤儿行清理（fix-knowledge-freshness-ledger）

## 阶段 0：提案与规范

- [x] 1. 创建 OpenSpec 变更 `fix-knowledge-freshness-ledger`（proposal / specs / design / tasks），`openspec validate fix-knowledge-freshness-ledger --strict` 与 `openspec validate --all --strict` 通过 【static】
  - 证据：见 evidence.md §3.1（`Change 'fix-knowledge-freshness-ledger' is valid`；`openspec validate --all --strict` 全部通过）
- [x] 2. 修复前隔离回放：知识根与运行库的仓库外副本上，用临时配置与真实 `KnowledgeSinkAdapter` 重放终态折叠、孤儿行、空根守卫（空根 / 全零字节 / 开关打开）、写入初始状态与回滚清行，记录改动前的行为 【real】
  - 证据：evidence.md §2（retired / deprecated / placeholder 台账仍为 `fresh`；写入 `status: retired` 初始状态为 `fresh`；孤儿行同步后仍在；空根守卫保住 FTS 与台账但开关打开时只重建 FTS 不清理台账；回滚删除新建文档后台账行仍为 `fresh`）
- [x] 3. 记录改动前基线门禁的四项结果（含前端）与 pytest 数量 【test】
  - 证据：evidence.md §1（guardrails 132 / hygiene 681 files / openspec 19 items / pytest 1863 passed；前端 vitest 14 files 92 tests passed 与 vite build 成功）

## 阶段 1：实现

- [x] 4. `backend/ai_flywheel/adapters/knowledge_types.py`：新增共享映射 `TERMINAL_STATUS_LEDGER`（`archived → archived`、`superseded → superseded`、`retired / deprecated / placeholder → archived`、`snapshot / process_data → None`）；`knowledge_index.py` 从它派生 `EXCLUDED_STATUSES` 与台账终态集合，`_retired_file_fields`、`_should_index_in_fts`、`_sync_freshness_entry` 全部按映射判断，不新增台账状态 【test】
  - 证据：evidence.md §3.1；`test_the_shared_mapping_feeds_the_index_and_ledger_vocabularies`、两个终态折叠用例、`test_a_folded_status_reactivates_only_with_a_strictly_later_last_verified`（反证中均失败）
- [x] 5. `backend/ai_flywheel/adapters/knowledge_index.py`：全量重建分支在守卫放行且 `_root_rebuild_usable`（候选文件至少一个非 0 字节或开关打开）时，删除文件确认不存在（`stat` 报 `FileNotFoundError`）的孤儿台账行，文件仍在的行（含不在候选面内的根目录核心文件与 `raw-原始素材/` 行）保留；空根且开关关闭时无论 FTS 表是否为空都不清理台账；增量分支不清理 【test】
  - 证据：evidence.md §3.1、§3.2（`test_a_deleted_file_loses_...`、`test_orphan_cleanup_keeps_rows_of_files_outside_the_candidate_surface`、`test_an_incremental_sync_removes_the_index_row_but_keeps_the_ledger_row`、四个守卫 / 开关用例）
- [x] 6. `backend/ai_flywheel/adapters/knowledge_write.py`：`initial_state` 改为 `TERMINAL_STATUS_LEDGER.get(doc_status) or "fresh"`；`rollback_deferred_writes` 对 `preimage_bytes is None` 且 `deleted_new_file` 的条目删除其台账行并记录 `freshness_ledger`，清理异常不掩盖回滚结果 【test】
  - 证据：evidence.md §3.1、§3.2（`test_write_initial_state_follows_the_shared_status_mapping` 与四个回滚用例）
- [x] 7. `backend/ai_flywheel/core/dream.py`：删除 `restore_misarchived_canonical_cards` 与 `__all__` 条目；改写 `tests/test_wiki_controlplane_fixes.py` 中随函数退役的用例与模块说明 【test】
  - 证据：evidence.md §3.1；`test_restore_misarchived_canonical_cards_is_gone`（反证中失败）；`tests/test_wiki_controlplane_fixes.py` 全部通过；全仓 grep 无剩余引用

## 阶段 2：测试

- [x] 8. 新增 `tests/test_knowledge_freshness_ledger.py`：覆盖探索报告 E.3 的 7 项回归场景——retired / deprecated / placeholder 折叠为 `archived` 且不进待复核、进已归档；删文件后新运行时全量同步删行、文件写回后重建行；空根 / 全零字节守卫下台账不删（带正向对照）与空表兜底、开关打开清理；控制台分桶；回滚清行（新建删除、已有保留、失败不删）；写入初始状态（各状态矩阵）；`snapshot` / `process_data` 不折叠；无 schema 根不索引终态页；`restore_misarchived_canonical_cards` 已删除且同步清理接替孤儿清理 【test】
  - 证据：evidence.md §3.2（19 项用例表）；`pytest tests/test_knowledge_freshness_ledger.py tests/test_wiki_controlplane_fixes.py -q` → `40 passed`
- [x] 9. 反证：在未改动的实现上跑同一用例集，记录失败的用例；恢复实现后全部通过 【test】
  - 证据：evidence.md §3.3（改动前实现 → `16 failed, 3 passed`，3 项为两侧都应成立的对照；恢复后 `40 passed`；相关 6 个内核套件 `229 passed`）
- [x] 10. 相关套件与全量门禁 `python scripts/verify_repo.py --frontend` 全绿，记录修复前后的用例数；恢复 `frontend/tsconfig.tsbuildinfo`（如被构建改写）【test】
  - 证据：evidence.md §3.4（apply 树 `7161c42`：guardrails 132 / hygiene 689 files / openspec 20 items / pytest 1882 passed in 416.69s / frontend built；基线 1863 → 1882；`tsconfig.tsbuildinfo` 无需恢复）

## 阶段 3：验证

- [x] 11. 修复后重跑隔离回放：终态折叠（含 `deprecated` / `placeholder` / `snapshot` 对照、归档桶、未来过期计数、改回 active 后恢复检索）、孤儿清理（删除与写回、离面行保留、增量不清理）、空根守卫（空根 / 全零字节 / 开关打开 / 恢复后清理）、写入初始状态与回滚清行 【real】
  - 证据：evidence.md §4.1（四个场景全部按预期：台账中全部 `retired` 页行折为 `archived` 且 `in_fts=0`；三个折叠状态页归档、`snapshot` 保持 `fresh`；已归档桶含全部 `retired` 页行、待复核桶不含；三个未来日期的过期计数下降；改回 `active` 后 `archived → fresh` 并回到 FTS；孤儿行剩余 0 条、8 条离面行不变；删文件后行不存在、写回重建为 `fresh`、增量不清理；空根与全零字节台账不变并告警、根恢复后清理孤儿行；开关打开后 FTS 0 行且台账 0 行；写入初始状态按映射、回滚删除新建文件后台账行不存在且条目 `freshness_ledger={"state":"deleted","rows":1}`）
- [x] 12. 提交后树上的 `python scripts/verify_repo.py --frontend` 四项 + 前端全绿、`openspec validate --all --strict` 通过，记录 pytest 与 openspec 数量 【test】
  - 证据：evidence.md §4.5（verify 树：guardrails 132 / hygiene 689 files / openspec 20 items / pytest 1882 passed in 369.18s / frontend built；`openspec validate --all --strict` 20 passed）
- [x] 13. Verify：逐条需求对到代码与测试（去掉实现即失败）、检查证据等级不虚标、公开仓卫生（无个人路径、无现网事故数字、无 owner handle / PR 链接）【static】
  - 证据：evidence.md §4.2（5 条 Requirement ↔ 代码 ↔ 用例对照，含原有场景与新增场景）、§4.3（完整性 / 正确性 / 一致性 / 卫生 / 未改动边界；回放写形状不抄行数，变更目录无个人绝对路径、owner handle 或现网事故数字）
- [x] 14. 归档演练：在仓库外的临时副本里归档，确认基线只替换三条 `control-plane-console` 与两条 `knowledge-write-gate` Requirement、原有场景逐字保留（有意改写的除外）、其余基线未变 【static】
  - 证据：evidence.md §4.4（仓库外副本归档：`~ 3 modified` + `~ 2 modified`、`+0 ~5 -0`；只有两个 spec 文件变；场景数 2→4、1→2、10→14、1→2、2→3，无场景丢失；归档副本 `openspec validate --all --strict` 19 passed）

## 阶段 4：落地（维护者）

- [x] 15. 合入 `main`，重启现役 `serve` 后核验启动日志与索引 / 台账状态 【real】
  - 证据：合并提交 `01993c1` 已推到 `origin/main`（`024630b..01993c1`）；合并后树上 `verify_repo.py --frontend` 5/5（guardrails 132 / hygiene 689 / openspec 20 / pytest 1882 passed in 393.01s / frontend built）。重启前 `doctor` PASS 7 / WARN 0 / FAIL 0（`knowledge_sink` PASS），`/health` 的 `lock` 为 null；重启后 `started_at 2026-12-27T14:03:36+08:00`，启动日志无 `knowledge_fts rebuild skipped`。重启前后只读 census（同一脚本、同一实库）：台账 981 → 971 行（fresh 937 → 902、archived 19 → 44、superseded 25 → 25），`knowledge_fts` 1005 → 1005，文件已不存在的台账行 10 → 0，文件 `status: retired` 仍记 fresh 的行 25 → 0（25 行全部落在 `(retired, archived)`）。
- [x] 16. 归档变更并更新基线 specs 【static】
  - 证据：在 `01993c1` 上执行 `openspec archive -y fix-knowledge-freshness-ledger`，归档为 `archive/2026-12-27-fix-knowledge-freshness-ledger`，`+0 ~5 -0`，只有 `control-plane-console` 与 `knowledge-write-gate` 两个基线 spec 变化。归档后用 `reconcile_archive.py` 以 `01993c1` 的基线为 before、归档目录内的 delta、工作区基线为 after 逐 Requirement 对账：`control-plane-console` 35 → 35 条 Requirement、顺序不变，3 条 MODIFIED 的正文与 delta 逐行一致，场景 2→4、1→2、10→14，被替换的旧行只有 6 行有意改写的措辞（终态词表、孤儿行判定、守卫放行条件）；`knowledge-write-gate` 21 → 21 条、顺序不变，2 条 MODIFIED 逐行一致，场景 1→2、2→3，旧行 0 丢失。与 §4.4 的归档演练结果一致。
