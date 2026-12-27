# 验证证据：fix-guard-zero-byte-knowledge-root

> 证据分级：**test**（自动测试 / openspec / 仓库门禁）、**static**（代码与规范核对）、**real**（隔离沙箱里的真实进程，不是现役服务）。
> 本轮约束：不触碰现役配置、运行库与挂载知识库，不重启现役 `serve`，不触发真实批次。所有回放都在仓库之外的临时目录里进行，各用一套临时配置、临时 SQLite 库与临时知识根目录；现役生效证据由维护者合入后补做。

## 1. 改动前基线（test：仓库门禁，HEAD `4933527`）

`python scripts/verify_repo.py`（未改前端，未加 `--frontend`），在改动前的干净工作树上运行（pytest 行末的 `(h:mm:ss)` 括注从略）：

```
[PASS] guardrails: 132 positive control(s) / root guard(s) held
[PASS] hygiene: 675 file(s) clean
[PASS] openspec: scanned: 21 | hits: 0
[PASS] pytest: 1851 passed in 531.31s
OK: 4 check(s) passed.
```

运行前 import 核对：`ai_flywheel.__file__` 指向本 worktree 的 `backend/ai_flywheel/__init__.py`（环境变量 `PYTHONPATH=<worktree>/backend;<worktree>/tests`）。pytest 探针：带 `PYTHONPATH` 与去掉它各跑一次，pytest 进程内的 `ai_flywheel.__file__` 均指向本 worktree（`tests/conftest.py` 自行插入本树的 `backend`），`tests/test_knowledge_index_empty_root_guard.py` 在改动前为 12 passed。

## 2. 修复前隔离回放（real：隔离沙箱，真实进程）

回放脚本在仓库之外的临时目录里建独立沙箱：自己的 `flywheel.yaml`（`server.data_dir=./data`、`knowledge_sink.root=./kb`，调度与飞书监听关闭）、自己的 SQLite 库与自己的知识根目录。每一步各起一个新进程，`PYTHONPATH` 指向被测代码树：

1. `seed`：写入 5 篇文档，执行 `FlywheelRuntime.create(config_path=..., process_role="serve")`，启动同步在其构造函数里运行；
2. `shape`：把候选文件全部截断为 0 字节（文件仍在）；
3. `restart`：再次执行 `FlywheelRuntime.create(config_path=..., process_role="serve")`——与 `flywheel serve` 在 uvicorn 接管前执行的启动路径相同；stderr 单独捕获；
4. `inspect`：以 `skip_fts_sync=True` 起一个不做同步的进程，读回表与检索结果。

| 根目录形态（改动前代码） | 重启后 `knowledge_fts` 行数 | 空正文行数 | `LENGTH(body)` | 检索 `replay-unique-token-3` | 重启 stderr |
|---|---|---|---|---|---|
| `zero`：5 个文件仍在、全部截断为 0 字节，无 schema | 5 | 5 | `[0, 0, 0, 0, 0]` | 0 命中 | 空 |
| `zero` + 挂了 schema：5 个页面全部截断为 0 字节 | 0 | 0 | `[]` | 0 命中 | 空 |

- 无 schema 时，候选文件数大于 0，现有防护不介入：宽松解析把每个 0 字节文件索引成一行空正文，检索失效，没有任何日志。
- 挂了 schema 时，这些页面全部解析失败，表被重建为 0 行，检索同样失效，没有任何日志。
- 每个沙箱用完即删除；现役服务、运行库与真实知识根目录未触碰。

## 3. 实现与测试（apply：test / static）

### 3.1 改动内容

- `backend/ai_flywheel/adapters/knowledge_index.py`：`_kept_rows_for_an_empty_root(current_files)` 改为接收同步已经 stat 过的 `current_files`，用其中现成的 `st_size` 数带内容的候选文件（`st_size > 0`）；带内容的候选文件数为 0 即判定为「空」，同时涵盖「没有候选文件」与「候选文件全部为 0 字节」两种形态。开关关闭且 `count_knowledge_fts() > 0` 时跳过全量重建、返回保留的行数，不写 FTS 表、不写保鲜台账、不留快照；WARNING 仍是模块记录器上的一条，以 `knowledge_fts rebuild skipped` 开头，含根路径、`N row(s)`、候选文件数（`candidate files: 0` 或 `candidate files: N, with content: 0`）与开关名。增量分支与 `sync_fts_index` 的其余逻辑未动（只更新了它的 docstring 说明）。
- `backend/ai_flywheel/config.py`、`flywheel.yaml.example`：只改 `knowledge_sink.allow_empty_root_rebuild` 的注释；键名、默认值、`EXPLAINED_KEYS` 未动，没有新增配置键。
- `tests/test_knowledge_index_empty_root_guard.py`：模块 docstring 改写；原先钉住旧边界的 `test_the_guard_keys_on_candidate_files_not_on_what_they_yield` 改写为 `test_a_restart_with_zero_byte_files_keeps_the_index_and_warns`；子进程 stderr 用例与「内容写回后重建」用例参数化覆盖「目录被删」与「文件全为 0 字节」；新增放行开关（0 字节）、首次运行（0 字节）、混合形态、挂了 schema 的 0 字节、只看 stat、非 0 字节但没有正文（四种内容）、增量截断等用例。用例项数 12 → 24。

### 3.2 用例表（`tests/test_knowledge_index_empty_root_guard.py`，24 项）

| 用例 | 钉住的行为 |
|---|---|
| `test_a_restart_with_an_empty_root_keeps_the_index_and_warns[deleted/emptied]` | 原有：候选为 0、表非空 → 新运行时启动同步保留表与台账逐行不变、返回保留行数、一条含 `candidate files: 0` 的 WARNING、同进程再同步仍保留并再告警 |
| `test_a_restart_with_zero_byte_files_keeps_the_index_and_warns` | 0 字节形态：新运行时启动同步保留表与台账逐行不变、检索仍命中、恰好一条 WARNING（开头、根路径、`3 row(s)`、`candidate files: 3`、`with content: 0`、开关名）、同进程再同步仍保留并再告警 |
| `test_the_warning_reaches_the_startup_output_without_any_logging_setup[deleted/zero-byte]` | 无日志配置的子进程里，两种形态的 WARNING 都出现在 stderr，表行数不变 |
| `test_the_index_rebuilds_once_the_root_is_back[deleted/zero-byte]` | 两种形态下跳过后检索仍命中；内容写回后再次同步从磁盘重建，检索恢复，无 WARNING |
| `test_the_switch_lets_the_rebuild_empty_the_index` | 原有：目录被删 + 开关打开 → 照常重建为空表 |
| `test_the_switch_lets_the_rebuild_run_on_zero_byte_files` | 0 字节 + 开关打开 → 照常重建（无 schema 时 N 个空正文行，返回 N），无 WARNING；带开关启动的进程同样 |
| `test_first_run_with_an_empty_table_and_an_empty_root_is_unchanged` | 原有：空表 + 空目录 → 照常重建，无 WARNING；正向对照：放入文档后同一运行时能索引 |
| `test_first_run_with_an_empty_table_and_zero_byte_files_is_unchanged` | 空表 + 全部 0 字节 → 照常重建（`rebuild_knowledge_fts` 收到 2 篇），无 WARNING；正向对照：写入内容后能索引 |
| `test_a_root_with_candidates_is_rebuilt_as_before` | 原有：候选里有带内容的文件 → 照常重建 |
| `test_a_root_mixing_zero_byte_and_non_empty_files_is_rebuilt_as_before` | 混合形态（1 篇带内容 + 2 篇 0 字节）→ 照常重建，0 字节文件成为空正文行，无 WARNING |
| `test_a_rebuild_that_legitimately_empties_the_table_still_runs` | 原有：候选全为归档文档 → 重建结果为空表照常执行，无 WARNING |
| `test_a_schema_governed_root_with_zero_byte_pages_keeps_the_index` | 挂了最小 `.wiki-schema.md` 的根目录，页面全为 0 字节 → 保留表与台账逐行不变、检索仍命中、一条含 `candidate files: 2` 的 WARNING（无防护时这会被重建为 0 行） |
| `test_the_guard_decides_on_stat_alone_without_reading_a_page` | 守卫命中时 `_build_search_doc` 一次都没有被调用（判定只看 stat）；正向对照：内容写回后同步会读页面 |
| `test_non_zero_byte_files_without_a_body_are_not_intercepted[whitespace-only/bom-only/frontmatter-only/undecodable]` | 已知边界：非 0 字节但没有正文的文件不触发守卫，照常重建，无 WARNING |
| `test_an_incremental_sync_with_every_document_gone_is_unchanged` | 原有：进程内增量同步把文档全部删掉 → 不拦 |
| `test_an_incremental_sync_with_every_file_truncated_is_unchanged` | 已知边界：进程内增量同步把文件全部截断为 0 字节 → 不拦，行变成空正文，无 WARNING |
| `test_the_switch_defaults_to_off_and_is_documented` / `test_config_explain_reports_the_switch` | 原有：开关默认关闭、在 `EXPLAINED_KEYS` 与示例配置中、`config explain` 能报出来源 |

### 3.3 反证（test）

把 `_kept_rows_for_an_empty_root` 的判定临时改回改动前的「候选文件数大于 0 即不拦」（`if current_files or allow: return None`），用最终版用例集跑：

```
FAILED tests/test_knowledge_index_empty_root_guard.py::test_a_restart_with_zero_byte_files_keeps_the_index_and_warns
FAILED tests/test_knowledge_index_empty_root_guard.py::test_the_warning_reaches_the_startup_output_without_any_logging_setup[zero-byte]
FAILED tests/test_knowledge_index_empty_root_guard.py::test_the_index_rebuilds_once_the_root_is_back[zero-byte]
FAILED tests/test_knowledge_index_empty_root_guard.py::test_a_schema_governed_root_with_zero_byte_pages_keeps_the_index
FAILED tests/test_knowledge_index_empty_root_guard.py::test_the_guard_decides_on_stat_alone_without_reading_a_page
5 failed, 19 passed
```

恢复判定后同一用例集 `24 passed`。失败的 5 项正是钉住新判定的用例；其余通过项里，原有 11 项和新增的 8 项（开关打开、空表首次运行、混合形态、非 0 字节无正文四种、增量截断）钉的是「不拦」的一侧，两种判定下都应通过。

### 3.4 相关套件与全量门禁（test）

- 触及 `sync_fts_index` / `allow_empty_root_rebuild` / `knowledge_index` 的 10 个内核测试文件一起跑：`173 passed in 30.66s`。
- 全量门禁 `python scripts/verify_repo.py`（apply 树，未改前端，未加 `--frontend`；pytest 行末耗时括注从略）：

```
[PASS] guardrails: 132 positive control(s) / root guard(s) held
[PASS] hygiene: 681 file(s) clean
[PASS] openspec: scanned: 22 | hits: 0
[PASS] pytest: 1863 passed in 400.44s
OK: 4 check(s) passed.
```

与基线相比：hygiene 文件数 675 → 681（新增变更目录 6 个文件），openspec 条目 21 → 22（新增本变更），pytest 1851 → 1863（+12 = 24 项新用例集 − 原 12 项）。
