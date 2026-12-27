# 验证证据：fix-knowledge-ledger-off-surface-rows

> 证据分级：**test**（自动测试 / openspec / 仓库门禁）、**static**（代码与规范核对）、**real**（隔离沙箱里的真实组件，不是现役服务）。
> 本轮约束：不触碰现役配置、运行库与挂载知识库，不重启现役 `serve`，不触发真实批次。所有回放都在仓库之外的临时目录里进行，各用一套临时配置、临时 SQLite 库与临时知识根目录（由运行库与知识根的副本复制而来）；现役收敛证据由维护者合入后补做。

## 1. 改动前基线（test：仓库门禁，基线提交 `65e64e2`，干净工作树）

在改动前的干净工作树上运行 `python scripts/verify_repo.py --frontend`（`PYTHONPATH=<worktree>/backend;<worktree>/tests`，`PYTHONDONTWRITEBYTECODE=1`；本 worktree 的 `frontend/node_modules` 由 `npm ci` 安装、不入库）：

```
[PASS] guardrails: 132 positive control(s) / root guard(s) held
[PASS] hygiene: 689 file(s) clean
[PASS] openspec: - Validating... (scanned: 19 | hits: 0)
[PASS] pytest: 1882 passed in 465.51s (0:07:45)
[PASS] frontend: the frontend built (scanned: 1661 | hits: 0)
OK: 5 check(s) passed.
```

运行前核对：`ai_flywheel.__file__ = <worktree>/backend/ai_flywheel/__init__.py`，Python 3.11.9。

### 1.1 改动前台账形状（real：运行库与知识根的只读副本）

只读 census（`mode=ro` 打开数据库副本；候选面用 `_iter_candidate_files` 计算）：

| 指标 | 数值 |
|---|---|
| 台账 `knowledge_card_metrics` 行数 | 977（`fresh` 908 / `superseded` 25 / `archived` 44） |
| `knowledge_fts` 行数 | 1010 |
| 挂 schema 的候选面文件数 | 1123 |
| 台账行中不在候选面的行 | 8（根目录核心文件 7、`raw-原始素材/` 下 1；全部 `fresh`，`surface_count = 0`、`cited_count = 0`、`helped_count` 1–10，`freshness_tier = evolving`，`last_verified_at` / `valid_until` 齐备而页面 frontmatter 无 freshness 字段） |
| `fresh` 但不在 `knowledge_fts` 的台账行 | 8（恰好是上面 8 条离面行） |
| 文件 frontmatter 为私密凭据页的台账行 | 0 |
| 磁盘上的私密凭据页 | 12（台账 0 行、FTS 0 行） |
| 文件已不存在的台账行 | 0 |
| FTS 中有文档但没有台账行 | 110（全部无日期） |
| 候选文件没有台账行 | 154（153 无日期） |
| FTS 中不在候选面的文档 | 0 |

## 2. 修复前隔离回放（real：隔离沙箱，被测代码 = 基线后端导出树）

回放脚本在仓库之外运行（`replay.py`，8 个场景），`PYTHONPATH` 指向 `git archive 65e64e2 backend` 导出的基线后端树（运行时 `ai_flywheel.__file__` 指到该导出树）。`real_copy` 场景把运行库副本与知识根副本整份复制到新的临时目录，用真实 `KnowledgeSinkAdapter` / `FlywheelDB` 执行一次完整重建（新实例，模拟进程重启后的首次同步）与归因调用；其余场景用合成的最小 Wiki schema 知识根与临时库。改动前的观察：

| 场景 | 操作 | 改动前的观察 |
|---|---|---|
| `real_copy`（完整重建） | 对运行库与知识根的副本用新实例执行 `sync_fts_index()` | 台账 977 → 977 行、逐行不变（`removed 0 / added 0 / changed 0`）；`knowledge_fts` 1010 行不变；离面 8 行、`fresh` 不在 FTS 8 行都还在；私密页 12 篇仍无行；核心卡渲染长度与「关键经验卡」末几行前后一致 |
| `real_copy`（归因） | 对副本的 8 条离面路径与 12 篇私密页各调用 `record_knowledge_surfaces`、`record_knowledge_usage`、`refresh_knowledge_freshness`；再对一篇在 FTS 的无日期候选页调用 `record_knowledge_surfaces` | 977 → 989 行：8 条离面路径与 12 篇私密页**全部**生成了台账行，`refresh_knowledge_freshness` 返回 20 条；候选页调用后 990 行 |
| `full_rebuild_off_surface` | 合成挂了 schema 的知识根：活跃候选 `notes/live.md`、根级 `README.md`、`raw-原始素材/raw.md`、私密 `notes/private.md` 与文件不存在的 `notes/ghost.md` 各有预置台账行，执行完整重建 | 只删了 `notes/ghost.md`；`README.md`、`raw-原始素材/raw.md`、`notes/private.md` 的行保留；核心卡在重建前后都列出 `README.md` |
| `empty_root_guard` | 空根（根目录移走、新建空目录）→ 同步；恢复根 → 再同步；全零字节根（schema 除外）→ 新实例同步；空根 + 放行开关 → 同步 | 空根与全零字节：`sync` 返回保留行数 3，FTS 与台账不变。恢复根后的全量重建删掉文件不存在的 `notes/ghost.md`、保留 `README.md`（收敛前口径）。开关打开：FTS 0 行，台账 3 行全部删除 |
| `incremental` | 同进程同步后删掉 `notes/gone.md` 与离面 `README.md`，再同步（增量）；随后新实例全量重建 | 增量：FTS 移除 `gone.md`，台账 3 行全保留（含离面 `README.md` 与已删文件的 `notes/gone.md`）。全量重建：删掉 `notes/gone.md`，保留 `README.md` |
| `lenient_root_schema` | 无 schema 根：`README.md`（无 frontmatter）、`lessons/undated.md`、`lessons/dated.md` 同步；再写 `lessons/fresh-undated.md`、增量同步并对它归因；随后挂上 schema（`formal_active` 仅 `notes/`，并放入 `notes/active.md`）再全量同步 | 宽松根：同步 3 篇进 FTS，只给带日期的 `lessons/dated.md` 建行，已有的 `README.md` / `lessons/undated.md` 行不变（`lessons/undated.md` 行在同步前预置）；归因给新无日期页建行（无日期）。schema 出现后：FTS 只剩 `notes/active.md`，台账 5 行全保留（`README.md` 与 `lessons/` 三行都在） |
| `private_sync` | 挂了 schema 的根：`notes/secret.md` 带行且已索引，磁盘改为 `sensitivity: private_sensitive` 后同进程增量同步；新增私密 `notes/new-secret.md` 再同步；`secret.md` 改回非私密再同步；`notes/keep.md` 改为私密后新实例全量重建 | 改为私密后：`secret.md` 移出 FTS，台账行原样保留（计数不变）；新私密页无行；改回后行仍在（日期更新）。`keep.md` 改为私密后全量重建：行仍保留 |
| `private_write` | 经 `FlywheelRuntime` + `write_document_verified` 在项目配置 vault 写 `project-config` 页：非私密新建 → 更新为私密（`sync_fts=False`）；另一篇同样流程用 `sync_fts=True`；直接新建私密页；给已存在的私密页预置一行后再更新 | 两次「更新为私密」后台账行**都还在**（`fresh`，无计数）；直接新建的私密页无行；预置了行的私密页更新后行仍在 |
| `attribution_matrix` | 挂了 schema 的根：在 FTS 无行的无日期候选 `notes/indexed-undated.md`、私密 `notes/private.md`、离面 `README.md`（预置行）、已有行的候选 `notes/has-row.md`（预置行）、不存在的 `notes/ghost.md`、终态行 `notes/archived-row.md`，依次调用三个归因写入点 | 三个写入点对每个路径都建行或累加：`private.md`、`ghost.md` 各被建出一行；`refresh_knowledge_freshness` 返回 5 条（跳过 `archived` 行） |

## 3. 实现（apply，提交 `f89a94e`）

### 3.1 改动内容（static）

只动三个后端文件与测试；不新增台账状态、表或 `knowledge_fts` 列，不改控制台 / 前端 / FTS 排除规则 / 一次性修复命令。

| 文件 | 改动 | 对应需求 |
|---|---|---|
| `backend/ai_flywheel/storage/db/knowledge_repo.py` | 新增共享助手 `_attribution_targets(conn, paths)`：先按主键分块查 `knowledge_card_metrics` 得到已有行的 `(freshness_tier, freshness_state)`；只有存在无行路径时才做一次 `SELECT doc_path FROM knowledge_fts` 取交集。`record_knowledge_surfaces`、`record_knowledge_usage` 跳过 `path not in rows and path not in indexed` 的路径；`refresh_knowledge_freshness` 保持跳过 `archived` / `superseded` 已有行，只续期「已有行」或「在 FTS」的路径，返回值不含被跳过的路径。已有行的 `INSERT ... ON CONFLICT DO UPDATE` 语句不变。 | 归因写入只为已进入全文索引的文档建立台账行 |
| `backend/ai_flywheel/adapters/knowledge_index.py` | 新增 `_is_sensitive_candidate_file(md)`（宽松解析 frontmatter + `is_sensitive_frontmatter`）；`_ledger_rows_for_missing_files` 换为 `_ledger_rows_off_the_candidate_surface(existing_map, current_files, sensitive_paths)`（`doc_path` 不在 `current_files` 或在 `sensitive_paths` 中的行）。全量重建读取非快照候选文件时收集 `sensitive_paths`，`_root_rebuild_usable` 为真时删除离面行与候选私密行；空根 / 全零字节且开关关闭时完全不删。增量分支对变化的可读候选文件若为私密页则加入 `ledger_drops`（不登记时效、不入 FTS），在 `update_knowledge_fts_incremental` 之后删行；增量从不删离面行或孤儿行。`_root_rebuild_usable` / `sync_fts_index` docstring 同步更新。 | 空知识根目录不覆盖既有知识索引；知识保鲜台账只为候选面上的非私密文档保留行 |
| `backend/ai_flywheel/adapters/knowledge_write.py` | `_write_document_transaction` 中 `if not is_sensitive_frontmatter(fm_parsed):` 的 `else` 分支调用 `delete_knowledge_card_metrics([rel])`。新建私密页没有行可删（原本就不登记）；已有文档更新为私密页时随写入删行，不论 `sync_fts` 两态；此后的回滚只恢复文件字节，不恢复该行。 | 写入后的索引同步与时效登记；P04 合批 D2 Postflight 与全批逆序 Preimage 回滚 |

### 3.2 用例（test）

新增 `tests/test_knowledge_ledger_surface.py`（14 个用例，624 行）。「基线」列是移除实现（三个后端文件退回 `65e64e2`、用例保持本提交）后的结果，即「移除实现 → 用例失败」的反证（数字见 §3.3）：

| 用例 | 钉住的行为 | 基线 |
|---|---|---|
| `test_full_rebuild_deletes_off_surface_orphan_and_private_rows_and_keeps_candidate_rows` | 全量重建删离面根文件（文件仍在）、排除段文件、候选私密页、文件不存在的孤儿行；保留活跃 / 无日期 / `archived` / `snapshot` 候选行；同步返回 2 | 失败 |
| `test_core_card_drops_off_surface_rows_after_the_full_rebuild` | 重建前核心卡列出离面 `README.md`，重建后不再列出、候选行仍在 | 失败 |
| `test_the_empty_root_guard_keeps_off_surface_rows_and_the_switch_lets_the_rebuild_clear_them` | 空根与全零字节守卫保留离面行；放行开关打开后清空 | 通过（对照：守卫行为不变） |
| `test_incremental_sync_keeps_off_surface_and_orphan_rows` | 增量不删离面行、不存在的行、已删候选行；下一次全量重建收敛为仅候选行 | 失败（尾部全量重建断言） |
| `test_incremental_sync_deletes_the_row_of_a_candidate_that_turned_private` | 候选页改为 `private_sensitive` 或 `contains_credentials: true` 后增量同步删行并移出 FTS；从一开始就私密的新页没有行 | 失败 |
| `test_a_private_page_that_turns_public_again_registers_from_its_dates_or_attribution` | 私密页改回非私密：有日期的由同步重新登记，无日期的在进入 FTS 后由归因建行 | 失败 |
| `test_full_rebuild_deletes_the_row_of_a_candidate_that_turned_private_and_deletes_nothing_else` | 新实例全量重建删掉刚变私密的候选行，其他候选行不变 | 失败 |
| `test_a_lenient_root_keeps_root_level_rows_and_a_later_schema_removes_them` | 无 schema 根下根级 `README.md` 是候选（行保留、计数累加）；schema 出现后下一次全量重建只留新候选行 | 失败 |
| `test_write_path_deletes_the_row_when_an_existing_document_turns_private` | 写入路径把已有文档更新为私密页后行不存在（`sync_fts` 两态），随后的同步不把它放进 FTS；同根其他行不变 | 失败 |
| `test_write_path_registers_no_row_for_a_new_private_page_and_removes_a_stale_one` | 新建私密页无行、不入 FTS；已有私密页带一行时更新后该行被删 | 失败 |
| `test_rollback_of_an_existing_document_does_not_restore_a_row_deleted_by_the_private_write` | 私密更新后回滚恢复 preimage 字节但不恢复行；下一次同步按日期重新登记 | 失败 |
| `test_record_knowledge_surfaces_creates_rows_only_for_indexed_documents` | `record_knowledge_surfaces`：在 FTS 无行（无日期候选）→ 建行；私密页、不存在路径 → 不建；已有行（离面、索引、`archived`）照常累加 | 失败 |
| `test_record_knowledge_usage_creates_rows_only_for_indexed_documents` | `record_knowledge_usage` 同上，含 `cited_paths` | 失败 |
| `test_refresh_knowledge_freshness_renews_only_indexed_or_existing_documents` | `refresh_knowledge_freshness`：在 FTS 无行 → 建行并续期；离面已有行与索引已有行 → 续期；`archived` 跳过；私密页、不存在路径不建行、不进返回列表 | 失败 |

改写与适配的既有用例：

| 用例 | 改动 | 原因 |
|---|---|---|
| `tests/test_knowledge_freshness_ledger.py::test_orphan_cleanup_keeps_rows_of_files_outside_the_candidate_surface` → `test_full_rebuild_drops_rows_off_the_candidate_surface` | 断言离面 `README.md` 与 `raw-原始素材/raw.md` 的行在全量重建后不存在（原断言保留行） | 旧用例钉住的是收敛前口径（只删文件不存在的孤儿行）；口径「台账面 = 候选面」与之相反 |
| `tests/test_cross_module_hygiene.py::test_knowledge_repo_methods_ignore_absolute_and_non_markdown_paths` | 新增 `_seed_index_row(rt, "lessons/ok.md")` | 用例通过 `record_knowledge_surfaces` / `record_knowledge_usage` 验证路径归一化，原先靠归因给未索引文档建行；按口径 B 先预置索引行 |
| `tests/test_cross_module_hygiene.py::test_record_outcome_normalizes_used_knowledge_paths_against_the_root` | 预置 `lessons/absolute-card.md`、`lessons/relative-card.md` 的索引行 | 同上，`record_outcome` 走归因写入 |
| `tests/test_passive_attribution_and_reminder.py::test_p05_passively_attributes_cited_cards_once` | 预置 `CARD` 的索引行 | 引用卡在真实流程里来自检索命中（必在索引中），测试原来省略了这一步 |
| `tests/test_passive_attribution_and_reminder.py::test_p05_does_not_double_count_explicit_outcome_paths` | 预置 `CARD` 的索引行 | 同上 |
| `tests/test_lean_dispatch_budget.py::test_fully_trimmed_knowledge_pointers_are_not_recorded_surfaced_or_deduped` | 桩掉 `search_knowledge_fts` 之后预置 `paths` 的索引行 | 用例桩掉检索返回 hits，真实流程中 hits 必来自 `knowledge_fts`；预置索引行使曝光登记走同一路径 |
| `tests/test_lean_dispatch_budget.py::test_partially_trimmed_knowledge_records_only_the_kept_pointers` | 同上 | 同上 |

### 3.3 反证（test）

- 把三个后端文件退回 `65e64e2`（用例保持 `f89a94e`），在 worktree 后端路径下运行 `pytest tests/test_knowledge_ledger_surface.py tests/test_knowledge_freshness_ledger.py -q`：**14 failed, 19 passed in 5.08s**。14 个失败 = 新增 13 个（除空根守卫对照外全部）+ 改写 1 个；通过的 19 个 = 空根守卫对照 + `test_knowledge_freshness_ledger.py` 其余 18 个原有用例。
- 同一基线下运行三个被适配的测试文件 `pytest tests/test_cross_module_hygiene.py tests/test_lean_dispatch_budget.py tests/test_passive_attribution_and_reminder.py -q`：**41 passed in 6.45s**（预置索引行在旧实现下同样成立：旧实现只是对已有行累加，断言语义不变）。
- 恢复实现（`f89a94e`）后上述两组全部通过。

### 3.4 相关套件与全量运行（test）

实现提交后第一次全量 `pytest tests -q`：4 failed, 1892 passed —— 失败的 4 个全是按口径 B 需要适配的既有用例（`test_lean_dispatch_budget.py` 2 个、`test_passive_attribution_and_reminder.py` 2 个，均假设归因会为未索引文档建行）。按上表预置索引行后重跑这两个文件 28 passed。最终树上的全量门禁见 §4.5。

## 4. 验证（verify）

### 4.1 修复后隔离回放（real）

同一回放脚本与场景（`replay.py`，8 个场景），`PYTHONPATH` 指向 worktree 的 `backend/`（运行前核对 `ai_flywheel.__file__` 指到 worktree）。与 §2 的改动前观察逐项对照：

| 场景 | 操作 | 修复后的观察 |
|---|---|---|
| `real_copy`（完整重建） | 同 §2：对副本用新实例执行 `sync_fts_index()` | 台账 977 → 969 行（`fresh` 908 → 900，`superseded` 25、`archived` 44 不变）；删除 8 条：根目录核心文件 7（`.wiki-schema.md` 与 6 个根级 Markdown）与 `raw-原始素材/` 下 1 篇；新增 0、既有行改动 0；`knowledge_fts` 1010 行不变；离面行 8 → 0；`fresh` 不在 FTS 8 → 0；私密页 12 篇仍为台账 0 行、FTS 0 行；文件不存在的行 0；FTS 无台账行 110、候选无台账行 154 不变；核心卡全文长度 6976 → 7180 字符 |
| `real_copy`（归因） | 先做完整重建，再对副本的 8 条离面路径与 12 篇私密页各调用三个归因写入点；再对一篇在 FTS 的无日期候选页调用 `record_knowledge_surfaces` | 离面与私密调用前后台账 969 → 969 行不变；`refresh_knowledge_freshness` 返回 0 条；离面路径与私密页的台账行都是 0；随后对在 FTS 的无日期候选页调用 → 970 行，新行 `fresh / surface_count 1 / helped 0 / cited 0 / evolving`、无日期 |
| `full_rebuild_off_surface` | 同 §2 | 重建前 5 行 `[README.md, notes/ghost.md, notes/live.md, notes/private.md, raw-原始素材/raw.md]` → 重建后只剩 `[notes/live.md]`（删 4 行，FTS 仅 `notes/live.md`）；核心卡重建前列出 `README.md`，重建后不再列出、仍列出 `notes/live.md` |
| `empty_root_guard` | 同 §2 | 空根：同步返回保留 1 行、FTS 与台账都不变（3 行）；恢复根后全量重建收敛为 `[notes/live.md]`；全零字节根：台账 3 行不变；空根 + 放行开关：FTS 0 行、台账 0 行 |
| `incremental` | 同 §2 | 增量：FTS 只剩 `notes/live.md`，台账 3 行 `[README.md, notes/gone.md, notes/live.md]` 全部保留；随后的全量重建收敛为 `[notes/live.md]` |
| `lenient_root_schema` | 同 §2 | 宽松根：3 篇进 FTS；带日期的 `lessons/dated.md` 由同步建行，`README.md` / `lessons/undated.md` 的既有行不变；归因给新无日期页 `lessons/fresh-undated.md` 建行（无日期）；schema 出现后：FTS 与台账都只剩 `[notes/active.md]` |
| `private_sync` | 同 §2 | `notes/secret.md` 改为私密后增量：其台账行不存在、FTS 只剩 `notes/keep.md`、`keep.md` 行不变；新建私密页无行；`secret.md` 改回后按日期重新得到 `fresh` 行；`keep.md` 改为私密后全量重建：台账只剩 `[notes/secret.md]`、`keep.md` 行不存在 |
| `private_write` | 同 §2 | `sync_fts=False` 与 `sync_fts=True` 两条：新建为普通页后都有行，更新为私密后行都不存在且随后不在 FTS；直接新建私密页无行；已带一行的私密页再更新后行被删 |
| `attribution_matrix` | 同 §2 | 三个写入点：`notes/indexed-undated.md`（在 FTS 无行）各建一行（surfaces 1 / usage helped 1 cited 1 / refresh 建行并续期）；`README.md`（离面已有行）照常累加 2 → refresh 续期；`notes/has-row.md` 照常累加 2 → refresh 续期；`notes/archived-row.md` 计数累加、refresh 跳过；`notes/private.md` 与 `notes/ghost.md` 始终无行、refresh 不返回；`refresh_knowledge_freshness` 返回 `[notes/indexed-undated.md, README.md, notes/has-row.md]` |

### 4.2 需求 ↔ 代码 ↔ 测试（static）

| 需求 / 场景 | 代码 | 用例 |
|---|---|---|
| **空知识根目录不覆盖既有知识索引**（MODIFIED，14 个场景） | | |
| 场景 1–4（空根 / 零字节重启保留索引并告警、告警进 stderr、根恢复后照常重建） | `knowledge_index.py` 守卫（未改） | `tests/test_knowledge_index_empty_root_guard.py` 同名 4 个用例 |
| 场景 5 放行开关打开时重建为空（含台账收敛） | `knowledge_index.py` `_root_rebuild_usable` + `_ledger_rows_off_the_candidate_surface` | `test_the_switch_lets_the_rebuild_empty_the_index`；`test_knowledge_ledger_surface.py::test_the_empty_root_guard_keeps_off_surface_rows_and_the_switch_lets_the_rebuild_clear_them`（开关段）；`test_the_switch_cleans_missing_rows_on_an_empty_root_rebuild` |
| 场景 6–10（首次运行空表、零字节放行、首次空表遇零字节、有一个非零字节、进程内增量不受影响） | 守卫（未改） | `test_knowledge_index_empty_root_guard.py` 对应 5 个用例 |
| 场景 11 空根守卫触发时台账不被清理 | `knowledge_index.py` 仅在 `_root_rebuild_usable` 为真时收敛 | `test_knowledge_freshness_ledger.py::test_an_empty_root_guard_keeps_the_ledger_untouched_and_the_next_real_rebuild_cleans_it`、`test_an_all_zero_byte_root_keeps_the_ledger_untouched`；`test_knowledge_ledger_surface.py::test_the_empty_root_guard_keeps_off_surface_rows_and_the_switch_lets_the_rebuild_clear_them`（守卫段） |
| 场景 12 空表遇空根重建但不清理台账 | 同上 | `test_an_empty_table_with_an_empty_root_rebuilds_without_cleaning_the_ledger` |
| 场景 13 真实重建把台账收敛到候选面并保留候选文件的行 | `_ledger_rows_off_the_candidate_surface` + 全量重建分支的 `sensitive_paths` | `test_knowledge_ledger_surface.py::test_full_rebuild_deletes_off_surface_orphan_and_private_rows_and_keeps_candidate_rows`、`test_full_rebuild_deletes_the_row_of_a_candidate_that_turned_private_and_deletes_nothing_else`；`test_knowledge_freshness_ledger.py::test_full_rebuild_drops_rows_off_the_candidate_surface`、`test_a_deleted_file_loses_its_ledger_row_on_the_next_full_sync_and_rebuilds_when_written_back` |
| 场景 14 进程内增量同步不清理孤儿台账行 | 增量分支只对私密变化文件删行 | `test_knowledge_ledger_surface.py::test_incremental_sync_keeps_off_surface_and_orphan_rows`；`test_knowledge_freshness_ledger.py::test_an_incremental_sync_removes_the_index_row_but_keeps_the_ledger_row` |
| **知识保鲜台账只为候选面上的非私密文档保留行**（ADDED，5 个场景） | | |
| 增量同步删除刚变为私密页的候选行 | `knowledge_index.py` 增量分支 `_is_sensitive_candidate_file` → `ledger_drops` | `test_incremental_sync_deletes_the_row_of_a_candidate_that_turned_private`；回放 `private_sync` |
| 新建或手工放入的私密页没有台账行 | 同步建行分支对私密页不登记（既有）+ 增量跳过 | `test_incremental_sync_deletes_the_row_of_a_candidate_that_turned_private`（`new-secret.md` 段）、`test_write_path_registers_no_row_for_a_new_private_page_and_removes_a_stale_one` |
| 私密页改回非私密后按日期重新登记 | 既有同步建行规则 + `_attribution_targets` | `test_a_private_page_that_turns_public_again_registers_from_its_dates_or_attribution`；回放 `private_sync` |
| 无 schema 的宽松根下根级文件仍是候选 | `_iter_candidate_files`（未改）+ `_ledger_rows_off_the_candidate_surface` 以 `current_files` 为准 | `test_a_lenient_root_keeps_root_level_rows_and_a_later_schema_removes_them`（前半）；回放 `lenient_root_schema` |
| schema 出现后根级文件的台账行在下一次全量重建被删除 | 同上 | `test_a_lenient_root_keeps_root_level_rows_and_a_later_schema_removes_them`（后半） |
| **归因写入只为已进入全文索引的文档建立台账行**（ADDED，4 个场景） | | |
| 在索引且无行的无日期候选页，三个归因写入点各自建行 | `knowledge_repo.py::_attribution_targets` 三处调用 | `test_record_knowledge_surfaces_creates_rows_only_for_indexed_documents`、`test_record_knowledge_usage_creates_rows_only_for_indexed_documents`、`test_refresh_knowledge_freshness_renews_only_indexed_or_existing_documents`；回放 `attribution_matrix`、`real_copy`（归因段） |
| 不在索引且无行的路径，三个写入点都不建行 | 同上 | 同上三个用例（`notes/private.md`、`notes/ghost.md`）；回放 `real_copy`（归因段） |
| 已有行的路径不论是否在索引都照常更新 | 同上（`rows` 命中即不跳过） | 同上三个用例（`README.md`、`notes/has-row.md`、`notes/archived-row.md`） |
| 台账收敛后核心卡不再列出台账外的离面路径 | `core/core_card.py`（未改，读台账） | `test_core_card_drops_off_surface_rows_after_the_full_rebuild`；回放 `full_rebuild_off_surface`、`real_copy` |
| **写入后的索引同步与时效登记**（MODIFIED，4 个场景） | | |
| 写入成功后登记时效 / 终态文档按共享映射登记 | `knowledge_write.py` 既有分支（未改） | `test_knowledge_freshness_ledger.py::test_write_initial_state_follows_the_shared_status_mapping` 等既有写入用例 |
| 把已有文档更新为私密凭据页时删除其台账行 | `knowledge_write.py` `else: delete_knowledge_card_metrics([rel])` | `test_write_path_deletes_the_row_when_an_existing_document_turns_private`；回放 `private_write` |
| 新建私密凭据页不登记台账行 | 同上 `else` 分支 | `test_write_path_registers_no_row_for_a_new_private_page_and_removes_a_stale_one`；回放 `private_write` |
| **P04 合批 D2 Postflight 与全批逆序 Preimage 回滚**（MODIFIED，4 个场景） | | |
| 场景 1–3（合批一次、逆序回滚、回滚新建文档删台账行） | 回滚逻辑（未改） | `test_knowledge_freshness_ledger.py::test_rollback_deletes_the_ledger_row_of_a_new_file`、`test_rollback_of_an_existing_file_keeps_its_ledger_row`、`test_rollback_keeps_the_ledger_row_when_the_new_file_is_not_deleted`、`test_a_ledger_cleanup_error_does_not_mask_the_rollback` 及既有合批 postflight 用例 |
| 场景 4 回滚把写入时变为私密页的已有文档恢复为 preimage 时不恢复台账行 | `knowledge_write.py` 删除发生在写入当次；`knowledge_write.py` 回滚只恢复字节 | `test_rollback_of_an_existing_document_does_not_restore_a_row_deleted_by_the_private_write` |

无核心卡独立规格，`core/core_card.py` 未改动，因此不产生核心卡规格增量。

### 4.3 完整性、一致性与卫生（static）

- 完整：8 个回放场景全部重跑并记录（§4.1）；新增用例覆盖「全量重建删离面行 / 空根守卫不删 / 增量不删 / 归因三分支 / 私密页同步与写入两路径 / 新私密页无行 / 宽松根根级文件仍是候选 / schema 出现后删行」，每个都有移除实现后失败的证据（§3.3）。
- 一致：三个后端文件的改动与两份增量规格逐条对应（§4.2）；`AGENTS.md` 的跨层清单无触发项（无新配置键、无新节点、无新写入目标、无新秘密形状、无新审批来源、无新公开产物类型；`AGENTS.md` / `README.md` / `docs/` 未见与「台账面 = 候选面」矛盾的表述，未改文档）。
- 卫生：变更目录 grep 个人路径、个人用户名、owner handle、PR 链接、仓库 URL 与现网事故数字均无命中；`verify_repo.py` 的 hygiene 检查覆盖全部被跟踪文件（§4.5）。回放与测试里的路径都是合成的最小知识根路径或运行库副本的相对路径。
- 边界：未触碰现役配置、运行库与知识根；未重启现役 `serve`；未跑真实批次；`frontend/tsconfig.tsbuildinfo` 在 `--frontend` 后被恢复。
- 非阻塞提示：归档时 `openspec archive` 会对 `proposal.md` 的 Why 段打印长度提示（超过 1000 字符），不影响校验与归档。

### 4.4 归档演练（在仓库外临时副本）

把 `openspec/` 整份复制到仓库外临时目录，在副本里运行 `openspec archive fix-knowledge-ledger-off-surface-rows --yes`：

```
Specs to update:
  control-plane-console: update
  knowledge-write-gate: update
Applying changes to openspec/specs/control-plane-console/spec.md:
  + 2 added
  ~ 1 modified
Applying changes to openspec/specs/knowledge-write-gate/spec.md:
  ~ 2 modified
Totals: + 2, ~ 3, - 0, → 0
Change 'fix-knowledge-ledger-off-surface-rows' archived as '2026-12-27-fix-knowledge-ledger-off-surface-rows'.
```

副本的基线校验 `openspec validate --all --strict`：`Totals: 19 passed, 0 failed (19 items)`。逐项核对合并后的基线：

- `control-plane-console`：「空知识根目录不覆盖既有知识索引」14 个场景；其中 1 个场景按新口径改写（原名「真实重建删除文件已不存在的孤儿行并保留文件仍在的行」→「真实重建把台账收敛到候选面并保留候选文件的行」），其余 13 个逐字保留；新增「知识保鲜台账只为候选面上的非私密文档保留行」（5 个场景）与「归因写入只为已进入全文索引的文档建立台账行」（4 个场景）。
- `knowledge-write-gate`：「写入后的索引同步与时效登记」2 → 4 个场景（原 2 个逐字保留 + 2 个新增）；「P04 合批 D2 Postflight 与全批逆序 Preimage 回滚」3 → 4 个场景（原 3 个逐字保留 + 1 个新增）。
- 未改动其他规格文件。

### 4.5 最终树上的门禁（test）

在提交 `b0dd51b` 的干净工作树上运行 `python scripts/verify_repo.py --frontend`（`PYTHONPATH=<worktree>/backend;<worktree>/tests`，`PYTHONDONTWRITEBYTECODE=1`；运行前核对 `ai_flywheel.__file__` 指到 worktree，`frontend/node_modules` 由 `npm ci` 安装、不入库）：

```
[PASS] guardrails: 132 positive control(s) / root guard(s) held
[PASS] hygiene: 697 file(s) clean
[PASS] openspec: - Validating... (scanned: 20 | hits: 0)
[PASS] pytest: 1896 passed in 350.48s (0:05:50)
[PASS] frontend: the frontend built (scanned: 1661 | hits: 0)
OK: 5 check(s) passed.
```

- `openspec validate --all --strict`：`Totals: 20 passed, 0 failed (20 items)`（基线 19 + 本变更 1）。
- 用例数：基线 1882 → 1896（+14 个新用例；改写的 1 个用例原地改名，适配的 7 个既有用例只加预置步骤，不增数量）。
- 记录本节的文档提交（只改 `evidence.md` 与 `tasks.md` 两个文件）之后在同一最终树上重跑门禁，结果一致。
