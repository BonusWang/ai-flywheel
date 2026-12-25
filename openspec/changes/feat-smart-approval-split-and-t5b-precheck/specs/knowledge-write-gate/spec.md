# knowledge-write-gate Delta Specification

## MODIFIED Requirements

### Requirement: 通用计划文档归一化为 T5 经验卡
当门禁适用时，系统 SHALL 提供归一化入口，把 P03 产出的通用知识文档按路由声明改写为挂载 Wiki 可接受的 `project-practice-note`（T5 新版 v5）或 `project-practice-lite`（T5b 轻记卡）：

- 门禁不适用或 Schema 读取失败时，原样返回；
- 草稿在其目标路径上已通过写前校验时 MUST 以路径为准：页面类型属于可路由页面类型、且路由结论的项目与路径所示项目一致时原样返回，否则 MUST 返回"无法归属"；
- 其余情况 MUST 先按"知识文档路由声明校验"得出路由结论再落点：页面类型与项目取自结论；结论为不写入时 MUST 返回"无法归属"，不得选择任何项目；
- T5 正文保留草稿代码块（含围栏内空行与缩进/行尾空格）与表格、按 H2 语义段完整映射至新版 v5 骨架（`可执行做法` / `避坑红线` / `关键事实与边界` / `证据指针`），不得按固定下标劈断列表、不得截断单行、不得合成「本次会话未记录具体的错误示范」等占位废话；
- T5b 正文按不超过 20 行（`T5B_MAX_BODY_LINES`）的三段式（`结论` / `适用范围` / `来源`）生成，不带背景或分流尾注；
- **T5b 超行自动升格为 T5**：当路由声明为 `project-practice-lite` 时，适配器渲染轻记卡正文后 MUST 采用与 `validator.py::validate_document` 完全一致的正文行数口径（去除首尾空行后的有效行数，即 `len(_body_lines(body))`）检查是否超过 `T5B_MAX_BODY_LINES`（20 行）。当渲染正文不超过 20 行时 MUST 保持 `type: project-practice-lite` 不变；当超过 20 行时 MUST 自动升格为 `project-practice-note`（T5 新版 v5，80 行上限），改用 T5 重卡骨架重新渲染正文并将 frontmatter 的 `type` 设为 `project-practice-note`，使文档通过写前门禁并在项目笔记索引中按重卡（T5）完成原子登记；
- 工作流编排 SHALL 在 P03 对每项 `knowledge_doc` 计划先做路由声明校验，再带着路由结论调用该入口（并在升格时同步页面类型后再执行索引副作用规划与静态 `validate_document` 预检）；P04 仅复核路由与索引范围，MUST NOT 再次调用该入口改写已批准的路径、日期或正文。

#### Scenario: T5 实战卡完整保留代码块与表格且不合成占位废话
- **WHEN** 规划器提交含多空行代码块、Markdown 表格与语义 H2 小节的实战经验草稿（未写避坑红线）
- **THEN** `t5_adapter` 产出的 v5 页面逐行保留代码块与表格，不出现占位废话，不劈断列表

#### Scenario: 短于等于 20 行的单点事实与命令保持为 T5b 轻记卡
- **WHEN** 规划器声明写入 `project-practice-lite` 页面类型，且归一化渲染后的正文行数不超过 20 行
- **THEN** 适配器保持 `type: project-practice-lite` 与三段式轻记卡骨架（结论 / 适用范围 / 来源），并通过写前契约校验

#### Scenario: 超过 20 行的 T5b 草稿在归一化阶段自动升格为 T5 重卡
- **WHEN** 规划器声明写入 `project-practice-lite` 页面类型，但按轻记卡骨架渲染后的正文超过 20 行（例如 26 行）
- **THEN** `normalize_planned_document` 自动将其升格为 `type: project-practice-note` 并按 T5 新版 v5 骨架重新渲染正文，结果通过 `validate_document` 零报错
- **AND** 项目笔记索引登记与 P03 副作用预览均按升格后的重卡类型执行

### Requirement: 敏感项目配置页强制审批与凭据零落盘护栏
当 `knowledge_doc` 计划项的目标页面类型为 `project-config` 或目标路径命中敏感配置分区时，系统默认（`workflow.smart_auto_approve_project_config = False`）MUST 使 `models.is_sensitive_write()` 返回真，在审批门、Web 控制台与外部审批卡片上统一触发人工审批，不得在 `smart` 模式下自动静默落盘。

仅当维护者显式开启 `workflow.smart_auto_approve_project_config = True` 且写入动作为非破坏性动作时，非私密 `project-config` 页面可在 `smart` 模式下豁免人工审批；但**私密与凭据硬护栏永不可豁免**：只要草稿 frontmatter 或目标路径磁盘既有文件 frontmatter 声明 `sensitivity: private_sensitive` 或 `contains_credentials: true`（`declares_private_page` 为真），`models.is_sensitive_write()` 与 P03 规范化 MUST 始终判定为敏感并强制人工审批。

该类写入项在计划阶段与落盘阶段 MUST 继续经过 `SECRET_PATTERNS` 密钥检测：命中密码、Token 或私钥明文形态时 MUST 丢弃或阻断（`SECRET_LEAK_BLOCKED`），绝不落盘。

#### Scenario: 默认配置下项目配置增量更新强制进入人工审批
- **WHEN** `smart_auto_approve_project_config` 保持默认 `False`，P03 规划对项目 alpha 的 `项目配置/database.md` 执行 `action="update"` 以补充逻辑库实例映射与连库注意事项（不含密码明文）
- **THEN** `is_sensitive_write()` 返回真，该计划项停在待审批状态等待维护者确认，不静默落盘

#### Scenario: 开启非涉密配置页放行后私密配置页仍强制人工审批
- **WHEN** `smart_auto_approve_project_config = True`，目标 `项目配置/database.md` 的草稿或磁盘既有文件声明了 `sensitivity: private_sensitive` 或 `contains_credentials: true`
- **THEN** 该计划项 MUST 保持 `requires_approval = True` 并触发人工审批，不得静默落盘

#### Scenario: 配置更新包含密码明文时被密钥门禁阻断
- **WHEN** 对项目配置页的更新内容包含未脱敏密码或密钥形态
- **THEN** 系统在写入前以 `SECRET_LEAK_BLOCKED` 丢弃或阻断该项，目标配置页字节不变

### Requirement: Schema 治理 Wiki 的受控事故台账（incident）路由与强制敏感审批
当挂载 Wiki 的 `.wiki-schema.md` 声明了 `incident` 页面类型（且 `knowledge_sink.allowed_write_prefixes` 明确包含对应事故目录前缀）时，系统 SHALL 支持在 P03–P04 链路中受控起草与写入协作事故卡，并默认强制经过人工审批门：
- `discover_routing_candidates` MUST 识别 `.wiki-schema.md` 中声明的 `incident` 页面类型及其允许分区路径，仅当 `allowed_write_prefixes` 放行该分区前缀时将其加入可路由候选；
- `evaluate_route` 校验 `wiki_route.page_type == "incident"` 时，MUST 校验目标路径位于声明的事故分区内、符合日期/编号文件名模式并通过写前门禁与密钥拦截；
- 在默认配置（`workflow.smart_auto_approve_incidents = False`）下，`models.is_sensitive_write()` 与飞书审批卡片 `is_sensitive()` MUST 将所有 `incident` 页面类型的写入项统一判定为**敏感写入（强制挂起等待人工审批）**，即使在 `approval_mode = "smart"` 且单批只有 1 项写入时也不得自动放行；仅当显式开启 `workflow.smart_auto_approve_incidents = True` 且写入为非破坏性、非私密项时，才允许在 `smart` / `auto` 模式下自动放行，且所有通道判定 MUST 与 `models.is_sensitive_write()` 保持一致。

#### Scenario: 默认配置且允许前缀包含事故目录时 incident 路由通过并强制触发人工审批
- **WHEN** `smart_auto_approve_incidents` 保持默认 `False`，挂载 Wiki 的 `.wiki-schema.md` 声明了 `incident` 类型、`allowed_write_prefixes` 包含对应事故分区前缀，P03 返回一条合规的 `incident` `knowledge_doc` 计划项且当前为 `approval_mode = "smart"`
- **THEN** 路由校验必须通过且 `is_sensitive_write()` 必须返回 `True`
- **AND** 流水线必须在 P03 之后挂起为 `AWAITING_APPROVAL` 等待维护者审批

#### Scenario: 开启事故卡自动放行后非私密事故卡可免挂起落盘
- **WHEN** `smart_auto_approve_incidents = True` 且 `approval_mode = "smart"`，P03 返回一条合规、非破坏性、非私密的 `incident` 计划项
- **THEN** 该事故卡可自动放行并经 P04 与根索引原子登记落盘；若草稿声明私密/凭据或为破坏性动作，仍 MUST 强制人工审批

#### Scenario: allowed_write_prefixes 未开放事故前缀时拒绝路由
- **WHEN** 挂载 Wiki 声明了 `incident` 类型，但 `allowed_write_prefixes` 未包含事故目录前缀
- **THEN** `incident` 不得进入可路由候选，模型强行声明 `incident` 时必须被拦截为未路由并留痕
