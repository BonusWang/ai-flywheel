# 沉淀队列增量：已结算状态不称为"已沉淀"

## MODIFIED Requirements

### Requirement: 撤回再输入与增量水位线
系统 SHALL 支持对话在归档后被撤回、继续输入并再次归档的完整闭环，不得丢失已回顾结算的历史或重复生成冗余排队项。队列状态 `processed` 表示该区间已被回顾并完成队列结算，MUST NOT 表述为已经生成沉淀产物；是否生成文档以 P04 写入记录为准。

#### Scenario: 未消费项撤回后再次归档不产生重复排队
- **WHEN** 某会话归档进入 `queued`（`rev 1`）后触发 `WITHDRAW`，随后追加新对话再次触发 `ARCHIVE`
- **THEN** 原 `rev 1` 必须保持 `withdrawn` 状态不被消费，新归档必须以 `rev 2` 进入 `queued`

#### Scenario: 已回顾结算的会话续聊后再归档仅针对增量入队
- **WHEN** 某会话 `rev 1` 已完成回顾结算（`status = "processed"`）并记录消费水位线，随后会话新增多轮对话再次归档
- **THEN** 系统必须保留 `rev 1` 的 `processed` 记录与批次归属，并为新增区间生成 `rev 2`（`consumed_from_turn` 接续上次水位线）进入 `queued`
- **AND** 若内容哈希相比已消费水位线无任何变化，则不得重复入队
