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

## 4. 验证（verify：real / test / static）

### 4.1 修复后隔离回放（real：隔离沙箱，非现役服务；代码 `8d08bc2`）

回放脚本与 §2 相同。每个场景各用一套新的临时配置、临时 SQLite 库与临时知识根目录（在系统临时目录下，用完即删）；每一步是一个新进程，`PYTHONPATH` 指向本 worktree，`tree` 一栏为 `guard-zero-byte-knowledge-root`；`serve` 步骤起的是真实的 `flywheel serve` 进程（临时配置、独立端口，`/health` 返回 HTTP 200 后终止）。检索词为沙箱文档里的 `replay-unique-token-3`。

| 场景 | 步骤 | 重启 / 启动后 `knowledge_fts` | 空正文行数 | 检索 | 重启 / 启动 stderr |
|---|---|---|---|---|---|
| `zero`（无 schema，5 个文件截断为 0 字节） | seed → shape zero → restart → inspect | 5 行 | 0 | 命中 `lessons/doc-003.md` | 一条 WARNING：`every candidate document under the knowledge root is 0 bytes (candidate files: 5, with content: 0)`、`5 row(s)`、根路径、开关名 |
| `zero-schema`（挂了 schema，5 个页面截断为 0 字节） | seed --schema → shape zero → restart → inspect | 5 行 | 0 | 命中 `notes/doc-003.md` | 一条 WARNING（`candidate files: 5`、`5 row(s)`） |
| `zero-then-restore` | seed → zero → restart → inspect → restore → restart → inspect | 跳过时 5 行 / 恢复后 5 行 | 0 / 0 | 命中 / 命中 | 第一次一条 WARNING / 恢复后为空 |
| `zero-switch-on`（开关打开） | seed → zero → switch on → restart → inspect | 5 行（全部空正文） | 5 | 0 命中 | 空（放行，照常重建） |
| `rmtree`（根目录被删） | seed → shape rmtree → restart → inspect | 5 行 | 0 | 命中 | 一条 WARNING（`candidate files: 0`） |
| `clear`（根目录被清空） | seed → shape clear → restart → inspect | 5 行 | 0 | 命中 | 一条 WARNING（`candidate files: 0`） |
| `zero-serve`（真实 `flywheel serve`） | seed → zero → serve → inspect | 5 行 | 0 | 命中 | 启动 stderr 里 1 条 WARNING（`candidate files: 5, with content: 0`）；stdout 有 `AI Flywheel running at http://127.0.0.1:<端口>` 与 `/health` 200 |

所有场景 `failed_steps=0`，沙箱均已删除。与 §2 修复前对照：同一 0 字节形态从「无 schema：5 行空正文、0 命中、stderr 空；有 schema：0 行、0 命中、stderr 空」变为「原 5 行保留、检索仍命中、一条 WARNING」。

### 4.2 需求 ↔ 实现 ↔ 用例对照（static + test）

| 规格要求（MODIFIED Requirement `空知识根目录不覆盖既有知识索引`） | 实现 | 用例 / 回放 |
|---|---|---|
| 全量重建时在读取任何页面之前判定；只依据 `stat`，不读页面 | `knowledge_index.py:483-489`（stat 收集 `current_files`）、`:503-504`（`if not incremental:` 首行判定）、`:507` 才 `_search_documents()` | `test_the_guard_decides_on_stat_alone_without_reading_a_page` |
| 「空」＝没有候选文件，或候选文件全部为 0 字节 | `knowledge_index.py:363-365`（`st_size > 0` 的候选数为 0），`:369-376` 两种形态的告警措辞 | `test_a_restart_with_an_empty_root_keeps_the_index_and_warns`、`test_a_restart_with_zero_byte_files_keeps_the_index_and_warns`、`test_a_schema_governed_root_with_zero_byte_pages_keeps_the_index`；回放 `zero` / `zero-schema` / `rmtree` / `clear` |
| 表与台账逐行不变，返回保留的行数 | `knowledge_index.py:366-385`（`return kept` 在写 FTS 表、写台账与更新快照之前） | `_snapshot` 逐行相等断言；回放 `inspect` 的 `body_lengths` 仍为 68 |
| WARNING 含根路径、保留行数、候选文件数、放行办法；候选文件数能分清两种形态 | `knowledge_index.py:369-384`（`candidate files: 0` 对 `candidate files: N, with content: 0`） | `test_a_restart_with_zero_byte_files_keeps_the_index_and_warns`、子进程用例（两种形态）、回放 stderr |
| 跳过不留快照，根目录恢复后下一次同步照磁盘重建 | `knowledge_index.py:504-506` 的提前返回不经过 `:575` 的快照赋值 | 同进程再同步仍保留并再告警；`test_the_index_rebuilds_once_the_root_is_back[deleted/zero-byte]`；回放 `zero-then-restore` |
| 至少一个候选不是 0 字节，或表本来为空时，行为与没有防护时一致 | `knowledge_index.py:363-368`（`with_content` 或 `kept == 0` 时放行） | `test_a_root_mixing_zero_byte_and_non_empty_files_is_rebuilt_as_before`、`test_first_run_with_an_empty_table_and_zero_byte_files_is_unchanged`、`test_non_zero_byte_files_without_a_body_are_not_intercepted[whitespace-only/bom-only/frontmatter-only/undecodable]`、`test_a_rebuild_that_legitimately_empties_the_table_still_runs` |
| 开关 `knowledge_sink.allow_empty_root_rebuild` 复用，默认关闭 | `config.py:205`、`:788`（`EXPLAINED_KEYS` 未变）；`flywheel.yaml.example:197` | `test_the_switch_defaults_to_off_and_is_documented`、`test_config_explain_reports_the_switch`、两个开关用例；回放 `zero-switch-on` |
| 增量同步、`doctor`、写入链路、HTTP 路由、MCP、SQLite 结构、前端不动 | 代码改动只落在 `knowledge_index.py`（全量分支的判定与 docstring）、`config.py` 与 `flywheel.yaml.example` 的注释、测试文件与变更文档 | `test_an_incremental_sync_with_every_document_gone_is_unchanged`、`test_an_incremental_sync_with_every_file_truncated_is_unchanged`；`git diff --stat` |

场景覆盖（MODIFIED Requirement 的 10 个场景）：

| 场景 | 用例 / 回放 |
|---|---|
| 知识根工作树被删后重启保留索引并告警 | `test_a_restart_with_an_empty_root_keeps_the_index_and_warns[deleted/emptied]`、子进程 `[deleted]`；回放 `rmtree` / `clear` |
| 候选文件全部为零字节时重启保留索引并告警 | `test_a_restart_with_zero_byte_files_keeps_the_index_and_warns`、子进程 `[zero-byte]`、schema 用例；回放 `zero` / `zero-schema` |
| 告警出现在未配置日志的启动输出里 | 子进程 `[deleted/zero-byte]`；回放 `zero-serve` |
| 根目录恢复后照常重建 | `test_the_index_rebuilds_once_the_root_is_back[deleted/zero-byte]`；回放 `zero-then-restore` |
| 放行开关打开时照常重建为空 | `test_the_switch_lets_the_rebuild_empty_the_index` |
| 首次运行空表空目录 | `test_first_run_with_an_empty_table_and_an_empty_root_is_unchanged` |
| 零字节形态下放行开关打开时照常重建 | `test_the_switch_lets_the_rebuild_run_on_zero_byte_files`；回放 `zero-switch-on` |
| 首次运行空表遇到零字节文件 | `test_first_run_with_an_empty_table_and_zero_byte_files_is_unchanged` |
| 候选文件里只要有一个不是零字节时不受影响 | 混合形态用例、非 0 字节无正文用例（4 种）、`test_a_root_with_candidates_is_rebuilt_as_before`、`test_a_rebuild_that_legitimately_empties_the_table_still_runs` |
| 进程内增量同步不受影响 | 两个增量用例（全部删除 / 全部截断） |

### 4.3 Verify 三维度（static）

| 维度 | 结论 |
|---|---|
| Completeness | tasks 1–13 已勾（每项带证据），14–15 按约定留给维护者（合入、重启现役 `serve`、归档）；1 条 MODIFIED Requirement、10 个场景都有实现与用例；无未勾的实现/测试任务 |
| Correctness | 需求逐句对到代码与用例（§4.2）；反证去掉 0 字节判定后 5 项零字节用例失败（§3.3），说明用例真的钉住了新判定；证据等级如实：隔离回放标 real（隔离沙箱、非现役服务），门禁/套件/用例标 test，对照表与归档演练标 static；无 CRITICAL、无 WARNING |
| Coherence | 实现遵循 design 决策 1–7：单一守卫与单一告警、复用开关不新增配置键、增量路径原样、`doctor` 与前端不动；已知边界（非 0 字节无正文、增量截断、重复告警）写进 Non-Goals 与 Open Questions 并用用例钉住；代码风格与文件内既有写法一致（无 SUGGESTION 级问题） |

Verify 结论：无 CRITICAL / WARNING 级问题，可归档（归档为维护者决定）。

### 4.4 归档演练（static）

在仓库之外的临时副本里（只复制 `openspec/` 目录）运行 `openspec archive fix-guard-zero-byte-knowledge-root --yes`：

- 输出 `Applying changes to openspec/specs/control-plane-console/spec.md: ~ 1 modified`、`Totals: + 0, ~ 1, - 0, → 0`，变更目录移入 `openspec/changes/archive/`；
- 与基线逐行对比（忽略换行符）：只有 `空知识根目录不覆盖既有知识索引` 这一条 Requirement 变化；`空根目录重建放行开关` 与其余 Requirement 逐字未变（归档工具只在文件末尾补了一个空行，属副本内现象）；
- 该 Requirement 的场景 7 → 10：原有 6 个逐字保留，`根目录仍有候选文件时不受影响` 替换为 `候选文件里只要有一个不是零字节时不受影响`，新增 3 个零字节场景；
- 同一 spec 文件有增量的其他 4 个活跃变更目录（`feat-console-today-action-desk`、`fix-console-tabs-and-bundle`、`chore-experience-feedback-followups`、`chore-smart-approval-followups`）与 worktree 逐文件一致；
- 副本里 `openspec validate --all --strict` → `Totals: 21 passed, 0 failed (21 items)`；
- 临时副本用完即删；本 worktree 的基线 specs 未动。

### 4.5 全量门禁（test）

`python scripts/verify_repo.py`（verify 树，未改前端，未加 `--frontend`；pytest 行末耗时括注从略）：

```
[PASS] guardrails: 132 positive control(s) / root guard(s) held
[PASS] hygiene: 681 file(s) clean
[PASS] openspec: scanned: 22 | hits: 0
[PASS] pytest: 1863 passed in 374.75s
OK: 4 check(s) passed.
```

`openspec validate --all --strict` → `Totals: 22 passed, 0 failed (22 items)`。与 apply 树（§3.4）相比只多了变更文档的改动，用例数与文件数不变。
