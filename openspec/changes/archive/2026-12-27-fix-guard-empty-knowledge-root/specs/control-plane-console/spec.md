# 空知识根目录防护：控制台预检契约增量规格

## ADDED Requirements

### Requirement: 空知识根目录不覆盖既有知识索引

`sync_fts_index` 在本次同步决定全量重建时，MUST 先统计知识根目录下的候选文件数。候选文件数为 0 且 `knowledge_fts` 现有行数大于 0 时，系统 MUST 跳过本次重建：

- `knowledge_fts` 的每一行与 `knowledge_card_metrics` 台账 MUST 保持不变，`sync_fts_index` MUST 返回保留的行数；
- 系统 MUST 记录一条 WARNING 级日志，内容 MUST 同时包含知识根路径、保留的行数和放行办法（恢复根目录，或打开 `knowledge_sink.allow_empty_root_rebuild`）；
- 跳过 MUST NOT 留下「已同步」的快照：根目录恢复后，下一次 `sync_fts_index` MUST 照常按磁盘内容重建。

候选文件数大于 0，或表本来为空（首次运行）时，全量重建与增量同步的行为 MUST 与本变更之前完全一致。

#### Scenario: 知识根工作树被删后重启保留索引并告警
- **WHEN** 知识索引已有 N 篇文档，知识根目录被整个删除或被清空，随后进程重启并执行启动同步
- **THEN** 不发生整表重建，`knowledge_fts` 仍为 N 行且逐行内容不变，`sync_fts_index` 返回 N
- **AND** 记录一条 WARNING，包含知识根路径、保留的 N 行与放行开关名 `knowledge_sink.allow_empty_root_rebuild`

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

#### Scenario: 根目录仍有候选文件时不受影响
- **WHEN** 表内有 N 行，本次同步决定全量重建且根目录下仍有候选文件
- **THEN** 重建照常进行，索引等于本次从磁盘读出的结果，不记录上述 WARNING

#### Scenario: 进程内增量同步不受影响
- **WHEN** 同一进程内已同步 N 篇，随后没有 schema 的知识库下文档被全部删除（Wiki schema 签名未变），再次执行 `sync_fts_index`
- **THEN** 仍按增量同步移除对应行，行为与变更前一致，不记录上述 WARNING

### Requirement: 空根目录重建放行开关

`KnowledgeSinkConfig` MUST 提供 `knowledge_sink.allow_empty_root_rebuild: bool = False`，并同步写入 `flywheel.yaml.example` 的默认值与注释；`flywheel config explain` MUST 报告该键的现行取值与来源。

#### Scenario: 开关默认关闭并可在示例配置中找到
- **WHEN** 以默认值构造配置，并读取 `flywheel.yaml.example`
- **THEN** `knowledge_sink.allow_empty_root_rebuild` 默认为 `false`，示例配置给出同名键与 `false`
- **AND** `flywheel config explain --json` 的条目里包含该键，值为 `false`、来源为 `default`

#### Scenario: 配置文件打开开关后如实报告
- **WHEN** `flywheel.yaml` 写有 `knowledge_sink.allow_empty_root_rebuild: true`
- **THEN** `flywheel config explain --json` 对该键报告 `true`，来源为 `yaml`
