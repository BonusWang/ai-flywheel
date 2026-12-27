# Design: 知识新鲜度台账收敛终态词表、清理孤儿行并退役未接线的修复函数

## Context

知识保鲜台账是 SQLite 表 `knowledge_card_metrics`，`freshness_state` 只有四个合法值：`fresh`、`needs_recheck`、`superseded`、`archived`（`storage/db/knowledge_repo.py` 的 `upsert_knowledge_freshness_many` 把不在白名单里的值强制成 `fresh`）。控制台「待复核」桶、核心卡、Dream 自动归档、回执与前端标签都以 `freshness_state in {"archived", "superseded"}` 判定「已归档」。

同步层 `adapters/knowledge_index.py` 有两份状态集合：`EXCLUDED_STATUSES`（七个文档状态：`archived`、`deprecated`、`retired`、`snapshot`、`placeholder`、`process_data`、`superseded`，决定页面不进检索面）与 `RETIRED_DOC_STATUSES`（只有 `archived`、`superseded`，决定台账终态与检索面排除）。`_retired_file_fields` 只给 `RETIRED_DOC_STATUSES` 里的状态返回台账字段，`_should_index_in_fts` 与 `_sync_freshness_entry` 只认这两个值；写入路径 `adapters/knowledge_write.py` 又在登记初始状态时硬编码了同一对值。

结果是同一份「表单状态词表」分叉成三处：schema 的 `formal_active.exclude_status` 排除 `retired`、`deprecated`、`placeholder`，它们被挡在全文索引之外，台账却仍按 `fresh` 记录，到期后进入「待复核」而不是「已归档」。另有孤儿行问题：文件从知识根删除后没有任何路径清理它在台账里的行（同步只重建 FTS；`rollback_deferred_writes` 删除新建文件时也不清理写入时登记的台账行）。`core/dream.py` 里曾有一个 `restore_misarchived_canonical_cards`，带孤儿清理与私密行清理，但全仓没有任何生产调用点，且它的恢复半边会把控制台人工归档（磁盘仍是 `status: active`）的页面改回 `fresh`。

修复前的隔离回放（仓库外临时目录、临时库、知识根副本，真实 `KnowledgeSinkAdapter` 与 `sync_fts_index`）确认：`retired` / `deprecated` / `placeholder` 页面同步后台账仍为 `fresh`；经写入路径新写的 `status: retired` 页面初始状态为 `fresh`；删掉文件后新运行时全量同步，台账行仍在；P04 回滚删除新建文档后，文件已不在而台账行仍为 `fresh`。

## Goals / Non-Goals

**Goals:**
- 一份共享映射（`TERMINAL_STATUS_LEDGER`）同时驱动索引排除、台账终态、检索面排除、写入初始状态，`retired` / `deprecated` / `placeholder` 折叠进台账 `archived`，不新增台账状态。
- 全量重建真正执行（守卫放行且知识根可用）后清理文件已不存在的孤儿台账行；守卫触发或空根且开关关闭时台账保持不变。
- P04 合批回滚删除新建文档时同步删除其台账行。
- 删除 `restore_misarchived_canonical_cards` 及其导出与测试，不接回。
- 无一次性数据迁移命令：下一次同步自动收敛既有数据。

**Non-Goals:**
- 不动 8 条离面归因行（根目录下的 7 个核心文件与 `raw-原始素材/` 下的 1 个文件；它们的文件仍在，只是不在候选面内）：它们在本次按「文件存在即保留」处理，归因口径与是否建行留给后续独立变更。
- 不接回 `restore_misarchived_canonical_cards` 的恢复半边，也不在同步里添加「台账 archived 而磁盘 active 就恢复 fresh」的逻辑：磁盘 `status` 是唯一事实来源，控制台人工归档要恢复由 `restore` 动作或磁盘 `last_verified` 严格更新完成（既有契约）。
- 不新增台账状态（`retired` 等独立状态），不改 `knowledge_repo.py` 的白名单与 SQL 过滤、控制台分桶、核心卡、Dream、回执或前端标签。
- 不做增量同步的孤儿清理（见决策 4）；不清理私密凭据页既有台账行（写入路径与同步都不为私密页建行，存量行不在本次范围）。
- 不新增配置键、HTTP 路由、MCP 工具或 SQLite 结构；不改 `doctor`、审批、P04 写入以外的流程。
- 不改 `snapshot` / `process_data` 的口径：它们不折叠为台账终态，台账中已有的行保持不变；挂了 schema 时它们照旧不进检索面，未挂 schema 时照旧按宽松规则进检索面。
- 不回滚「更新已有文档」回滚时台账行的日期：`preimage_bytes` 非空时只恢复文件字节，台账行保留（见决策 5）。
- 不提供一次性修复命令或脚本。

## Decisions

### 1. 一份共享映射放在 `adapters/knowledge_types.py`，索引与写入两个 mixin 都从它派生

- **采用**：在 `knowledge_types.py`（索引与写入 mixin 共享的叶子模块，两者不互相导入）新增：

  ```python
  TERMINAL_STATUS_LEDGER: dict[str, str | None] = {
      "archived": "archived",
      "superseded": "superseded",
      "retired": "archived",
      "deprecated": "archived",
      "placeholder": "archived",
      "snapshot": None,
      "process_data": None,
  }
  ```

  值为 `None` 的两个状态保留在映射里，使「被索引排除但不折叠」成为映射的显式一格，而不是缺省。`knowledge_index.py` 从它派生 `EXCLUDED_STATUSES = frozenset(TERMINAL_STATUS_LEDGER)` 与台账终态集合 `RETIRED_LEDGER_STATES = frozenset(v for v in TERMINAL_STATUS_LEDGER.values() if v)`（即 `archived`、`superseded`）；原 `RETIRED_DOC_STATUSES` 更名为 `RETIRED_LEDGER_STATES`，避免同名常量在同步层指文档状态、在映射层指台账状态。`_retired_file_fields` 返回映射后的台账状态作为第一个字段；`_should_index_in_fts` 与 `_sync_freshness_entry` 判断文档状态时用 `TERMINAL_STATUS_LEDGER.get(doc_status) is not None`、判断台账 `prev` 状态时用 `RETIRED_LEDGER_STATES`；`knowledge_write.py` 的 `initial_state` 改为 `TERMINAL_STATUS_LEDGER.get(doc_status) or "fresh"`。
- **备选：映射放在 `knowledge_index.py`，写入 mixin 从它导入**。拒绝：两个 mixin 共同组成 `KnowledgeSinkAdapter`，互相导入会把组合关系变成循环依赖风险；`knowledge_types.py` 存在的理由就是让两个 mixin 共享一份叶子定义。
- **备选：保留两份集合并加测试钉住两者一致**。拒绝：测试只能事后发现分叉，不能让第四处消费点自动跟随。

### 2. `retired` / `deprecated` / `placeholder` 折叠进台账 `archived`，不新增台账状态

- **采用（决策 1a）**：这三个状态在 schema 语义里与 `archived` 一样「非搜索、非活跃」，折叠后控制台分桶、过期判定、核心卡、Dream、回执、前端标签零改动即一致：不再待复核，计入已归档。
- **备选：新增台账状态 `retired`（决策 1b）**。拒绝：需要同步改 repo 白名单、约十处 `IN / NOT IN ('archived', 'superseded')` SQL、治理分桶、Dream、回执、核心卡与前端三个组件（标签、灰点、图标、联合类型）；漏一处就被强制成 `fresh` 或显示成「有效」。收益只是 UI 上区分「归档」与「退役」，而两者在 schema 语义里没有行为差别。
- **`snapshot` / `process_data` 不折叠**：它们只出现在 `raw-原始素材/` 等非候选面，不产生台账行；保留它们「被排除出检索面但不改台账」的现状（映射里值为 `None`）。
- **连带变化（无 schema 的宽松知识根）**：`_should_index_in_fts` 改为按映射排除文档状态后，未挂 schema 的知识库里 `retired` / `deprecated` / `placeholder` 页面也不再进入 `knowledge_fts`（改动前它们会进）。挂了 schema 时它们本来就被 `_parse_page` 排除，没有变化。这是「一份映射」的直接结果，规格里写明了「无论知识根是否挂了 Wiki schema」。

### 3. 孤儿行的判定是「不在候选文件集合里，且文件确认不存在」

- **采用**：全量重建已为候选面做过一次 `stat` 扫描（`current_files`）。对 `existing_map` 中不在 `current_files` 的每个 `doc_path`：按知识根下的相对路径解析（`replace("\\", "/").lstrip("/")`，解析后必须在知识根之内），再 `stat()`；只有 `FileNotFoundError` 判为孤儿行并删除。其它 `OSError`（权限、占用）、空路径、解析报错或路径越出根目录一律保留。
- **为什么不是字面上的「不在 `current_files` 就删」**：决策 B 的措辞是「删除 existing_map 中不在 current_files 的台账行」，而决策 D 与探索报告的孤儿定义都要求保留文件仍在、只是不在候选面内的行（根目录核心文件与 `raw-原始素材/` 下的行：挂了 schema 时候选面只走 `formal_active` 分区，这些路径从来不在 `current_files` 里）。按字面执行会把决策 D 要保留的行一并删掉。本次按决策 D 与报告的定义执行，用「文件确认不存在」把「孤儿」与「离面但存在」分开，并在交付报告里向协调者说明这一处措辞冲突。
- **代价**：每个不在候选面的台账行多一次 `stat`；孤儿行本来就少，且只在全量重建（进程首次同步等）时发生。
- **备选：按「距上次扫描的候选集合」判断**。拒绝：同步没有保存上一次的候选集合，且候选面随 schema 变化，「文件是否还在」是唯一与 schema 无关的事实。

### 4. 清理只挂在全量重建分支、守卫放行且知识根可用之后；空表兜底；增量不清理

- **采用**：守卫 `_kept_rows_for_an_empty_root` 与清理共用同一个判定 `_root_rebuild_usable(current_files)`：候选文件里至少有一个 `st_size > 0`，或 `knowledge_sink.allow_empty_root_rebuild` 打开。全量重建分支流程：
  1. `_root_rebuild_usable` 为假且 `knowledge_fts` 非空 → 守卫触发：跳过重建，返回保留行数，FTS 与台账都不动（既有行为，WARNING 不变）。
  2. `_root_rebuild_usable` 为假且 `knowledge_fts` 为空 → 重建照常执行（既有行为：表里没有可丢的行），但**不清理台账**：此时根目录没有带内容的内容，清理会把所有台账行当成孤儿删掉。
  3. `_root_rebuild_usable` 为真 → 重建执行，随后清理已确认不存在的文件对应的台账行。
- **空表兜底的理由**：空根（或全零字节）且开关关闭时，决策要求「守卫触发时不得动台账」。但守卫在 `knowledge_fts` 为空时会因为没有可保留的行而放行（`fix-guard-zero-byte-knowledge-root` 的契约），此时若按「守卫放行即清理」执行，一次空根同步就会在没有任何提示的情况下删光台账行。台账在空根下「同样保持不变」需要它自己的判定，不能用 FTS 表是否为空代替。
- **开关打开时的含义**：`allow_empty_root_rebuild` 是操作者明确接受「可以空根重建」的表态。打开后空根全量重建不仅把 `knowledge_fts` 重建为空，也会删除文件确认已不存在的台账行；这是「只在真实重建时清理」在开关打开这条路径上的含义，写进规格的「放行开关打开时照常重建为空」场景。零字节形态下开关打开时文件都还在，孤儿清理不会删任何行。
- **只放全量分支**：增量分支只在线程内已同步过的 `current_files` 上做差量，它没有空根守卫（没有 schema 的根目录被删时 schema 签名不变，走增量路径），放进去就绕过了守卫；决策也写的是全量重建分支。增量删掉的文件只丢 FTS 行，台账行留到下一次全量重建（进程重启、schema 变化或表行数与快照不符）清理。规格与用例把这条边界钉住。
- **不加比例阈值**：按决策只受既有守卫保护；部分文件被删会按事实删行（这正是修复目的）。

### 5. 回滚只清理新文件的台账行，且不覆盖回滚结果

- **采用**：`rollback_deferred_writes` 对 `entry.preimage_bytes is None` 的条目，在 `_rollback` 返回 `state == "deleted_new_file"` 时调用 `self.db.delete_knowledge_card_metrics([entry.rel])`，在条目结果里记录 `freshness_ledger: {"state": "deleted", "rows": n}`；`state == "rollback_failed"`（删除失败，文件还在）记 `{"state": "kept", "reason": ...}` 且不删行；删除抛异常时记 `{"state": "error", "error": ...}` 并继续回滚，不让台账清理失败掩盖回滚本身。
- **为什么不回滚已有文档的台账行**：`preimage_bytes` 非空时恢复的是文件字节；台账行里的 `last_verified_at` / `valid_until` 在写入时由写入内容算出，回滚后下一次同步会按恢复后的文件重新收敛（源文件日期不变时同步不降级、不覆盖 `valid_until` 的旧值——这是同步层既有契约）。把台账行按 preimage 全量快照回滚需要为每个条目保存写入前的台账行，超出本次范围，列 Non-Goals。
- **写前事务内回滚**：`_write_document_transaction` 里写盘后门禁失败立即回滚的路径发生在登记台账之前，不会留行，无需改动。

### 6. 删除 `restore_misarchived_canonical_cards`，不接回

- **采用**：删除 `core/dream.py` 的函数、`__all__` 条目与 `tests/test_wiki_controlplane_fixes.py` 里对应断言；孤儿清理已在同步里（决策 3、4）。
- **为什么不接回**：它的恢复半边把「台账 `archived` 且磁盘 `status: active`」的行改回 `fresh`。控制台人工归档只改台账、不改磁盘（既有契约），一旦接回，下一次调用就会把人工归档撤销回 `fresh`；探索阶段的沙箱探针实测了这一点。它的私密行清理半边也不再需要：写入路径与同步都不为私密页建台账行。函数删除后，`_COMPACTION_EXCLUDED_STATUSES` 等其余 Dream 逻辑不变。

### 7. 无 schema（宽松）知识根的连带行为

宽松模式把所有 Markdown 文件都当候选；改动前 `_should_index_in_fts` 只排除 `archived` / `superseded`，`retired` / `deprecated` / `placeholder` 会被索引并记 `fresh`。改动后它们既不进 FTS，台账记为 `archived`，与挂了 schema 的根一致。`snapshot` / `process_data` 仍按宽松规则索引且不改台账，与改动前一致。

### 8. 验证方式与证据等级

- **test**：新增 `tests/test_knowledge_freshness_ledger.py`，覆盖探索报告 E.3 的 7 项回归场景（终态折叠与已归档桶、删文件后新运行时全量同步删行与写回重建、空根守卫下台账不删与正向对照、控制台分桶、回滚清行、写入初始状态、`restore_misarchived_canonical_cards` 已删除与同步孤儿清理接替），每项带负向对照（不以修复为条件的断言在改动前失败）。
- **test**：`tests/test_wiki_controlplane_fixes.py` 随函数退役改写；既有相关套件与 `python scripts/verify_repo.py --frontend`、`openspec validate --all --strict` 全绿。
- **real（隔离沙箱，非现役服务）**：在仓库之外的临时目录里，用知识根与运行库的副本重放改动前 / 改动后：终态折叠、孤儿清理、空根守卫（空根、全零字节、开关打开）、写入初始状态与回滚清行。不触碰现役运行库、知识根与 `serve`。
- **real（现役）**：按本轮约束不重启现役 `serve`、不写运行库；现役生效证据由维护者合入后在下次重启或同步时补做（tasks 里留空）。

## Risks / Trade-offs

- [孤儿行清理会丢掉该行上的 `surface_count` / `helped_count` 统计] → 文件已不存在，统计已无对应的知识卡；这是决策「删除」的既定代价。
- [开关 `allow_empty_root_rebuild` 打开时，空根全量重建会清空 FTS 并删除全部文件已不存在的台账行] → 开关本身就是「接受从空根重建」的显式表态；零字节形态下文件仍在，不会删行。写进规格场景与 WARNING 文案（既有）提示恢复根目录是首选。
- [宽松知识根的 `retired` / `deprecated` / `placeholder` 页面不再进入 `knowledge_fts`] → 与 schema 语义一致；若某个无 schema 的根依赖这些页面被检索，属于词表折叠的直接结果，规格已写明。
- [回滚已有文档时台账日期不回滚] → 写入失败后的批次不会交付；下一次同步按恢复后的文件收敛。列 Non-Goals。
- [增量删除的文件台账行要等到下一次全量重建才清理] → 决策只要求全量分支；增量路径没有空根守卫，清理放进去会绕过守卫。
- [文件仍在但不在候选面内的台账行（根目录核心文件、`raw-原始素材/`）不会被任何路径清理] → 本次明确不动（决策 D），列 Non-Goals。

## Migration Plan

无数据迁移、无新增配置键、无一次性命令。合入后在下次 `serve` 重启或任意一次全量同步时自动收敛：存量 `retired` / `deprecated` / `placeholder` 页面的台账行转为 `archived`，文件已不存在的孤儿行被删除。回滚即撤回 `knowledge_types.py`、`knowledge_index.py`、`knowledge_write.py` 的改动（`dream.py` 的函数删除可独立保留）。

## Open Questions

1. 根目录核心文件与 `raw-原始素材/` 下存量归因行的口径（是否建行、是否计入归因）留给后续独立变更。
2. 私密凭据页的存量台账行（若存在）是否需要在同步里清理，留给后续变更。
3. 增量同步是否要在根目录正常时也清理刚删除文件的台账行，留给后续变更（会绕开现有空根守卫，需要单独的判定）。
