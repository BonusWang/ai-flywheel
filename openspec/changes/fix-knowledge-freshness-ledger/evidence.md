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

待填。

## 4. 验证（verify：real / test / static）

待填。
