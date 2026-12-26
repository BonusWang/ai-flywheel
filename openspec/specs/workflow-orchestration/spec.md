# workflow-orchestration Specification

## Purpose
一次 P00–P07 沉淀运行的完整生命周期：独占锁、固定 8 节点状态机、准备与准入、只读的全文审查与错题候选、路由与写入计划、审批门、受控写入、结算、报告与交付，以及失败时的 fail-run 契约。
## Requirements
### Requirement: 独占运行锁
系统 SHALL 保证同一时刻只有一个运行持有独占锁。已有运行持锁时再次启动 MUST 抛出 `WorkflowLockError`，且不创建新运行。安全阀 `WORKFLOW_ENABLED` 关闭时 MUST 拒绝启动。

#### Scenario: 重复启动被拒绝
- **WHEN** 已有运行持有独占锁时再次启动运行
- **THEN** 抛出 `WorkflowLockError` 并指明当前持锁运行，不产生新的运行记录

### Requirement: 固定 8 节点状态机与节点回执
每次运行 SHALL 依次经过 P00 准备、P01 启动、P02 审查、P03 路由与计划、P04 写入与验收、P05 结算、P06 报告、P07 交付八个节点。每个节点结束时 MUST 把节点快照写入不可变回执存储并记录回执哈希前缀，同时向事件总线发布节点状态更新。

#### Scenario: 节点结束落回执
- **WHEN** 任一节点进入终态
- **THEN** 在回执存储生成 `runs/{run_id}/{node_id}` 回执，运行记录带该回执的哈希前缀

### Requirement: P00 准备与对账
P00 SHALL 校验内置策略完整性、按配置的扫描源对账登记新会话，并在未显式指定会话时执行规则初筛；初筛跳过数大于 0 时 MUST 追加 `triage_skipped` 审计事件。待审会话取显式指定的会话，否则取 `pending` 会话并按 P0 核心、P1 信号、P1 一般、P2 元信息的优先级排序。

优先级排序 MUST 落在 SQL 里，不得对一页有限的结果在内存里排序——否则落在窗口之外的高优先级会话会被饿死。显式指定的会话 MUST 逐个按会话键取回，不得靠过滤一页最近会话。

#### Scenario: 初筛跳过留痕
- **WHEN** 规则初筛跳过了临时或碎片会话
- **THEN** P00 摘要给出跳过数量，并写入 `triage_skipped` 审计事件

#### Scenario: 高优先级会话不被饿死
- **WHEN** 待审会话里有一条 P0 核心会话排在结果窗口之外
- **THEN** 该会话仍出现在按优先级排序的待审列表首位

#### Scenario: 显式指定的会话逐个取回
- **WHEN** 调用方显式指定了一个不在最近会话窗口里的会话
- **THEN** 该会话仍被准入本轮

### Requirement: P01 独占准入
P01 SHALL 在单次运行会话数上限与总字符预算内依次准入候选会话（单会话正文截取上限 24000 字符），把准入会话置为 `in_progress`。继续准入将超预算且已有准入会话时 MUST 停止准入。

使用模型执行器（`api` / `cli`）时，单次准入的会话数 MUST 不超过模型审查一次能读完的会话数上限，多出来的会话 MUST 留在 `pending` 等待下一批，不得被准入后跳过审查又按已回顾结算。

#### Scenario: 字符预算截断准入
- **WHEN** 下一个候选会话会使总字符数超过 `max_chars_per_run`，且已有至少一个准入会话
- **THEN** 停止准入，P01 摘要给出准入数量与已用字符数

#### Scenario: 多出来的会话留在队列里
- **WHEN** 待审会话数超过模型审查一次能读完的会话数上限
- **THEN** 本轮只准入上限内的会话，其余仍是 `pending`

### Requirement: P02 全文审查与错题候选
P02 SHALL 调用执行器审查准入会话。执行器按配置选择：`api` 模式且已配置地址与模型时用 OpenAI 兼容 API，`cli` 模式且已配置命令时用本地 CLI，否则用零成本的启发式演练执行器。

P02 SHALL 只读：审查产出的错题与分歧 MUST 只作为候选保留在节点载荷里，不得写入错题观察池或分歧表。可晋升清单 MUST 由两处合成：观察池里仍在观察中且为高危沉默错误或自查拦截类累计出现不少于 3 次的记录，以及本次审查发现、其预计出现次数（已有次数加上本次新增，出现过同一会话的会话不重复计数）达到门槛的错题。分歧与反例 MUST 单独留存，不覆盖既有规则。

候选列表 MUST 写进节点载荷，使审批挂起或进程重启后候选仍然可用。错题候选与分歧候选的落库 MUST 推迟到 P04，即审批放行之后。

P02 MUST 在节点摘要与节点载荷里写明审查来源（模型、本地 CLI 或本地启发式审查器），并写明本次实际送审的会话键。执行器的审查结果没有声明来源时，节点 MUST 写明来源未声明，不得推断。

执行器报告审查不可用时，P02 MUST 按 fail-run 契约失败：节点为 `FAILED`，节点摘要与载荷保留原因与诊断，追加 `review_unavailable` 审计事件；不得改用其他审查器，不得把任何错题或分歧写入观察池。

#### Scenario: 自查拦截类满三次进入可晋升
- **WHEN** 同一根因键的自查拦截类错题累计出现 3 次
- **THEN** 该错题进入本轮可晋升清单

#### Scenario: 高危沉默错误首次即可晋升
- **WHEN** 审查产出一条高危沉默错误
- **THEN** 该错题首次出现即进入本轮可晋升清单

#### Scenario: P02 不写观察池
- **WHEN** P02 审查出了错题与分歧
- **THEN** 错题观察池与分歧表没有新增记录，候选只出现在 P02 节点载荷里

#### Scenario: 模型审查不可用时整轮失败
- **WHEN** `api` 模式下模型的 P02 回复在格式修复后仍不是 JSON 对象
- **THEN** P02 为 `FAILED`，P03–P07 为 `SKIPPED`，运行为 `FAILED`，准入会话回到 `pending`，独占锁已释放；节点摘要与载荷写明原因；存在 `review_unavailable` 与 `run_failed` 审计事件；错题观察池没有新增记录，知识库与技能目录没有任何新增文件

#### Scenario: 模型没有给出任何发现
- **WHEN** `api` 模式下提示词里有会话，模型返回空的 `findings`
- **THEN** P02 为 `FAILED`，诊断的原因是没有发现；磁盘上已存在同一批次的坏缓存文件时，失败信息给出该缓存文件名

#### Scenario: 审查来源写进节点
- **WHEN** `runner.mode` 为 `api` 且模型返回可用的审查
- **THEN** P02 为 `PASS`，节点摘要写明审查来源为 API 模型，节点载荷的 `review_source` 为 `model`

#### Scenario: 演练模式标明审查来源
- **WHEN** `runner.mode` 为 `dry_run`
- **THEN** P02 摘要写明审查来自本地启发式审查器，节点载荷的 `review_source` 为 `heuristic`

#### Scenario: 执行器没有声明来源
- **WHEN** 执行器的审查结果里没有来源
- **THEN** P02 照常通过，节点摘要写明审查来源未声明

### Requirement: P03 路由与写入计划
P03 SHALL 调用执行器生成写入计划：与既有规则和技能查重，写入项数量不超过 `max_writes_per_run` 与知识落点 `max_write_set` 的较小值；计划文档的默认前缀取第一个允许写入前缀。单批上限 MUST 按"保留下来的写入数"计，不得按读到的项序号计——不合规的项 MUST NOT 占用后面合规项的名额。

计划项进入写入环节前 MUST 过隐私前置门：正文里的 `<private>...</private>` 片段先脱敏，正文或规则标题、检查项里出现凭据的整项丢弃并留痕。写入环节的隐私与密钥门禁 MUST 保留，作为第二道防线。

P03 MUST 在节点摘要与节点载荷里写明计划来源（模型、本地 CLI 或本地启发式计划器）。

执行器报告有计划项被丢弃或未列入时，P03 MUST 在节点摘要里给出数量，在节点载荷里列出明细，并追加 `plan_items_dropped` 审计事件；节点不得因此失败。

执行器报告计划不可用时，P03 MUST 按 fail-run 契约失败：节点为 `FAILED`，节点载荷保留逐项原因，有被丢弃项时先追加 `plan_items_dropped` 审计事件；不得改用其他计划器，不得产生任何写入。

执行器报告有重复流程候选未生成 Skill 计划时，P03 MUST 在节点摘要里给出数量，在节点载荷里列出候选，并追加 `skill_candidates_deferred` 审计事件。

挂载 Schema 治理的 Wiki 时，P03 还 MUST：

- 发现路由候选集，并随计划请求交给执行器；
- 执行器为模型执行器（`api` / `cli`）时，提示词 MUST 包含候选集，并要求每项 `knowledge_doc` 声明页面类型、项目（或显式"无归属"）与理由；执行器 MUST 把声明原样带到计划项上，校验前不改写；
- 对每项 `knowledge_doc` 先做路由声明校验，结论为写入的再执行 T5 归一化；
- 留痕：已路由与未路由两张清单进节点载荷，分别写 `planned_doc_routed` 与 `planned_doc_unrouted` 审计事件，节点摘要给出未写入的数量与原因分布。

#### Scenario: 写入项数量受限
- **WHEN** 执行器返回的写入项超过单批上限
- **THEN** 只保留上限内的写入项，P03 内部检查记录计划数与上限

#### Scenario: 不合规项不占用名额
- **WHEN** 执行器返回的项里有不合规项排在合规项前面，且总数超过单批上限
- **THEN** 保留的写入项数等于单批上限，不合规项被丢弃并留痕

#### Scenario: 部分丢弃留痕
- **WHEN** `api` 模式下模型返回 5 项，其中 1 项不合规
- **THEN** 运行继续，P03 为 `PASS`；节点摘要写明计划来源为模型、1 项未列入；节点载荷列出该项的序号、类型与原因；存在 `plan_items_dropped` 审计事件

#### Scenario: 全部无效时整轮失败
- **WHEN** `api` 模式下模型的计划项全部不合规
- **THEN** P03 为 `FAILED`，P04–P07 为 `SKIPPED`，运行为 `FAILED`，准入会话回到 `pending`，独占锁已释放；存在 `plan_items_dropped` 与 `run_failed` 审计事件；写入计划为空，知识库与技能目录没有任何新增文件

#### Scenario: 带凭据的计划项被丢弃
- **WHEN** 模型的知识文档项正文里含未脱敏的凭据
- **THEN** 该项在进入写入计划前被丢弃并留痕，本轮不写入任何内容

#### Scenario: 演练模式标明来源与未成计划的 Skill 候选
- **WHEN** `runner.mode` 为 `dry_run`，审查结果含重复流程候选
- **THEN** P03 摘要写明计划来自本地启发式计划器并给出未生成计划的候选数量，写入计划里没有 Skill 项，存在 `skill_candidates_deferred` 审计事件

#### Scenario: 候选集进入提示词
- **WHEN** 门禁适用且执行器为模型执行器
- **THEN** P03 提示词包含可路由页面类型，以及每个候选项目的目录名、`project_id`、别名与描述

#### Scenario: 按声明归属的笔记被写入并留痕
- **WHEN** 模型为某篇知识文档声明的项目与证据不冲突
- **THEN** 该笔记归一化到声明项目的 `实战笔记/` 下，存在 `planned_doc_routed` 审计事件，节点载荷中它的路由来源为 `declared`

#### Scenario: 草稿无项目标识但声明正确
- **WHEN** 草稿全文没有声明项目的标识，工作区也没有命中
- **THEN** 该笔记仍按声明写入

#### Scenario: 演练执行器的计划走证据判定
- **WHEN** 门禁适用且执行器为零配置演练执行器
- **THEN** 知识文档按证据判定归属，节点载荷中它的路由来源为 `evidence`

### Requirement: 审批门
P03 之后系统 SHALL 按生效审批模式决定是否挂起：`auto` 不挂起（私密页仍受硬护栏保护，且未启用事故卡豁免时事故卡仍需遵循敏感判定）；`always` 只要有写入计划就挂起；`smart` 仅在出现敏感情项（Skill 封装 / 优化、标记需审批、删除或覆盖核心文件、私密或含凭据页，以及未配置豁免时的事故卡与项目配置页）或写入项数超过 `workflow.high_write_count_threshold` 时挂起。调用方显式传入的自动放行 / 强制审批覆盖优先于配置。

`WorkflowConfig` MUST 提供 3 个默认值为 `False` 的分层与分流开关（并同步记录在 `flywheel.yaml.example` 中），通过 `GET /api/site/automations` 的 `policy` 对象透出，并可通过既有 `PUT /api/site/automations/schedule` 更新（含 `high_write_count_threshold >= 1`）：

- `smart_auto_approve_incidents: bool = False`：为真时，非破坏性且非私密的事故卡（`incident`）在 `smart`（及 `auto`）模式下不视为必须挂起的敏感情项；
- `smart_auto_approve_project_config: bool = False`：为真时，非破坏性且**草稿与磁盘既有页面均未声明私密或凭据**（`declares_private_page` 均为假）的 `project-config` 页面在 `smart` 模式下不视为必须挂起的敏感情项；
- `split_routine_and_sensitive: bool = False`：为真时，在 `smart` 模式下启用同批常规与敏感情项分流执行（见「同批常规与敏感情项分流执行」需求）。

**不可豁免硬护栏**：`models.is_sensitive_write(write, *, allow_auto_incidents=False, allow_auto_project_config=False)` MUST 作为跨层唯一事实源，并保持 P03 规范化、审批门、Web 控制台、飞书审批卡片与 Webhook 对敏感情项的判定完全一致。以下项无论上述开关如何配置都 MUST 始终判定为敏感情项并触发审批门：

- 任意 `skill_improvement`（新建或追加）；
- 动作属于 `delete` 或 `overwrite_core` 的破坏性写入；
- 草稿 frontmatter 或磁盘既有文件 frontmatter 声明 `sensitivity: private_sensitive` 或 `contains_credentials: true` 的私密/凭据页面。

挂起时 P04 置为等待审批、运行置为 `AWAITING_APPROVAL`，系统 MUST 追加 `awaiting_approval` 审计事件，创建决策卡并登记门户投递；飞书通道启用时一并登记飞书投递。决策卡的选项为「同意并写入」「取消本次写入」，计划同时含常规项与敏感情项时增加「仅同意常规项」。通道的发送与状态回写按 `approval-card-channels` 执行。审批门放行 MUST 走「批准与取消的原子认领」：维护者经门户或飞书可批准任何一项；主管服务身份启用后，主管可经 `/api/supervisor/runs/{run_id}/approve` 以 `orca-supervisor` 来源批准任何一项或其中几项（全权口径，审核类与非审核类写入、任何审批模式皆可，见 `supervisor-integration`），经门户批准也照常生效。审批门自身不预设哪一项留给哪一个审批来源。

#### Scenario: smart 模式遇 Skill 变更挂起
- **WHEN** 审批模式为 `smart`，且计划含 Skill 封装或优化项（即使开启所有分层放行开关）
- **THEN** 该 Skill 项仍判定为敏感情项，运行在 P03 后挂起等待审批（或分流至待审批子运行），P04 置为等待审批

#### Scenario: smart 模式常规笔记直接放行
- **WHEN** 审批模式为 `smart`，计划只含常规笔记与规则且数量不超过 `high_write_count_threshold`
- **THEN** 运行不挂起，追加 `auto_approved` 审计事件后直接进入 P04

#### Scenario: 开启事故卡自动放行后非私密事故卡直接放行
- **WHEN** 审批模式为 `smart`、`smart_auto_approve_incidents = True`，计划仅包含 1 张非破坏性、非私密协作事故卡且未超过条数阈值
- **THEN** P03 清除该项的 `requires_approval`，审批门不挂起并自动放行进入 P04

#### Scenario: 开启非涉密项目配置页自动放行但私密或凭据页仍强制审批
- **WHEN** 审批模式为 `smart`、`smart_auto_approve_project_config = True`
- **THEN** 不含私密/凭据声明且磁盘既有页也非私密的 `project-config` 写入自动放行
- **AND** 若草稿或磁盘既有页声明 `sensitivity: private_sensitive` 或 `contains_credentials: true`，该项 MUST 保持 `requires_approval = True` 并挂起等待人工审批（维护者或主管服务身份）

#### Scenario: 默认配置保持全部向后兼容
- **WHEN** 3 个新增开关均保持默认 `False`
- **THEN** 事故卡与项目配置页在 `smart` 模式下继续强制挂起等待人工审批，与改动前行为完全一致

#### Scenario: 人工批准后续跑
- **WHEN** 对等待审批的运行批准了部分写入项
- **THEN** 仅被批准的项进入 P04，运行状态回到运行中并继续执行

#### Scenario: 混合批次提供仅同意常规项
- **WHEN** 未开启同批分流时，挂起的运行同时含常规项与敏感情项，维护者选择「仅同意常规项」
- **THEN** 只有常规项进入 P04，敏感情项不写入，决策卡记录所选的选项

### Requirement: 拒绝放行
对等待审批的运行执行拒绝时，系统 SHALL 把准入会话恢复为 `pending`，把 P04–P07 标记为跳过，运行置为 `CANCELLED` 并记录原因，释放独占锁，关闭决策卡，追加 `rejected` 审计事件。`CANCELLED` 表示「维护者主动取消、没有任何写入」，与表示「部分完成」的 `PARTIAL` 区分开，取消 MUST NOT 用 `PARTIAL` 表达。拒绝时 MUST NOT 有任何写入副作用：错题观察池、分歧表、知识库与技能目录都不得改变。

#### Scenario: 取消本次写入
- **WHEN** 用户对等待审批的运行选择取消
- **THEN** 没有任何写入发生，准入会话回到 `pending`，独占锁被释放，错题观察池与分歧表没有新增记录

### Requirement: fail-run 契约
任一节点抛出异常时，系统 SHALL 把该节点置为 `FAILED` 并记录原因，把其后所有未执行节点显式置为 `SKIPPED`，运行置为 `FAILED`，把准入会话全部恢复为 `pending`，释放独占锁，追加 `run_failed` 审计事件并落失败回执；飞书通道启用时 MUST 推送异常告警。

#### Scenario: P04 首项写入失败
- **WHEN** P04 中某项写入被门禁拒绝并抛出异常
- **THEN** P04 为 `FAILED`，P05–P07 为 `SKIPPED`，运行为 `FAILED`，准入会话回到 `pending`，锁已释放

### Requirement: P04 受控写入

P03 SHALL 在写入计划中为项目实战卡携带项目笔记索引副作用预览，并提供主卡与索引去重后的物理写入路径数。
该预览 MUST 随运行记录持久化，控制台和已启用的审批消息通道 MUST 显示索引目标与待新增条目。

P04 MUST 在处理错题、分歧、知识、规则或 Skill 之前复核所有已批准知识写入的物理路径集合，
总数不得超过 `knowledge_sink.max_write_set`。对每张项目实战卡，P04 MUST 在目标索引锁内按最新文件
重新生成登记计划，并与该计划项保存的索引副作用逐项比对目标、动作与条目内容。实际需要新增但审批中
没有对应记录，或目标/条目与批准内容不一致时 MUST 失败关闭，且不得写入主卡。

同一项目索引被多张已批准卡片共用时 SHALL 计为一个物理路径。重复执行和历史运行中出现卡片条目
已存在的状态时 MUST 去重，不新增第二行。

P04 SHALL 把实际项目索引路径加入写入回执、节点载荷、审计可见的产物路径和可选本地 Git 提交范围。
D2 后检、自动 Git 提交与失败回执 MUST 使用同一组已批准的物理路径。

#### Scenario: 审批前可见索引副作用

- **WHEN** P03 生成一张需要新增索引条目的实战卡
- **THEN** 写入计划项含索引目标、动作和精确条目预览，运行重载后这些字段仍存在

#### Scenario: 共享索引只占一个物理路径

- **WHEN** 同一批三张卡片属于同一项目
- **THEN** 三张主卡与一个项目索引共同参与物理路径上限计算

#### Scenario: P04 在锁内重读

- **WHEN** 审批后同一索引已被另一进程追加了其它卡片
- **THEN** P04 重读最新索引，保留其它条目，再追加本次已批准条目

#### Scenario: 历史计划缺少副作用批准

- **WHEN** 持久化的旧计划需要新增索引条目但没有 `side_effect` 记录
- **THEN** P04 失败关闭，不写主卡，要求重新生成计划并审批

#### Scenario: 索引路径或条目漂移

- **WHEN** P04 重新计算的索引目标或条目与已批准内容不同
- **THEN** P04 在任何业务副作用前失败，计划项不被部分执行

#### Scenario: 索引加入 Git 范围

- **WHEN** `auto_git_commit` 为真且本次新增了项目索引条目
- **THEN** 本地提交只包含已批准主卡与项目索引，P04 载荷和审计事件列出相同文件

### Requirement: P05 结算
P05 SHALL 把本次真正审查过的准入会话结算为 `processed`，其中 P02 判定为不值得沉淀（`worthy` 为假）的会话结算为 `archived`；本次没有被审查的准入会话 MUST 退回 `pending`，等待下一批。被结算会话的待复盘项 MUST 在本轮关闭并挂上本轮运行标识；被退回会话的待复盘项 MUST 保持开启。阶段含周复盘时执行周五蒸馏；每次结算后 MUST 重建核心索引卡。

#### Scenario: 不值得沉淀的会话归档
- **WHEN** 某准入会话在 P02 被判定 `worthy` 为假
- **THEN** P05 把该会话置为 `archived`，其余被审查过的准入会话置为 `processed`

#### Scenario: 未审查的会话退回队列
- **WHEN** 某准入会话本次没有被送进审查
- **THEN** P05 把该会话置为 `pending`，并在节点载荷里给出退回的会话列表

#### Scenario: 结算关掉本会话的待复盘项
- **WHEN** 本轮结算了某会话，且该会话有开启中的待复盘项
- **THEN** 这些待复盘项被关闭并挂上本轮运行标识，节点载荷给出关闭数量

### Requirement: P06 报告与 P07 交付
P06 SHALL 生成运行摘要（处理对话数、沉淀笔记、新增规则、Skill 变更、核心索引卡状态及各节点结果）。P07 SHALL 按配置执行交付，随后把运行置为 `PASS`、释放独占锁、把决策卡置为完成、追加 `run_completed` 审计事件并落最终回执。

#### Scenario: 交付完成后释锁
- **WHEN** P07 交付执行完毕
- **THEN** 运行状态为 `PASS`，`lock_released` 为真，并写入 `run_completed` 审计事件

### Requirement: 阶段解析
触发阶段为 `auto` 时，系统 SHALL 按东八区时间判定：周五解析为 `both`（每日 + 周复盘），其余日期解析为 `daily`；`friday_weekly_enabled` 关闭时 `both` MUST 降为 `daily`。

#### Scenario: 非周五的自动阶段
- **WHEN** 东八区时间为非周五且触发阶段为 `auto`
- **THEN** 运行阶段解析为 `daily`

### Requirement: 无法归属项目的知识文档处理
当某项 `knowledge_doc` 计划的路由结论为不写入（含 T5 归一化返回"无法归属"）时，系统 SHALL 不为它生成写入：

- P03 MUST 把该项移出写入计划，在节点摘要中给出数量与原因分布，并在节点载荷与 `planned_doc_unrouted` 审计事件中列出标题、原路径、来源会话、原因码、模型声明与证据命中；
- 运行不得因此失败或挂起；移除后计划为空时按"无写入计划"继续；
- P04 再次遇到时 MUST 写入状态为 `SKIPPED_UNROUTED_PROJECT` 的回执（带原因码）并继续处理其余写入项，节点摘要给出跳过数量。

#### Scenario: 无法归属的笔记不落库也不阻断
- **WHEN** 一批计划中有两项知识文档无法归属项目，其余计划正常
- **THEN** 运行状态为 `PASS`，这两项未写入，存在 `planned_doc_unrouted` 审计事件，且 P03 摘要给出数量 2

#### Scenario: 计划全部无法归属
- **WHEN** 本批全部知识文档都无法归属项目，且没有其他写入项
- **THEN** 写入计划为空，运行照常完成后续节点

#### Scenario: 声明与证据冲突留痕
- **WHEN** 模型为某篇知识文档声明项目 beta，而来源会话工作区命中项目 alpha
- **THEN** 该笔记不写入，`planned_doc_unrouted` 审计事件中它的原因码为 `workspace_mismatch`，并列出声明与工作区命中

#### Scenario: 无归属声明保留理由
- **WHEN** 模型声明某篇知识文档无归属并给出理由
- **THEN** 该笔记不写入，审计事件中它的原因码为 `declared_none` 并保留该理由

#### Scenario: 模型计划缺声明不写入
- **WHEN** 模型执行器的某项知识文档计划没有路由声明
- **THEN** 该笔记不写入，原因码为 `declaration_missing`

### Requirement: 批准与取消的原子认领
批准一个等待审批的运行时，系统 SHALL 在同一个写事务内完成：写入或续期锁行（含新鲜的心跳时间）、认领、写入被批准的项、把提问卡置为已决定并记录所选选项（版本加一）、追加审计事件。写入或续期锁行指锁空闲、已过期、有效期为空，或属于本运行（刷新有效期与心跳）时成功；其他运行持有未过期的锁即为失败。认领指把运行从 `AWAITING_APPROVAL` 改为运行中，MUST 只在运行仍处于等待审批时成功。任一步失败时系统 MUST 回滚整个事务，运行、锁与提问卡保持原状，并拒绝本次批准。事务提交后系统 MUST 以库内状态为准，不得用事务前读到的运行对象覆盖它。

认领 MUST 能向调用方区分三种结果：已认领；锁被其他运行占用（并给出锁的到期时间）；运行已不在等待审批。运行进入终态（失败、取消、完成）MUST 经同一个入口、以先写终态后释锁的同一个事务形状落库：带条件的运行状态更新影响 1 行才继续，同一事务内写提问卡状态与结果摘要、审计事件并删除本运行的锁行。提问卡的状态或所选选项每次变化 MUST 使版本加一。运行保存 MUST 拒绝用非终态状态覆盖已是终态的运行。

取消 MUST 用同一认领原语，在同一个写事务内把运行改为 `CANCELLED`、把准入会话恢复为 `pending`、把 P04–P07 置为跳过、写入完成标记与原因、释放本运行的锁、关闭提问卡并追加审计事件；取消不需要取得锁，MUST NOT 删除其他运行的锁行。

批准与取消的审计事件 MUST 记录来源渠道（取值为门户、飞书或主管）；锁是重新取得而不是连续持有的，MUST 在审计事件中标明。主管（`orca-supervisor`）的批准与取消 MUST 走同一个认领原语，MUST NOT 另开一条绕过锁与状态校验的路径。

#### Scenario: 并发批准只生效一次
- **WHEN** 两个调用方同时批准同一个等待审批的运行
- **THEN** 只有一方执行 P04–P07，`approved` 审计事件恰有一条，另一方被拒绝

#### Scenario: 批准与取消并发
- **WHEN** 一方批准、另一方取消同一个等待审批的运行
- **THEN** 只有一方生效，会话状态与锁与生效的一方一致，不存在另一方的审计事件

#### Scenario: 独占锁被占用时批准被拒而取消不受影响
- **WHEN** 另一个运行持有未过期的独占锁，此时一方批准、另一方取消同一个等待审批的运行
- **THEN** 批准被拒绝且运行与提问卡不变；取消照常生效，那个运行持有的锁保持不动

#### Scenario: 认领失败时锁保持原状
- **WHEN** 一个运行已被另一方批准、不再处于等待审批，此时再次批准它
- **THEN** 整个事务回滚，锁与运行保持原状，本次批准被拒绝

#### Scenario: 挂起近一小时后批准
- **WHEN** 一个运行挂起 59 分钟后被批准
- **THEN** 认领成功，锁的有效期被刷新，审计事件标明锁为连续持有，执行期间启动新运行被拒绝

#### Scenario: 批准来源留痕
- **WHEN** 一次批准或取消生效
- **THEN** 对应审计事件的载荷记录来源渠道

#### Scenario: 主管批准走同一认领原语
- **WHEN** 主管的批准通过请求检查并生效
- **THEN** `approved` 审计事件的执行方与载荷里的来源都是 `orca-supervisor`，锁的占用情况与其他来源一样被记录

### Requirement: 独占锁续期与执行心跳
取锁 MUST 只有一个实现，其可取条件以「批准与取消的原子认领」的定义为准；启动运行与批准认领 MUST 共用它，且取锁 MUST 同时写入心跳时间。启动运行取锁失败时 MUST 抛出锁冲突异常、不创建运行记录、不写审计。

心跳覆盖从取锁（或认领）到运行终态的全程：心跳线程 MUST 在取锁或认领提交后启动、在挂起返回前与终态释锁前停止；挂起期间 MUST NOT 续期。执行期间系统 MUST 至少每 15 秒续期一次，并在每个副作用之前做同步续期检查（P04 每写入一项之前、P05 每个会话结算之前、P07 交付之前），以续期更新的行数为准；行数为 0 且不是自己刚释放的锁时，系统 MUST 停止后续写入，按 fail-run 契约结束运行，并注明执行期间失去独占锁。续期抛出的异常 MUST NOT 使心跳线程退出。

#### Scenario: 长时间执行期间锁不过期
- **WHEN** 一次运行的 P04 持续超过 30 分钟
- **THEN** 期间启动新运行被拒绝，运行结束后锁被释放

#### Scenario: 过期锁上的竞争
- **WHEN** 锁已过期，批准认领与启动新运行同时到达
- **THEN** 只有一方取得锁，另一方被拒绝

#### Scenario: 执行期间失去锁
- **WHEN** 运行执行期间锁被其他运行取得
- **THEN** 该运行在下一次同步续期检查后置为 `FAILED`，审计事件注明执行期间失去独占锁

#### Scenario: 挂起返回后心跳停止
- **WHEN** 一次运行在审批门挂起并返回
- **THEN** 心跳线程已停止，锁的有效期不被刷新，挂起超过有效期后锁可被其他运行取得

### Requirement: 收尾没有执行者的运行
`serve` 启动时及之后每 30 秒，对状态为运行中、而心跳为空或已停止刷新超过 5 分钟的运行，系统 SHALL 按 fail-run 契约收尾：失败节点取第一个未终结的节点（全部节点已终态时在审计中注明没有失败节点），审计事件与提问卡注明执行被中断。收尾 MUST 经终态入口的条件更新执行，影响 0 行即跳过；心跳仍在刷新的运行 MUST 不受影响。被收尾的运行若执行者仍在，它 MUST NOT 再改动会话状态，只能把运行推向失败。

#### Scenario: 执行中崩溃后重启
- **WHEN** 一次运行执行到 P04 中途时 `serve` 被强制结束，随后 `serve` 重新启动，心跳已停止刷新超过 5 分钟
- **THEN** 该运行置为 `FAILED`，P04 为 `FAILED`、P05–P07 为 `SKIPPED`，其准入会话回到 `pending`，提问卡状态为执行失败

#### Scenario: 运行期间发现执行者消失
- **WHEN** 一次运行的执行进程在没有停止 `serve` 的情况下消失，心跳停止刷新超过 5 分钟
- **THEN** 之后的一次检查把它按 fail-run 契约收尾

#### Scenario: 其它进程正在执行的运行不受影响
- **WHEN** `serve` 启动时有一个运行由另一个仍在刷新心跳的进程执行
- **THEN** 该运行不被改动

#### Scenario: 收尾只执行一次
- **WHEN** 收尾与被中断执行者的收尾同时到达，或两个 `serve` 进程同时收尾
- **THEN** 只有一次收尾生效，审计与告警各只有一份

### Requirement: 提问卡状态与运行终态一致
运行状态与提问卡状态的对应关系 SHALL 由对账维护：`PASS` 对应已完成，`PARTIAL` 对应已关闭，`CANCELLED` 对应已关闭，`FAILED` 对应执行失败；运行中不动；仍在等待审批的运行，提问卡不是待决时校正回待决并清空已决定时间与所选选项。没有提问卡的运行 MUST 不被凭空造卡。每次校正 MUST 是一条同时核对运行状态的更新，并使提问卡版本加一、留审计。

#### Scenario: 批准后运行失败
- **WHEN** 批准生效后某个节点失败
- **THEN** 提问卡状态为 `failed`，结果摘要含失败节点

#### Scenario: 旧的已决定卡片被校正
- **WHEN** `serve` 启动时库里有一张提问卡停在已决定，而对应运行的状态是 `FAILED`
- **THEN** 这张提问卡被校正为 `failed`，版本加一，并存在说明校正的审计事件

#### Scenario: 等待审批而卡片非待决
- **WHEN** 一个运行仍处于等待审批，而它的提问卡不是待决
- **THEN** 提问卡被校正回待决，已决定时间与所选选项被清空，版本加一

#### Scenario: 无提问卡的运行
- **WHEN** 对账遇到一个已终态但没有提问卡的运行
- **THEN** 不创建提问卡，状态不变

#### Scenario: 对账期间发生批准
- **WHEN** 对账读取运行与校正提问卡之间，另一个调用方完成了批准
- **THEN** 校正语句因运行状态已变为运行中而不生效，提问卡保持已决定

### Requirement: 模块化流水线包与兼容门面
P00–P07 的实现 MUST 位于 `backend/ai_flywheel/core/pipeline/`，并按职责拆分：节点常量与错误（`constants`）、事件总线（`events`）、候选归一化与路由辅助（`helpers`）、心跳、锁检查点与终态路径（`recovery`）、阶段序列（`coordinator`）、可选的本地 Git 提交（`git_commit`）。

`backend/ai_flywheel/core/orchestrator.py` MUST 保留为兼容门面，且少于 100 行。`WorkflowOrchestrator`、`EventBroker`、`WorkflowLockError`、`ApprovalLockBusy`、`LockLostError`、`NODE_TEMPLATES`、`PLAN_SOURCE_LABELS`、`REVIEW_SOURCE_LABELS` 与 `commit_p04_written_files` MUST 从该门面导入成功，且 MUST 与从 `core/pipeline/*` 导入的是同一对象。

流水线 MUST 在调用时经该门面解析可替换协作者（`build_runner`、`run_dream_consolidation`、`rebuild_core_card`），使既有对门面模块属性的替换继续作用到流水线。

拆分 MUST NOT 改变任何阶段的副作用边界、独占锁不变量、心跳检查点与 fail-run 契约。

#### Scenario: 旧导入路径解析到同一对象
- **WHEN** 既有代码从 `ai_flywheel.core.orchestrator` 导入编排器、事件总线、节点表或错误类型
- **THEN** 导入成功，且对象与从 `ai_flywheel.core.pipeline.*` 导入的是同一个

#### Scenario: 门面上的协作者替换仍然生效
- **WHEN** 测试替换 `ai_flywheel.core.orchestrator.build_runner` 后启动一次运行
- **THEN** P02 使用被替换的执行器，替换前的导入方式与替换点都不需要改动

#### Scenario: 阶段副作用边界不变
- **WHEN** 拆分后运行一次带错题候选与分歧候选的批次
- **THEN** P02 仍只把候选留在节点载荷里，P04 才落库；失败批次的准入会话回到 `pending` 且独占锁已释放

### Requirement: P04 可选的写入后本地 Git 提交
当 `knowledge_sink.auto_git_commit` 为真时，P04 SHALL 在本批写入全部校验通过后，把本批写出的知识文档与 Skill 文件提交到它们所在的本地 Git 仓库。提交 MUST 按仓库根分组，且每次只暂存并提交本批写出的路径（`git add -- <paths>`、`git commit --only -- <paths>`）；MUST NOT 使用 `git add -A` 或 `git add .`，MUST NOT 改动同一工作区的其它已修改或未跟踪文件，MUST NOT 执行 `git push`。

仓库已配置的 `user.name` / `user.email` MUST 被保留；仅当仓库与全局配置都没有身份时，才使用中性回退身份。提交信息 MUST 含 `run_id`、审批来源与本次提交的相对文件清单。

提交成功后 MUST 追加 `p04_git_commit` 审计事件并把结果写入 P04 节点载荷；本批写入路径不在任何 Git 仓库内时 MUST 追加 `p04_git_commit_skipped`；Git 缺失或提交失败时 MUST 追加 `p04_git_commit_failed`。任何 Git 侧结果 MUST NOT 回滚已通过校验的写入，也 MUST NOT 使运行失败。该配置默认为假。

审批来源 MUST 取自批准认领事务写入的审计事件（门户或飞书）；未挂起、自动放行的批次记为 `auto`。

#### Scenario: 默认关闭不产生提交
- **WHEN** `auto_git_commit` 保持默认假，在 Git 仓库内完成一次写出知识文档的 P04
- **THEN** 仓库的提交数不变，文档留在工作区且未被暂存，P04 节点载荷没有 Git 提交结果

#### Scenario: 开启时只提交本批写入的文件
- **WHEN** `auto_git_commit` 为真，工作区同时存在一个已修改的已跟踪文件与一个未跟踪文件
- **THEN** 恰好多出一个提交，该提交只包含 P04 写出的文件；已修改的已跟踪文件仍未提交，未跟踪文件仍未跟踪

#### Scenario: 提交信息可追溯
- **WHEN** 一次开启自动提交的批次完成
- **THEN** 提交主题为 `flywheel(p04): <run_id> (<N> file(s))`，正文含 `run_id`、`approval_source` 与相对文件清单，且存在 `p04_git_commit` 审计事件

#### Scenario: 仓库外路径留痕且不阻断
- **WHEN** `auto_git_commit` 为真，而知识落点不在任何 Git 仓库内
- **THEN** 追加 `p04_git_commit_skipped` 审计事件，P04 载荷的提交状态为 `skipped`、原因为 `not_a_git_repo`，运行仍以 `PASS` 结束

#### Scenario: Git 侧失败不失败批次
- **WHEN** Git 可执行文件缺失或提交命令失败
- **THEN** 追加 `p04_git_commit_failed` 审计事件，已通过校验的写入保持不变，运行不因 Git 失败而失败

### Requirement: 流水线认领、结算与失败重试衔接沉淀队列
工作流编排器 SHALL 在 P00–P07 阶段中与 `distill_queue` 协同工作，支持显式 `queue_ids` 插队认领与自动按优先级认领，并在结算、失败与审批取消时精确维护队列状态、会话水位线与重试计数。

#### Scenario: P01 认领队列项并在 P05 结算推进水位线
- **WHEN** 启动一次工作流批次（未指定 `session_keys` 或指定 `queue_ids`）
- **THEN** P01 必须将认领的 `distill_queue` 条目标记为 `processing` 并绑定当前 `run_id`
- **AND** P05 必须将已审查条目标记为 `processed` 且更新对应 `sessions` 主档的 `last_consumed_turn` 与 `last_consumed_hash`，将未审查条目安全退回 `queued`

#### Scenario: 批次失败递增重试与审批取消零惩罚退回
- **WHEN** 已认领队列项的批次执行失败（`FAILED`）
- **THEN** 对应队列项必须递增 `retry_count`；当 `retry_count >= max_retries` 时转入 `dead_letter`，否则退回 `queued`
- **AND** 当批次在审批门被拒绝（`CANCELLED`）时，对应队列项必须直接退回 `queued` 且不得递增 `retry_count`

### Requirement: 项目索引失败状态可见

P04 SHALL 在项目索引登记失败、D2 阻断、回滚或同步失败时保留结构化状态。运行终态 MUST 使用现有失败契约，
下游节点标记 `SKIPPED`，准入会话回到 `pending`，并释放独占锁。

#### Scenario: 主卡写后索引回读失败

- **WHEN** 项目索引写入后回读内容与计划不一致
- **THEN** P04 恢复两处 preimage，抛出门禁错误，运行 `FAILED`，P05–P07 为 `SKIPPED`

### Requirement: P03 对 governance_only 会话跳过知识文档写入并保留治理产出
当批次准入的队列项携带 `distill_mode = "governance_only"`（已由客户端即时手工完成知识文档落盘）时，流水线 SHALL 保持 P02 审查不变（正常抽取错题候选、分歧候选与重复流程候选），并在 P03 强制执行以下过滤契约：
- 若某条 `knowledge_doc` 计划项的所有 `source_session_keys` 均为本批中的 `governance_only` 会话，P03 MUST 将其从最终写入计划中移除，不得写入任何知识文档；
- 被过滤的 `knowledge_doc` 项 MUST 记录到 P03 节点载荷（`governance_only_skipped_docs`）并追加一条 `governance_only_wiki_skipped` 审计事件，节点不得因此失败；
- 来自 `governance_only` 会话的 `flywheel_rule`、`skill_improvement` 以及 P02 产出的错题候选与分歧候选 MUST 完整保留，按既有审批门与 P04 契约正常推进；
- 若同一批次混合了普通会话与 `governance_only` 会话，普通会话产出的 `knowledge_doc` MUST 照常路由与写入，不受影响。

#### Scenario: governance_only 会话不重复写 Wiki 但正常产出规则与错题
- **WHEN** 本批次准入一条 `distill_mode = "governance_only"` 的会话，P02 产出 1 条高危沉默错题候选与 1 条发现，P03 执行器返回 1 条 `knowledge_doc` 和 1 条 `flywheel_rule`（`source_session_keys` 均指向该会话）
- **THEN** P03 最终写入计划必须移除该 `knowledge_doc`、保留该 `flywheel_rule`
- **AND** P03 节点载荷与 `audit_events` 必须记录 `governance_only_wiki_skipped`
- **AND** 审批放行进入 P04 后，知识库不得新增文件，规则表与错题观察池必须正常落库

#### Scenario: 混合批次中普通会话的知识文档照常生成
- **WHEN** 本批次同时准入普通会话 `s-normal` 与 `governance_only` 会话 `s-hand`，P03 返回分别归属两者的 2 条 `knowledge_doc`
- **THEN** 仅移除归属 `s-hand` 的 `knowledge_doc`，归属 `s-normal` 的 `knowledge_doc` 必须照常进入路由校验与写入计划

### Requirement: 演示种子回执使用非自然演示标识
演示种子写入的验证回执 SHALL 使用非自然的演示标识（`origin = synthetic` 且检查项证据类型不是 `real`），MUST NOT 再以 `natural` + `real` + `pass` 写入固定字符串。演示回执 MUST NOT 触发规则晋升、规则降级或知识卡保鲜续期；种子数据中关于规则状态的说明文字 MUST 与实际状态一致。

#### Scenario: 演示回执不改变规则状态
- **WHEN** 在空库上执行演示种子
- **THEN** 回执的 `origin` MUST 为 `synthetic`，检查项 `kind` MUST NOT 为 `real`，且演示规则的验证状态 MUST 保持未验证

#### Scenario: 种子说明文字与实际状态一致
- **WHEN** 在空库上执行演示种子后读取演示运行摘要
- **THEN** 摘要 MUST NOT 声称规则已被自然验证晋升

### Requirement: P05 已结算会话的被动知识卡片归因

P05 SHALL 在本批会话结算完成后，对结算为 `processed` 的会话做一次被动知识卡片归因，用于补齐只有显式 `flywheel_record_outcome` 才能写入的卡片引用台账：

- 归因证据 MUST 来自两处只读数据：该会话在 `preflight_receipts` 中被推送过的知识指针，以及该会话的正文/transcript 文本与本轮认领的队列文本（安全截断）；
- 命中判定 MUST 由纯函数完成：完整相对路径出现即命中，`/` 与 `\` 视为同一分隔符；仅当文件名 stem 长度不少于 6、不是 `README` / `index` / `CHANGELOG` / `SKILL` / `AGENTS` 等泛化名、且该文件名在本次推送集合中唯一时，才允许按完整文件名（含 `.md`）精确边界命中；短词、泛化名、更长文件名的一部分 MUST NOT 命中；
- 该会话已在显式 `outcomes` 中上报过的路径 MUST NOT 重复计数；
- 命中卡片 MUST 通过一次 `record_knowledge_usage(..., cited_paths=matched)` 补记，并追加 `entity_type=session`、`event_type=passive_knowledge_attributed` 审计事件作为幂等标记；同一 `session_key` 的二次结算 MUST NOT 再次累加；
- P05 节点载荷 MUST 记录 `passive_cited_cards` 数量（无命中时为 0），节点摘要 MUST 仅在数量大于 0 时简要注明；
- 归因 MUST NOT 触碰知识文档、规则、Skill、错题观察池或分歧记录；任何单条会话的读取或写入失败 MUST NOT 阻塞 P05 正常结算；
- 被 P02 判定为不值得沉淀并结算为 `archived` 的会话 MUST NOT 参与被动归因。

#### Scenario: 会话真实引用了被推送的卡片时补记一次引用
- **WHEN** 一个会话由 preflight 推送过知识卡片 `A`，其正文以完整路径或唯一文件名引用了 `A`，且该会话结算为 `processed`
- **THEN** P05 对 `A` 执行一次 `record_knowledge_usage(..., cited_paths=[A])`，`knowledge_card_metrics` 的 `helped_count` 与 `cited_count` 各加 1
- **AND** P05 节点载荷的 `passive_cited_cards` 为 1，节点摘要包含“被动归因补记 1 张知识卡片引用”，并留下 `passive_knowledge_attributed` 审计事件

#### Scenario: 显式回执已上报的路径不重复计数
- **WHEN** 同一会话已通过 `flywheel_record_outcome` 的 `used_knowledge_paths` 上报过卡片 `A`，P05 又在正文中匹配到 `A`
- **THEN** P05 MUST NOT 再次为 `A` 调用 `record_knowledge_usage`，`helped_count` 与 `cited_count` 保持显式回执后的值
- **AND** P05 载荷的 `passive_cited_cards` 为 0，`passive_explicit_paths_skipped` 至少为 1

#### Scenario: 同一会话二次结算保持幂等
- **WHEN** 已被动归因过的会话在后续批次中再次结算为 `processed`
- **THEN** 既有 `passive_knowledge_attributed` 审计事件使 P05 跳过该会话，卡片计数不再增加

#### Scenario: 单条会话读取失败不阻塞结算
- **WHEN** 某个已结算会话的 transcript 或队列文本读取失败
- **THEN** P05 仍按原契约完成会话、队列与待复盘项结算，仅记录告警并跳过该会话的归因

#### Scenario: 泛化名与短词不被当成引用
- **WHEN** 会话正文只出现 `README.md`、`index.md`、`AGENTS.md` 等泛化名，或只出现短词
- **THEN** 即使这些文件名对应的卡片曾被推送，P05 MUST NOT 补记任何引用

### Requirement: execution 模式命中先例规则的收尾轻提醒

`ActivationEngine.preflight_activate` SHALL 在生效的反偷懒模式为 `execution` 且本轮存在未在同会话前序轮次展示过的新注入先例规则（`new_rules` 非空）时，在 `compact_context` 末尾追加且仅追加一行收尾提醒，提示执行者在完成真实验证后调用 `flywheel_record_outcome` 提交结构化回执以更新规则验证状态。

当同一 `session_id` 续轮命中的先例规则均已去重（`new_rules` 为空）时，`compact_context` MUST NOT 重复追加收尾提醒，以遵守会话级增量注入契约；若同一会话后续在 `execution` 模式下命中此前未展示过的新规则（`new_rules` 非空），SHALL 在该轮末尾重新追加且仅追加一行收尾提醒。

该提醒 MUST NOT 改变 `ReceiptService` 的显式证据门槛、规则转正条件或任何写入/审批行为；`mode` 不是 `execution` 或本轮无新注入先例规则时 MUST NOT 追加。

#### Scenario: execution 模式新注入先例规则时追加一行提醒
- **WHEN** preflight 的生效模式为 `execution`，且任务命中至少一条在同会话前序轮次未展示过的先例规则（`new_rules` 非空）
- **THEN** `compact_context` 的最后一行是收尾提醒，且完整上下文中该提醒只出现一次

#### Scenario: baseline 模式或未命中规则时不追加
- **WHEN** preflight 的生效模式为 `baseline`，或任务没有命中任何规则
- **THEN** `compact_context` 中不出现收尾提醒

#### Scenario: 同会话续聊命中规则全部去重时不重复追加
- **WHEN** 同一 `session_id` 在 `execution` 模式下续轮，且本轮命中的规则均已在同会话前序轮次展示过（`new_rules` 为空）
- **THEN** `compact_context` 中不出现收尾提醒

#### Scenario: 显式证据门槛保持不变
- **WHEN** 执行者只收到收尾提醒而没有提交 `flywheel_record_outcome`
- **THEN** 规则状态不因该提醒发生任何变化，仍停留在原状态

### Requirement: Preflight 会话级卡片去重与低价值卡噪音抑制

系统 SHALL 在单次会话的多轮 `preflight_activate` 调用间排除已曝光卡片，并对低行动价值页与高曝光零帮助卡施加更严格的门槛，同时支持 Hook 从工作目录推断项目归属。

- `preflight_activate` MUST 查询当前 `session_key` 已曝光的知识卡路径并作为 `exclude_paths` 传入 FTS 检索，避免同一会话反复推送同一卡片；已曝光状态 MUST 以预算裁剪后实际注入 `compact_context` 的指针为准，被预算裁掉的指针不记为已曝光、后续轮次仍可再次注入（契约见 control-plane-console）。
- Preflight FTS 检索 MUST 对通用技术 ASCII 词禁止触发单字阈值减半、采用词边界匹配，并对 `source` / `session-crystallization` 等低行动价值页要求至少 2 个非通用特征词元数据命中。
- 高曝光零帮助卡（`surface_count >= 15` 且 `helped_count == 0`、`cited_count == 0`）：当 `lean_context.enabled` 为真时 MUST 被预检排除（契约见 control-plane-console）；为假时 MUST 沿用"至少 2 个非通用特征词元数据命中"的门槛。
- Hook 入口在调用方未显式传项目或传 `generic` 时，MUST 从 `cwd`/`workspace` 末段目录推断项目名。

#### Scenario: 同一会话第二轮 preflight 不再重复推送已曝光卡片
- **WHEN** 同一 `session_key` 连续两轮触发相同高相关技术查询
- **THEN** 第一轮命中的知识卡在第二轮被 `exclude_paths` 过滤，不再重复刷屏

#### Scenario: 被预算裁掉的知识卡不算已曝光，下一轮仍可注入
- **WHEN** 第一轮预检命中若干知识卡但预算把其中部分或全部从 `compact_context` 裁掉
- **THEN** 回执 `knowledge_pointers` 与曝光计数只含保留的卡片，被裁掉的卡片不进入该会话的已曝光状态
- **AND** 下一轮预算允许时这些卡片 MUST 再次进入检索结果并可被注入

#### Scenario: 高曝光零帮助的原始素材卡不再因通用词被频繁唤醒
- **WHEN** 一张 `type: source` 且累计曝光 20 次、帮助与引用均为 0 的卡片仅在正文中包含通用技术词
- **THEN** `lean_context.enabled` 为真时该卡片被预检排除；为假时 Preflight 检索按既有门槛将其抑制；Hook 携带工作目录路径时自动解析目录末段为项目名

### Requirement: 同批常规与敏感情项分流执行
当生效审批模式为 `smart` 且 `workflow.split_routine_and_sensitive` 为真时，系统 SHALL 在 P03 完成计划与敏感度规范化后对混合批次执行常规项与敏感情项分流：

- 系统 MUST 使用 `models.is_sensitive_write(..., allow_auto_incidents=..., allow_auto_project_config=...)` 将 `planned_writes` 划分为常规项列表 `routine_writes` 与敏感情项列表 `sensitive_writes`；
- 仅当 `routine_writes` 与 `sensitive_writes` 均非空，且 `len(routine_writes) <= workflow.high_write_count_threshold` 时触发分流；其余情况（全常规、全敏感或常规项数已超阈值）保持原整批审批门逻辑；
- 分流触发后，主运行 MUST 将 `run.planned_writes` 收敛为 `routine_writes`，记录 `approval_split_routine_pass` 审计事件并持久化，随后通过审批门自动放行并执行 P04–P07（落盘常规项、写入错题与分歧、正常结算准入会话并释放独占锁）；
- 仅当主运行最终状态为 `PASS` 时，系统 MUST 派生一条独立后续运行用于敏感情项审批：
  - 为子运行申请独占锁并创建 `WorkflowRunRecord`：`trigger = "approval_split"`、`phase = "daily"`、`runner_mode` 与 `approval_mode` 继承主运行、`admitted_sessions = []`、`planned_writes = sensitive_writes`；
  - 将子运行的 P00–P03 节点直接置为 `PASS`，且 P02 节点的 `mistake_candidates` 与 `dissent_candidates` MUST 为空（避免在子运行 P04 重复写入已由主运行落库的错题观察与分歧记录），P03 节点载荷 MUST 记录 `parent_run_id` 指向主运行；
  - 调用审批门使子运行进入 `AWAITING_APPROVAL`，创建仅含 `sensitive_writes` 的决策卡与外部审批通道投递，并在主运行上追加引用子运行 ID 的 `approval_split_followup_created` 审计事件；
- 若主运行执行失败（非 `PASS`），系统 MUST NOT 派生敏感情项子运行；
- 批准子运行 SHALL 仅将 `sensitive_writes` 写入并推进至 `PASS`；拒绝子运行 SHALL 使子运行终态为 `CANCELLED`、零写入副作用，且因 `admitted_sessions` 为空 MUST NOT 回退主运行已结算为 `processed` / `archived` 的会话。

#### Scenario: 混合批次先自动落盘常规项并派生敏感情项审批子运行
- **WHEN** `approval_mode = "smart"`、`split_routine_and_sensitive = True`，且 P03 计划同时包含 1 篇常规实战笔记与 1 项 Skill 封装（常规项数不超过阈值）
- **THEN** 主运行仅保留该常规笔记并自动完成 P04–P07 达到 `PASS`，准入会话正常结算，且记录 `approval_split_routine_pass` 与 `approval_split_followup_created` 审计事件
- **AND** 系统派生一条 `trigger = "approval_split"` 的子运行，状态为 `AWAITING_APPROVAL`，其 `planned_writes` 仅含该 Skill 项、`admitted_sessions` 为空、P03 载荷含 `parent_run_id`

#### Scenario: 批准分流子运行仅写入敏感情项且不重复落库错题
- **WHEN** 维护者批准上述 `trigger = "approval_split"` 子运行
- **THEN** 子运行执行 P04–P07 仅写入该 Skill 项并以 `PASS` 结束，错题观察池与分歧表不会因主运行与子运行被重复累加

#### Scenario: 拒绝分流子运行不回退主运行已结算会话
- **WHEN** 维护者拒绝上述 `trigger = "approval_split"` 子运行
- **THEN** 子运行终态为 `CANCELLED`、Skill 文件未被写入，且主运行已结算为 `processed` 的准入会话状态保持不变

#### Scenario: 常规项数超过阈值时不触发分流
- **WHEN** `split_routine_and_sensitive = True`，但 `routine_writes` 数量大于 `high_write_count_threshold`
- **THEN** 不触发分流，整批保持原逻辑在审批门挂起等待维护者确认

### Requirement: P03 归一化后的静态写前门禁预检
当挂载 Schema 治理 Wiki 且门禁适用时，P03 在对 `knowledge_doc` 计划项完成路由校验、归一化（含 T5b 自动升格为 T5 后的 frontmatter `type` 同步）之后、进入审批门之前，SHALL 对归一化产物执行一次只读静态写前校验（`wiki_gate.validate_document(new_rel, new_md)`）：

- 若 `validate_document` 返回失败（`not precheck.ok`），P03 MUST 将该项移出最终 `planned_writes`，并记入 `unrouted_docs`（原因码 `pre_write_validation_failed`，载荷保留具体问题码与说明消息），同时随既有 `planned_doc_unrouted` 审计路径留痕；
- P03 的静态预检 MUST 保持严格只读，不得触碰磁盘文件或提前产生写入副作用；
- 单条草稿被静态预检拦截 MUST NOT 导致同批其它合规计划项被阻断或整批失败；
- 若 `t5_adapter` 在归一化阶段将 `project-practice-lite` 自动升格为 `project-practice-note`，P03 MUST 在计算项目笔记索引副作用（`plan_practice_index_registration`）与应用路由结果（`apply_route_decision`）前将 `decision.page_type`（及声明字典中的 `page_type`）同步为归一化产物 frontmatter 中的实际 `type`。

#### Scenario: 静态写前校验失败的草稿在 P03 被丢弃而不进入审批门
- **WHEN** 某篇 `knowledge_doc` 归一化后仍未通过 `wiki_gate.validate_document` 校验（例如正文超过 T5 硬上限或缺少必需结构），而同批另有一篇合规文档
- **THEN** 不合规草稿被移出写入计划并记入 `unrouted_docs`（`reason_code = "pre_write_validation_failed"` 及具体问题码），合规文档照常进入审批门与 P04，整批不会因该草稿在 P04 崩溃

#### Scenario: T5b 自动升格后 P03 同步页面类型与索引副作用
- **WHEN** 声明为 `project-practice-lite` 的草稿在 P03 归一化时自动升格为 `project-practice-note`
- **THEN** P03 将路由结论的 `page_type` 同步为 `project-practice-note`，项目笔记索引副作用预览按重卡类型生成，且静态预检与 P04 验收均通过

### Requirement: P04 使用已批准快照，不重新生成日期路径
对已批准的 `knowledge_doc` 计划项，P04 SHALL 按批准时的 `relative_path` 与 `content_preview` 写入，MUST NOT 在审批后重新规范化正文、重新生成 `record_id`、`event_date` 或路径，MUST NOT 再次调用归一化入口。P04 仍 MUST 复核路由仍然成立、索引副作用仍在批准范围内；复核不通过时按既有契约跳过或失败关闭并留回执。

#### Scenario: 跨日审批后写入仍使用批准日期
- **WHEN** 一个包含 `project-practice-lite` 草稿的批次在 12-14 进入待审批，12-15 才被批准
- **THEN** P04 写入的路径、`record_id`、`event_date` 与索引条目仍为批准快照中的 12-14 值，P04 不再因跨日重算而报 `not in the approved write scope`

#### Scenario: 已批准的常规 T5b 卡片不被重写
- **WHEN** P03 规范化后的 T5b 正文通过写前校验并进入批准快照
- **THEN** P04 不调用归一化器改写这份正文，写入字节与 `content_preview` 完全一致

### Requirement: Skill 派发资格、上限与回执观测

`ActivationEngine` SHALL 按任务文本为每个已扫描 Skill 打分：rule-bound 命中与名称 token 命中记为主要命中，描述词 token 命中只计入排序分（封顶 12），通用词记 1 分。当 `lean_context.enabled` 为真时：

- Skill MUST 至少有一个主要命中（rule-bound 或名称）才具备派发资格，描述词 token MUST NOT 单独构成资格；
- `fast` 与非 `fast` 模式 MUST 统一按得分降序截取至多 `lean_context.skill_max_per_turn`（默认 3）条；
- 回执载荷 MUST 记录 `skills_considered`（参与打分的 Skill 数），`suggested_skills` 字段保持既有语义。

当 `lean_context.enabled` 为假时 MUST 沿用变更前行为：`fast` 模式 `min_score=15` 且全部返回达线者，非 `fast` 模式 `min_score=3` 取前 3。

#### Scenario: 仅凭描述词命中的 Skill 不具备派发资格
- **WHEN** 任务文本只命中某 Skill 描述中的词，未命中其名称且无 rule-bound 绑定
- **THEN** 开关开启时该 Skill MUST 不出现在 `suggested_skills`
- **AND** 开关关闭时按变更前打分规则处理

#### Scenario: fast 模式也受每轮上限约束
- **WHEN** `fast` 模式下有 5 个 Skill 具备资格且得分达线
- **THEN** `suggested_skills` 只包含得分最高的 `lean_context.skill_max_per_turn` 条，回执 `skills_considered` 为参与打分的 Skill 总数

### Requirement: 先例规则派发的作用域优先与 generic 阈值

`match_rules` SHALL 只取 `verified_active` / `unverified_active` 规则，按 `projects` 含当前项目或 `generic` 过滤，trigger 命中每条 +10、无 trigger 时标题 token 命中不少于 2 个才每条 +3、verified +2。当 `lean_context.enabled` 为真时：

- `projects` 含当前项目的规则 MUST 排在全部 generic 规则之前；
- generic 规则 MUST 至少有 `lean_context.rule_generic_min_hits`（默认 2）个信号命中（trigger 或标题 token）才具备注入资格；
- 每轮最多注入 5 条的既有上限不变；回执 MUST 记录被 generic 阈值排除的规则数 `rules_generic_excluded`；
- 规则被分层或总量预算从 `compact_context` 裁掉时 MUST NOT 记为已注入：回执 `injected_rules` 只含实际渲染的规则（检查项与禁用路线与实际渲染的行一致，`matched_rule_ids` 保持命中语义），该规则后续轮次仍可再次注入。

当 `lean_context.enabled` 为假时 MUST 沿用变更前行为。

#### Scenario: 项目作用域规则优先于 generic 规则
- **WHEN** 当前项目为 `proj-a`，一条 `proj-a` 作用域规则与一条 generic 规则都只命中 1 个 trigger
- **THEN** 注入顺序中 `proj-a` 规则在前；generic 规则因只有 1 个信号命中被排除，`rules_generic_excluded` 为 1

#### Scenario: generic 规则多个信号命中时照常注入
- **WHEN** 一条 generic 规则命中 2 个 trigger
- **THEN** 该规则具备注入资格

#### Scenario: 被预算裁掉的规则不记为已展示，下一轮可再次注入
- **WHEN** 命中两条规则但预算把其中一条从 `compact_context` 裁掉
- **THEN** 回执 `injected_rules` 只包含实际渲染的那条规则，`matched_rule_ids` 仍包含两条
- **AND** 下一轮预算允许时被裁掉的规则 MUST 再次注入

