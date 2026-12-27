# Change: 知识新鲜度台账收敛终态词表、清理孤儿行并退役未接线的修复函数

## Why

1. **现象**：知识保鲜台账 `knowledge_card_metrics` 与挂载知识库的实际状态有两处不一致：
   - frontmatter 为 `status: retired`（以及 schema 同样排除的 `deprecated`、`placeholder`）的页面已被挡在全文索引之外，但同步只把 `archived` / `superseded` 两个状态记为台账终态；这类页面在台账里仍为 `fresh`，到期后会以「待复核」出现在控制台，而不是计入「已归档」。
   - 文件已从知识根删除后，它在台账里的行不会被任何路径删除：同步只重建全文索引，不清理台账；P04 批末回滚删除新建文档时也不清理写入时登记的台账行。孤儿行会一直留在台账里（带过期日期时进入「待复核」）。
2. **根因**：同一份「表单状态词表」被写成两份互不相干的集合（`EXCLUDED_STATUSES` 管索引、`RETIRED_DOC_STATUSES` 只管台账终态），写入路径 `knowledge_write.py` 又各自硬编码了一份 `{"archived", "superseded"}`；孤儿清理没有任何归属，`core/dream.py` 里曾有一个未接线的 `restore_misarchived_canonical_cards` 带清理逻辑，但它的恢复半边会把控制台人工归档的页面按磁盘 `status: active` 改回 `fresh`，不能接回。
3. **修复前隔离回放**（仓库外临时目录、临时库、知识根副本）：`retired` / `deprecated` / `placeholder` 页面同步后台账仍为 `fresh`；经写入路径新写的 `status: retired` 页面初始状态记为 `fresh`；删掉文件后新运行时全量同步，台账行仍在；空根或全零字节形态下守卫保住台账，但没有任何清理；P04 回滚删除新建文档后台账行仍在 `fresh`。
4. **边界**：`snapshot` / `process_data` 不折叠（它们只出现在 `raw-原始素材/` 等非候选面，不产生台账行）；不新增台账状态；根目录核心文件与 `raw-原始素材/` 下的存量归因行（文件仍在）本次不动，列后续独立变更；不做一次性数据迁移命令，下一次同步自动收敛。

## What Changes

- **终态词表折叠为一份共享映射**（`backend/ai_flywheel/adapters/knowledge_types.py` 新增 `TERMINAL_STATUS_LEDGER`）：`archived → archived`、`superseded → superseded`、`retired / deprecated / placeholder → archived`，`snapshot / process_data → 不折叠`。`knowledge_index.py` 的 `EXCLUDED_STATUSES`、台账终态集合、`_retired_file_fields`、`_should_index_in_fts`、`_sync_freshness_entry` 与 `knowledge_write.py` 的写入初始状态全部从这一份映射派生；台账 4 状态词表与所有以 `archived` / `superseded` 判定的消费点（repo SQL、控制台、核心卡、Dream、回执、前端标签）不动。
- **孤儿台账行清理**（`backend/ai_flywheel/adapters/knowledge_index.py`）：全量重建分支在空根 / 全零字节守卫放行之后、且知识根可用（候选文件里至少有一个不是 0 字节，或 `knowledge_sink.allow_empty_root_rebuild` 打开）时，删除 `knowledge_card_metrics` 中文件确认已不存在（不在候选文件集合里，且在知识根下 `stat` 报 `FileNotFoundError`）的孤儿行；文件仍在的行（含不在候选面内的根目录核心文件与 `raw-原始素材/` 行）保留。守卫触发时、或空表遇空根且开关关闭时，台账保持不变。进程内增量同步不清理台账行。
- **P04 回滚清理新文件的台账行**（`backend/ai_flywheel/adapters/knowledge_write.py`）：`rollback_deferred_writes` 对 `preimage_bytes is None` 且文件被删除（`deleted_new_file`）的条目同步 `delete_knowledge_card_metrics([rel])`，结果条目记录 `freshness_ledger`；其它回滚路径不变。
- **退役 `restore_misarchived_canonical_cards`**（`backend/ai_flywheel/core/dream.py` 及导出的 `__all__` 条目、对应测试）：孤儿清理归入同步后删除该函数，不接回。
- **规范与测试**：更新 `control-plane-console`（终态口径扩到折叠后的集合、空根守卫契约补台账不变量与孤儿清理）与 `knowledge-write-gate`（写入初始状态映射、合批回滚清理新文件台账行）两条能力的增量规格；新增 `tests/test_knowledge_freshness_ledger.py` 覆盖回归用例，并改写 `tests/test_wiki_controlplane_fixes.py` 中随函数退役的用例。

## Capabilities

### Modified Capabilities
- `control-plane-console`: 知识保鲜台账的终态口径（`retired` / `deprecated` / `placeholder` 折叠为 `archived`）、台账与 FTS 同步的终态排除，以及空知识根目录守卫下的台账不变量与全量重建时的孤儿行清理。
- `knowledge-write-gate`: 写入成功时台账初始状态按共享映射登记；P04 合批回滚删除新建文档时同步清理其台账行。

## Impact

- 后端：`backend/ai_flywheel/adapters/knowledge_types.py`、`backend/ai_flywheel/adapters/knowledge_index.py`、`backend/ai_flywheel/adapters/knowledge_write.py`、`backend/ai_flywheel/core/dream.py`
- 测试：`tests/test_knowledge_freshness_ledger.py`（新增）、`tests/test_wiki_controlplane_fixes.py`（随函数退役改写）
- 规范：`openspec/changes/fix-knowledge-freshness-ledger/specs/control-plane-console/spec.md`、`openspec/changes/fix-knowledge-freshness-ledger/specs/knowledge-write-gate/spec.md`
- 不新增配置键、HTTP 路由、MCP 工具、台账状态或 SQLite 结构，不改前端、审批、`doctor` 或归因口径。
