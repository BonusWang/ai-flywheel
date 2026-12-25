## ADDED Requirements

### Requirement: P04 使用已批准快照，不重新生成日期路径
对已批准的 `knowledge_doc` 计划项，P04 SHALL 按批准时的 `relative_path` 与 `content_preview` 写入，MUST NOT 在审批后重新规范化正文、重新生成 `record_id`、`event_date` 或路径，MUST NOT 再次调用归一化入口。P04 仍 MUST 复核路由仍然成立、索引副作用仍在批准范围内；复核不通过时按既有契约跳过或失败关闭并留回执。

#### Scenario: 跨日审批后写入仍使用批准日期
- **WHEN** 一个包含 `project-practice-lite` 草稿的批次在 12-14 进入待审批，12-15 才被批准
- **THEN** P04 写入的路径、`record_id`、`event_date` 与索引条目仍为批准快照中的 12-14 值，P04 不再因跨日重算而报 `not in the approved write scope`

#### Scenario: 已批准的常规 T5b 卡片不被重写
- **WHEN** P03 规范化后的 T5b 正文通过写前校验并进入批准快照
- **THEN** P04 不调用归一化器改写这份正文，写入字节与 `content_preview` 完全一致
