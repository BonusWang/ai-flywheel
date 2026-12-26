# 验证证据：fix-guard-empty-knowledge-root

> 证据分级：**test**（自动测试 / openspec / 仓库门禁）、**static**（代码与规范核对）、**real**（隔离沙箱里的真实进程，不是现役服务）。
> 本轮约束：不触碰现役配置、运行库与挂载知识库，不重启现役 `serve`，不触发真实批次。所有回放都在临时配置、临时 SQLite 库与临时根目录下进行；现役生效证据由维护者合入后补做。

## 1. 改动前基线（test：仓库门禁，HEAD `ffb080d`）

`python scripts/verify_repo.py`（未改前端，未加 `--frontend`）：

```
[PASS] guardrails: 132 positive control(s) / root guard(s) held
[PASS] hygiene: 629 file(s) clean
[PASS] openspec: scanned: 19 | hits: 0
[PASS] pytest: 1839 passed in 466.76s (0:07:46)
OK: 4 check(s) passed.
```

运行前 import 核对：`ai_flywheel.__file__` 指向本 worktree 的 `backend/ai_flywheel/__init__.py`（环境变量 `PYTHONPATH=<worktree>/backend;<worktree>/tests`）。另在去掉 `PYTHONPATH` 后以 pytest 探针核对一次：pytest 自身通过 `tests/conftest.py` 仍解析到本 worktree 的 `backend`。

## 2. 修复前隔离回放（real：隔离沙箱，真实进程）

回放脚本在临时目录建独立 `flywheel.yaml`（`server.data_dir=./data`、`knowledge_sink.root=./kb`），两步各起一个新进程：

1. `seed`：写入 5 篇文档，建运行时并 `sync_fts_index()`；
2. `restart`：按给定形态清空根目录，再执行 `FlywheelRuntime.create(config_path=..., process_role="serve")`——与 `flywheel serve` 在 uvicorn 接管前执行的启动路径相同，启动同步在其构造函数里运行；stderr 单独捕获。

| 根目录形态 | 重启后 `knowledge_fts` 行数 | 空正文行数 | 抽样 `LENGTH(body)` | 检索 `replay-unique-token-3` | 重启 stderr |
|---|---|---|---|---|---|
| `rmtree`（根目录被整个删除） | 0 | 0 | — | 0 命中 | 空 |
| `clear`（根目录保留、内容清空） | 0 | 0 | — | 0 命中 | 空 |
| `zero`（5 个文件仍在、内容写为空，无 schema） | 5 | 5 | 0 | 0 命中 | 空 |

- 前两种即「知识根工作树被删、目录为空」的形态：既有 5 行索引被清空，检索失效，且没有任何日志。
- 第三种是任务边界之外的形态：候选文件数大于 0，宽松解析把空文件索引成空正文行，检索同样失效——与事故记录里「空内容记录 + 检索失效」的描述吻合；本次变更不改变这一形态（见 design.md Open Questions）。

## 3. 实现与单测（test / static）

实现（任务 3–5）：

- `backend/ai_flywheel/config.py`：`KnowledgeSinkConfig.allow_empty_root_rebuild: bool = False`；`EXPLAINED_KEYS` 登记 `knowledge_sink.allow_empty_root_rebuild`。
- `flywheel.yaml.example`：`knowledge_sink` 下补 `allow_empty_root_rebuild: false` 与注释。
- `backend/ai_flywheel/adapters/knowledge_index.py`：新增 `KnowledgeIndexMixin._kept_rows_for_an_empty_root(candidate_count)`，在 `_sync_fts_index` 的 `if not incremental:` 分支开头调用：候选文件数为 0、开关未打开且 `count_knowledge_fts() > 0` 时返回保留行数、记录 WARNING（根路径、保留行数、放行办法）并跳过重建（不写 FTS 表、不写保鲜台账、不更新进程内快照）；其余路径（候选数 > 0、空表、增量）未改动。

新增 `tests/test_knowledge_index_empty_root_guard.py`（12 个用例，全部使用 pytest 临时目录与临时 SQLite 库）：

| 用例 | 覆盖 |
|---|---|
| `test_a_restart_with_an_empty_root_keeps_the_index_and_warns[deleted/emptied]` | 根目录被删 / 被清空后新运行时启动同步：表仍 3 行、`knowledge_fts` 与 `knowledge_card_metrics` 逐行不变、检索命中、恰好一条 WARNING 且含根路径 / `3 row(s)` / 开关名 |
| `test_the_warning_reaches_the_startup_output_without_any_logging_setup` | 无任何日志配置的子进程里启动同步，WARNING 出现在 stderr，表行数仍为 3 |
| `test_the_index_rebuilds_once_the_root_is_back` | 根目录恢复后下一次同步按磁盘现状重建（2 篇），无 WARNING |
| `test_the_switch_lets_the_rebuild_empty_the_index` | 开关打开后同一场景照常重建为空表，无 WARNING |
| `test_first_run_with_an_empty_table_and_an_empty_root_is_unchanged` | 空表 + 空目录：仍调用 `rebuild_knowledge_fts([])`、返回 0、无 WARNING；随后写入文档即索引（正对照） |
| `test_a_root_with_candidates_is_rebuilt_as_before` | 候选数 > 0：照常全量重建为磁盘上的新集合，无 WARNING |
| `test_a_rebuild_that_legitimately_empties_the_table_still_runs` | 候选数 > 0 但全部为 retired 状态：照常重建为空表，无 WARNING |
| `test_the_guard_keys_on_candidate_files_not_on_what_they_yield` | 已知边界：文件在但正文为空 → 仍按原行为重建为空正文行，无 WARNING |
| `test_an_incremental_sync_with_every_document_gone_is_unchanged` | 已知边界：同进程增量同步删除全部文档仍照常清空，无 WARNING |
| `test_the_switch_defaults_to_off_and_is_documented` | 默认 `False`、`EXPLAINED_KEYS` 含该键、示例配置为 `false` |
| `test_config_explain_reports_the_switch` | `flywheel config explain --json` 报告 `(False, "default")` → 写 yaml 为 true 后 `(True, "yaml")` |

去掉守卫的失败验证（红）：把 `_sync_fts_index` 里调用守卫的一行临时改为 `kept = None` 后重跑该文件 → `4 failed, 8 passed`（4 个覆盖守卫的用例失败：保留行数断言 `0 == 2`、WARNING 缺失），恢复该行后 `12 passed`。

定向套件（`tests/test_knowledge_index_empty_root_guard.py`、`test_config_explain_and_cleanup.py`、`test_arch_invariants.py`、`test_preflight_cache_and_llm_perf.py`、`test_lean_knowledge_scope.py`、`test_preflight_retrieval_gate.py`、`test_runtime_config_and_time.py`、`test_wiki_controlplane_fixes.py`、`test_pipeline_stage_boundaries.py`、`tests/plugins/test_wiki_gate_and_metrics.py`）：`237 passed in 49.73s`。

## 4. 修复后隔离回放（real：隔离沙箱，真实进程）

同一回放脚本（`seed` 5 篇 → 清空根目录 → 新进程 `FlywheelRuntime.create(config_path=..., process_role="serve")`，即 `flywheel serve` 启动同步路径）：

| 根目录形态 | 重启后 `knowledge_fts` 行数 | 空正文行数 | 检索 `replay-unique-token-3` | 重启 stderr |
|---|---|---|---|---|
| `rmtree`（守卫默认开） | 5 | 0 | 1 命中（`lessons/doc-003.md`） | 1 条 WARNING：含根路径、`5 row(s)`、`knowledge_sink.allow_empty_root_rebuild: true` 放行提示 |
| `clear`（守卫默认开） | 5 | 0 | 1 命中 | 同上 |
| `rmtree` + 配置 `allow_empty_root_rebuild: true` | 0 | 0 | 0 命中 | 空 |
| `zero`（文件在、正文为空） | 5 | 5 | 0 命中 | 空（已知边界，未变） |

真实 `serve` 进程（临时配置、临时库、临时根目录、空闲端口，独立于现役 8765）：

- 启动命令：`python -m ai_flywheel.cli --config <临时>/flywheel.yaml serve --host 127.0.0.1 --port <空闲端口>`；`GET /health` 返回 200 后终止进程。
- stdout：`AI Flywheel running at http://127.0.0.1:<port> ...` 与 `GET /health 200 OK`。
- stderr 首行即 WARNING：`knowledge_fts rebuild skipped: the knowledge root holds no candidate document while the index still has 5 row(s); the index is kept as it is (root: <临时>/kb). Restore the knowledge root and sync again, or set knowledge_sink.allow_empty_root_rebuild: true to rebuild from an empty root.`（位于 uvicorn 的 `Started server process` 之前，出现 1 次）。
- 进程结束后读回临时库：`rows=5 empty_body_rows=0`，检索 `replay-unique-token-3` 命中 `lessons/doc-003.md`。
- 临时目录已删除；现役服务与 `data/flywheel.db` 未触碰。

## 5. 修复后门禁（test：仓库门禁，工作区改动 + 新测试）

`python scripts/verify_repo.py`（未改前端，未加 `--frontend`；运行前 import 核对指向本 worktree）：

```
[PASS] guardrails: 132 positive control(s) / root guard(s) held
[PASS] hygiene: 636 file(s) clean
[PASS] openspec: scanned: 20 | hits: 0
[PASS] pytest: 1851 passed in 357.74s (0:05:57)
OK: 4 check(s) passed.
```

pytest 数量：基线 1839 → 修复后 1851（+12，即新增用例文件）；openspec 扫描项 19 → 20（新增本变更）；hygiene 文件 629 → 636。
