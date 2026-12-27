# 知识新鲜度台账：写入门禁契约增量规格

## MODIFIED Requirements

### Requirement: 写入后的索引同步与时效登记
每次写入结束后（含回滚后）系统 SHALL 重建知识全文索引：挂载 Schema 时只索引 `formal_active` 范围声明的分区，并排除归档 / 退役 / 占位等状态、重定向页、`raw` / `archive-*` 路径与私密凭据页。写入成功时 MUST 按文档 frontmatter 登记时效：`freshness_tier` 默认 `evolving`（非法取值按 `evolving`），`valid_until` 缺省时按档位对应天数推算（30 / 90 / 180 天）。

登记的台账初始状态 MUST 按共享的文档状态到台账状态映射（`adapters/knowledge_types.py` 的 `TERMINAL_STATUS_LEDGER`）决定，与 `sync_fts_index` 的终态口径共用同一来源：

- `status` 为 `archived` 时记 `archived`，为 `superseded` 时记 `superseded`，为 `retired`、`deprecated` 或 `placeholder` 时记 `archived`；
- 其余状态（含 `active`、`snapshot`、`process_data` 与缺省）记 `fresh`；
- 私密凭据页 MUST NOT 登记台账行（与变更前一致）。

#### Scenario: 写入成功后登记时效
- **WHEN** 文档通过全部门禁并成功落盘
- **THEN** 该路径的时效记录被写入（档位、最近核验日、有效期），状态为 fresh

#### Scenario: 写入终态文档时初始状态按共享映射登记
- **WHEN** 写入成功的文档 frontmatter 为 `status: retired`、`deprecated` 或 `placeholder`（或 `archived`、`superseded`）
- **THEN** 该路径的台账初始 `freshness_state` 为 `archived`（`superseded` 时为 `superseded`），不是 `fresh`
- **AND** 随后一次全量同步后该行保持同一终态，且该文档不进入 `knowledge_fts`

### Requirement: P04 合批 D2 Postflight 与全批逆序 Preimage 回滚

系统 SHALL 支持在 P04 多文档写入批次中以 1 次批前 preflight 与 1 次批末合批 postflight 替代逐文档 O(2N) 验收，并在任何验收失败时按逆序完整回滚本批所有文档与共享索引。

- `KnowledgeSinkConfig` MUST 提供 `batch_postflight: bool = True` 配置项并同步写入 `flywheel.yaml.example`。
- 启用 `batch_postflight` 且本批实际写入多篇 `knowledge_doc` 时，P04 MUST 仅在批前调用 1 次 `run_preflight()`、批末对合并后的 `write_set` 调用 1 次 `run_postflight()`；每篇文档写入时仍 MUST 独立执行隐私门禁、写前 schema 校验、原子写入、回读校验与 `topic_lint`。
- 当合批 `run_postflight()` 失败或批内出现未验证异常时，系统 MUST 按逆序恢复本批每篇文档及受影响索引文件的 preimage 字节，并调用 `resync_after_rollback()`。
- 回滚一个新建文档（`preimage_bytes` 为空、文档被删除，回滚结果 `document.state == "deleted_new_file"`）时，系统 MUST 同时删除该路径在 `knowledge_card_metrics` 中的台账行，并在该条回滚结果中记录 `freshness_ledger`（`deleted` / `kept` / `error`）；回滚已有文档（恢复 preimage）或删除失败（`rollback_failed`）时 MUST NOT 删除台账行；台账清理出错 MUST NOT 覆盖或中断回滚结果本身，仅在 `freshness_ledger` 记为 `error`。

#### Scenario: 多文档批次仅触发一次 preflight 与一次合批 postflight
- **WHEN** `batch_postflight=True` 且 P04 批准写入 3 篇知识文档（含共享笔记索引更新）
- **THEN** `run_preflight` 与 `run_postflight` 各仅调用 1 次，合批 postflight 路径集合包含全部 3 篇文档与索引文件，且落盘文件均为 LF 换行

#### Scenario: 合批 postflight 失败时逆序回滚全部文档与连续修改的共享索引
- **WHEN** 同一批更新 1 篇已有文档并新建 2 篇同项目实战笔记（连续两次追加同一 `笔记索引.md`），随后合批 postflight 返回阻断失败
- **THEN** 2 篇新建文档被删除，已有文档与共享 `笔记索引.md` 均逐字节恢复到批前 preimage，`resync_after_rollback` 被调用，批次终态为 `FAILED`

#### Scenario: 回滚新建文档时同步清理其台账行
- **WHEN** 批内新建的文档已登记台账行，随后批末合批 postflight 失败触发回滚（或直接调用 `rollback_deferred_writes`）
- **THEN** 新建文档被删除，其路径在 `knowledge_card_metrics` 中的行 MUST 不再存在，该回滚条目记录 `freshness_ledger.state == "deleted"`
- **AND** 同一批中被更新（恢复 preimage）的已有文档的台账行 MUST 保留
