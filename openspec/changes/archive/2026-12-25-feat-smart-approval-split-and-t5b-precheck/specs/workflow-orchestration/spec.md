# workflow-orchestration Delta Specification

## MODIFIED Requirements

### Requirement: 审批门
P03 之后系统 SHALL 按生效审批模式决定是否挂起：`auto` 不挂起（私密页仍受硬护栏保护，且未启用事故卡豁免时事故卡仍需遵循敏感判定）；`always` 只要有写入计划就挂起；`smart` 仅在出现敏感情项（Skill 封装 / 优化、标记需审批、删除或覆盖核心文件、私密或含凭据页，以及未配置豁免时的事故卡与项目配置页）或写入项数超过 `workflow.high_write_count_threshold` 时挂起。调用方显式传入的自动放行 / 强制审批覆盖优先于配置。

`WorkflowConfig` MUST 提供 3 个默认值为 `False` 的分层与分流开关（并同步记录在 `flywheel.yaml.example` 中），通过 `GET /api/site/automations` 的 `policy` 对象透出，并可通过既有 `PUT /api/site/automations/schedule` 更新（含 `high_write_count_threshold >= 1`）：

- `smart_auto_approve_incidents: bool = False`：为真时，非破坏性且非私密的事故卡（`incident`）在 `smart`（及 `auto`）模式下不视为必须挂起的敏感情项；
- `smart_auto_approve_project_config: bool = False`：为真时，非破坏性且**草稿与磁盘既有页面均未声明私密或凭据**（`declares_private_page` 均为假）的 `project-config` 页面在 `smart` 模式下不视为必须挂起的敏感情项；
- `split_routine_and_sensitive: bool = False`：为真时，在 `smart` 模式下启用同批常规与敏感情项分流执行（见「同批常规与敏感情项分流执行」需求）。

**不可豁免硬护栏**：`models.is_sensitive_write(write, *, allow_auto_incidents=False, allow_auto_project_config=False)` MUST 作为跨层唯一事实源，并保持 P03 规范化、审批门、Web 控制台、飞书审批卡片与 Webhook 对敏感情项的判定完全一致。以下项无论上述开关如何配置都 MUST 始终判定为敏感情项并触发人工审批：

- 任意 `skill_improvement`（新建或追加）；
- 动作属于 `delete` 或 `overwrite_core` 的破坏性写入；
- 草稿 frontmatter 或磁盘既有文件 frontmatter 声明 `sensitivity: private_sensitive` 或 `contains_credentials: true` 的私密/凭据页面。

挂起时 P04 置为等待审批、运行置为 `AWAITING_APPROVAL`，系统 MUST 追加 `awaiting_approval` 审计事件，创建决策卡并登记门户投递；飞书通道启用时一并登记飞书投递。决策卡的选项为「同意并写入」「取消本次写入」，计划同时含常规项与敏感情项时增加「仅同意常规项」。通道的发送与状态回写按 `approval-card-channels` 执行。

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
- **AND** 若草稿或磁盘既有页声明 `sensitivity: private_sensitive` 或 `contains_credentials: true`，该项 MUST 保持 `requires_approval = True` 并挂起等待人工审批

#### Scenario: 默认配置保持全部向后兼容
- **WHEN** 3 个新增开关均保持默认 `False`
- **THEN** 事故卡与项目配置页在 `smart` 模式下继续强制挂起等待人工审批，与改动前行为完全一致

#### Scenario: 人工批准后续跑
- **WHEN** 对等待审批的运行批准了部分写入项
- **THEN** 仅被批准的项进入 P04，运行状态回到运行中并继续执行

#### Scenario: 混合批次提供仅同意常规项
- **WHEN** 未开启同批分流时，挂起的运行同时含常规项与敏感情项，维护者选择「仅同意常规项」
- **THEN** 只有常规项进入 P04，敏感情项不写入，决策卡记录所选的选项

## ADDED Requirements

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
