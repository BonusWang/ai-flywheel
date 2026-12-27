# 知识新鲜度台账：控制台预检契约增量规格

## MODIFIED Requirements

### Requirement: 知识保鲜台账同步 Wiki 归档状态并尊重人工/自动归档边界
系统 SHALL 在 `sync_fts_index` 扫描挂载知识库时同步文档 frontmatter 中的 `status` 与 `last_verified` 到 `knowledge_card_metrics` 台账。文档状态到台账状态的映射 MUST 来自同一份共享常量（`adapters/knowledge_types.py` 的 `TERMINAL_STATUS_LEDGER`），同步的索引排除、台账同步与写入路径的初始状态 MUST 共用它：
- 终态文档状态折叠为台账终态：`archived` 记为 `archived`，`superseded` 记为 `superseded`，`retired`、`deprecated` 与 `placeholder` 均记为 `archived`；台账状态词表不变（仍为 `fresh` / `needs_recheck` / `superseded` / `archived`），MUST NOT 为它们新增台账状态，既有以 `archived` / `superseded` 判定的消费点（过期判定、控制台分桶、核心卡、Dream、回执）MUST 继续按这两个台账终态工作；
- `snapshot` 与 `process_data` MUST NOT 折叠为台账终态：它们不写入台账终态，台账中已有的行 MUST 保持同步前的状态；
- 当源文档 frontmatter 的 `status` 属于上述终态文档状态时，系统 MUST 将对应台账记录的 `freshness_state` 同步为映射后的台账终态，使其自动退出「待复核」清单并计入已归档；
- 当某篇文档在飞轮台账中已处于 `archived` 或 `superseded` 时，常规 FTS 同步 MUST 保持其归档状态不变，仅当源文档 frontmatter 出现严格更新的 `last_verified` 日期（且 `status` 映射出的台账终态为空，即不是终态文档状态）时才自动重新激活为 `fresh`。

#### Scenario: Wiki 源文件标记 status archived 后同步退出待复核
- **WHEN** 某篇过期笔记的 Markdown frontmatter 被更新为 `status: archived` 并触发 `sync_fts_index()`
- **THEN** `knowledge_card_metrics` 中该文档的 `freshness_state` 必须更新为 `archived`
- **AND** `GET /api/site/knowledge` 中该文档的 `is_expired` 必须为 `false`，不再计入 `expired_total`

#### Scenario: 已在飞轮台账归档的笔记在源文件未更新时保持归档，源文件更新后自动重新激活
- **WHEN** 某篇笔记在飞轮台账被标为 `archived`，其源文件 `last_verified` 未变化时执行 `sync_fts_index()`
- **THEN** 该笔记在台账中必须保持 `archived` 不被覆盖回 `fresh`
- **AND** 当源文件 `last_verified` 更新为更晚日期后再次同步，该笔记必须重新激活为 `fresh` 并重算 `valid_until`

#### Scenario: retired / deprecated / placeholder 页同步后折叠为 archived 并进入已归档
- **WHEN** 某篇台账为 `fresh` 或无台账行的文档 frontmatter 为 `status: retired`（或 `deprecated`、`placeholder`）并触发 `sync_fts_index()`
- **THEN** `knowledge_card_metrics` 中该文档的 `freshness_state` 必须为 `archived`，`is_expired` 为 `false`
- **AND** 它 MUST NOT 进入 `GET /api/site/knowledge` 的待复核桶，而 MUST 出现在已归档桶中
- **AND** 当源文档随后改为 `status: active` 且 `last_verified` 严格晚于台账记录时，再次同步后该行 MUST 变为 `fresh`

#### Scenario: snapshot 与 process_data 不折叠为台账终态
- **WHEN** 文档 frontmatter 为 `status: snapshot` 或 `status: process_data`，台账中该文档的行同步前为 `fresh`，执行 `sync_fts_index()`
- **THEN** 该文档的台账 `freshness_state` 保持 `fresh` 不变，不被改写为 `archived` 或 `superseded`

### Requirement: 台账归档或替代的知识卡片退出全文检索召回
系统 SHALL 确保在 `knowledge_card_metrics` 台账中处于 `archived` 或 `superseded` 状态的知识卡片，以及 frontmatter `status` 为终态文档状态（`archived` / `superseded` / `retired` / `deprecated` / `placeholder`，即 `TERMINAL_STATUS_LEDGER` 映射到台账终态的文档状态）的知识卡片，立即退出全文检索与预检召回：
- `search_knowledge_fts` 与 `_search_knowledge_like` MUST 过滤掉 `knowledge_card_metrics.freshness_state IN ('archived', 'superseded')` 的文档，使周五蒸馏自动归档与控制台手动归档在下次全量重建索引前即刻生效；
- `sync_fts_index` MUST 在构建 `knowledge_fts` 前读取既有台账状态，排除仍保持 `archived` / `superseded`（且源文档 `last_verified` 未严格晚于台账记录）的卡片，以及 frontmatter `status` 映射为台账终态的文档（无论知识根是否挂了 Wiki schema）；
- 当卡片通过控制台 `restore` 或源文档 `last_verified` 严格更新恢复为 `fresh` 时，系统 MUST 恢复其全文检索召回。

#### Scenario: 周五蒸馏或控制台归档后立即退出检索，恢复后立即可召回
- **WHEN** 一篇活跃知识卡片被台账归档（手动 `archive` 或周五蒸馏 `auto_archive_stale_zero_help_cards`）
- **THEN** 即使尚未执行 `sync_fts_index`，`search_knowledge_fts` 与 `preflight_activate` MUST 不再返回该卡片
- **AND** 执行 `sync_fts_index` 后 `knowledge_fts` 中不再保留该卡片记录；若随后在台账 `restore` 或磁盘 `last_verified` 严格更新并重同步，该卡片 MUST 恢复可检索

#### Scenario: frontmatter 为 retired / deprecated / placeholder 的文档不进入全文检索
- **WHEN** 一篇 `status: retired`（或 `deprecated`、`placeholder`）的文档触发 `sync_fts_index()`
- **THEN** `knowledge_fts` 中 MUST NOT 出现该文档，无论知识根是否挂了 Wiki schema
- **AND** 当源文档改为 `status: active` 且 `last_verified` 严格晚于台账记录后再次同步，该文档恢复可检索

### Requirement: 空知识根目录不覆盖既有知识索引

`sync_fts_index` 在本次同步决定全量重建时，MUST 在读取任何页面之前判定知识根目录是否为空。「空」指根目录下没有候选文件，或候选文件全部为 0 字节；该判定 MUST 只依据文件 `stat` 的结果，MUST NOT 为了判定而读取页面内容。判定为空、`knowledge_fts` 现有行数大于 0 时，系统 MUST 跳过本次重建：

- `knowledge_fts` 的每一行与 `knowledge_card_metrics` 台账 MUST 保持不变，`sync_fts_index` MUST 返回保留的行数；
- 系统 MUST 记录一条 WARNING 级日志，内容 MUST 同时包含知识根路径、保留的行数、候选文件数和放行办法（恢复根目录后再次同步，或打开 `knowledge_sink.allow_empty_root_rebuild`）；其中候选文件数 MUST 能让读者分清「根目录下没有候选文件」与「候选文件都在但全部为 0 字节」；
- 跳过 MUST NOT 留下「已同步」的快照：根目录恢复后，下一次 `sync_fts_index` MUST 照常按磁盘内容重建。

知识根目录为空（没有候选文件，或候选文件全部为 0 字节）且放行开关 `knowledge_sink.allow_empty_root_rebuild` 关闭时，`knowledge_card_metrics` 台账 MUST 同样保持不变：即使 `knowledge_fts` 为空表（守卫因为没有可保留的行而放行），系统 MUST NOT 清理台账行，也 MUST NOT 记录上述 WARNING。

只在全量重建真正执行、且知识根目录可用（候选文件里至少有一个不是 0 字节，或放行开关打开）时，系统 MUST 在全量重建分支清理孤儿台账行：

- 孤儿行指 `knowledge_card_metrics` 中 `doc_path` 不在本次同步的候选文件集合里、且按知识根下的相对路径解析后确认文件不存在（`stat` 报 `FileNotFoundError`）的行；系统 MUST 删除这些行；
- 文件仍然存在的台账行 MUST 保留，即使它不在候选面内（如根目录核心文件或 `raw-原始素材/` 下的文件）；无法确认不存在（权限错误等其它 `OSError`、解析报错或路径越出知识根目录）的行 MUST 保留；
- 孤儿行清理 MUST 只发生在全量重建分支；进程内增量同步 MUST NOT 清理台账行，孤儿行在下一次全量重建时清理。

候选文件里只要有一个不是 0 字节，或表本来为空（首次运行）时，全量重建与增量同步对 `knowledge_fts` 的行为 MUST 与没有该防护时完全一致。

#### Scenario: 知识根工作树被删后重启保留索引并告警
- **WHEN** 知识索引已有 N 篇文档，知识根目录被整个删除或被清空，随后进程重启并执行启动同步
- **THEN** 不发生整表重建，`knowledge_fts` 仍为 N 行且逐行内容不变，`sync_fts_index` 返回 N
- **AND** 记录一条 WARNING，包含知识根路径、保留的 N 行与放行开关名 `knowledge_sink.allow_empty_root_rebuild`

#### Scenario: 候选文件全部为零字节时重启保留索引并告警
- **WHEN** 知识索引已有 N 篇文档，知识根目录下的候选文件都还在但全部变成 0 字节，随后进程重启并执行启动同步
- **THEN** 不发生整表重建，`knowledge_fts` 仍为 N 行且逐行内容不变，`sync_fts_index` 返回 N，原有文档仍可检索
- **AND** 记录一条 WARNING，包含知识根路径、保留的 N 行、候选文件数 N（「没有候选文件」时该数为 0）与放行开关名 `knowledge_sink.allow_empty_root_rebuild`

#### Scenario: 告警出现在未配置日志的启动输出里
- **WHEN** 进程启动时的首次同步命中上述情况，且进程没有配置任何日志处理器
- **THEN** 该 WARNING 出现在进程的标准错误输出中

#### Scenario: 根目录恢复后照常重建
- **WHEN** 上述跳过发生后，知识根目录的文档被恢复，再次执行 `sync_fts_index`
- **THEN** 索引按磁盘内容重新建立，原有文档恢复可检索

#### Scenario: 放行开关打开时照常重建为空
- **WHEN** `knowledge_sink.allow_empty_root_rebuild` 为真，候选文件数为 0 且表内有 N 行
- **THEN** 全量重建照常执行，`knowledge_fts` 变为 0 行，`sync_fts_index` 返回 0，且不记录上述 WARNING
- **AND** 文件已不存在的台账行按孤儿规则被清理

#### Scenario: 首次运行空表空目录
- **WHEN** `knowledge_fts` 为空表，知识根目录没有任何候选文件
- **THEN** `sync_fts_index` 不报错、返回 0，行为与变更前一致，且不记录上述 WARNING

#### Scenario: 零字节形态下放行开关打开时照常重建
- **WHEN** `knowledge_sink.allow_empty_root_rebuild` 为真，表内有 N 行，知识根目录下的候选文件全部为 0 字节
- **THEN** 全量重建照常执行，索引等于本次从磁盘读出的结果，`sync_fts_index` 返回本次重建写入的行数，且不记录上述 WARNING

#### Scenario: 首次运行空表遇到零字节文件
- **WHEN** `knowledge_fts` 为空表，知识根目录下的候选文件全部为 0 字节
- **THEN** `sync_fts_index` 不报错，重建照常执行，结果与没有该防护时一致，且不记录上述 WARNING

#### Scenario: 候选文件里只要有一个不是零字节时不受影响
- **WHEN** 表内有 N 行，本次同步决定全量重建，且根目录下至少有一个候选文件不是 0 字节（其余候选文件可以是 0 字节）
- **THEN** 重建照常进行，索引等于本次从磁盘读出的结果，不记录上述 WARNING

#### Scenario: 进程内增量同步不受影响
- **WHEN** 同一进程内已同步 N 篇，随后没有 schema 的知识库下文档被全部删除（Wiki schema 签名未变），再次执行 `sync_fts_index`
- **THEN** 仍按增量同步移除对应行，行为与变更前一致，不记录上述 WARNING

#### Scenario: 空根守卫触发时台账不被清理
- **WHEN** 台账中有文件已不存在的孤儿行，知识根目录被整个删除或清空（或候选文件全部为 0 字节），新运行时执行全量同步命中守卫
- **THEN** `knowledge_card_metrics` 的行数与逐行内容保持不变，孤儿行不被删除
- **AND** 正向对照：根目录恢复后下一次全量同步真正执行，文件已不存在的孤儿行被删除

#### Scenario: 空表遇到空根时重建照常但不清理台账
- **WHEN** `knowledge_fts` 为空表、知识根目录没有任何带内容的候选文件、放行开关关闭，而台账中仍有行
- **THEN** 全量重建照常执行并返回 0，不记录上述 WARNING
- **AND** `knowledge_card_metrics` 的行数与逐行内容保持不变

#### Scenario: 真实重建删除文件已不存在的孤儿行并保留文件仍在的行
- **WHEN** 知识根目录可用（至少一个候选文件带内容），台账中既有文件已删除的孤儿行，也有文件仍存在但不在候选面内的行（如根目录核心文件或 `raw-原始素材/` 下的文件），执行全量同步
- **THEN** 文件已不存在的孤儿行 MUST 从 `knowledge_card_metrics` 删除
- **AND** 文件仍在的行 MUST 保留且逐行不变
- **AND** 把已删除的文件写回后再次全量同步，该路径的台账行重新建立为 `fresh`

#### Scenario: 进程内增量同步不清理孤儿台账行
- **WHEN** 同一进程内已同步，随后删掉一篇带台账行的文档并再次执行 `sync_fts_index`
- **THEN** 全文索引按增量同步移除该文档的行，该路径的台账行保持原样到下一次全量重建
