# 知识台账：离面归因行与私密页存量行收敛 —— 控制台预检契约增量规格

## MODIFIED Requirements

### Requirement: 空知识根目录不覆盖既有知识索引

`sync_fts_index` 在本次同步决定全量重建时，MUST 在读取任何页面之前判定知识根目录是否为空。「空」指根目录下没有候选文件，或候选文件全部为 0 字节；该判定 MUST 只依据文件 `stat` 的结果，MUST NOT 为了判定而读取页面内容。判定为空、`knowledge_fts` 现有行数大于 0 时，系统 MUST 跳过本次重建：

- `knowledge_fts` 的每一行与 `knowledge_card_metrics` 台账 MUST 保持不变，`sync_fts_index` MUST 返回保留的行数；
- 系统 MUST 记录一条 WARNING 级日志，内容 MUST 同时包含知识根路径、保留的行数、候选文件数和放行办法（恢复根目录后再次同步，或打开 `knowledge_sink.allow_empty_root_rebuild`）；其中候选文件数 MUST 能让读者分清「根目录下没有候选文件」与「候选文件都在但全部为 0 字节」；
- 跳过 MUST NOT 留下「已同步」的快照：根目录恢复后，下一次 `sync_fts_index` MUST 照常按磁盘内容重建。

知识根目录为空（没有候选文件，或候选文件全部为 0 字节）且放行开关 `knowledge_sink.allow_empty_root_rebuild` 关闭时，`knowledge_card_metrics` 台账 MUST 同样保持不变：即使 `knowledge_fts` 为空表（守卫因为没有可保留的行而放行），系统 MUST NOT 清理台账行，也 MUST NOT 记录上述 WARNING。

只在全量重建真正执行、且知识根目录可用（候选文件里至少有一个不是 0 字节，或放行开关打开）时，系统 MUST 在全量重建分支把 `knowledge_card_metrics` 台账收敛到候选面（候选面与非私密的定义见「知识保鲜台账只为候选面上的非私密文档保留行」）：

- 台账面即候选面：`doc_path` 不在本次同步候选文件集合里的台账行 MUST 全部删除——无论文件是否仍在磁盘上（文件已删除的、根目录核心文件、`raw-原始素材/` 等被排除路径下的文件同样删除）；
- 候选文件中 frontmatter 为私密凭据页（`core/privacy.py` 的 `is_sensitive_frontmatter`：`sensitivity: private_sensitive`，或 `contains_credentials` 为真）的台账行 MUST 删除：私密凭据页不持有台账行；
- 其余候选文件的台账行 MUST 保留，含终态折叠行与 `snapshot` / `process_data` 页的既有行；
- 这次收敛 MUST 只发生在全量重建分支；进程内增量同步 MUST NOT 清理不在候选面的行（它们在下一次全量重建时清理），候选页在磁盘上变为私密页时的删行按「知识保鲜台账只为候选面上的非私密文档保留行」执行。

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
- **AND** 台账中不在候选文件集合里的行（含文件已不存在的行）按全量重建的收敛规则被清理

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

#### Scenario: 真实重建把台账收敛到候选面并保留候选文件的行
- **WHEN** 知识根目录可用（至少一个候选文件带内容），台账中既有文件已删除的行，也有文件仍存在但不在候选面内的行（如根目录核心文件或 `raw-原始素材/` 下的文件），还有一篇 frontmatter 为私密凭据页的候选文件的台账行，以及活跃候选文件的行，执行全量同步
- **THEN** 文件已不存在的行、不在候选面内但文件仍在的行、私密凭据页的行 MUST 全部从 `knowledge_card_metrics` 删除
- **AND** 活跃候选文件的台账行 MUST 保留且逐行不变
- **AND** 把已删除的文件写回后再次全量同步，该路径的台账行重新建立为 `fresh`；私密凭据页改回非私密后再次全量同步，该路径的台账行按其 freshness 日期重新登记

#### Scenario: 进程内增量同步不清理孤儿台账行
- **WHEN** 同一进程内已同步，随后删掉一篇带台账行的文档并再次执行 `sync_fts_index`
- **THEN** 全文索引按增量同步移除该文档的行，该路径的台账行保持原样到下一次全量重建

## ADDED Requirements

### Requirement: 知识保鲜台账只为候选面上的非私密文档保留行

`knowledge_card_metrics` 的每一行 SHALL 对应候选面上的一个非私密文档。「候选面」由 `KnowledgeIndexMixin._iter_candidate_files` 定义：挂了 Wiki schema 时为 `formal_active` 范围声明的分区内的 Markdown 文件；未挂 schema 时为知识根下除 `raw` / `raw-原始素材` / `.wiki-tmp` / `.wiki-agent-memory` / `archive-*` 路径段外的全部 Markdown 文件。「非私密」指 frontmatter 不满足 `core/privacy.py` 的 `is_sensitive_frontmatter`（`sensitivity: private_sensitive`，或 `contains_credentials` 为真）。根目录核心文件（如 `README.md`、`AGENTS.md`）与 `raw-原始素材/` 下的文件不在候选面内，MUST NOT 持有台账行。

- 全量重建真正执行时，按「空知识根目录不覆盖既有知识索引」的收敛规则删除不在候选面的行与候选私密页的行；空根守卫触发、或空根且放行开关关闭时，台账 MUST 保持不变；
- 进程内增量同步遇到候选文件在磁盘上变为私密页（frontmatter 出现 `sensitivity: private_sensitive` 或 `contains_credentials` 为真）时，该路径若已有台账行 MUST 删除该行；增量同步 MUST NOT 删除不在候选面的行，也不为新建的私密页建行；
- 私密页改回非私密后按既有建行规则重新登记：带 freshness 日期字段的候选页由同步建行，无日期的候选页在进入 `knowledge_fts` 后由归因建行；
- 无 schema 的宽松知识根下，根级文件仍是候选：同步与归因都保留或更新它的既有行；Wiki schema 出现后根级文件退出候选面，下一次全量重建删除其行。

#### Scenario: 增量同步删除刚变为私密页的候选行
- **WHEN** 一篇带台账行的候选页经增量同步索引后，磁盘上的 frontmatter 被改为 `sensitivity: private_sensitive`（或 `contains_credentials: true`），同一进程内再次执行 `sync_fts_index`
- **THEN** 该路径的台账行 MUST 不存在，`knowledge_fts` 也不含该文档
- **AND** 同一根下其他候选页的台账行不变

#### Scenario: 新建或手工放入的私密页没有台账行
- **WHEN** 知识根下新增一篇 frontmatter 为私密凭据页的候选文件，执行全量或增量同步
- **THEN** `knowledge_fts` 与 `knowledge_card_metrics` 都不含该路径

#### Scenario: 私密页改回非私密后按日期重新登记
- **WHEN** 一篇刚被删去台账行的私密页改回非私密，再次执行 `sync_fts_index`
- **THEN** 带 freshness 日期字段的页面重新获得 `fresh` 台账行并回到 `knowledge_fts`；无日期的页面回到 `knowledge_fts` 但没有台账行，直到归属它的归因写入被调用

#### Scenario: 无 schema 的宽松根下根级文件仍是候选
- **WHEN** 知识根没有 Wiki schema，根目录下的 `README.md` 已有台账行（由带日期的同步或归因建立），执行同步
- **THEN** 该行 MUST 保留并照常更新，根级文件与其他文件一样进入 `knowledge_fts`

#### Scenario: schema 出现后根级文件的台账行在下一次全量重建被删除
- **WHEN** 无 schema 的宽松根下根级文件持有台账行，随后知识根挂上 Wiki schema（`formal_active` 分区存在），新运行时或 schema 签名变化后执行全量重建
- **THEN** 根级文件退出候选面：其台账行 MUST 被删除，`knowledge_fts` 也不含该文档；候选分区内页面的行不受影响

### Requirement: 归因写入只为已进入全文索引的文档建立台账行

知识台账的三个归因写入点——`record_knowledge_surfaces`（预检注入面计数）、`record_knowledge_usage`（调用与引用计数）、`refresh_knowledge_freshness`（自然结果后的时效续期）——SHALL 共用一个建行判定（`storage/db/knowledge_repo.py` 的 `_attribution_targets`）：写入时先查既有台账行，对没有行的路径再查 `knowledge_fts` 是否持有该文档。

- 已有台账行的路径 MUST 照常更新：`record_knowledge_surfaces` / `record_knowledge_usage` 累加计数并写时间戳，`refresh_knowledge_freshness` 更新 `last_verified_at` / `valid_until` 并置为 `fresh`（`archived` / `superseded` 的既有行仍按既有规则跳过）；无论该文档当时是否在 `knowledge_fts` 里；
- 没有台账行的路径只有在文档当前在 `knowledge_fts` 里时才 MUST 建立新行：`record_knowledge_surfaces` 建 `surface_count = 1` 的行，`record_knowledge_usage` 建 `helped_count = 1` 的行，`refresh_knowledge_freshness` 建带日期的 `fresh` 行并把该路径计入返回值；
- 没有台账行且不在 `knowledge_fts` 里的路径 MUST NOT 建立台账行：离面路径（根目录核心文件、`raw-原始素材/` 等）、私密凭据页、磁盘上不存在的路径都被静默跳过，`refresh_knowledge_freshness` 的返回值 MUST NOT 包含它们；
- 同步的建行规则不变：带 freshness 日期字段的候选页由同步建行，无日期的候选页进入 `knowledge_fts` 后由归因建行；
- 控制台 `update_knowledge_freshness_action` 不在这个判定内（仍可为任意路径建行，见 design 的 Open Question）；这类行在下一次真实全量重建时被收敛规则删除。

#### Scenario: 在索引且无行的无日期候选页，三个归因写入点各自建行
- **WHEN** 一篇无 freshness 日期字段的候选页已在 `knowledge_fts` 里且没有台账行，分别调用 `record_knowledge_surfaces`、`record_knowledge_usage`、`refresh_knowledge_freshness`
- **THEN** `record_knowledge_surfaces` 建出 `surface_count = 1` 的行，`record_knowledge_usage` 建出 `helped_count = 1` 的行（被引用的路径 `cited_count = 1`），`refresh_knowledge_freshness` 建出带 `last_verified_at` / `valid_until` 的 `fresh` 行并把该路径列入返回值

#### Scenario: 不在索引且无行的路径，三个归因写入点都不建行
- **WHEN** 对没有台账行、也不在 `knowledge_fts` 里的路径（根目录核心文件等离面路径、私密凭据页、磁盘上不存在的路径）分别调用三个归因写入点
- **THEN** `knowledge_card_metrics` 行数不变，这些路径都没有台账行，`refresh_knowledge_freshness` 的返回值不含它们

#### Scenario: 已有行的路径不论是否在索引都照常更新
- **WHEN** 对已有台账行的路径（包括不在 `knowledge_fts` 里的离面路径）分别调用三个归因写入点
- **THEN** `record_knowledge_surfaces` / `record_knowledge_usage` 的计数照常加一，`refresh_knowledge_freshness` 照常更新日期并置为 `fresh` 且把路径列入返回值
- **AND** 已有终态（`archived` / `superseded`）的行仍按既有规则在 `refresh_knowledge_freshness` 中被跳过

#### Scenario: 台账收敛后核心卡不再列出台账外的离面路径
- **WHEN** 核心卡渲染前，台账里有一条属于根目录核心文件（离面）的记录，随后一次全量重建把台账收敛到候选面
- **THEN** 渲染出的核心卡不再列出该路径，候选面上活跃卡片的列出不受影响
