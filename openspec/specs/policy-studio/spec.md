# policy-studio Specification

## Purpose
TBD - created by archiving change feat-policy-studio-v2-and-collab-contract. Update Purpose after archive.
## Requirements
### Requirement: 策略加载边界只接受显式策略文件
策略引擎 SHALL 对所有目录（内置 `profile/policies/*.yaml`、外部覆盖目录 `policies/*.yaml` 与外部覆盖根目录）执行统一策略发现规则：显式按保留文件名排除 `project_mappings.yaml`、`site.yaml`、`taxonomy.yaml`（即使内含 `policy_id` 亦不纳入），其余文件只有声明了非空 `policy_id` 的 YAML 映射才纳入策略集合；任何未声明 `policy_id` 的杂项 YAML（如 `notes.yaml`）MUST NOT 进入策略集合。项目映射只由分诊配置加载器消费。

#### Scenario: 外部根目录的项目映射文件不成为策略
- **WHEN** 外部覆盖根目录存在 `project_mappings.yaml`（内含 `workspace_project_rules`）且未声明 `policy_id`
- **THEN** `list_policies()` 的结果 MUST NOT 包含 `project_mappings` 或任何以该文件名为键的策略

#### Scenario: 外部根目录的显式策略文件仍被加载
- **WHEN** 外部覆盖根目录存在声明了 `policy_id: user_preferences` 的 `user_preferences.yaml`
- **THEN** `list_policies()["user_preferences"]` MUST 反映该覆盖，且 `_source` 为 `profile_override`

### Requirement: 公开快照只导出内置默认公开策略的白名单元数据
系统 SHALL 提供 `list_public_default_policies()` 与 `load_public_site_profile()`，固定从随包发布的内置默认目录（而非可由用户改指的 `profile.default_dir` 或 `override_dir`）读取白名单策略（`anti_laziness`、`hard_gates`）元数据与公有站点配置（`brand` 与 `loop_steps` 白名单字段）。`export_public_snapshot()` 及所有 `public_mode=True` 公开视图（HTTP `/api/v1/overview`、`/api/v1/about`、`/api/v1/public-snapshot`、`/llms.txt` 与 CLI 公开导出）MUST 仅输出严格白名单字段（状态、计数、经严格 ISO-8601 日期时间格式校验的时间戳与封闭枚举，未知枚举归为 `other`、非法分隔符/仅日期/自由文本时间戳归一化为 `None`），公开端点 URL 使用固定相对路径（绝不暴露实例主机名或监听端口），并剥离本地规则自由文本、来源文件名、运行摘要、会话键与锁持有者标识。

#### Scenario: 挂载私有覆盖后公开快照零私有标记
- **WHEN** 实例挂载了含虚构身份块的私有 `user_preferences`、外部 `project_mappings.yaml`、网页覆盖与一份自定义策略，随后导出公开快照
- **THEN** 公开快照 JSON 中私有标记字符串的出现次数 MUST 为 `0`，且 `policies` 只包含白名单策略的元数据

#### Scenario: 私有视图仍能看到完整策略
- **WHEN** 本地门户调用 `GET /api/site/policies`
- **THEN** 返回值 MUST 仍包含合并后的完整策略（含外部覆盖与网页覆盖）

### Requirement: 网页覆盖只保存经过类型校验的稀疏 patch
`update_policy(policy_id, patch)` SHALL 严格按权威可编辑白名单校验策略 ID、字段路径、类型与取值范围：仅接受 `anti_laziness`（`enabled`、`baseline.rules`、`execution.rules`、`execution.trigger_keywords` 项非空）、`user_preferences`（`address_as` 去空白非空且 ≤64 字、`expression_style`、`thinking_framework`、`non_negotiables`）、`hard_gates`（`enabled`、`retry_breaker.enabled`、`retry_breaker.alert_at_attempt` 为 `[2, 10]` 整数且非布尔、`outcome_gate.require_evidence_for_applied_rules`、`high_risk_patterns` 项非空）。所有未知策略 ID、未知字段、只读字段、空白称呼、空白匹配模式条目（空列表 `[]` 仍表示显式清空）、越界阈值及畸形类型 MUST 抛出 `ValueError`（HTTP 422）且 MUST NOT 写入；消费者端亦 MUST 防御存量空白匹配项。覆盖写/删与审计事件 MUST 在同一 SQLite `BEGIN IMMEDIATE` 写事务内提交并在提交成功后才失效读缓存。文档元数据 `_override_fields` 与 `_ui_override_fields` MUST 返回点分叶子字段路径（如 `execution.rules`），`_has_ui_override` 反映持久层是否存在覆盖行。

#### Scenario: 只改称呼不覆盖其他字段
- **WHEN** 对 `user_preferences` 提交 `{"address_as": "Maintainer-Custom"}`
- **THEN** `policy_overrides` 中该策略的覆盖 MUST 只有 `address_as` 一个键，其余字段在后续修改底层 YAML 后 MUST 透出新值

#### Scenario: 显式空列表清空、缺失字段继承
- **WHEN** 对 `user_preferences` 提交 `{"expression_style": []}`
- **THEN** 生效策略的 `expression_style` MUST 为空列表，而未提交的 `non_negotiables` MUST 保持 YAML 的值

#### Scenario: 畸形类型被拒绝
- **WHEN** 对 `user_preferences` 提交 `{"expression_style": "结论先行"}` 或对 `hard_gates` 提交 `{"retry_breaker": {"alert_at_attempt": "3"}}`
- **THEN** `update_policy` MUST 抛出 `ValueError`，HTTP 路由 MUST 返回 422，且 `policy_overrides` MUST NOT 被写入

#### Scenario: 结构化思考条目被接受并渲染
- **WHEN** 对 `user_preferences` 提交 `{"thinking_framework": [{"when": "排障时", "action": "先定位根因", "done_when": "记下证据"}]}`
- **THEN** 提交 MUST 被接受，且偏好卡 MUST 渲染出该条目的触发时机、动作与收口标准

#### Scenario: 没有消费者的结构化条目被拒绝
- **WHEN** 对 `user_preferences` 提交 `{"non_negotiables": [{"text": "结构化红线"}]}`，或提交带未知键 `don_when` 的思考条目
- **THEN** 提交 MUST 被拒绝并返回 422

#### Scenario: 重置回到下层覆盖
- **WHEN** 网页覆盖存在时调用 `reset_policy`
- **THEN** 该策略的网页覆盖 MUST 被删除，生效值回到外部覆盖或内置默认值，返回文档的 `_source` MUST 标明生效的来源层

#### Scenario: 现行控制台的保存请求仍被接受
- **WHEN** 控制台并发保存三份策略，其中回带了与 YAML 相同的字段
- **THEN** 三个请求 MUST 都成功，且只有与下层不同的字段被存为覆盖

### Requirement: 旧整份覆盖被迁移为稀疏覆盖
策略引擎打开存储时 SHALL 在单一 SQLite `BEGIN IMMEDIATE` 写事务内把 `policy_overrides` 迁至现行可编辑合同：无下层策略文件的孤立/已退役覆盖行（如旧 `ai_soul`）MUST 被移除并记 `policy_override_retired` 审计；带 `policy_id` 键的跨版本整份快照以及残留 `_legacy_snapshot: true` 标记的旧迁移行，因无法区分真实用户定制与旧版默认拷贝，MUST 把未经后续 `policy_override_updated` 审计确认的字段从活跃覆盖中隔离移除，并将原快照及 `quarantined_fields` 完整记入 `policy_override_migrated` 审计待人工确认后再启用，绝不静默覆盖新版 YAML（经审计可确认的字段保留）；同版本整份快照与含不合法/只读/未知字段的旧稀疏覆盖 MUST 剥离违规与重复下层字段，保留合法且有差异的字段并记审计。迁移 MUST 幂等，审计写入失败时整笔事务回滚且缓存不变。

#### Scenario: 只重复了下层的整份快照不再遮住 YAML 更新
- **WHEN** 存储中有一份与当时 YAML 完全相同的整份快照，迁移后 YAML 的某个字段被修改
- **THEN** 该覆盖行 MUST 被删除，生效策略 MUST 反映 YAML 的新值，`_source` MUST 为 `default`

#### Scenario: 跨版本旧快照或遗留迁移标记行隔离待确认，不静默覆盖新版 YAML
- **WHEN** 存储中有一份跨版本整份快照（或残留 `_legacy_snapshot: true` 标记且无确认审计的旧行），其中 `address_as` 与 `expression_style` 与当前下层不同
- **THEN** 迁移 MUST 将这些未确认字段从活跃 `policy_overrides` 中移除，生效策略 MUST 透出新版 YAML，`policy_override_migrated` 审计 MUST 记录原快照、`quarantined_fields` 与 `quarantined_for_confirmation: true`，且二次迁移不产生新写入

#### Scenario: 策略文档按点分叶子路径标明网页层仍在决定的字段
- **WHEN** 仅在网页层修改 `anti_laziness.execution.rules` 后读取策略列表
- **THEN** `_override_fields` 与 `_ui_override_fields` MUST 返回点分叶子路径 `["execution.rules"]`，且不包含同组未改动的兄弟字段 `execution.trigger_keywords`

### Requirement: 网页保存与重置入审计台账
一次成功的网页保存 MUST 记审计事件 `policy_override_updated`，其载荷 MUST 含本次提交的字段名与 patch、保存前的稀疏覆盖原值、保存后网页层仍在决定的字段。`reset_policy` 清除了一份确实存在的网页覆盖时 MUST 记审计事件 `policy_override_reset`，其载荷 MUST 含被清除的覆盖原值。被拒绝的 patch 与没有覆盖可清除的重置 MUST NOT 产生审计事件——没有状态变化就没有可解释的内容。

#### Scenario: 一次保存替换掉的值可从台账找回
- **WHEN** 网页覆盖已是 `{"address_as": "Maintainer"}`，随后提交 `{"address_as": "Maintainer-Custom"}`
- **THEN** 台账 MUST 新增一条 `policy_override_updated`，其载荷的 `previous_override` 为 `{"address_as": "Maintainer"}`、`patch` 为 `{"address_as": "Maintainer-Custom"}`

#### Scenario: 被拒绝的提交不留审计
- **WHEN** 提交一个类型畸形的 patch
- **THEN** `policy_overrides` 与审计台账 MUST 都保持原样

#### Scenario: 重置记下被清除的覆盖
- **WHEN** 网页覆盖存在时调用 `reset_policy`
- **THEN** 台账 MUST 新增一条 `policy_override_reset`，其载荷含被清除的覆盖原值；对没有网页覆盖的策略再次重置 MUST NOT 新增事件

### Requirement: 偏好卡渲染三维结构并支持结构化思考条目
`render_user_preferences_card()` SHALL 依次渲染 `[协作对象]`、`[表达偏好]`、`[思考判断]`、`[协作红线]` 四段。`thinking_framework` 为 `list[str]` 时每条原样输出；为 `list[dict]`（`id` / `when` / `action` / `done_when`）时 MUST 渲染成含触发时机、执行动作与收口标准的可读句。偏好策略 `enabled: false` 时 MUST 返回空字符串。

#### Scenario: 三维偏好卡包含思考判断段
- **WHEN** 偏好策略含 `address_as`、`expression_style`、`thinking_framework`、`non_negotiables`
- **THEN** 卡片 MUST 同时包含 `[协作对象]`、`[表达偏好]`、`[思考判断]`、`[协作红线]` 四段

#### Scenario: 旧格式的结构化条目仍可读
- **WHEN** `thinking_framework` 的条目是 `{"id": "first_principles", "when": "...", "action": "...", "done_when": "..."}`
- **THEN** 卡片 MUST 输出包含 `when`、`action`、`done_when` 内容的单句

### Requirement: 续轮注入按偏好内容变化补发偏好卡
预检在续轮（同一会话已有预检回执）默认不再重复注入偏好卡；但系统 SHALL 把偏好卡的内容哈希写入预检回执，并在数据库按时间/序号倒序单独读取该会话**真正最新的一条**偏好回执（不受前 200 条历史上限影响）与之对比；当当前偏好卡哈希与最近一条回执的哈希不同（包括 `A → B → A` 恢复旧值）时，MUST 重新注入最新偏好卡。

#### Scenario: 偏好内容变更后补发
- **WHEN** 同一会话的第二轮预检之前，偏好策略内容发生变化
- **THEN** 第二轮的 `compact_context` MUST 包含最新偏好卡

#### Scenario: 偏好未变时不重复注入
- **WHEN** 同一会话连续两轮预检且偏好策略未变
- **THEN** 第二轮的 `compact_context` MUST NOT 包含偏好卡

### Requirement: 硬门禁顶层开关与重试阈值被真实消费
Hook 的 `PreToolUse` 处理 SHALL 消费顶层 `hard_gates.enabled`：为 `false` 时 MUST 跳过高危观察与重试观察。`retry_breaker` 的告警阈值 SHALL 以 `alert_at_attempt` 为单一权威；仅提供 `max_same_cause_retries` 时 SHALL 推导为 `max_same_cause_retries + 1`；阈值无法读出时 MUST 回落到默认值 3。告警后 MUST 保持 fail-open：无论 `mode` 取什么值，Hook 都 MUST 只追加提示，MUST NOT 拦截工具调用。

#### Scenario: 顶层开关关闭时不观察
- **WHEN** `hard_gates.enabled` 为 `false`，同一命令工具相同输入在一轮内被调用 5 次，且其中包含高危模式
- **THEN** Hook MUST 返回 `continue: true` 且不产生任何信号

#### Scenario: 只给旧键时按 max + 1 告警
- **WHEN** `retry_breaker` 只配置 `max_same_cause_retries: 2` 且未配置 `alert_at_attempt`
- **THEN** 第 3 次相同输入 MUST 触发告警

#### Scenario: mode 不是拦截开关
- **WHEN** `retry_breaker.mode` 被设为任意取值（例如 `enforce`），命令工具在一轮内重复高危输入
- **THEN** Hook 的输出 MUST 只含提示性上下文，MUST NOT 含任何拦截决定

### Requirement: 回执门禁的固定不变量始终受检
`validate_outcome_request` SHALL 把 `outcome_gate.require_evidence_for_applied_rules` 作为唯一可配开关，且仅在顶层 `hard_gates.enabled` 不为 `false` 时生效。以下两条 MUST 作为固定不变量始终受检，与配置无关：声称 `real` 且 `pass` 的检查项必须有非空证据；`status == success` 要求所有必填检查项为 `pass`。

#### Scenario: 关闭顶层开关后不变量仍拦截
- **WHEN** `hard_gates.enabled` 为 `false`，提交一个 `real` + `pass` 但无证据的检查项
- **THEN** 提交 MUST 被 `OutcomeGateError` 拒绝

#### Scenario: 关闭可配开关后规则证据不再强制
- **WHEN** `hard_gates.enabled` 为 `false`，提交带 `applied_rule_ids` 但检查项无证据的回执
- **THEN** 提交 MUST 被接受

### Requirement: 复盘建议按信号类型与证据字段分级
`advise_retro_item` SHALL 只依据信号类型与证据字段给出建议等级，MUST NOT 接收用户偏好：`missing_evidence` 与带 `rule_id` 或证据字段的 `rule_recurrence` 建议留存；不带规则也不带证据字段的 `rule_recurrence` 只提示先核对证据；其他信号摘要中出现实证类关键词时只提示人工核对，MUST NOT 判为高价值。`matched_preference` MUST 恒为空字符串（线索里没有能确认适用哪条偏好的字段）。

#### Scenario: 任何线索都不关联个人红线
- **WHEN** 对一条重试循环线索或一条执行工具的高危线索生成建议
- **THEN** `matched_preference` MUST 为空字符串

#### Scenario: 普通摘要关键词不判高价值
- **WHEN** 一条 `custom` 信号摘要为"请列出证据字段名供参考"
- **THEN** 建议等级 MUST NOT 为 `keep`，且标签 MUST 提示人工核对

#### Scenario: 明确的缺证信号建议留存
- **WHEN** 一条 `missing_evidence` 信号被生成建议
- **THEN** 建议等级 MUST 为 `keep`

#### Scenario: 不带证据的复发信号不直接判高价值
- **WHEN** 一条 `rule_recurrence` 信号不带 `rule_id` 也不带证据字段
- **THEN** 建议等级 MUST NOT 为 `keep`，标签 MUST 提示先核对证据

#### Scenario: 带证据字段的复发信号建议留存
- **WHEN** 一条 `rule_recurrence` 信号带 `rule_id`，或 `detail` 中带证据字段
- **THEN** 建议等级 MUST 为 `keep`

### Requirement: 策略资源标明运行时消费者
MCP 资源 `flywheel://policies/active` SHALL 为每份策略标注 `_runtime_consumers`（实际读取该策略的运行时模块）。没有运行时消费者的策略 MUST 以空列表标注，表示它只作为配置加载、不驱动任何运行时行为；资源说明 MUST 写明它返回的是配置视图。

#### Scenario: 资源返回消费者清单
- **WHEN** 客户端读取 `flywheel://policies/active`
- **THEN** 内置的三份策略 MUST 各自带有非空的 `_runtime_consumers` 列表，`hard_gates` 的列表 MUST 包含回执门禁与 Hook

### Requirement: 策略工作室前端工作台按三维展示与编辑（Phase 3）
控制台 SHALL 提供策略工作室工作台：按「执行纪律」（行为契约 + 底部可折叠运行护栏与只读底层工具名单）与「协作方式」（沟通表达 / 思考判断 / 协作红线三维分区）分层展示与编辑，并在区块/字段旁展示字段级来源微标以区分同策略内来自 YAML 基线与来自网页自定义的字段；编辑单条思考判断时 MUST 保留同列表其余未编辑条目的原始结构化对象；保存时 MUST 只提交实际变更字段并展示后端 422 原因；重置按钮 MUST 依据 `_has_ui_override` 判定可点性，文案明确说明「清除网页自定义」与未保存草稿处理范围；父页读取与重置期间 MUST 防护迟到 GET 覆盖与并发输入丢失；`labels.ts` 的队列 `processed` 标签 MUST 与后端字典一致；`CluesRetrosSubView` 不再渲染恒为空的个人红线分支。

#### Scenario: 三维分区展示偏好
- **WHEN** 用户打开策略工作室
- **THEN** 页面 MUST 分别渲染沟通表达、思考判断、协作红线三个分区，并显示每条当前生效内容及其来源层

#### Scenario: 保存只提交变更字段
- **WHEN** 用户只修改称呼并保存
- **THEN** 请求体 MUST 只包含 `address_as`，且保存后其他字段仍随 YAML 更新

#### Scenario: 畸形输入显示后端原因
- **WHEN** 用户提交一个类型不合法的值
- **THEN** 界面 MUST 显示后端 422 的原因，且不显示保存成功

### Requirement: 内置反偷懒策略文案精简且触发契约不变
内置 `profile/policies/anti_laziness.yaml` SHALL 保持策略结构与触发契约不变，仅精简 `description` 与规则文案：
- `policy_id`、`name`、`version`、`enabled` 与 `tag` MUST 保持原值；`baseline.rules` MUST 仍为 3 条，`execution.rules` MUST 仍为 4 条；
- `execution.trigger_keywords` MUST 保持原 22 个、唯一且集合不变；
- 精简后的每条规则 MUST 保留原约束语义：权威源与实现、四档证据等级（`real`/`test`/`static`/`unknown`）与缺证/冲突/阻塞暴露；改前验收与消费者终点行为验真、真实调用与授权、同因失败停试/换路、写改清边界与替换语义/资产隔离/回读；
- `render_anti_laziness_text` 与 `render_anti_laziness_card` 的段落标签、模式分流与空策略行为 MUST 不变；`determine_anti_laziness_mode` MUST 继续按既有触发词与优先级路由。

#### Scenario: 内置策略结构与触发词不变
- **WHEN** 读取内置 `anti_laziness` 策略
- **THEN** `version` 为 `2.0.0`，`baseline.rules` 长度为 3、`execution.rules` 长度为 4，`execution.trigger_keywords` 为 22 个唯一值且包含 `沉淀`、`构建`、`压测`、`导入`

#### Scenario: 执行路由与注入段落不变
- **WHEN** 任务命中执行触发词（如「修复登录超时」或 `fix the login timeout`），或任务为未命中触发词的普通长文本
- **THEN** `determine_anti_laziness_mode` 分别返回 `execution` 与 `baseline`，`render_anti_laziness_text` 仍输出原段落标签与对应规则条数，执行模式包含基线段与执行段

#### Scenario: 固定口径统计不超过基线
- **WHEN** 对变更目录 `evidence/policy_baseline.yaml`、当前 `profile/policies/anti_laziness.yaml` 与 `evidence/frontend_after.json` 运行 `evidence/count_copy.py`
- **THEN** 内置策略总长度 MUST 为 343 字（基线 402 字），公开默认页面合计 MUST 为 689 字（基线 1057 字）

