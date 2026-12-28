# rule-lineage Specification

## Purpose
TBD - created by archiving change feat-webhook-approval-and-rule-lineage. Update Purpose after archive.
## Requirements
### Requirement: 规则沿革字段与幂等迁移
`rules` 表 MUST 提供三个可空列：`supersedes_rule_id`（本规则替代的规则编号）、`effective_from`（生效起点）、`effective_to`（生效终点，空表示仍在生效）。数据库初始化时 MUST 以幂等方式为既有库补齐这三列（`ALTER TABLE ... ADD COLUMN`），MUST NOT 重建表、MUST NOT 丢失既有规则行；补齐前的行，其沿革字段保持为空。

#### Scenario: 旧库升级
- **WHEN** 一个不含这三个列的既有 SQLite 库首次被当前版本打开
- **THEN** 三列被补齐，既有规则行与其原有字段值全部保留

#### Scenario: 重复启动不重复迁移
- **WHEN** 已补齐三列的库再次启动
- **THEN** 迁移不报错，也不改变任何既有数据

### Requirement: 新规则的默认生效起点
新建规则时系统 MUST 写入 `effective_from = 当前时间`、`effective_to = 空`。登记请求声明的 `supersedes_rule_id` MUST 原样保存在新规则上；该编号不存在时 MUST 只保存指针，MUST NOT 因此让登记失败。

#### Scenario: 新建规则
- **WHEN** 维护者新建一条规则
- **THEN** 该规则的 `effective_from` 已写入，`effective_to` 为空

#### Scenario: 指向不存在的规则
- **WHEN** 登记请求声明的 `supersedes_rule_id` 在系统里不存在
- **THEN** 新规则照常建立并保存该指针，没有规则被停用

### Requirement: 替代即停用
登记请求声明的 `supersedes_rule_id` 指向一条已存在的规则，且该规则尚未 `retired` 时，系统 MUST 把它转为 `retired`、写入 `effective_to = 当前时间`、追加一条 `revalidation_history` 记录（`event = superseded`，含 `superseded_by`），并追加 `rule_superseded` 审计事件。该规则已经是 `retired` 时 MUST 保持不变，MUST NOT 重复追加历史或审计。

#### Scenario: 替代一条现行规则
- **WHEN** 新规则的登记声明替代某条 `unverified_active` 规则
- **THEN** 新规则保存替代指针与生效起点，旧规则变为 `retired`、`effective_to` 已写入，历史中含 `superseded` 事件，审计中含一条 `rule_superseded`

#### Scenario: 重复登记不重复留痕
- **WHEN** 再次登记一条规则，其声明的被替代规则已经是 `retired`
- **THEN** 该规则的状态、生效终点与历史不再变化，审计不新增重复事件

### Requirement: 生效窗口随状态流转
规则转入 `dormant` 或 `retired` 时，系统 MUST 写入 `effective_to = 当前时间`（自动休眠同样适用）。规则重新激活为 `unverified_active` 或 `verified_active` 时，系统 MUST 清空 `effective_to`，并 MUST 保证 `effective_from` 有值：缺失时补齐，从 `dormant` / `retired` 回来时刷新为当前时间。

#### Scenario: 休眠关闭窗口
- **WHEN** 维护者把一条规则转为 `dormant`，或规则因长期零命中被自动休眠
- **THEN** 该规则的 `effective_to` 已写入

#### Scenario: 唤醒重新开窗
- **WHEN** 维护者把一条 `dormant` 或 `retired` 的规则重新激活
- **THEN** 该规则的 `effective_to` 为空，`effective_from` 刷新为本次激活时间

#### Scenario: 停用关闭窗口
- **WHEN** 维护者把一条规则转为 `retired`
- **THEN** 该规则的 `effective_to` 已写入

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

### Requirement: 核心索引卡如实显示缺检查项且不显示 Skill 使用计数
核心索引卡 SHALL 对没有检查项的生效规则显示"缺检查项，查看规则详情"，MUST NOT 补入通用口号。卡片 MUST NOT 出现任何 Skill 的调用次数、成功回执、失败次数或健康态；页头 MAY 保留「已登记 Skill：N 个」登记总数，章节编号 MUST 为 `## 1.` 生效避坑规则、`## 2.` 错题观察池、`## 3.` 关键经验卡与时效提醒。

#### Scenario: 缺检查项的规则如实显示
- **WHEN** 核心卡渲染一条 `checklist` 为空的生效规则
- **THEN** 该行 MUST 显示"缺检查项，查看规则详情"

#### Scenario: 核心卡不再出现 Skill 实效账本一节
- **WHEN** 核心卡渲染已登记的 Skill（含历史上留有调用与失败计数的 `skill_assets` 行）
- **THEN** 卡片文本 MUST NOT 包含「活跃 Skill 与实效账本」标题，也不出现「调用 N / 成功回执 N / 失败 N」形式的 Skill 计数，第三节 MUST 为「关键经验卡与时效提醒」

