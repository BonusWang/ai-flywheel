# 规则沿革增量：晋升与核心卡不伪造检查项

## ADDED Requirements

### Requirement: 错题晋升不伪造口号式检查项且根因待查禁止晋升
手工晋升（`promote_observation`）、P02/P03 自动候选筛选（`eligible_promotions` / 启发式规划）与 P04 规则注册写入 SHALL 共用同一资格校验：观察必须同时具备具体可执行的"正确做法"（`truth`）与已立证的根因（`thinking_root_cause`）。若根因待查、字段为空或整句仅为通用口号，手工入口 MUST 拒绝晋升（抛出 `ObservationPromotionError` 并返回缺失字段列表，HTTP 路由返回 422），自动候选与 P04 入口 MUST 跳过并阻断注册（记审计与未写入回执），观察保持 `observing` 状态且 MUST NOT 创建或激活规则向会话注入。口号用语之外还说了具体对象或通过判据的条目 SHALL 被接受并成为新规则检查项。

#### Scenario: 根因待查或无具体检查项的观察禁止晋升
- **WHEN** 一条 `thinking_root_cause` 为"根因待查"或 `truth` 为空/仅为通用口号的观察被请求晋升
- **THEN** `promote_observation` MUST 拒绝晋升并指出缺失字段，观察 MUST 保持 `observing`，且 MUST NOT 创建新规则

#### Scenario: 有具体正确做法与已立证根因的观察照常晋升
- **WHEN** 观察带有具体的 `truth` 与已立证的 `thinking_root_cause`
- **THEN** 新规则的 `checklist` MUST 等于该 `truth`，`forbidden_routes` MUST 等于该 `thinking_root_cause`

#### Scenario: 含口号用语但说了具体对象的条目保留
- **WHEN** 观察的 `truth` 为"执行前真实验证 /health 接口返回 200" 且 `thinking_root_cause` 具体明确
- **THEN** 晋升 MUST 成功且新规则的 `checklist` MUST 包含这一条

### Requirement: 核心索引卡如实显示缺检查项与回执口径
核心索引卡 SHALL 对没有检查项的生效规则显示"缺检查项，查看规则详情"，MUST NOT 补入通用口号。Skill 实效账本的通过计数文案 SHALL 为"成功回执"，MUST NOT 称为"实测通过"。

#### Scenario: 缺检查项的规则如实显示
- **WHEN** 核心卡渲染一条 `checklist` 为空的生效规则
- **THEN** 该行 MUST 显示"缺检查项，查看规则详情"

#### Scenario: Skill 计数文案为成功回执
- **WHEN** 核心卡渲染 Skill 账本
- **THEN** 计数文案 MUST 为"成功回执"
