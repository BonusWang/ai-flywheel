# Design: 知识台账：离面归因行与私密页存量行收敛

## Context

知识保鲜台账是 SQLite 表 `knowledge_card_metrics`（主键 `doc_path`）。它由两类写入点填充：

- **同步建的日期行**：`sync_fts_index` 对带 `freshness_tier` / `last_verified` / `valid_until` 任一字段的候选页登记（`_sync_freshness_entry`）；无日期的候选页同步不建行（`if not (tier or last_v or valid_u): return`，自 `9f5e1ea` 起）。
- **归因写入点**：`record_knowledge_surfaces`（预检注入面计数，`core/activation.py` 调用）、`record_knowledge_usage`（结果回执与 P05 被动命中，`core/receipts.py`、`core/pipeline/stage_post_approval.py` 调用）、`refresh_knowledge_freshness`（自然结果后的时效续期，`core/receipts.py` 调用），外加控制台手动动作 `update_knowledge_freshness_action` 与写入路径的 `upsert_knowledge_freshness`。三个归因写入点都是 `INSERT ... ON CONFLICT(doc_path) DO UPDATE`，调用即建行，不检查文档是否在检索面上。

`_iter_candidate_files`（自 `cb49225` 起）把候选面定为：挂了 Wiki schema 时 `formal_active` 范围声明的分区内的 Markdown 文件；未挂 schema 时整个知识根下除 `raw` / `raw-原始素材` / `.wiki-tmp` / `.wiki-agent-memory` / `archive-*` 路径段外的文件。根目录核心文件（如 `README.md`、`AGENTS.md`）与 `raw-原始素材/` 下的文件不在候选面内，从不进入 `knowledge_fts`。

**核实过的存量成因**（运行库与知识根的隔离副本上做的 census 与探针，不是猜测）：

- 副本台账 977 行（`fresh` 908 / `superseded` 25 / `archived` 44），`knowledge_fts` 1010 行，挂 schema 的候选面 1123 个文件；台账行中不在候选面的 8 行（7 行是根目录核心文件、1 行在 `raw-原始素材/` 下），全部为 `fresh`，`surface_count = 0`、`cited_count = 0`、`helped_count` 在 1–10 之间，`freshness_tier = evolving`，`last_verified_at` / `valid_until` 齐备而磁盘页面的 frontmatter 没有任何 freshness 字段。其余 969 行的路径全在候选面上；文件已不存在的台账行 0；`fresh` 但不在 FTS 的行恰好就是这 8 行。
- 这 8 行**不是**宽松时期同步建的（同步从不给无日期页建行），也不是分区引入前同步留下的：它们的 `created_at` 与 `last_helped_at` 对得上（其中 5 行两者相等），`last_verified_at` 等于 `last_helped_at` 的日期（个别行晚一天），形态正是「`record_knowledge_usage` 先为被显式结果点名的离面路径建出无日期的行，随后 `refresh_knowledge_freshness` 给它补上核验日与有效期」。副本 `outcomes` 表里距今保留下来的结果中仍有指名离面路径的记录（`.wiki-schema.md`、`AGENTS.md`，均为自然结果），探针也复现了这条链：`record_knowledge_usage(["README.md"])` 单独调用即建出一行（日期为空），`refresh_knowledge_freshness` 单独调用也会为无行的离面路径建出带日期的 `fresh` 行。
- 私密凭据页在副本磁盘上有 12 篇，台账与 FTS 都没有它们的行（`_parse_page` 与写入路径都排除了它们），但写入路径只做到「不登记」：把已有文档更新为私密页时原行保留；增量同步与全量重建都不删候选页变为私密后留下的行（探针中带日期的私密候选页在增量同步、全量重建、经写入路径更新为私密页之后行都还在）。
- FTS 中有 110 篇文档没有台账行，全部是无日期页；候选文件没有台账行的 154 篇中 153 篇无日期。归因写入点对任何不在索引且无行的路径（离面路径、私密页、磁盘上不存在的路径）都会建行（探针）。
- 核心卡 `render_core_card` 的「关键经验卡」列表按台账行渲染（`get_knowledge_card_metrics(limit=60)`，只过滤非 `.md` / 绝对路径），所以 8 条离面行里的 7 条根目录文件会出现在核心卡上。

## Goals / Non-Goals

**Goals:**
- 台账面 = 候选面：台账行只对应候选面上的非私密文档。全量重建真正执行（守卫放行且知识根可用）时把台账收敛到这一口径：不在候选文件集合的行（文件仍在也一样）与候选私密页的行删除，其余候选行保留。空根 / 全零字节守卫下台账不变。
- 候选页在磁盘上变为私密页时，增量同步删除其台账行；经写入路径把已有文档更新为私密页时删除其台账行；新建私密页不建行。
- 三个归因写入点共用一个建行判定：已有行一律更新；只有当前在 `knowledge_fts` 里的文档才允许 `INSERT`；其余路径静默跳过。
- 无 schema 的宽松根下根级文件仍算候选，不误删；schema 出现后它的行在下一次全量重建被删。
- 下一次真实全量重建自动收敛现役库：台账减去离面行，FTS 不变，不新增配置键或一次性命令。

**Non-Goals:**
- 不新增台账状态、不改 `knowledge_card_metrics` 表结构、不改 `freshness_state` 词表与四态语义。
- 不改 FTS 的排除规则（`_parse_page`、`_should_index_in_fts`）、不改读守卫 `read_document`、不改 `list_documents`。
- 不改控制台分桶、`/api/site/knowledge`、前端标签与组件。
- 不改 `update_knowledge_freshness_action`（控制台手动动作）：它仍可为任意 `doc_path` 建行，见 Open Questions。
- 不做一次性数据迁移命令或脚本；不改 `CHANGELOG.md`。
- 不动同步的建行规则：带 freshness 日期的候选页仍由同步建行，无日期的候选页仍由归因在进入索引后建行。
- 不回滚「更新已有文档」回滚时已删除的私密页台账行（见决策 5）。

## Decisions

### 1. 全量重建把台账收敛到候选面：`_ledger_rows_off_the_candidate_surface`

- **采用**：`knowledge_index.py` 的 `_ledger_rows_for_missing_files(existing_map, current_files)` 换为 `_ledger_rows_off_the_candidate_surface(existing_map, current_files, sensitive_paths)`，返回 `existing_map` 中「不在 `current_files`」或「在 `sensitive_paths`」的全部 `doc_path`。全量重建分支保留既有守卫与可用性判定：只有 `_root_rebuild_usable(current_files)`（至少一个候选文件非 0 字节，或 `knowledge_sink.allow_empty_root_rebuild` 打开）为真时调用 `delete_knowledge_card_metrics`；守卫触发（空根 / 全零字节且表非空、开关关闭）与空表遇空根时不清理。
- **私密候选页的判定**：全量重建遍历 `current_files` 时，不在 `snapshot` 里的文件就是非检索文档（敏感页、终态页、重定向页、解析失败的页）；对它们用 `_retired_file_fields(md)` 得到 `(readable, fields)` 之后，`readable` 为真时再用新助手 `_is_sensitive_candidate_file(md)`（读文件、宽松解析 frontmatter、`is_sensitive_frontmatter`）判定私密，成立则加入 `sensitive_paths`。`_retired_file_fields` 保持返回二元组不动（既有测试把它 monkeypatch 为返回 `(False, None)`）。
- **为什么不按「文件仍在就保留」**：台账描述的是检索面；离面文件与私密页都不在检索面上，它们的行只会在核心卡、零助益封禁统计与过期计数里冒充知识卡。上一轮只清理「文件确认不存在」是当时口径的边界，这一轮把口径推进到「台账面 = 候选面」。
- **为什么不把私密判定放进 `_retired_file_fields`**：该函数签名被既有测试按二元组使用；且 `fields is None` 同时覆盖私密页、`snapshot` / `process_data` 页与重定向页，不能单凭它区分。
- **代价**：全量重建对非检索候选文件（私密页、终态页、`snapshot` / `process_data` 页）各多读一次文件做私密判定；只在全量重建发生。

### 2. 增量同步只删「刚变为私密页的候选文件」的行

- **采用**：增量分支对发生变化的候选文件拿到 `doc is None` 后，`readable` 为真且 `_is_sensitive_candidate_file(md)` 为真时把 `rel` 收进 `ledger_drops`，循环结束后 `delete_knowledge_card_metrics(ledger_drops)`（与 `pending_rows` 同一收尾段）。增量同步仍不删除不在候选面的行（它们留给下一次全量重建），也不为新建私密页建行（`doc is None` 且 `fields` 为 `None`，既无 `upsert` 也无 `pending_rows`）。
- **为什么增量要删**：私密页的转型发生在磁盘上（编辑器 / 外部工具），而下一次全量重建可能很久以后（进程长驻、schema 未变）；增量同步本来就因为该文件 mtime 变化而重读它，此刻是唯一能看到「变为私密」的时机。
- **私密页改回非私密**：下一次同步重读它，`doc` 不为 `None`；带日期的页面由 `_sync_freshness_entry` 重新建行，无日期的页面回到索引且没有行（归因在建行时按决策 4 补上）。

### 3. 写入路径在写入当次删除私密页的台账行

- **采用**：`knowledge_write.py::_write_document_transaction` 在 `if sync_fts: self.sync_fts_index()` 之后解析 `fm_parsed`；`if not is_sensitive_frontmatter(fm_parsed)` 分支不变，`else` 分支调用 `self.db.delete_knowledge_card_metrics([rel])`。新建私密页由此不建行（原本也不建），已有文档更新为私密页时已有行被删。`sync_fts=True` 时同步可能已经先删了行，再删一次是幂等的。
- **为什么不依赖同步**：P04 写入与部分写入调用以 `sync_fts=False` 运行，且私密页不进 FTS，增量同步在 `sync_fts=False` 时根本不会看它。

### 4. 三个归因写入点共用 `_attribution_targets`，INSERT 仅限在 `knowledge_fts` 的文档

- **采用**：`storage/db/knowledge_repo.py` 新增共享助手：

  ```python
  def _attribution_targets(
      self, conn: sqlite3.Connection, paths: list[str]
  ) -> tuple[dict[str, tuple[str, str]], set[str]]:
      """已有台账行的路径 -> (freshness_tier, freshness_state)；无行但在 knowledge_fts 的路径集合。"""
  ```

  先用主键 `WHERE doc_path IN (...)`（按 `_FTS_DELETE_CHUNK` 分块）查出已有行；只有存在没有行的路径时，才做一次 `SELECT doc_path FROM knowledge_fts` 扫描并与这些路径求交。`record_knowledge_surfaces` 与 `record_knowledge_usage` 只对 `在已有行里 或 在 indexed 里` 的路径执行原有 upsert 语句；`refresh_knowledge_freshness` 对已有行保持原规则（`archived` / `superseded` 跳过，档位取自行），对 `indexed` 里的无行路径建带日期的 `fresh` 行，对两者都不是的路径跳过且不计入返回值。
- **为什么先查主键再扫 FTS**：`knowledge_fts.doc_path` 是 `UNINDEXED` 列，按路径等值查询要全表扫（副本上约 10 ms/次）；主键查台账行约 0.009 ms/次。归因的绝大多数路径已有行，此时完全不碰 FTS；只有出现无行路径时才扫一次 FTS（副本上约 11 ms）。
- **为什么只在 `knowledge_fts` 上判定**：归因写入点在 `core/` 里，不持有知识根，无法判定候选面；`knowledge_fts` 就是「当前检索面」的现成投影——只有候选面上的非私密、非终态、已索引文档在表里。离面路径、私密页、磁盘上不存在的路径都不在表里，因此不会被归因建行。
- **为什么已有行照常更新**：行已存在说明它曾进入台账（例如控制台动作、或候选面与索引状态在两次同步之间的短暂窗口）；计数是事实记录，不应因为一次 `sync_fts_index` 尚未跑过而丢。已有行若属于离面路径，会在下一次真实全量重建被决策 1 的收敛删掉。
- **对称口径**：`refresh_knowledge_freshness` 的返回值只包含真正被续期的路径，调用方（`core/receipts.py`）不回读返回值做判定。
- **同步建行规则不变**：这一条只约束归因写入点的 `INSERT`；带日期的候选页在同步里仍由 `upsert_knowledge_freshness_many` 建行，无日期的候选页进入 FTS 后由归因建行。

### 5. 回滚与私密删除的边界

- **采用**：`rollback_deferred_writes` 不改。新建文件回滚（`preimage_bytes is None`）沿用既有 `_clear_ledger_row_after_rollback`；已有文档恢复 preimage 时不碰台账行。因此一篇在写入时变为私密页、台账行已被决策 3 删掉的已有文档，回滚后文件字节恢复为 preimage，但台账行不写回；下一次同步（带日期的页面由 `_sync_freshness_entry` 重新登记）自然收敛。规格在「P04 合批 D2 Postflight 与全批逆序 Preimage 回滚」里加了这条例外及其场景。
- **为什么不把删除前的行存进 `DeferredWriteRollback` 再回滚写回**：回滚对象已携带 preimage 字节、practice index 与 wiki index 的 preimage，再加一份台账行快照会让每个条目在内存里多存一行，且写回的语义（回滚后文件不是私密页，行属于哪次写入）需要另外定义；下一次同步的日期重登记已经足够，而回滚本身表示「这批写入没有交付」。

### 6. 宽松根与 schema 出现

- 无 schema 时 `_iter_candidate_files` 走整根（排除路径段），根级文件是候选：同步不删它的行，归因对它照常按决策 4 处理（在 FTS 里 → 可建行）。schema 出现后，`_schema_signature` 变化触发全量重建，根级文件退出候选面，决策 1 的收敛删除其行，同时 FTS 也不再含它。新增用例把这两段都钉住。

### 7. 核心卡列表的可见变化

`core/core_card.py::render_core_card` 的「关键经验卡」列表读取 `get_knowledge_card_metrics(limit=60)` 并按 `_is_renderable_card_path`（相对 `.md` 路径）过滤，不检查候选面。收敛后 7 条根目录核心文件的行消失，核心卡上不再出现它们（原 8 条离面行里另 1 条在 `raw-原始素材/` 下，按该过滤本就不渲染）。这是有意的可见变化：核心卡列出的应当是能被检索与调用的经验卡。既有依赖离面行渲染核心卡的用例随本次口径改写（见 evidence.md 的改写清单）。

### 8. 控制台 `update_knowledge_freshness_action` 不在本次收口范围

控制台的手动「核验 / 归档 / 恢复」动作按 `doc_path` 直接写行（可以给任意路径建行，包括离面路径、私密页或不存在的路径）。本轮按协调者口径不改它；由此产生的行属于操作者显式动作的结果，会在下一次真实全量重建时被决策 1 的收敛删掉。是否限制控制台动作的目标已列 Open Questions，留给后续变更。

### 9. 验证方式与证据等级

- **test**：新增 `tests/test_knowledge_ledger_surface.py`，覆盖：全量重建删除离面行（文件仍在）、孤儿行、私密候选行、保留活跃候选行与核心卡变化；空根 / 全零字节守卫不删与开关打开；增量不删离面 / 孤儿行；增量删刚变为私密的候选行、新建私密页无行、私密页改回后按日期重新登记；宽松根根级行保留与 schema 出现后删除；写入路径新建私密页无行、更新为私密页删行（`sync_fts` 两态）、更新回滚不写回；三个归因写入点 × {在索引无行 → 建行；不在索引无行（离面、私密、不存在）→ 不建行；已有行 → 无论是否在索引都照常累加}。每项都带「去掉实现即失败」的反证（在新实现的 revert 上跑的失败数记入 evidence.md）。
- **test**：改写 `tests/test_knowledge_freshness_ledger.py` 中钉住旧口径的一例与依赖归因给无索引文档造行的既有用例；`python scripts/verify_repo.py --frontend` 与 `openspec validate --all --strict` 全绿。
- **real（隔离沙箱，非现役服务）**：仓库外临时目录里对运行库与知识根副本做完整重建（真实 `KnowledgeSinkAdapter`）、归因回放（离面路径与私密页调用后台账行数不变；在 FTS 的无日期候选页调用后建行）、以及合成场景（收敛、守卫、增量、宽松根、私密切换、写入路径、归因矩阵）改动前 / 改动后各跑一遍。
- **real（现役）**：按本轮约束不写运行库、不重启现役 `serve`；现役收敛证据由维护者合入后在下次真实重建时补做（tasks 留空）。

## Risks / Trade-offs

- [删除离面行与私密行的 `surface_count` / `helped_count` 统计] → 这些统计从此只描述检索面上的知识卡，正是本次目的；被删路径不是可检索的候选页。
- [归因不再为离面路径建行] → 显式结果里点名根目录核心文件（如 `.wiki-schema.md`、`AGENTS.md`）时不再产生 `helped_count` 记录；这是「台账面 = 候选面」的直接代价。
- [归因调用出现无行路径时多一次 FTS 扫描] → 仅当该次调用里存在没有行的路径；副本上 1010 行约 11 ms；无行路径通常是刚进入索引的无日期页，第一次归因建行后不再触发。
- [回滚不恢复写入时删掉的私密页台账行] → 回滚恢复文件字节后，下一次同步按日期重新登记；无日期页面要等下一次归因。规格已写明例外。
- [控制台手动动作仍可给任意路径建行] → 下一次真实全量重建删除；列 Open Questions。
- [核心卡列表少了原来被列出的根目录核心文件] → 有意；核心卡与台账、检索面口径统一。
- [增量同步只处理「发生变化的文件」] → 私密页转型必须伴随文件 mtime / size 变化才会被增量同步重读（编辑器保存与写入路径都会）；不经过磁盘变化的状态只能由全量重建收敛。

## Migration Plan

无数据迁移、无新增配置键、无一次性命令。合入后在下次 `serve` 重启或任意一次全量同步时自动收敛现役库：副本回放显示台账减少 8 行（全部是 `fresh` 的离面行，其中 7 条在核心卡上渲染），`knowledge_fts` 行数不变，12 篇私密页没有行可删。回滚即撤回 `knowledge_index.py`、`knowledge_write.py`、`knowledge_repo.py` 的改动。

## Open Questions

1. **控制台 `update_knowledge_freshness_action` 的建行范围**：它可以为任意 `doc_path` 建行（离面路径、私密页、磁盘上不存在的路径），本轮不改。建议：后续若有控制台入口对离面 / 私密路径做手动动作的需要，再限定目标为候选面上的文档；在下一次真实全量重建只保留当前口径的收敛。
2. **被收敛掉的离面行是否需要保留统计**：本轮直接删除（含 `helped_count`）；若以后要让根目录核心文件参与「经验卡调用记录」，应把它们纳入候选面而不是恢复离面建行。
