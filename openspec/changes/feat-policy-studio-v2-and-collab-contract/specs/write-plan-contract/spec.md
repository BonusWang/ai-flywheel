# 写入计划契约增量：类型专属结构与规则载荷诚实性

## ADDED Requirements

### Requirement: 知识文档按 Wiki 页面类型专属结构生成
P03 提示词 SHALL 区分 Wiki 页面类型专属结构与通用笔记结构：路由到声明了自身结构的页面类型（如 `incident`、T5、T5b、项目领域页或卡片模板）的 `knowledge_doc`，其 `content_preview` MUST 只按该类型的合同生成，MUST NOT 附加通用笔记的"适用前提与失效条件"与"分歧与反例"两段；只有没有专属结构的通用笔记才使用默认 frontmatter 与这两段。

#### Scenario: 事故卡不被要求附加通用两段
- **WHEN** 挂载了提供 `incident` 页面类型的 Wiki 并构造 P03 提示词
- **THEN** 提示词 MUST 说明事故卡按其五段结构生成，且不附加通用笔记的两段

#### Scenario: 通用笔记仍要求两段
- **WHEN** 构造 P03 提示词
- **THEN** 提示词 MUST 说明没有专属结构的通用笔记使用"适用前提与失效条件"与"分歧与反例"两段

### Requirement: 规则载荷归一化不补口号式检查项
`normalize_rule_payload` SHALL 只保留载荷中实际给出的检查项（别名键映射照常生效），MUST NOT 在检查项为空时补入通用口号。归一化结果 MUST 仍能通过 `CreateRuleRequest` 校验。

#### Scenario: 没有检查项的规则载荷保持为空
- **WHEN** 计划项的 `rule_payload` 与 `summary` 都没有可用的检查项
- **THEN** 归一化结果的 `checklist` MUST 为空列表

#### Scenario: 别名键仍然映射为检查项
- **WHEN** 载荷带有 `scope` 与 `requirement` 字符串
- **THEN** 归一化结果的 `checklist` MUST 包含由它们映射出的条目
