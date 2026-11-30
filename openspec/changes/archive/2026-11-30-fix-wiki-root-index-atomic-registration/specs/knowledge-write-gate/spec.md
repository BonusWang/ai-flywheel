# knowledge-write-gate Specification (Delta)

## ADDED Requirements

### Requirement: 非项目正式页与挂载 Wiki 根索引原子登记
当 Schema 治理的挂载 Wiki 在 `core_contract.core_files` 中存在根分类索引（`type: index`），且 P04 写入的是 `formal_active` 范围内非项目分区（不在 `partition_contract.families.project` 内）且状态属于该页面类型 `indexable_status` 的正式页面（如 `incident` 事故卡）时，系统 SHALL 在同一受控补偿事务中确保该根索引正文包含指向该页面的路径限定 WikiLink（`- [[<相对路径去后缀>|<文件名>]]`）：

- P03 路由规划阶段 MUST 预计算该根索引副作用（`kind="wiki_index_entry"`）并记录在计划项 `side_effects` 中，同时计入单批物理写入路径上限；
- P04 写入前 MUST 核验该根索引副作用在已批准写入范围内，并通过跨进程文件锁串行执行读改写；同一页面已有路径限定链接时 MUST 视为已登记（`already_present`），不得重复插入；
- 写入成功时 MUST 将主文档与根索引一并传入 D2 后检的 `--write-set`；主文档写入、回读校验、topic lint 或 D2 后检任一步失败时，系统 MUST 将主文档与根索引同时回滚至写前字节（preimage），再执行回滚后索引重同步；
- 挂载 Wiki 不存在根 `type: index` 文件时，系统 MUST 视为无需根索引登记，保持既有写入行为不变；
- 直接以 `knowledge_doc` 指向根索引文件的写入 MUST 继续被前缀白名单与核心文件门禁（`CORE_FILE_BLOCKED`）阻断。

#### Scenario: 事故卡写入时原子登记到根索引并一并送入 D2 后检
- **WHEN** 挂载 Wiki 存在根 `type: index` 文件，且 P03 规划的两张事故卡经人工审批进入 P04
- **THEN** P03 为每张事故卡预览 `wiki_index_entry` 副作用；P04 串行向根索引对应分区追加两条路径限定 WikiLink，并将卡片与根索引路径一并传入 D2 后检；重复规划已登记卡片时返回 `already_present`

#### Scenario: D2 后检阻断时主文档与根索引双路径回滚
- **WHEN** 事故卡与根索引写入后 D2 后检返回阻断
- **THEN** 新建事故卡被删除且根索引恢复至精确写前字节，批次回退为 `FAILED`
