# rule-lineage Delta Specification

## REMOVED Requirements

### Requirement: 核心索引卡如实显示缺检查项与回执口径
**Reason**: 核心索引卡不再渲染 Skill 实效账本，「成功回执」计数文案失去承载；缺检查项的如实显示保留。
**Migration**: 由「核心索引卡如实显示缺检查项且不显示 Skill 使用计数」取代：保留缺检查项的显示口径，并约定卡片不出现任何 Skill 调用 / 成功回执 / 失败计数或健康态。

## ADDED Requirements

### Requirement: 核心索引卡如实显示缺检查项且不显示 Skill 使用计数
核心索引卡 SHALL 对没有检查项的生效规则显示"缺检查项，查看规则详情"，MUST NOT 补入通用口号。卡片 MUST NOT 出现任何 Skill 的调用次数、成功回执、失败次数或健康态；页头 MAY 保留「已登记 Skill：N 个」登记总数，章节编号 MUST 为 `## 1.` 生效避坑规则、`## 2.` 错题观察池、`## 3.` 关键经验卡与时效提醒。

#### Scenario: 缺检查项的规则如实显示
- **WHEN** 核心卡渲染一条 `checklist` 为空的生效规则
- **THEN** 该行 MUST 显示"缺检查项，查看规则详情"

#### Scenario: 核心卡不再出现 Skill 实效账本一节
- **WHEN** 核心卡渲染已登记的 Skill（含历史上留有调用与失败计数的 `skill_assets` 行）
- **THEN** 卡片文本 MUST NOT 包含「活跃 Skill 与实效账本」标题，也不出现「调用 N / 成功回执 N / 失败 N」形式的 Skill 计数，第三节 MUST 为「关键经验卡与时效提醒」
