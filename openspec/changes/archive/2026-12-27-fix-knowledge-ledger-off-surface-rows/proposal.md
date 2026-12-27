# Change: 知识台账：离面归因行与私密页存量行收敛

## Why

1. **现象**：知识保鲜台账 `knowledge_card_metrics` 里存在与检索面不一致的存量行：
   - 若干行属于**不在候选面**的路径（知识根下的根目录核心文件，以及 `raw-原始素材/` 这类被排除路径段下的文件）。挂了 Wiki schema 时候选面只走 `formal_active` 分区，这些文件从不进入 `knowledge_fts`，却持有 `fresh` 台账行，于是出现在核心卡的「关键经验卡」列表里，也参与 `surface_count` / `helped_count` 的统计。
   - 归因写入点（`record_knowledge_surfaces`、`record_knowledge_usage`、`refresh_knowledge_freshness`）对任何路径都 `INSERT ... ON CONFLICT DO UPDATE`：只要被调用一次就会为离面路径、甚至私密凭据页或磁盘上不存在的路径建出一行（`refresh_knowledge_freshness` 还会给无日期的离面路径补上核验日与有效期）。
   - 候选页一旦在磁盘上变为私密凭据页（`sensitivity: private_sensitive` 或 `contains_credentials: true`），同步只把它移出 `knowledge_fts`，不删台账行；经写入路径把已有文档更新为私密凭据页时同样保留原行；全量重建的清理只认「文件确认不存在」，文件仍在的离面行与私密行都不清理。
2. **根因**：
   - 全量重建的清理规则（上一轮 `fix-knowledge-freshness-ledger`）只把「不在候选文件集合里且 `stat` 报 `FileNotFoundError`」的行当孤儿，把「文件仍在」当成保留理由，而台账真正应该描述的是**候选面上的非私密文档**——候选面由 `KnowledgeIndexMixin._iter_candidate_files` 定义（挂 schema 为 `formal_active` 分区，未挂 schema 为整个根），离面文件与私密页都不在其中。
   - 归因写入点把「出现即建行」写死在各自的 SQL 里，没有校验文档当前是否在检索面上；同步的建行规则（有 freshness 日期的候选页由同步建行，无日期的候选页进入索引后由归因建行）因此被绕过：离面路径永远不会进入索引，却被归因建了行。
   - 私密页转型只有「移出索引」一条路径，没有「删去台账行」的对应动作；写入路径只判断「不登记」，没有判断「已有行要删」。
3. **修复前隔离回放**（仓库外临时目录、运行库与知识根的副本、真实 `KnowledgeSinkAdapter` / `FlywheelDB`）：对副本做一次完整重建后台账行数不变，离面行逐行保留；归因对离面路径与私密页各调一次后两者都生出新行；带日期的私密候选页在增量同步与全量重建后都保留台账行；经写入路径把已有文档更新为私密页后原行仍在；三个归因写入点对不在索引且无行的路径都会建行。
4. **边界**：口径为「台账面 = 候选面」+「归因只为已进入索引的文档建行」；不新增台账状态，不改 FTS 排除规则与读守卫，不改控制台分桶与前端，不做一次性修复命令，不改 CHANGELOG；下一次真实全量重建自动收敛现役库。

## What Changes

- **全量重建把台账收敛到候选面**（`backend/ai_flywheel/adapters/knowledge_index.py`）：全量重建分支在空根 / 全零字节守卫放行且知识根可用（`_root_rebuild_usable`）时，`_ledger_rows_for_missing_files` 换为 `_ledger_rows_off_the_candidate_surface`：`doc_path` 不在 `current_files` 的行一律删除（文件已删、根目录核心文件、被排除路径段下的文件都一样），候选文件中 `is_sensitive_frontmatter` 为真的行也删除，其余候选行保留。守卫触发、或空根且放行开关关闭时台账不变；开关打开时的空根重建照常删除不在候选文件集合里的行。
- **增量同步删除刚变为私密页的候选行**（`knowledge_index.py`）：增量分支对发生变化的候选文件，若读到的 frontmatter 是私密凭据页，删除该路径的台账行；不删除不在候选面的行，不为新建私密页建行。新增 `_is_sensitive_candidate_file` 判定。
- **写入路径删除写入当次变为私密页的台账行**（`backend/ai_flywheel/adapters/knowledge_write.py`）：`_write_document_transaction` 在 `is_sensitive_frontmatter(fm_parsed)` 为真时调用 `delete_knowledge_card_metrics([rel])`（原先只是不登记）；新建私密页因此不建行，已有文档更新为私密页时已有行被删。回滚只恢复文件字节，不回滚这次删除。
- **归因写入共用建行判定**（`backend/ai_flywheel/storage/db/knowledge_repo.py`）：新增 `_attribution_targets(conn, paths) -> (rows, indexed)`：先按主键查既有台账行，对没有行的路径再查 `knowledge_fts`。`record_knowledge_surfaces`、`record_knowledge_usage`、`refresh_knowledge_freshness` 三处都调用它：已有行的路径照常 `UPDATE`；无行路径只有在 `knowledge_fts` 里时才 `INSERT`；其余路径静默跳过（`refresh_knowledge_freshness` 的返回值不含它们）。同步的建行规则不变。
- **规范与测试**：更新 `control-plane-console`（空根 Requirement 的收敛规则与场景；新增「知识保鲜台账只为候选面上的非私密文档保留行」与「归因写入只为已进入全文索引的文档建立台账行」两条 Requirement）与 `knowledge-write-gate`（写入私密页删行；回滚不恢复这次删除）；新增 `tests/test_knowledge_ledger_surface.py`，改写 `tests/test_knowledge_freshness_ledger.py` 中钉住旧口径的一例与依赖归因给无索引文档建行的既有用例。

## Capabilities

### Modified Capabilities
- `control-plane-console`: 知识保鲜台账的保留口径（候选面上的非私密文档）、全量重建时的收敛规则、增量同步对变为私密页的候选行的删除、归因写入点的建行判定。
- `knowledge-write-gate`: 写入私密凭据页时删除该路径既有台账行；合批回滚不把这次删除写回。

## Impact

- 后端：`backend/ai_flywheel/adapters/knowledge_index.py`、`backend/ai_flywheel/adapters/knowledge_write.py`、`backend/ai_flywheel/storage/db/knowledge_repo.py`
- 测试：`tests/test_knowledge_ledger_surface.py`（新增）、`tests/test_knowledge_freshness_ledger.py`（改写离面行一例）、靠归因给无索引文档造行的既有用例（预置索引行）
- 规范：`openspec/changes/fix-knowledge-ledger-off-surface-rows/specs/control-plane-console/spec.md`、`openspec/changes/fix-knowledge-ledger-off-surface-rows/specs/knowledge-write-gate/spec.md`
- 不新增配置键、HTTP 路由、MCP 工具、台账状态或 SQLite 结构；不改前端、审批、`doctor`、控制台 `update_knowledge_freshness_action` 或 CHANGELOG。
- 可见变化：核心卡的「关键经验卡」列表按台账行渲染，离面行被收敛后不再出现在列表中（见 design 决策 7）。
