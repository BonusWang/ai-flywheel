# knowledge-write-gate Delta Specification

## MODIFIED Requirements

### Requirement: Schema 感知的写前门禁
当知识库根目录存在 `.wiki-schema.md` 且 `wiki_gate_enabled` 为真时，系统 MUST 在写盘前读取该文件的 `core_contract` / `partition_contract` / `content_contract`（按文件修改时间缓存），并按页面类型逐项校验：

- 核心文件（`core_files`，按相对路径或文件名匹配）永不可直接写入；
- `raw` / `archive-*` / 过程目录路径段不可写入；
- frontmatter 必须从文件首字节开始，不得带 BOM，必须是合法 YAML 映射；
- `type` 必填、不得是遗留别名、必须是已声明的页面类型；
- 通用必填字段、页面类型必填字段、条件必填字段齐全；状态、加载策略、取值枚举合规；
- 日期必须是真实 ISO 日期且不晚于当天；
- 经验卡（`project-practice-note` / `project-practice-lite`）字段不得超出白名单，`description` 不超过 120 字，`tags` 为不超过 8 项的列表，`load_policy` 为 `on_demand`，`default_load` 为假，不得使用遗留的原文 / 提炼双层目录；
- 目标路径必须位于该页面类型声明的分区内并匹配路径 / 文件名模式；
- 凭据页只能位于 `{project}/项目配置/` 下，且加载策略为 `explicit_or_task_required`、`default_load` 为假、带 `access_scope`；
- 正文骨架：恰好一个 H1；T5 重卡同时接受新版 v5 四段式（可执行做法 / 避坑红线 / 关键事实与边界 / 证据指针，可选跳过无内容的避坑红线，H1 后首组连续引注含非空 `> 一句话结论：` 与非空 `> 适用触发：`）与存量 v4 五段式（好流程 / 错误示范 / 关键事项 / 遗留与待办 / 证据指针，`> 背景与结论：` 与 `> 分流判定：`），禁止混用两代骨架，正文不超过 80 行；T5b 轻记卡 H2 必须依次为 结论 / 适用范围 / 来源，正文不超过 20 行，且不带背景与分流判定引注。

任一项不满足 MUST 抛出 `WikiGateError`（列出全部问题码），并在门禁证据目录落一份 `pre_write` 证据 JSON，且不写文件。根目录没有 `.wiki-schema.md` 或门禁被关闭时，门禁不适用（`skipped_reason` 为 `not_a_schema_governed_wiki_root`），写入不做 Schema 校验。

#### Scenario: 核心文件拒写
- **WHEN** 目标是 Schema 声明的核心文件，即使写入前缀允许该路径
- **THEN** 抛出 `WikiGateError`（CORE_FILE_BLOCKED），核心文件字节不变

#### Scenario: 缺少页面类型
- **WHEN** 文档 frontmatter 没有 `type` 字段
- **THEN** 抛出 `WikiGateError`（FIELD_REQUIRED，字段 `type`），不写文件，并留下 `pre_write` 证据

#### Scenario: 经验卡放置不合规
- **WHEN** 页面类型声明的路径模式与目标相对路径不匹配
- **THEN** 抛出 `WikiGateError`（PATH_PATTERN_MISMATCH 或 FILE_PATTERN_MISMATCH），不写文件

#### Scenario: 无 Schema 的知识库
- **WHEN** 知识库根目录不存在 `.wiki-schema.md`
- **THEN** 门禁判定为不适用，写入不做 Schema 校验

#### Scenario: T5 新版 v5 与存量 v4 均通过校验而混用被拒
- **WHEN** 分别校验合规的新版 v5 T5 实战卡、合规的存量 v4 T5 实战卡、以及混用 v4/v5 小节标题的实战卡
- **THEN** 新版 v5 与存量 v4 均通过写前校验，混用两代小节的文档被拒并报告结构不合规

#### Scenario: T5b 轻记卡校验通过
- **WHEN** 文档声明 `type: project-practice-lite` 且正文为不超过 20 行的三段式（结论 / 适用范围 / 来源）
- **THEN** 写前 Schema 校验通过

### Requirement: 通用计划文档归一化为 T5 经验卡
当门禁适用时，系统 SHALL 提供归一化入口，把 P03 产出的通用知识文档按路由声明改写为挂载 Wiki 可接受的 `project-practice-note`（T5 新版 v5）或 `project-practice-lite`（T5b 轻记卡）：

- 门禁不适用或 Schema 读取失败时，原样返回；
- 草稿在其目标路径上已通过写前校验时 MUST 以路径为准：页面类型属于可路由页面类型、且路由结论的项目与路径所示项目一致时原样返回，否则 MUST 返回"无法归属"；
- 其余情况 MUST 先按"知识文档路由声明校验"得出路由结论再落点：页面类型与项目取自结论；结论为不写入时 MUST 返回"无法归属"，不得选择任何项目；
- T5 正文保留草稿代码块（含围栏内空行与缩进/行尾空格）与表格、按 H2 语义段完整映射至新版 v5 骨架（`可执行做法` / `避坑红线` / `关键事实与边界` / `证据指针`），不得按固定下标劈断列表、不得截断单行、不得合成「本次会话未记录具体的错误示范」等占位废话；
- T5b 正文按不超过 20 行的三段式（`结论` / `适用范围` / `来源`）生成，不带背景或分流尾注；
- 工作流编排 SHALL 在 P03 对每项 `knowledge_doc` 计划先做路由声明校验，再带着路由结论调用该入口，并在 P04 写入前再次调用。

#### Scenario: T5 实战卡完整保留代码块与表格且不合成占位废话
- **WHEN** 规划器提交含多空行代码块、Markdown 表格与语义 H2 小节的实战经验草稿（未写避坑红线）
- **THEN** `t5_adapter` 产出的 v5 页面逐行保留代码块与表格，不出现占位废话，不劈断列表

#### Scenario: 单点事实与命令可路由为 T5b 轻记卡
- **WHEN** 规划器声明写入 `project-practice-lite` 页面类型
- **THEN** 路由器与适配器生成不超过 20 行的三段式轻记卡（结论 / 适用范围 / 来源），并通过写前契约校验

### Requirement: 经验卡正文保真映射
归一化生成的经验卡正文 SHALL 忠实于草稿原意与格式结构，不得合成草稿中没有的事实性陈述或占位废话：

- 草稿按 H2 语义段完整映射至新版 v5 骨架（`可执行做法` / `避坑红线` / `关键事实与边界` / `证据指针`，并兼容映射旧版草稿小节名）；
- 草稿中的围栏代码块（遵循 CommonMark 同字符同长度闭合规则，保留围栏内连续空行、缩进与行尾空格）与 Markdown 表格 MUST 整块保留，不得剥离、不得按固定下标劈断列表、不得截断单行；
- 某小节没有真实内容时不合成「本次会话未记录具体的错误示范」或「后续在同类真实任务中复测验证」类机器占位套话；其中 `避坑红线` 无内容时可整节省略（写前校验同步放行）；
- `description` 与顶部「一句话结论」MUST 取草稿有信息量的陈述，不回显通用会话编号占位摘要。

#### Scenario: 四反引号代码块内嵌三反引号与标题不被错误切段
- **WHEN** 实战草稿在四反引号围栏内包含三反引号示例、`## 标题`、连续空行与行尾空格
- **THEN** 归一化后的 T5 页面完整保留整个外层代码块及内部所有空行与行尾空格，不把内部 `##` 拆成新小节

#### Scenario: 无避坑红线草稿省略该节并通过写前校验
- **WHEN** 草稿未记录避坑红线/异常小节
- **THEN** 归一化页面不含空心占位句子，且写前 Schema 校验对省略 `避坑红线` 的 v5 骨架予以通过

## ADDED Requirements

### Requirement: 事故卡自动递增编号、源会话保留与台账防重
系统 SHALL 为未编号的新事故卡自动分配台账最大编号加一的 `NNN-` 前缀（含同一批次内多张事故卡顺次递增），始终在 `sources` 保留源会话标记，并全量扫描有效事故台账与同批已规划事故卡以阻止同源会话生成重复活跃事故卡。

#### Scenario: 同批多张未编号事故卡顺次递增编号
- **WHEN** 事故台账已有 `049-` 编号事故卡，同一 P03 批次规划两张不同会话的未编号事故卡
- **THEN** 两张卡依次获得 `050-` 与 `051-` 编号，互不冲突

#### Scenario: 草稿自带外部来源时仍保留源会话标记并触发防重
- **WHEN** 事故卡草稿已填写外部文档 `sources`，且规划项绑定了 `source_sessions`
- **THEN** 生成的事故卡 `sources` 同时保留外部来源与 `ai-flywheel session: <session_key>`，后续同会话再建卡时被 `incident_duplicate_session` 拒绝

#### Scenario: 超过 500 篇的台账仍完整覆盖同会话防重
- **WHEN** 事故台账目录存在超过 500 篇历史事故卡且第 501 篇为当前会话的活跃事故卡
- **THEN** 同会话防重检查仍能检出该文件并返回 `incident_duplicate_session`
