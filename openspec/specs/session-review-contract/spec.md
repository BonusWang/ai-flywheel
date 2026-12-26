# session-review-contract Specification

## Purpose
TBD - created by archiving change fix-p02-silent-review-fallback. Update Purpose after archive.
## Requirements
### Requirement: 审查输入与提示词
P02 提示词 SHALL 包含阶段、准入会话（前 `P02_MAX_SESSIONS`（12）个，每段正文按 `runner.api.p02_session_char_limit`（默认 16000，范围 2000..64000）做头尾摘录：未超预算原样传入，超预算时保留开头与结尾（默认各不超过 7800 字符）及中间省略标记，且省略标记计入预算、总长不超过该配置上限）、未处理复盘线索的摘要与既有 Skill 名单，并要求模型只返回 JSON，含审查发现、错题、分歧、重复流程候选四个列表。不值得沉淀的会话 MUST 在审查发现里标记 `worthy` 为假并给出原因。周复盘阶段 MUST 提示模型格外关注跨会话的重复流程、与既有 Skill 重叠的流程，以及反复出现、值得沉淀为 Skill 或规则的问题。

#### Scenario: 提示词带齐审查输入
- **WHEN** 生成 P02 提示词
- **THEN** 提示词包含阶段、会话、未处理复盘线索与既有 Skill，并写明四个列表的 JSON 结构

#### Scenario: 长会话取头尾摘录
- **WHEN** 某段会话正文超过 `runner.api.p02_session_char_limit`（默认 16000 字符）
- **THEN** 提示词里的该段正文保留开头与结尾（默认各不超过 7800 字符）加中间省略标记，且省略标记计入预算、总长不超过配置上限；未超预算的会话原样传入

### Requirement: 审查输出缓存与格式修复
API 与 CLI 审查执行器 SHALL 按阶段与提示词缓存已解析的输出（API 另含地址、模型与推理强度），命中缓存时 MUST 不重复调用模型或 CLI。缓存 MUST 只在审查结果通过语义校验（是 JSON 对象、含 `findings` 列表、且送审了会话时列表非空）之后写入；未通过校验的回复 MUST NOT 落缓存，也 MUST NOT 被下一次同批调用命中。API 模式下回复非空而不是 JSON 对象时 MUST 只做一次仅修 JSON 语法的重试，重试后仍不是 JSON 对象时不再重试；回复为空时不重试。

#### Scenario: 畸形输出只重试一次
- **WHEN** 模型首次返回的 P02 输出不是合法 JSON，重试返回合法 JSON
- **THEN** 执行器发起一次格式修复重试，修复后的输出进入审查结果的判定

#### Scenario: 第二次调用命中缓存
- **WHEN** 同一提示词第二次调用审查
- **THEN** 不再调用模型，结果与第一次相同

#### Scenario: 不可用的回复不落缓存
- **WHEN** 模型的回复没有 `findings` 列表
- **THEN** 执行器不写缓存文件，同一提示词的第二次调用重新询问模型，失败原因不变

### Requirement: 审查来源写进结果
三个审查执行器 SHALL 在审查结果里写明来源：API 执行器为模型，CLI 执行器为本地 CLI，启发式审查器为本地启发式审查器。结果 SHALL 同时给出送审会话数与审查发现条数。

#### Scenario: 三种执行器各报各的来源
- **WHEN** 分别用 API 执行器、CLI 执行器与启发式审查器审查同一批会话
- **THEN** 三份结果的 `review_source` 依次为 `model`、`cli`、`heuristic`，送审会话数与发现条数与各自的结果一致

### Requirement: 审查来源唯一
`api` 与 `cli` 模式下，P02 执行器 MUST 只返回模型或 CLI 输出的审查结果。出现下列任一情况时，执行器 MUST 报告审查不可用并携带诊断，不得返回本地启发式审查：

- 没有回复，或回复（API 模式经一次格式修复后）不是 JSON 对象；
- 回复是 JSON 对象，但没有 `findings` 列表；
- 提示词里有会话，而 `findings` 为空。

提示词里没有会话时，空列表 MUST 视为正常。

#### Scenario: 回复无法解析时报告审查不可用
- **WHEN** `api` 模式下模型的 P02 回复在格式修复后仍不是 JSON 对象
- **THEN** 执行器报告审查不可用，原因为无法解析，不调用本地启发式审查器

#### Scenario: 回复为空
- **WHEN** 模型返回空回复
- **THEN** 执行器报告审查不可用，原因为空回复，不发起格式修复

#### Scenario: 缺少 findings 列表
- **WHEN** 模型回复是 JSON 对象，但没有 `findings` 列表
- **THEN** 执行器报告审查不可用，原因为缺少 `findings` 列表；磁盘上已存在同一批次的坏缓存文件时，诊断给出该缓存文件名

#### Scenario: 送审了会话却没有发现
- **WHEN** 提示词里有 3 个会话，模型返回空的 `findings`
- **THEN** 执行器报告审查不可用，原因为没有发现，不调用本地启发式审查器

#### Scenario: 没有会话时空列表正常
- **WHEN** 提示词里没有会话，模型返回空的 `findings`
- **THEN** 执行器返回 0 条发现的审查，不报告不可用

#### Scenario: 模型的正常审查原样返回
- **WHEN** 模型返回带 `findings` 列表的审查
- **THEN** 执行器返回该审查，来源为模型

#### Scenario: CLI 输出无法解析
- **WHEN** 本地 CLI 的 P02 输出不是 JSON 对象
- **THEN** 执行器报告审查不可用，不调用本地启发式审查器

### Requirement: 审查不可用的诊断
执行器报告审查不可用时 MUST 给出诊断：来源、原因码、送审会话数、回复字符数（有回复时）、是否做过格式修复、缓存文件名与是否命中缓存。缓存文件名 MUST 只在磁盘上确实存在该缓存文件时给出——不可用的回复不落缓存，只有读到了已存在的坏缓存文件时才有文件名可指。回复不是 JSON 对象时，诊断 MUST 说明原因：回复里没有 JSON、JSON 对象没有闭合，或解码器对最外层花括号的报错与出错位置；做过格式修复时，修复后的回复同样处理。格式修复的调用没有完成（例如超时）时，诊断 MUST 记下异常类型，不得记成已做过格式修复；MUST NOT 记下异常的原文。诊断 MUST NOT 包含回复正文。

审查诊断 SHALL 另带本次模型调用的留痕：尝试次数、耗时毫秒、实际服务的模型与 token 用量。网关未给出用量、或调用被替换为桩时，留痕 MUST 记为缺省，MUST NOT 因此报错。

#### Scenario: 诊断不含回复正文
- **WHEN** 模型回复一段无法解析的文本，文本里带有不应外传的内容
- **THEN** 诊断给出原因码、回复字符数与是否做过格式修复，不含回复的任何片段

#### Scenario: 无法解析的回复带上解码器的报错
- **WHEN** 模型回复的 JSON 在第二个发现处被截断
- **THEN** 诊断记下解码器的报错与出错位置，失败信息据此说明回复像是被截断

#### Scenario: 审查诊断带调用留痕
- **WHEN** 一次模型审查完成
- **THEN** 审查诊断带尝试次数、耗时、实际服务的模型与 token 用量，且不含回复正文

#### Scenario: 网关不给用量时留痕缺省
- **WHEN** 回复里没有用量字段
- **THEN** 审查诊断的 token 记为缺省，审查照常完成

### Requirement: 审查结果抽取项目领域核实线索
P02 提示词与结果归一化器 SHALL 在 `findings` 项中支持可选字段 `domain_signals`，用于结构化记录会话中真实查证或核实过的项目领域知识线索：

- `database_tables`：会话中实际查询、读码或核实过的业务表及其已证字段、枚举值、关联键与边界坑（不要求完整全表 DDL）；
- `project_configs`：会话中查实、核对且具有跨会话复用价值的项目配置事实（如数据源/实例与逻辑库映射、环境连库约束等），严禁包含密码、Token 或私钥明文；
- `architecture_flows`：会话中核实的服务协作拓扑或交互链路；
- `business_calibers`：会话中拍板或核实的业务算法与统计口径。

提示词 MUST 明确要求只记录会话中真实核实过的线索，未涉及的领域留空，不得编造或泛化推测；模型省略 `domain_signals` 时，归一化器 MUST 视为空对象且不得因此判定审查失败。

#### Scenario: 排查会话提取表结构与配置线索
- **WHEN** 送审会话包含对某业务表关键字段与枚举的查证记录以及某数据源连库约束的核实记录
- **THEN** P02 审查结果中对应 finding 的 `domain_signals.database_tables` 包含该表与已证字段，`domain_signals.project_configs` 包含该配置事实且不含密码明文

#### Scenario: 无领域线索的普通会话兼容缺省
- **WHEN** 模型返回的 finding 未包含 `domain_signals` 字段
- **THEN** 归一化器将其补齐为空结构，不触发审查失败或丢弃该 finding

### Requirement: P02 高保真输入预算、结构化摘要置顶与阶段模型分层
系统 SHALL 消除固定 3000 字符截断对长排查会话造成的中段事实丢失，并支持为 P02 审查独立配置模型档位：
- `ApiRunnerConfig` MUST 提供 `p02_session_char_limit`（默认 `16000`，范围 `2000..64000`），P02 组装单会话正文时 MUST 使用该配置预算，不得再硬编码 3000 字符上限；头尾摘录的头部与尾部预算 MUST 各按该配置值的 50% 计算，不得再用固定常量封顶，使配置值真实生效；
- P02 提示词携带的辅助上下文 MUST 受 Top-K 约束：Skill 摘要按与本批会话文本的名称 / 描述词重合度选取前 `p02_max_skills`（默认 15）条且描述截断 60 字；observations 最多 `p02_max_observations`（默认 10）条；preflight rules 最多 `p02_max_preflight_rules`（默认 10）条且只含本批回执实际命中的规则；
- 当队列项载荷携带 `structured_brief` 时，P02 提示词 MUST 将该结构化摘要置顶置于该会话文本之前，确保客户端主动提炼的关键表名、配置事实与结论不被截断；
- `ApiRunnerConfig` MUST 支持可选 `review_model` 与 `review_reasoning_effort`（为空时回退至 `model` / `reasoning_effort`）；`OpenAICompatibleRunner` 执行 P02 时 MUST 使用阶段生效模型与推理强度，并将两者纳入 `api_cache` 缓存键，避免切换阶段模型误命中旧缓存；
- P02 审查输出契约 SHALL 支持可选 `events` 数组（每项含 `event_id`、`kind` ∈ `delivery|incident|decision|domain_fact`、`title`、`summary`、`session_key`），用于将同一会话内独立成立的业务交付与协作事故拆分为不同事件；缺失时向后兼容为空数组。

#### Scenario: 长会话按配置的 16000 字符预算保留中段核心表名与根因
- **WHEN** `p02_session_char_limit = 16000` 且送审一条 12000 字符的排查对话（关键表名与报错根因位于对话中段）
- **THEN** P02 提示词必须完整携带该会话内容，不得丢失中段关键表名与根因

#### Scenario: 更大的会话预算真实生效
- **WHEN** `p02_session_char_limit = 24000` 且送审一条 30000 字符的会话
- **THEN** 摘录长度 MUST 明显大于 15624 字且不超过配置预算，而非被固定头尾常量封顶

#### Scenario: 辅助上下文按 Top-K 截取
- **WHEN** 本批有 48 个 Skill、30 条 observations 与 12 条回执命中规则
- **THEN** P02 提示词最多携带 `p02_max_skills` 条 Skill 摘要、`p02_max_observations` 条 observations 与 `p02_max_preflight_rules` 条规则，且规则只含本批实际命中者

#### Scenario: P02 使用独立 review_model 时缓存键与调用参数隔离
- **WHEN** 配置 `runner.api.model = "cheap-model"` 且 `runner.api.review_model = "strong-review-model"`、`review_reasoning_effort = "high"`
- **THEN** P02 请求体必须发送 `model = "strong-review-model"` 与 `reasoning_effort = "high"`，且生成的 `api_cache` 键必须与默认模型区分

### Requirement: P02 只读规则回溯验证与 P04 自动结算
系统 SHALL 在 P02 只读审查时向审查执行器注入本批会话命中过的活跃先例规则清单以产出 `rule_evaluations` 候选，并在审批通过后的 P04 结算自然通过或复发降级。

#### Scenario: P02 评估通过后在 P04 推进试运行规则生效
- **WHEN** 某试运行规则曾在非源会话的 `preflight_receipts` 中命中，P02 给出带证据的 `passed` 候选且批次审批通过
- **THEN** P04 将该规则 `natural_pass_count` 加一、状态晋升为 `verified_active` 并写审计记录；未命中或缺少证据时不改动规则状态

#### Scenario: P02 评估违背规则时在 P04 降级修订
- **WHEN** P02 对会话命中规则给出 `violated` 候选且批次审批通过
- **THEN** P04 将该规则标记为 `needs_revision` 并累加 `recurrence_count`

#### Scenario: 兼容不接受新参数的旧版执行器
- **WHEN** 编排使用的执行器 `review_sessions` 未声明 `preflight_rules` 参数
- **THEN** P02 按原签名正常调用且不报错

### Requirement: 停录轻微自纠错题与拦截孤儿规则分歧
系统 SHALL 不再将 `green_minor` 级别的一次性自纠小错写入 `mistake_observations`，并在 P04 拦截指向不存在规则 ID 的 `target_type="rule"` 分歧。

#### Scenario: 轻微自纠候选不入错题观察池
- **WHEN** P02 候选包含 `severity_grade="green_minor"` 的错题记录
- **THEN** P04 跳过落库，仅持久化 `red_silent` 与 `yellow_caught` 观察记录；且 P02 提示词全局包含停录 `green_minor` 约束（`preflight_rules=[]` 与省略参数保持逐字节一致，但相对引入停录约束前的旧版提示词存在预期缓存刷新）

#### Scenario: 孤儿规则分歧被 P04 拒绝并审计
- **WHEN** P04 收到 `target_type="rule"` 且 `target_id` 不存在于 `rules` 表的分歧候选
- **THEN** 系统跳过写入 `dissent_records` 并记录审计告警

### Requirement: 先例规则检查如实说明证据来源与证据充分性
当 P02 提示词携带 `preflight_rules` 时，系统 SHALL 如实说明这些先例来自**当次批次的预检回执**（哪些会话被展示了哪些规则），并 SHALL 要求审查者只在会话证据充分时给出 `passed` 或 `violated`：只有观察到明确的合规动作或违例、并能引用会话证据时才可判定；仅回执命中、规则版本不明、摘录不全会话 MUST 记为 `not_applicable` 并在 `evidence` 中写明证据不足。提示词 MUST NOT 声称先例是在会话运行前"注入"的现行规则内容。

#### Scenario: 提示词说明先例来自预检回执
- **WHEN** 批次携带非空的 `preflight_rules` 构造 P02 提示词
- **THEN** 提示词 MUST 包含"预检回执"的来源说明、证据充分性要求，以及证据不足时使用 `not_applicable`

#### Scenario: 未携带先例时提示词不变
- **WHEN** 调用方不传 `preflight_rules` 或传入空列表
- **THEN** 提示词 MUST 不包含先例规则检查段落与 `rule_evaluations` 输出

### Requirement: P04 只依据有证据的违反判定降级规则
`_settle_rule_evaluations` SHALL 只在 `violated` 条目带有非空 `evidence` 时把规则降级为待修订；`violated` 条目证据为空时 MUST 保持规则状态不变，并 MUST 留下 `skipped_violation_without_evidence` 效果记录。`passed` 条目仍然要求非空证据。

#### Scenario: 无证据的违反不降级规则
- **WHEN** 审查返回 `{"verdict": "violated", "evidence": ""}`
- **THEN** 规则状态、复发计数与自然通过计数 MUST 保持不变，效果列表 MUST 包含 `skipped_violation_without_evidence`

#### Scenario: 有证据的违反仍然降级
- **WHEN** 审查返回 `{"verdict": "violated", "evidence": "会话跳过了失效键核对"}`
- **THEN** 规则 MUST 被降级为待修订，并留下违反审计事件

### Requirement: P02 错题根因键复用输入

系统 SHALL 把当前 `observing` 状态的错题观察精简清单注入 P02 提示词，引导审查方对同根因错题复用既有 `root_cause_key`，使复发在同一观察记录上累加，而不是每批新建一条。

- P02 编排 MUST 只读读取 `status="observing"` 错题观察池，并将最多 30 条精简清单作为可选关键字参数 `existing_observations` 传给审查执行器；三个执行器（API、CLI、启发式）MUST 接受该参数，缺省为 `None`。
- 清单非空时，提示词渲染器 MUST 追加复用指令，并在输入 JSON 中携带 `existing_observations`：最多 30 条（渲染器层截断上限），每条 MUST 只含 `root_cause_key`、`title`、`severity_grade`、`occurrence_count` 四个字段；`title` MUST 经隐私 / 密钥脱敏并截断至不超过 60 字。
- 清单为空或未提供时，P02 提示词 MUST 与改造前逐字节一致，输入 JSON MUST NOT 出现 `existing_observations` 键。
- 清单非空时，提示词 MUST 明确要求：本次发现的错题若与既有条目根因一致，必须精确复用该条目的 `root_cause_key`；确属全新根因才可新建短 kebab-case key。
- P02 MUST 保持只读：读取观察池不得写库；错题落库仍由 P04 在审批通过后执行。
- 编排 MUST 兼容不接受 `existing_observations` 的旧版 runner：此类 runner 的调用方式 MUST 与改造前一致，不得因新关键字失败。

#### Scenario: 没有既有错题时提示词不变
- **WHEN** `existing_observations` 为 `None` 或空列表
- **THEN** P02 提示词与改造前逐字节一致，且输入 JSON 不含 `existing_observations` 键

#### Scenario: 注入精简清单与复用指令
- **WHEN** 向提示词渲染器传入 35 条 `observing` 错题
- **THEN** 提示词携带传入列表中的前 30 条，每条只有 `root_cause_key`、`title`、`severity_grade`、`occurrence_count` 四个字段；超长 `title` 截断至 60 字以内，凭据与 `<private>` 内容被脱敏；提示词包含「根因一致必须精确复用既有 key」的指令

#### Scenario: 同根因复发在 P04 累加
- **WHEN** 观察池已有 `root_cause_key = "pool-limit-too-small"` 且 `occurrence_count = 1`，P02 对另一会话的同类错题复用该 key，批次审批通过
- **THEN** P04 落库后该观察记录的 `occurrence_count` 变为 2，`session_keys` 同时包含新旧会话，不新建同根因记录

#### Scenario: 只提供观察中的错题
- **WHEN** 观察池同时存在 `observing` 与 `archived` 状态的错题
- **THEN** P02 提示词的 `existing_observations` 只包含 `observing` 状态的条目

#### Scenario: 旧版 runner 不认识新参数
- **WHEN** 编排使用的 runner 的 `review_sessions` 不接受 `existing_observations`
- **THEN** 编排按原签名调用该 runner，P02 正常完成，不因新关键字失败

### Requirement: P02 批次容量上限与批次相关性观察池召回

系统 SHALL 提高 P02 单批会话上限并按当前批次相关性从最多 300 条 `observing` 候选错题池中排序召回候选键，同时在启动时幂等清理已被活跃规则覆盖的幽灵观察记录。

- `P02_MAX_SESSIONS` MUST 调整为 `12`，使 `workflow.max_sessions_per_run` 与 `max_chars_per_run` 正常生效。
- `MigrationsMixin._init_schema` MUST 幂等将 `status='observing'` 且其 `root_cause_key` 已被非 `retired` 规则覆盖的历史错题更新为 `status='promoted'` 并补齐 `promoted_rule_id`（不修改表结构 DDL）。
- `eligible_promotions` MUST 过滤已存在非 `retired` 规则的 `root_cause_key`。
- `_run_p02_review` MUST 按仓储优先级读取最多 300 条 `observing` 候选观察池，排除已被非 `retired` 规则覆盖的键后，经 `select_relevant_observations` 按当前批次会话相关性排序（保留高优槽位），选取最多 `P02_EXISTING_OBSERVATIONS_LIMIT`（30）条传入 P02 提示词，同时保持既有 4 字段精简隐私白名单不变。

#### Scenario: 幽灵 observing 错题在启动迁移中自动收敛且不再进入晋升列表
- **WHEN** 一条 `status='observing'` 的错题其 `root_cause_key` 已有活跃规则覆盖
- **THEN** `eligible_promotions` 排除该键；重新初始化 `FlywheelDB` 后该行状态自动收敛为 `promoted` 并关联对应 `rule_id`

#### Scenario: 超过 30 条观察池时召回排位靠后但与当前批次相关的错题键
- **WHEN** 观察池包含 60 条 `observing` 错题且第 56 条主题与当前批次会话高度重合
- **THEN** `select_relevant_observations` 返回的 30 条清单包含该批次相关错题的 `root_cause_key`

### Requirement: 交付版本约束结果归属

现有结果入口 SHALL 支持主任务交付标识、验收版本、关联预检和子任务证据、必检项、未决和确认状态。重复提交不得重复记功，冲突或错绑须可识别，既有历史可读取。

#### Scenario: 同版本重放

- **WHEN** 主任务重复上报同一版本
- **THEN** 同一交付版本只计一次，历史证据仍可追溯

#### Scenario: 成功证据缺失

- **WHEN** 交付缺少必检证据或未通过
- **THEN** 拒绝登记为已验收成功，单项真实验证与整体验收分别表述

#### Scenario: 首次结论与失败重试

- **WHEN** 首次明确结论为部分完成且下一版本成功
- **THEN** 首次通过率分母只记一个交付，分子不增加，回执中的通过项仍可单独核验

#### Scenario: 归因写入中断

- **WHEN** 版本审计写入失败后客户端重试
- **THEN** 失败事务中的结果、计数和归因全部回滚，重试最多记功一次

### Requirement: 可验证的经验候选

系统 SHALL 在只读审查中区分执行偏差、主动变化和已验证成功方法，按来源、根因或方法及适用范围去重。经验内容须有适用与排除条件、正反例、推荐动作和可核验依据，仅通过既有审批和受控写入路径沉淀。

#### Scenario: 新要求与成功证据不足

- **WHEN** 用户新增需求或交付缺少可核验的成功证据
- **THEN** 不误记为执行偏差或成功经验，拒绝审批时不进入正式知识

#### Scenario: 经验写入由引擎绑定候选快照

- **WHEN** 写入计划项带 `experience_id` 声明承载某个经验候选，且该候选属于本次审查、候选的 `session_key` 列在该项的 `source_session_keys` 中
- **THEN** 引擎把该候选的完整结构化快照（`experience_id`、`session_key`、`kind`、`root_cause_key`、`scope`、`exclusions`、`positive_examples`、`negative_examples`、`recommended_action`、`verification_method`、`source`、`recurrence_condition`；`success` 另含 `acceptance_evidence`、`verification_kind`，候选已有 `first_acceptance` / `confirmation` 时一并带上）绑定到该项的 `PlannedWrite.experience` 并随计划持久化；不要求模型在 `content_preview` 或 `rule_payload` 中逐字抄写候选字段，模型自带的 `experience` 字段一律被剥离或覆盖

#### Scenario: 写入声明承载经验候选但不成立

- **WHEN** 写入计划项带 `experience_id`，但该候选不属于本次审查（`EXPERIENCE_UNKNOWN`），或候选的 `session_key` 不在该项的 `source_session_keys` 中（`EXPERIENCE_SOURCE_MISMATCH`）
- **THEN** 只去掉该项的 `experience_id`，该项作为普通写入保留在计划中并沿用同一审批与受控写入门禁，不计为经验写入；被去掉的声明连同原因码写入 P03 计划诊断、P03 节点摘要，并追加 `experience_binding_dropped` 审计事件，批次不因此失败
- **AND** 未带 `experience_id` 的普通写入（同一会话的经验卡、规则或 Skill）原样通过，不被要求携带经验字段

### Requirement: 单项知识消费和验证

系统 SHALL 保留旧回执读取，区分推荐、送达、阅读、采用、执行与有效验证。仅对关联到实际使用知识且有真实通过证据的检查项续期。

#### Scenario: 多篇知识只有一篇经过验证

- **WHEN** 两篇知识均被采用而真实检查只证明其中一篇有效
- **THEN** 只有该篇可续期，重放同一版本不重复计数

