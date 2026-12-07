# 数据建模增量：队列状态口径校准

## ADDED Requirements

### Requirement: 队列已结算状态标签不夸大产物完成
内置字典中队列状态 `processed` 的中文标签 SHALL 为"已回顾结算"，其说明 SHALL 表述为"已回顾并完成队列结算，是否生成文档以 P04 写入记录为准"，MUST NOT 表述为"已沉淀"。

#### Scenario: 字典返回校准后的标签
- **WHEN** 读取内置字典的 `queue_status` 项
- **THEN** `processed` 的 `label_zh` MUST 为"已回顾结算"
