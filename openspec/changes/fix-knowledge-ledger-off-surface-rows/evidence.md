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
