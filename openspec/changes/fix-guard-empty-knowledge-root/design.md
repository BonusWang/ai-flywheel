# Design: 空知识根目录不覆盖既有知识索引

## Context

`KnowledgeSinkAdapter.sync_fts_index()`（`backend/ai_flywheel/adapters/knowledge_index.py`）在一次进程内首次同步、Wiki schema 签名变化或 `count_knowledge_fts()` 与上次快照对不上时走全量重建：读完全部候选页面后调用 `db.rebuild_knowledge_fts(fts_docs)`，后者先 `DELETE FROM knowledge_fts` 再写入本次结果。`FlywheelRuntime.__init__`（`skip_fts_sync=False` 时，含 `serve` 启动）与 `update_runtime_config` 都会调用它。

`adapter.root` 属性带 `mkdir(parents=True, exist_ok=True)`，所以根目录被删后访问 `root` 会得到一个新的空目录；`_load_schema()` 在 `.wiki-schema.md` 不存在时返回 `None`，`_iter_candidate_files()` 于是走宽松模式扫描空目录，得到 0 篇候选，全量重建把整表清空。修复前的隔离回放（临时配置、临时库、临时目录，真实进程走 `FlywheelRuntime.create(..., process_role="serve")`）确认：先索引 5 篇，再删掉或清空根目录并重启，表为 0 行、检索 0 命中、进程 stderr 为空。

## Goals / Non-Goals

**Goals:**
- 根目录一个候选文件都没有、而索引表里还有行时，全量重建不执行，原表与保鲜台账逐行保留，`serve` 启动输出里有一条能定位问题的 WARNING。
- 提供显式放行开关，默认关闭；打开后行为回到变更前。
- 表本来为空、根目录仍有候选文件、进程内增量同步三种情形行为不变。

**Non-Goals:**
- 不覆盖「根目录仍有候选文件但重建结果为空/空正文」的情形（例如零字节文件且没有 schema）：按任务边界，候选数大于 0 时行为与变更前完全一致。修复前回放 `empty=zero`（保留 5 个文件、内容清空、无 schema）得到 5 行空正文、检索 0 命中、无告警——与事故记录里「空内容记录 + 检索失效」的描述吻合；若现网事故属于这一形态，本变更的防护不会触发，需要在后续变更里决定是否放宽触发条件（见 Open Questions）。
- 不改增量同步路径，不改 `doctor`，不改写入链路与审批，不改 HTTP 路由、MCP 工具、SQLite 结构或前端。

## Decisions

### 1. 防护放在全量重建分支，条件取「候选文件数」

- **采用**：`_sync_fts_index` 已经为两条路径都做过一次只 stat 不读内容的扫描（`current_files`）。全量重建分支在读取任何页面之前判断：`current_files` 为空、且 `knowledge_sink.allow_empty_root_rebuild` 为假、且 `db.count_knowledge_fts() > 0` 时，记录 WARNING 并直接返回现有行数，不调用 `rebuild_knowledge_fts`、不写快照、不动台账。
- **备选 A：按重建结果判断**（读完页面后，有效文档为 0 且表非空则保留）。拒绝作为本轮实现：它会改变「候选数大于 0」时的行为（任务明确要求保持不变），且要把整批页面读一遍才发现问题；留作 Open Questions 的后续候选。
- **备选 B：只在 `FlywheelRuntime.__init__` 的启动同步处检查**。拒绝：`update_runtime_config`、P04 之后和 P04 写入路径上的 `sync_fts_index()` 同样可能走全量重建；放在 `_sync_fts_index` 的全量重建分支可覆盖全部入口，也与调用方无关。
- **开销**：正常路径（候选数大于 0）只多一次 `len(current_files)` 判断，没有额外 IO、没有额外查询；只有全量重建且候选为 0 时才查一次 `count_knowledge_fts()`。

### 2. 跳过时不留快照，下一次同步重新评估

跳过时 `_fts_snapshot` 与 `_fts_schema_sig` 都保持原样（进程首次同步时仍为 `None`），`knowledge_card_metrics` 台账不写。下一次同步因此仍会重新判断是否全量重建：根目录还没恢复就再次跳过并再次告警；根目录恢复后候选数大于 0，照常重建，索引回到磁盘内容。返回值为保留的行数（`sync_fts_index` 的契约是「表里现在有多少篇」）。

**备选**：把快照写成空映射。拒绝：快照的含义是「上次同步留下的结果」，写一个与实际表不符的快照会让下一次的增量判断失真，且没有收益。

### 3. 告警用 WARNING 日志而不是让启动失败

- **采用**：模块记录器 `ai_flywheel.adapters.knowledge_index` 上 `logger.warning(...)`，内容包含根路径、保留的行数、放行办法（恢复根目录，或把 `knowledge_sink.allow_empty_root_rebuild` 设为 `true`）。仓库不配置根记录器，uvicorn 的默认日志配置也不动根记录器（`disable_existing_loggers: False`），因此这条 WARNING 由 Python logging 的 `lastResort` 处理器直接写到 stderr，出现在 `serve` 的启动输出里，无需任何日志配置。
- **备选 A：抛异常让启动失败**。拒绝：12-25 的门禁修复失败关闭，是因为那条路径要写知识库（写坏比不写更糟）；这里是派生索引，保留旧表让检索继续可用、同时告警，比让服务起不来更符合现网痛点。启动失败还会挡住调度与监听线程。
- **备选 B：写审计事件**。拒绝：要为它新增事件类型与文案，扩大跨层范围；任务要求的最小可观测面是启动日志里的 WARNING。
- **备选 C：打开开关时也补一条日志**。拒绝：开关打开就是变更前的既有路径，保持「照常重建」不变。

### 4. 放行开关 `knowledge_sink.allow_empty_root_rebuild`

- `KnowledgeSinkConfig.allow_empty_root_rebuild: bool = False`；登记进 `EXPLAINED_KEYS`（`flywheel config explain`），并写入 `flywheel.yaml.example`（`test_config_example_covers_every_config_leaf` 强制双向对齐）。不新增环境变量覆盖：放行是一次显式的人工决定，改 `flywheel.yaml` 后重启，或在配置更新触发的同步前写入即可。
- **备选**：`flywheel serve` 的一次性命令行开关。拒绝：任务指定放在配置 `knowledge_sink` 下。

### 5. 不在 `doctor` 加检查

`core/doctor.py` 的模块契约是只读体检：不创建目录、不打开数据库、不保存配置；`onboarding-cli` 基线还固定了七组检查。「索引有行但根目录无文档」必须读 `knowledge_fts` 的行数，加进去会打破「不打开数据库」的契约并改动检查组数，也会改变现有 `knowledge_sink` 检查在空根目录时的语义。因此不加；启动日志的 WARNING 承担发现职责。

### 6. 增量路径保持原样（已知边界）

进程内同步走了增量路径时（没有 schema 的知识库，根目录文档被全部删除而 schema 签名不变），本次不介入：这是任务给定的边界，spec 用一个场景把现状钉住，避免它悄悄变化。挂了 schema 的 Wiki 在根目录被删时 schema 签名随 `.wiki-schema.md` 一起变化，会进入全量重建分支，被本防护接住——正是现网事故的配置形态。

### 7. 验证方式与证据等级

- **test**：新增 `tests/test_knowledge_index_empty_root_guard.py`，覆盖：根目录被删/被清空后重启保留表与台账且内容逐行不变、WARNING 内容、无日志配置的新进程 stderr 里可见该 WARNING、根目录恢复后重建、放行开关打开后重建为空、首次运行空表空目录、候选数大于 0 时的边界（含「文件在但全为空正文」这条已知边界）、进程内增量同步不受影响、配置默认值 / 示例配置 / `config explain` 报告。
- **test**：既有 FTS 同步与配置套件（`tests/test_preflight_cache_and_llm_perf.py`、`tests/test_config_explain_and_cleanup.py`、`tests/test_arch_invariants.py` 等）与 `python scripts/verify_repo.py`、`openspec validate --all --strict` 全绿；基线（改动前 HEAD）1839 passed。
- **real（隔离沙箱，非现役服务）**：改动后重跑同一隔离回放（临时配置、临时库、临时根目录，真实进程走 `serve` 启动路径），确认表保留、stderr 出现 WARNING；再起一个隔离的 `flywheel serve` 进程（临时配置、独立端口）确认启动输出里能看到该 WARNING。
- **real（现役）**：按本轮约束不重启现役 `serve`、不写运行库；现役生效证据由维护者合入后在下次重启时补做（tasks 里留空）。

## Risks / Trade-offs

- [空根防护依赖「候选文件数」；候选文件在但内容为空时不触发] → 已在 Non-Goals 与 Open Questions 写明；修复前回放给出了该形态的复现数据。
- [每次同步都跳过时都会再记一条 WARNING（根目录尚未恢复期间）] → 同步只由启动、配置更新、P04 写入与每周蒸馏触发，没有周期循环调用；告警持续出现有利于提醒，合并做去重会引入状态。
- [根目录真的被有意清空（例如换了一个空知识库）时，索引不会自动清空] → 这是显式设计取舍：旧索引继续可用，直到维护者恢复根目录，或打开放行开关再同步一次。WARNING 写明了开关名。
- [全量重建分支里 `current_files` 为空但文件 stat 失败的情形也会被当成「候选为 0」] → 保守方向（保留旧表并告警），可接受。

## Migration Plan

无数据迁移。合入后在下次 `serve` 重启或任意一次同步生效；回滚即撤掉 `knowledge_index.py` 的守卫与配置键（示例配置与 `EXPLAINED_KEYS` 同步撤回，否则配置模板双向对齐不变量会失败）。

## Open Questions

1. **事故形态待确认**：事故记录写「用 894 条零字节记录覆盖 1002 行」，而「空目录 → 候选为 0 → 重建为空」得到的应是 0 行；若当时根目录下仍有 894 个文件（例如零字节占位文件且 schema 不在），候选数大于 0，本防护按边界不介入（修复前回放 `empty=zero` 复现了「N 行全空正文 + 检索 0 命中」）。若需覆盖该形态，可选做法是在同一守卫上追加条件，例如「挂载 Wiki 且 `.wiki-schema.md` 不在时不降级为宽松模式重建」，或「重建结果没有任何带正文的文档而表非空时保留原表」；两者都会改变候选数大于 0 时的行为，需要维护者裁定。
2. 是否需要把 `allow_empty_root_rebuild` 暴露到设置页或环境变量：当前不做，等有实际放行需求再评估。
