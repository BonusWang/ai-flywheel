# knowledge-write-gate Specification Delta

## MODIFIED Requirements

### Requirement: 敏感项目配置页强制审批与凭据零落盘护栏
当 `knowledge_doc` 计划项的目标页面类型为 `project-config` 或目标路径命中敏感配置分区时，系统默认（`workflow.smart_auto_approve_project_config = False`）MUST 使 `models.is_sensitive_write()` 返回真，在审批门、Web 控制台与外部审批卡片上统一触发人工审批，不得在 `smart` 模式下自动静默落盘。审批门由维护者批准；主管服务身份启用后，主管以 `orca-supervisor` 来源带着理由与证据批准时同样可经该审批门放行（全权口径：项目配置页，包括草稿或磁盘上的目标页声明私有的，均可由主管批准，见 `supervisor-integration`）。

仅当维护者显式开启 `workflow.smart_auto_approve_project_config = True` 且写入动作为非破坏性动作时，非私密 `project-config` 页面可在 `smart` 模式下豁免人工审批；但**私密与凭据硬护栏永不可豁免**：只要草稿 frontmatter 或目标路径磁盘既有文件 frontmatter 声明 `sensitivity: private_sensitive` 或 `contains_credentials: true`（`declares_private_page` 为真），`models.is_sensitive_write()` 与 P03 规范化 MUST 始终判定为敏感并强制进入审批门（等待维护者或主管服务身份批准）。

该类写入项在计划阶段与落盘阶段 MUST 继续经过 `SECRET_PATTERNS` 密钥检测：命中密码、Token 或私钥明文形态时 MUST 丢弃或阻断（`SECRET_LEAK_BLOCKED`），绝不落盘。

#### Scenario: 默认配置下项目配置增量更新强制进入人工审批
- **WHEN** `smart_auto_approve_project_config` 保持默认 `False`，P03 规划对项目 alpha 的 `项目配置/database.md` 执行 `action="update"` 以补充逻辑库实例映射与连库注意事项（不含密码明文）
- **THEN** `is_sensitive_write()` 返回真，该计划项停在待审批状态等待维护者确认（或由启用后的主管服务身份带着理由与证据批准），不静默落盘

#### Scenario: 开启非涉密配置页放行后私密配置页仍强制人工审批
- **WHEN** `smart_auto_approve_project_config = True`，目标 `项目配置/database.md` 的草稿或磁盘既有文件声明了 `sensitivity: private_sensitive` 或 `contains_credentials: true`
- **THEN** 该计划项 MUST 保持 `requires_approval = True` 并触发人工审批，不得静默落盘；主管服务身份启用后可由主管批准，未经批准不落盘

#### Scenario: 配置更新包含密码明文时被密钥门禁阻断
- **WHEN** 对项目配置页的更新内容包含未脱敏密码或密钥形态
- **THEN** 系统在写入前以 `SECRET_LEAK_BLOCKED` 丢弃或阻断该项，目标配置页字节不变

### Requirement: Schema 治理 Wiki 的受控事故台账（incident）路由与强制敏感审批
当挂载 Wiki 的 `.wiki-schema.md` 声明了 `incident` 页面类型（且 `knowledge_sink.allowed_write_prefixes` 明确包含对应事故目录前缀）时，系统 SHALL 支持在 P03–P04 链路中受控起草与写入协作事故卡，并默认强制经过人工审批门：
- `discover_routing_candidates` MUST 识别 `.wiki-schema.md` 中声明的 `incident` 页面类型及其允许分区路径，仅当 `allowed_write_prefixes` 放行该分区前缀时将其加入可路由候选；
- `evaluate_route` 校验 `wiki_route.page_type == "incident"` 时，MUST 校验目标路径位于声明的事故分区内、符合日期/编号文件名模式并通过写前门禁与密钥拦截；
- 在默认配置（`workflow.smart_auto_approve_incidents = False`）下，`models.is_sensitive_write()` 与飞书审批卡片 `is_sensitive()` MUST 将所有 `incident` 页面类型的写入项统一判定为**敏感写入（强制挂起等待人工审批）**，即使在 `approval_mode = "smart"` 且单批只有 1 项写入时也不得自动放行；仅当显式开启 `workflow.smart_auto_approve_incidents = True` 且写入为非破坏性、非私密项时，才允许在 `smart` / `auto` 模式下自动放行，且所有通道判定 MUST 与 `models.is_sensitive_write()` 保持一致。审批门由维护者批准；主管服务身份启用后，事故卡可由主管以 `orca-supervisor` 来源带着理由与证据批准（全权口径：事故卡，包括声明私有的，均可由主管批准，见 `supervisor-integration`）。

#### Scenario: 默认配置且允许前缀包含事故目录时 incident 路由通过并强制触发人工审批
- **WHEN** `smart_auto_approve_incidents` 保持默认 `False`，挂载 Wiki 的 `.wiki-schema.md` 声明了 `incident` 类型、`allowed_write_prefixes` 包含对应事故分区前缀，P03 返回一条合规的 `incident` `knowledge_doc` 计划项且当前为 `approval_mode = "smart"`
- **THEN** 路由校验必须通过且 `is_sensitive_write()` 必须返回 `True`
- **AND** 流水线必须在 P03 之后挂起为 `AWAITING_APPROVAL` 等待维护者审批（或由启用后的主管服务身份批准），不得自动放行

#### Scenario: 开启事故卡自动放行后非私密事故卡可免挂起落盘
- **WHEN** `smart_auto_approve_incidents = True` 且 `approval_mode = "smart"`，P03 返回一条合规、非破坏性、非私密的 `incident` 计划项
- **THEN** 该事故卡可自动放行并经 P04 与根索引原子登记落盘；若草稿声明私密/凭据或为破坏性动作，仍 MUST 强制进入审批门，等待维护者或主管服务身份批准

#### Scenario: allowed_write_prefixes 未开放事故前缀时拒绝路由
- **WHEN** 挂载 Wiki 声明了 `incident` 类型，但 `allowed_write_prefixes` 未包含事故目录前缀
- **THEN** `incident` 不得进入可路由候选，模型强行声明 `incident` 时必须被拦截为未路由并留痕
