# workflow-orchestration Specification Delta

## MODIFIED Requirements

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
