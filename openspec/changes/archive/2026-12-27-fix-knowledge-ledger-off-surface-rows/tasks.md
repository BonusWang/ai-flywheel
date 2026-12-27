# Tasks: 知识台账：离面归因行与私密页存量行收敛（fix-knowledge-ledger-off-surface-rows）

## 阶段 0：提案与规范

- [x] 1. 创建 OpenSpec 变更 `fix-knowledge-ledger-off-surface-rows`（proposal / specs / design / tasks），`openspec validate fix-knowledge-ledger-off-surface-rows --strict` 与 `openspec validate --all --strict` 通过 【static】
  - 证据：见 evidence.md §3.1
- [x] 2. 修复前隔离回放：仓库外临时目录里，用运行库与知识根的副本以及合成的最小知识根，以被测代码树上的真实 `KnowledgeSinkAdapter` / `FlywheelDB` / `FlywheelRuntime` 重放完整重建、归因三写入点、收敛 / 守卫 / 增量 / 宽松根 / 私密切换 / 写入路径，记录改动前行为 【real】
  - 证据：evidence.md §2
- [x] 3. 记录改动前基线门禁的四项结果（含前端）与 pytest 数量 【test】
  - 证据：evidence.md §1

## 阶段 1：实现

- [x] 4. `backend/ai_flywheel/storage/db/knowledge_repo.py`：新增共享助手 `_attribution_targets(conn, paths)`（先按主键查已有台账行，对无行路径再查 `knowledge_fts`）；`record_knowledge_surfaces`、`record_knowledge_usage`、`refresh_knowledge_freshness` 三处都调用它：已有行照常更新，无行路径只有在 `knowledge_fts` 里才建行，其余静默跳过（`refresh_knowledge_freshness` 返回值不含它们） 【test】
  - 证据：evidence.md §3.1、§3.2
- [x] 5. `backend/ai_flywheel/adapters/knowledge_index.py`：新增 `_is_sensitive_candidate_file`；`_ledger_rows_for_missing_files` 换为 `_ledger_rows_off_the_candidate_surface(existing_map, current_files, sensitive_paths)`，全量重建分支在 `_root_rebuild_usable` 为真时删除不在 `current_files` 的行与候选私密页的行；增量分支对变化后的私密候选文件删除其台账行；更新 `sync_fts_index` docstring 【test】
  - 证据：evidence.md §3.1、§3.2
- [x] 6. `backend/ai_flywheel/adapters/knowledge_write.py`：`_write_document_transaction` 在 `is_sensitive_frontmatter(fm_parsed)` 为真时调用 `delete_knowledge_card_metrics([rel])`（原先是只不登记） 【test】
  - 证据：evidence.md §3.1、§3.2

## 阶段 2：测试

- [x] 7. 新增 `tests/test_knowledge_ledger_surface.py`：全量重建删离面行（文件仍在）/ 孤儿行 / 私密候选行并保留活跃候选行、核心卡不再列出离面路径；空根与全零字节守卫不删、开关打开照常收敛；增量不删离面 / 孤儿行；增量删刚变为私密的候选行、新建私密页无行、私密页改回后按日期重新登记；宽松根根级行保留与 schema 出现后删除；写入路径新建私密页无行、更新为私密页删行（`sync_fts` 两态）、更新后回滚不写回；三个归因写入点 × {在索引无行 → 建行；不在索引无行（离面 / 私密 / 不存在）→ 不建行；已有行（含离面、含终态）→ 照常累加或按既有规则跳过} 【test】
  - 证据：evidence.md §3.2、§3.3
- [x] 8. 改写既有用例：`tests/test_knowledge_freshness_ledger.py::test_orphan_cleanup_keeps_rows_of_files_outside_the_candidate_surface` 按新口径改写；依赖归因给无索引文档造行的既有用例按协调者口径（预置索引行）改写，逐条记入 evidence.md 【test】
  - 证据：evidence.md §3.2
- [x] 9. 反证：在未改动的实现（`git archive` 导出的基线后端）上跑新用例与改写用例，记录失败数；实现后全部通过 【test】
  - 证据：evidence.md §3.3
- [x] 10. 相关套件与全量门禁 `python scripts/verify_repo.py --frontend` 全绿，记录修复前后用例数 【test】
  - 证据：evidence.md §3.4

## 阶段 3：验证

- [x] 11. 修复后重跑隔离回放：副本完整重建（台账行数、逐行差异、FTS、核心卡）、归因对副本的离面路径与私密页调用后台账行数不变且对在 FTS 的无日期候选页调用后建行、以及全部合成场景 【real】
  - 证据：evidence.md §4.1
- [x] 12. 提交后树上的 `python scripts/verify_repo.py --frontend` 5/5 与 `openspec validate --all --strict` 通过，记录 pytest 与 openspec 数量 【test】
  - 证据：evidence.md §4.5
- [x] 13. Verify：逐条需求对到代码与测试、检查证据等级不虚标、公开仓卫生（无个人路径、无现网事故数字、无 owner handle / PR 链接） 【static】
  - 证据：evidence.md §4.2、§4.3
- [x] 14. 归档演练：仓库外临时副本里归档，确认基线只替换 `control-plane-console` 1 条与 `knowledge-write-gate` 2 条 Requirement、并新增 `control-plane-console` 2 条 Requirement，原有场景逐字保留（有意改写的除外） 【static】
  - 证据：evidence.md §4.4

## 阶段 4：落地（维护者）

- [x] 15. 合入 `main`（merge `cfa1426`，其树与分支头 `5f087a0` 相同），重启现役 `serve` 后核验收敛：新进程 `started_at 2026-12-27T23:53:00+08:00`，启动日志无 `knowledge_fts rebuild skipped`、无 WARNING；只读 census 台账 977 → 970、`fresh` 908 → 901（重启前一分钟旧进程的被动曝光为一张在 FTS 的无日期候选页建行 +1，全量重建删去 8 条离面行 −8），fresh 且不在 FTS 的行 8 → 0，8 条离面路径全部不在台账，FTS 1010 不变，私密行 0 【real】
  - 证据：维护者 2026-12-27 重启后只读查询（census 脚本与 8 条路径逐条核对）
- [x] 16. 归档变更并更新基线 specs；逐 Requirement 对账：`control-plane-console` 1 条 MODIFIED 精确应用、2 条 ADDED 进入基线，`knowledge-write-gate` 2 条 MODIFIED 精确应用，其余基线行未丢失；`openspec validate --all --strict` 通过 【static】
  - 证据：维护者归档后用对账脚本比对归档前基线、delta 与归档后基线，`knowledge-write-gate`：脚本输出 `ALL MODIFIED REQUIREMENTS APPLIED EXACTLY`。`control-plane-console`：2 条 ADDED 脚本报精确应用；1 条 MODIFIED 脚本报不一致，逐行 diff 确认唯一差异是 delta 文件块末尾的分节标题 `## ADDED Requirements` 与其前一个空行，需求正文逐行一致（场景 14 → 14）
