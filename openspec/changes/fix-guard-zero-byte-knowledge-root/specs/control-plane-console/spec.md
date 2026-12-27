# 全零字节知识根防护：控制台预检契约增量规格

## MODIFIED Requirements

### Requirement: 空知识根目录不覆盖既有知识索引

`sync_fts_index` 在本次同步决定全量重建时，MUST 在读取任何页面之前判定知识根目录是否为空。「空」指根目录下没有候选文件，或候选文件全部为 0 字节；该判定 MUST 只依据文件 `stat` 的结果，MUST NOT 为了判定而读取页面内容。判定为空、`knowledge_fts` 现有行数大于 0 时，系统 MUST 跳过本次重建：

- `knowledge_fts` 的每一行与 `knowledge_card_metrics` 台账 MUST 保持不变，`sync_fts_index` MUST 返回保留的行数；
- 系统 MUST 记录一条 WARNING 级日志，内容 MUST 同时包含知识根路径、保留的行数、候选文件数和放行办法（恢复根目录后再次同步，或打开 `knowledge_sink.allow_empty_root_rebuild`）；其中候选文件数 MUST 能让读者分清「根目录下没有候选文件」与「候选文件都在但全部为 0 字节」；
- 跳过 MUST NOT 留下「已同步」的快照：根目录恢复后，下一次 `sync_fts_index` MUST 照常按磁盘内容重建。

候选文件里只要有一个不是 0 字节，或表本来为空（首次运行）时，全量重建与增量同步的行为 MUST 与没有该防护时完全一致。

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
