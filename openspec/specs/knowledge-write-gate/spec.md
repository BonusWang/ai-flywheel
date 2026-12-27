# knowledge-write-gate Specification

## Purpose
知识文档的受控写入链路：路径白名单、隐私与密钥门禁、针对挂载 Schema 的写前校验、原子写入与回读、写后 lint 与 D2 后检（失败回滚）、把通用计划文档归一化为 Wiki 经验卡，以及写入后的索引同步与时效登记。
## Requirements
### Requirement: 写入路径白名单
系统 SHALL 只允许写入落在 `knowledge_sink.allowed_write_prefixes` 之内、且解析后仍位于知识库根目录内的相对路径；任一条件不满足 MUST 抛出 `KnowledgeWriteError`，且不创建、不修改任何文件。

#### Scenario: 路径穿越被拒绝
- **WHEN** 相对路径解析后逃出知识库根目录
- **THEN** 抛出 `KnowledgeWriteError`（Path traversal blocked），目标文件不被创建或修改

#### Scenario: 前缀外路径被拒绝
- **WHEN** 已配置 `allowed_write_prefixes`，且目标路径不以其中任一前缀开头
- **THEN** 抛出 `KnowledgeWriteError`，目标文件不被创建或修改

### Requirement: 写时隐私与密钥门禁
每次知识文档写入 MUST 先经过隐私门：`<private>...</private>` 区块被替换为 `[REDACTED_PRIVATE]`；内容命中已知密钥形态（OpenAI / Anthropic Key、GitHub Token、AWS Access Key、Slack Token、私钥块）时 MUST 抛出 `SecretLeakError` 并放弃写入。

#### Scenario: 私有区块被脱敏
- **WHEN** 文档内容包含 `<private>` 区块且不含密钥形态
- **THEN** 落盘内容中该区块被替换为 `[REDACTED_PRIVATE]`，写入继续

#### Scenario: 密钥泄露被拦截
- **WHEN** 文档内容命中任一密钥形态
- **THEN** 抛出 `SecretLeakError`，不进入 Schema 校验，也不写文件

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

任一项不满足 MUST 抛出 `WikiGateError`（列出全部问题码），并在门禁证据目录落一份 `pre_write` 证据 JSON，且不写文件。

当 `knowledge_sink.type == local_markdown_wiki` 且 `wiki_gate_enabled` 为真时，该门禁是配置层强约束：系统 MUST 在任何知识文档写入之前检查门禁前置条件，MUST NOT 因挂载 Wiki 的 root 或契约缺失、不可读而静默降级为「门禁不适用」。具体而言：

- root 目录不存在、root 下没有 `.wiki-schema.md`，或 `.wiki-schema.md` 因缺少机器块、版本不兼容、deposit routing 声明无效、YAML 解析失败或无法读取而不可用时，批次 MUST 以明确失败结束（run `FAILED`，失败节点下游 `SKIPPED`，准入会话回到 `pending`，独占锁释放），节点错误与失败载荷 MUST 给出稳定原因码（`WIKI_GATE_ROOT_MISSING` / `WIKI_GATE_SCHEMA_MISSING` / `WIKI_GATE_SCHEMA_UNREADABLE`）并说明缺什么与根目录路径；
- 失败 MUST 在 P00 或 P03 的门禁前置检查、或最迟在 P04 任何写入副作用之前发生；批次 MUST NOT 产生任何知识文档写入，MUST NOT 把会话标为 `processed`，MUST NOT 吞掉 `WikiGateError`；
- 仅在 `wiki_gate_enabled` 为假，或知识库不是 `local_markdown_wiki` 且根目录没有 `.wiki-schema.md` 时，门禁才不适用（`skipped_reason` 为 `not_a_schema_governed_wiki_root`），写入不做 Schema 校验；root 与 schema 正常时，既有校验与写入行为保持不变。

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
- **WHEN** `wiki_gate_enabled` 为假，或知识库不是 `local_markdown_wiki`，且根目录不存在 `.wiki-schema.md`
- **THEN** 门禁判定为不适用，写入不做 Schema 校验

#### Scenario: 门禁启用但挂载 Wiki 缺少 schema 时失败关闭
- **WHEN** `knowledge_sink.type == local_markdown_wiki` 且 `wiki_gate_enabled` 为真，root 目录存在但没有 `.wiki-schema.md`，批次计划写入知识文档
- **THEN** 批次 FAILED，失败节点错误含 `WIKI_GATE_SCHEMA_MISSING` 与根目录路径，下游节点 SKIPPED，零知识文档写入，会话保持 `pending`，`run_failed` 载荷记录原因码；同一夹具在 schema 完整时应当实际写入（阳性对照）

#### Scenario: 门禁启用但挂载 Wiki 根目录不存在时失败关闭
- **WHEN** `knowledge_sink.type == local_markdown_wiki` 且 `wiki_gate_enabled` 为真，root 目录本身不存在
- **THEN** 批次 FAILED，失败节点错误含 `WIKI_GATE_ROOT_MISSING`，不创建任何知识文档，会话保持 `pending`

#### Scenario: 门禁启用但 schema 不可读时失败关闭
- **WHEN** `.wiki-schema.md` 文件存在，但缺少必需机器块、内容无法解析为 YAML，或版本 / deposit routing 声明无效
- **THEN** 批次在规划任何写入前 FAILED，失败节点错误含 `WIKI_GATE_SCHEMA_UNREADABLE` 与底层原因，零知识文档写入，会话保持 `pending`

#### Scenario: 审批期间 schema 消失时 P04 失败关闭
- **WHEN** 批次在 schema 完整时完成 P03 并挂起等待审批，批准前 `.wiki-schema.md` 被移除
- **THEN** 恢复执行在 P04 写入前 FAILED，错误含 `WIKI_GATE_SCHEMA_MISSING`，不写入任何已批准知识文档

#### Scenario: T5 新版 v5 与存量 v4 均通过校验而混用被拒
- **WHEN** 分别校验合规的新版 v5 T5 实战卡、合规的存量 v4 T5 实战卡、以及混用 v4/v5 小节标题的实战卡
- **THEN** 新版 v5 与存量 v4 均通过写前校验，混用两代小节的文档被拒并报告结构不合规

#### Scenario: T5b 轻记卡校验通过
- **WHEN** 文档声明 `type: project-practice-lite` 且正文为不超过 20 行的三段式（结论 / 适用范围 / 来源）
- **THEN** 写前 Schema 校验通过

#### Scenario: 巡检报告挂载 Wiki 缺 schema 的门禁故障
- **WHEN** `type == local_markdown_wiki` 且 `wiki_gate_enabled` 为真，root 目录存在但没有 `.wiki-schema.md`，运行 `doctor`
- **THEN** `knowledge_sink` 检查为 FAIL 并说明缺 schema，整体 `ok` 为假；门禁关闭时同一布局仍为 PASS 并保持「not applicable」说明

### Requirement: 原子写入与回读校验
通过写前校验后，系统 SHALL 先写临时文件再原子替换目标文件，并回读比对；回读内容与预期不一致 MUST 抛出 `KnowledgeWriteError`。动作为 `update` 而写入前后字节完全相同时 MUST 抛出 `KnowledgeWriteError`。

#### Scenario: 更新未产生字节变化
- **WHEN** 以 `update` 动作写入的内容与目标文件现有字节完全相同
- **THEN** 抛出 `KnowledgeWriteError`（Update action produced no byte change）

### Requirement: 写后 lint、D2 后检与失败回滚
门禁适用时，写盘后系统 SHALL 对 `topic` 页面运行 Wiki lint，并在 lint 通过后运行 D2 后检脚本（传入知识库根、写后变更路径、当天日期与 JSON 输出路径）。lint 或 D2 未通过时，系统 MUST 回滚本次写入（新文件则删除，已有文件则恢复写前字节），重跑一次跳过校验器的 D2 以重同步索引，落 `post_write` 证据（含回滚结果），再抛出 `WikiGateError`。脚本未配置且 `wiki_gate_require_scripts` 为真时 MUST 判为错误并回滚；为假时记为跳过。

#### Scenario: D2 判定阻断
- **WHEN** D2 脚本以退出码 3 结束
- **THEN** 本次写入被回滚，抛出 `WikiGateError`（D2_BLOCKED），证据记录回滚状态与索引重同步状态

#### Scenario: D2 通过
- **WHEN** lint 与 D2 均返回 0
- **THEN** 写入保留，返回结果 `verified` 为真并附 `preimage_sha256` / `postimage_sha256` 与门禁详情，落 `post_write` 证据

#### Scenario: 后检脚本缺失
- **WHEN** `wiki_gate_require_scripts` 为真而 D2 脚本未配置
- **THEN** 判为 D2_SCRIPT_MISSING 错误，本次写入被回滚

### Requirement: 通用计划文档归一化为 T5 经验卡
当门禁适用时，系统 SHALL 提供归一化入口，把 P03 产出的通用知识文档按路由声明改写为挂载 Wiki 可接受的 `project-practice-note`（T5 新版 v5）或 `project-practice-lite`（T5b 轻记卡）：

- 门禁不适用或 Schema 读取失败时，原样返回；
- 草稿在其目标路径上已通过写前校验时 MUST 以路径为准：页面类型属于可路由页面类型、且路由结论的项目与路径所示项目一致时原样返回，否则 MUST 返回"无法归属"；
- 其余情况 MUST 先按"知识文档路由声明校验"得出路由结论再落点：页面类型与项目取自结论；结论为不写入时 MUST 返回"无法归属"，不得选择任何项目；
- T5 正文保留草稿代码块（含围栏内空行与缩进/行尾空格）与表格、按 H2 语义段完整映射至新版 v5 骨架（`可执行做法` / `避坑红线` / `关键事实与边界` / `证据指针`），不得按固定下标劈断列表、不得截断单行、不得合成「本次会话未记录具体的错误示范」等占位废话；
- T5b 正文按不超过 20 行的三段式（`结论` / `适用范围` / `来源`）生成，不带背景或分流尾注；原稿小标题下的要点全部保留且顺序不变，但 MUST NOT 把原稿 H3 小标题提升为额外标题行，草稿已经写出的来源 MUST NOT 重复追加；
- T5b 超 20 行自动升格：当路由声明为 `project-practice-lite` 时，适配器 MUST 按与 `validator.validate_document` 一致的正文字数口径（`validator._body_lines`，去除首尾空行后的有效行数）统计渲染结果；不超过 `T5B_MAX_BODY_LINES`（20 行）时 MUST 保持 `type: project-practice-lite`；超过时 MUST 自动升格为 `project-practice-note`（T5 新版 v5），改用 T5 v5 骨架重新渲染并将 frontmatter `type` 设为 `project-practice-note`；
- 该入口 MUST 在返回前对规范化结果执行写前校验；仍不合规时 MUST 返回"无法归属"，不得把不合规正文交给 P03 写入批准快照；
- 工作流编排 SHALL 在 P03 对每项 `knowledge_doc` 计划先做路由声明校验，再带着路由结论调用该入口（升格时同步页面类型后再执行索引副作用规划与只读静态预检）；P04 仅复核路由与索引范围，MUST NOT 再次调用该入口改写已批准的路径、日期或正文。

#### Scenario: T5 实战卡完整保留代码块与表格且不合成占位废话
- **WHEN** 规划器提交含多空行代码块、Markdown 表格与语义 H2 小节的实战经验草稿（未写避坑红线）
- **THEN** `t5_adapter` 产出的 v5 页面逐行保留代码块与表格，不出现占位废话，不劈断列表

#### Scenario: 单点事实与命令可路由为 T5b 轻记卡
- **WHEN** 规划器声明写入 `project-practice-lite` 页面类型
- **THEN** 路由器与适配器生成不超过 20 行的三段式轻记卡（结论 / 适用范围 / 来源），并通过写前契约校验

#### Scenario: 规范化结果仍不合规时拒绝返回
- **WHEN** 草稿规范化后仍不能通过写前校验（含 T5b 自动升格后的 v5 正文仍超限或结构不合规）
- **THEN** 该入口返回"无法归属"，P03 把该计划项记入未路由清单，不进入审批计划

#### Scenario: 超过 20 行的 T5b 草稿在归一化阶段自动升格为 T5 重卡
- **WHEN** 规划器声明写入 `project-practice-lite` 页面类型，且按紧凑化后的 T5b 正文仍超过 20 行
- **THEN** `normalize_planned_document` 自动将其升格为 `type: project-practice-note` 并按 T5 新版 v5 骨架重新渲染正文，结果通过写前校验

### Requirement: 写入后的索引同步与时效登记
每次写入结束后（含回滚后）系统 SHALL 重建知识全文索引：挂载 Schema 时只索引 `formal_active` 范围声明的分区，并排除归档 / 退役 / 占位等状态、重定向页、`raw` / `archive-*` 路径与私密凭据页。写入成功时 MUST 按文档 frontmatter 登记时效：`freshness_tier` 默认 `evolving`（非法取值按 `evolving`），`valid_until` 缺省时按档位对应天数推算（30 / 90 / 180 天）。

登记的台账初始状态 MUST 按共享的文档状态到台账状态映射（`adapters/knowledge_types.py` 的 `TERMINAL_STATUS_LEDGER`）决定，与 `sync_fts_index` 的终态口径共用同一来源：

- `status` 为 `archived` 时记 `archived`，为 `superseded` 时记 `superseded`，为 `retired`、`deprecated` 或 `placeholder` 时记 `archived`；
- 其余状态（含 `active`、`snapshot`、`process_data` 与缺省）记 `fresh`；
- 私密凭据页（`core/privacy.py` 的 `is_sensitive_frontmatter`）MUST NOT 登记台账行；写入一份私密凭据页时——无论是新建，还是把一篇已有文档更新为私密凭据页——该路径若已有台账行 MUST 在该次写入中删除。删除发生在写入当次，与本次写入是否同时执行 `sync_fts_index` 无关；之后的回滚 MUST NOT 把该行写回（见「P04 合批 D2 Postflight 与全批逆序 Preimage 回滚」）。

#### Scenario: 写入成功后登记时效
- **WHEN** 文档通过全部门禁并成功落盘
- **THEN** 该路径的时效记录被写入（档位、最近核验日、有效期），状态为 fresh

#### Scenario: 写入终态文档时初始状态按共享映射登记
- **WHEN** 写入成功的文档 frontmatter 为 `status: retired`、`deprecated` 或 `placeholder`（或 `archived`、`superseded`）
- **THEN** 该路径的台账初始 `freshness_state` 为 `archived`（`superseded` 时为 `superseded`），不是 `fresh`
- **AND** 随后一次全量同步后该行保持同一终态，且该文档不进入 `knowledge_fts`

#### Scenario: 把已有文档更新为私密凭据页时删除其台账行
- **WHEN** 一篇已有台账行的文档经写入路径更新，更新后的 frontmatter 声明 `sensitivity: private_sensitive` 或 `contains_credentials: true`（分别以 `sync_fts=False` 与 `sync_fts=True` 写入）
- **THEN** 写入成功后该路径的台账行 MUST 不存在；`sync_fts=True` 时 `knowledge_fts` 也不含该文档，`sync_fts=False` 时随后的同步把它移出 `knowledge_fts`
- **AND** 同一根下其他文档的台账行不变

#### Scenario: 新建私密凭据页不登记台账行
- **WHEN** 经写入路径新建一篇 frontmatter 为私密凭据页的文档
- **THEN** 写入成功后该路径没有台账行；同步（`sync_fts=True` 或随后的同步）也不把它放进 `knowledge_fts`

### Requirement: 经验卡正文保真映射
归一化生成的经验卡正文 SHALL 忠实于草稿原意与格式结构，不得合成草稿中没有的事实性陈述或占位废话：

- 草稿按 H2 语义段完整映射至新版 v5 骨架（`可执行做法` / `避坑红线` / `关键事实与边界` / `证据指针`，并兼容映射旧版草稿小节名）；
- 草稿中的围栏代码块（遵循 CommonMark 同字符同长度闭合规则，保留围栏内连续空行、缩进与行尾空格）与 Markdown 表格 MUST 整块保留，不得剥离、不得按固定下标劈断列表、不得截断单行；
- 某小节没有真实内容时不合成「本次会话未记录具体的错误示范」或「后续在同类真实任务中复测验证」类机器占位套话；其中 `避坑红线` 无内容时可整节省略（写前校验同步放行）；
- `description` 与顶部「一句话结论」MUST 取草稿有信息量的陈述，不回显通用会话编号占位摘要；
- T5b 轻记卡规范化 MUST 产出不超过 20 行的三段式正文：原稿小标题下的要点全部保留、顺序不变，但 MUST NOT 把原稿 H3 小标题提升为额外标题行；对已经合规的 T5b 卡片再次规范化 MUST 逐字节幂等；T5 与 T5b 卡片均 MUST NOT 重复追加草稿已经写出的来源行。

#### Scenario: 四反引号代码块内嵌三反引号与标题不被错误切段
- **WHEN** 实战草稿在四反引号围栏内包含三反引号示例、`## 标题`、连续空行与行尾空格
- **THEN** 归一化后的 T5 页面完整保留整个外层代码块及内部所有空行与行尾空格，不把内部 `##` 拆成新小节

#### Scenario: 无避坑红线草稿省略该节并通过写前校验
- **WHEN** 草稿未记录避坑红线/异常小节
- **THEN** 归一化页面不含空心占位句子，且写前 Schema 校验对省略 `避坑红线` 的 v5 骨架予以通过

#### Scenario: 带 H3 小标题的 T5b 原稿规范化后合规且幂等
- **WHEN** 一份 11 行、带两个 H3 小标题的 `project-practice-lite` 原稿被规范化
- **THEN** 规范化后的正文通过写前校验、行数不超过 20，只少两行小标题，结论句与要点按原顺序都在，且再次规范化返回相同字节

#### Scenario: T5b 来源只保留一次
- **WHEN** 原稿的 `来源` 段已经写了来源
- **THEN** 规范化后的 `来源` 段不重复追加同一来源

### Requirement: 路由候选集发现
当门禁适用时，系统 SHALL 每次运行从挂载 Wiki 动态发现知识文档的路由候选集，不硬编码任何项目名：

- 可路由页面类型：`content_contract.page_types` 中，所属分区在 `partition_contract.partitions` 里可解析到根目录，且落点适配器登记了该类型正文映射器的页面类型；
- 候选项目：项目分区根目录下含 `实战笔记/` 的直接子目录（不含隐藏目录与归档目录）；每个候选带目录名、`project_id`（取自 `实战笔记/笔记索引.md` 的 frontmatter，缺失时为目录名）、别名与描述（同取自该索引页，可缺省）；
- 可路由页面类型或候选项目为空时候选集 MUST 如实为空，不得回退到内置类型或项目；
- 候选集 MUST NOT 依赖知识落点的允许写入前缀：那是配置而非合同，前缀与分区不符时写入仍 MUST 在 P04 显式失败；
- 门禁适用但 Schema 读不出来时 MUST 抛出 `WikiGateError`（运行因此在该节点失败），MUST NOT 当作候选集为空而计划零篇知识文档。

#### Scenario: 合同没有可映射的页面类型
- **WHEN** 挂载 Wiki 的合同没有声明落点适配器能映射的页面类型
- **THEN** 可路由页面类型为空

#### Scenario: 合同读不出来时报告错误
- **WHEN** 门禁适用，但 `.wiki-schema.md` 缺少机器块 `content_contract`
- **THEN** 发现候选集抛出 `WikiGateError` 并指明缺失的机器块，不返回空候选集

#### Scenario: 页面类型的分区无法解析
- **WHEN** 某可映射页面类型声明的分区在分区合同里不存在
- **THEN** 该页面类型不进入候选集

#### Scenario: 允许写入前缀不影响候选集
- **WHEN** 知识落点的允许写入前缀不包含某可映射页面类型所属的分区
- **THEN** 该页面类型仍在候选集内，写入时的前缀不符由写入门禁拒绝

#### Scenario: 项目目录即候选
- **WHEN** 项目分区下某目录含 `实战笔记/`，且其笔记索引声明了 `project_id` 与别名
- **THEN** 该目录成为候选项目，标识包括目录名、`project_id` 与别名

#### Scenario: 不含实战笔记的目录不是候选
- **WHEN** 项目分区下某目录没有 `实战笔记/`
- **THEN** 它不进入候选项目

#### Scenario: 候选随挂载 Wiki 变化
- **WHEN** 项目分区下新增一个含 `实战笔记/` 的目录并移除另一个
- **THEN** 候选项目随之变化，无需改动代码或配置

### Requirement: 知识文档路由声明校验
当门禁适用时，系统 SHALL 在归一化之前对每项 `knowledge_doc` 计划做确定性的路由校验，得出唯一的路由结论（写入或不写入），并给出可留痕的依据：路由来源、页面类型、项目、原因码、模型声明与证据命中。

路由声明是计划项上的 `wiki_route`，含页面类型、项目与理由。校验规则按序为：

- 草稿在其目标路径上已通过写前校验时以路径为准：页面类型不属于可路由页面类型 MUST 判为不写入（`page_type_not_routable`）；不带声明时只有允许证据判定的计划才按路径写入，否则 MUST 判为不写入（`declaration_missing`）；带声明时声明项目 MUST 等于路径所示项目（否则 `path_mismatch`），且同样 MUST 通过下文的冲突校验；
- 可路由页面类型或候选项目为空 MUST 判为不写入（`no_routable_target`）；
- 计划带路由声明时：
  - 声明项目为空 MUST 判为不写入（`declared_none`），并保留模型给出的理由；
  - 页面类型不在可路由页面类型内，或项目不能唯一匹配一个候选（按目录名、`project_id` 或别名精确匹配，忽略大小写）MUST 判为不写入（`declaration_invalid`），不得纠正到最接近的候选；
  - 声明项目与工作区证据冲突 MUST 判为不写入（`workspace_mismatch`）；与内容证据冲突 MUST 判为不写入（`content_mismatch`）；
  - 其余判为写入，页面类型与项目取自声明，路由来源为 `declared`；
- 计划不带路由声明时：零配置演练执行器的计划沿用证据判定（工作区证据优先于内容证据，取项目标识匹配最长的候选），有命中判为写入且路由来源为 `evidence`，无命中时按兜底项目配置处理，仍未命中判为不写入（`no_evidence`）；其他执行器的计划 MUST 判为不写入（`declaration_missing`）。

证据口径与冲突的定义：

- 工作区证据：来源会话工作区路径的某一段等于候选项目的目录名或 `project_id`，或该段包含项目标识（`project_id`、目录名、目录名开头的连续 ASCII 词；ASCII 标识必须落在字母数字边界上）；
- 内容证据：项目标识出现在草稿全文（项目提示、原路径、标题、摘要、正文）中；
- 长度小于 3 的片段与通用词（如 core、web、service）MUST NOT 作为证据；
- 工作区命中非空且不含声明项目即为冲突；工作区命中为空而内容命中非空且不含声明项目即为冲突；证据为空不算冲突，命中包含声明项目不算冲突；
- 声明「无归属」不参与冲突判定。

#### Scenario: 声明与证据一致
- **WHEN** 模型声明项目 alpha，来源会话工作区命中 alpha
- **THEN** 路由结论为写入，页面类型与项目取自声明，路由来源为 `declared`

#### Scenario: 已合规卡同样接受冲突校验
- **WHEN** 模型声明项目 alpha，草稿是 alpha 路径下已通过写前校验的 T5 卡，而来源会话工作区命中项目 beta
- **THEN** 路由结论为不写入，原因码为 `workspace_mismatch`

#### Scenario: 模型执行器的合规卡缺声明
- **WHEN** `api` 执行器的知识文档计划没有路由声明，但草稿在其目标路径上已通过写前校验
- **THEN** 路由结论为不写入，原因码为 `declaration_missing`；摆放位置不能代替声明

#### Scenario: 证据为空不构成冲突
- **WHEN** 模型声明项目 alpha，而工作区与草稿全文都没有任何候选项目的标识
- **THEN** 路由结论为写入，项目为 alpha

#### Scenario: 多个命中包含声明项目
- **WHEN** 模型声明项目 alpha，而草稿全文同时命中 alpha 与 beta
- **THEN** 不构成冲突，路由结论为写入

#### Scenario: 显式无归属
- **WHEN** 模型声明的项目为空并给出理由
- **THEN** 路由结论为不写入，原因码为 `declared_none`，理由被保留

#### Scenario: 项目不在候选集
- **WHEN** 模型声明的项目不能匹配任何候选
- **THEN** 路由结论为不写入，原因码为 `declaration_invalid`，不得改判到其他候选

#### Scenario: 页面类型不在候选集
- **WHEN** 模型声明的页面类型不是可路由页面类型
- **THEN** 路由结论为不写入，原因码为 `declaration_invalid`

#### Scenario: 与工作区证据冲突
- **WHEN** 模型声明项目 beta，而来源会话工作区命中项目 alpha
- **THEN** 路由结论为不写入，原因码为 `workspace_mismatch`

#### Scenario: 与内容证据冲突
- **WHEN** 模型声明项目 beta，工作区没有命中，而草稿全文只命中项目 alpha
- **THEN** 路由结论为不写入，原因码为 `content_mismatch`

#### Scenario: 无归属声明不参与冲突判定
- **WHEN** 模型声明无归属，而来源会话工作区命中项目 alpha
- **THEN** 路由结论为不写入，原因码为 `declared_none`

#### Scenario: 模型执行器的计划缺声明
- **WHEN** `api` 执行器的某项知识文档计划没有路由声明
- **THEN** 路由结论为不写入，原因码为 `declaration_missing`

#### Scenario: 演练执行器的计划走证据判定
- **WHEN** 零配置演练执行器的计划没有路由声明，来源会话工作区命中项目 alpha
- **THEN** 路由结论为写入，项目为 alpha，路由来源为 `evidence`

#### Scenario: 候选集为空
- **WHEN** 挂载 Wiki 没有可路由页面类型或没有候选项目
- **THEN** 不论声明如何，路由结论均为不写入，原因码为 `no_routable_target`

### Requirement: 写后钩子的中性配置名与遗留别名
`knowledge_sink` MUST 提供中性配置名 `postflight_hook_script`（环境变量 `FLYWHEEL_POSTFLIGHT_HOOK_SCRIPT`），用于声明契约根目录写入后的索引/校验钩子，使非 Wiki 的 Schema 治理知识库不必沿用 Wiki 术语。遗留配置名 `wiki_d2_postflight_script`（环境变量 `FLYWHEEL_WIKI_D2_POSTFLIGHT`）MUST 保持完全兼容。

系统 MUST 以「有效写后钩子」为唯一读取口径：取 `postflight_hook_script` 去除首尾空白后的值，为空时取 `wiki_d2_postflight_script` 去除首尾空白后的值。两者同时配置时中性名优先；空白值 MUST 视同未配置。

写前基线采集（开启差分后检时）、写后执行、回滚后的索引重同步、以及「要求脚本但未配置」的失败判定 MUST 全部读取该有效值：任一个配置名都能驱动同一个钩子，行为与只配置遗留名时完全一致。有效值为空且 `wiki_gate_require_scripts` 为真时，写后检查 MUST 仍以脚本缺失判定失败并回滚（错误码 `D2_SCRIPT_MISSING`）。

#### Scenario: 中性名优先
- **WHEN** `postflight_hook_script` 与 `wiki_d2_postflight_script` 同时配置了不同脚本
- **THEN** 有效写后钩子为 `postflight_hook_script` 的值

#### Scenario: 回落到遗留名
- **WHEN** 只配置了 `wiki_d2_postflight_script`
- **THEN** 有效写后钩子为该遗留值，写前基线采集与写后检查照常运行

#### Scenario: 环境变量配置中性名
- **WHEN** 设置 `FLYWHEEL_POSTFLIGHT_HOOK_SCRIPT` 而未在 `flywheel.yaml` 中配置任一名字
- **THEN** 加载后的 `postflight_hook_script` 为该环境变量的值，有效写后钩子取该值

#### Scenario: 两个名字都为空时失败关闭
- **WHEN** 契约根目录的写入需要写后钩子（`wiki_gate_require_scripts` 为真）而两个配置名都为空
- **THEN** 写后检查以 `D2_SCRIPT_MISSING` 失败并回滚本次写入

### Requirement: 项目实战卡与项目笔记索引原子登记

当 Schema 治理的项目实战卡 `project-practice-note` 或 `project-practice-lite` 写入成功时，系统 SHALL 在同一受控事务中确保对应项目的 `实战笔记/笔记索引.md` 含该卡片的精确链接条目。
主卡或索引任一步失败时 MUST 恢复两者写前字节，且不得把只完成一半的状态报告为成功。

索引条目 MUST 包含卡片日期、卡片类型和完整 Wiki 相对链接。系统 MUST 在写入前重新读取索引当前内容；
同一张卡片已有指向其路径的链接时 MUST 视为已登记，不新增重复条目。不同卡片并发登记同一索引时 MUST
串行完成读改写并保留所有不同条目。

项目索引缺失、索引类型不是 `project-practice-index`、路径逃出知识库根或索引写后校验失败时，
系统 MUST 抛出 `KnowledgeWriteError` / `WikiGateError`，且主卡不得落盘。

D2 写后钩子的 `--write-set` MUST 同时包含主卡与项目索引。成功、失败和回滚证据 MUST 记录索引目标、
新增条目、写前后 SHA-256、最终状态及回滚状态。

#### Scenario: 重卡原子登记

- **WHEN** 重卡与其项目笔记索引均通过写前校验且索引还没有该卡链接
- **THEN** 主卡写入，索引增加且只增加一条精确链接，回执状态为 `update`

#### Scenario: 轻记卡原子登记

- **WHEN** `project-practice-lite` 写入带有项目笔记索引的项目
- **THEN** 索引条目类型标为轻记卡，并与主卡在同一事务中通过或回滚

#### Scenario: 重复执行不重复登记

- **WHEN** 同一卡片内容再次执行且索引已有指向其路径的链接
- **THEN** 索引字节不变，回执状态为 `already_present`

#### Scenario: 并发共享索引

- **WHEN** 两张不同卡片同时写入同一项目
- **THEN** 索引锁使两次读改写串行，最终索引同时包含两条链接且各仅一次

#### Scenario: 索引在审批后消失

- **WHEN** P03 后项目索引被删除或移走，P04 尝试写入该卡
- **THEN** P04 失败关闭，主卡不在磁盘上，会话恢复为 `pending`

#### Scenario: 后检失败双路径回滚

- **WHEN** 主卡与索引写入后 D2 返回阻断
- **THEN** 主卡恢复为缺席、索引恢复 preimage，证据记录两处回滚，P04 为 `FAILED`

### Requirement: Schema 四域路由解析与领域页路由校验
当挂载 Wiki 启用门禁且 `.wiki-schema.md` 声明了 `content_contract.deposit_routing` 时，系统 SHALL 动态解析各领域的触发口径、目标分区路径模板与允许页面类型，并在路由候选发现时扫描候选项目对应子目录下的既有页面基名作为只读 `domain_inventory`（排除隐藏文件、归档目录，以及 frontmatter 显式声明的 `type` 不属于该领域允许 `page_types` 的非领域索引页，如 `project-config-index` 与 `project-knowledge-index`）。

系统 SHALL 对声明为项目领域页面类型（如 `project-algorithm`、`project-architecture`、`project-config`）的 `knowledge_doc` 计划项执行确定性路由与写前校验：
- 必须通过与经验卡同等的候选项目精确匹配与工作区/内容冲突校验；
- 目标相对路径必须落在该已验证项目对应领域的合法子目录下，并匹配 `.wiki-schema.md` 中声明的分区与 `path_pattern`；当目标路径的项目段使用该已验证项目的 `project_id` 或在候选集中唯一指向该项目的别名时，系统 MUST 将目标路径规范化为该项目的真实目录名路径，再执行既有页面读取、增量合并与写前校验；当路径项目段指向其他项目、未知项目或存在跨项目歧义别名时，MUST 拒绝路由（`domain_path_mismatch`），不得猜测或跨项目改判；
- 动作为 `update` 时目标文件必须已存在，且增量合并后必须保留原文件既有章节并在写前去除完全重复的内容（无新增实质内容时丢弃并留痕 `UPDATE_NO_NEW_CONTENT`）；增量预检所依据的小节模板 MUST 与写阶段合并取同一来源——目标页自身遵循的模板（由目标页 `type` 与 `knowledge_kind` 在领域模板中选定），MUST NOT 取领域内全部模板小节的并集；目标页无法确定模板时 MUST 拒绝路由（`increment_invalid`），不得回退并集或猜测；
- 动作为 `create` 而目标文件已存在时，MUST 不得静默覆写原文件（应改标或拒绝并留痕）。

#### Scenario: 领域目录中的索引页不进入 domain_inventory 且直接更新仍被拒收
- **WHEN** 候选项目 alpha 的配置目录同时存在 `database.md`（`type: project-config`）与 `配置索引.md`（`type: project-config-index`）
- **THEN** 路由候选发现得到的 `domain_inventory` 仅包含 `database`、不包含 `配置索引`
- **AND** 若计划仍直接以 `project-config` 路由更新 `配置索引.md`，路由校验 MUST 返回 `update_target_type_mismatch` 拒绝写入

#### Scenario: 已有表结构页按增量更新通过校验
- **WHEN** 计划项声明路由至项目 alpha 的数据库结构页 `orders.md` 且 `action="update"`，原文件已存在且本次新增 1 个已证字段与 1 条坑
- **THEN** 路由校验与写前门禁通过，落盘后原文件已有字段完整保留且新字段已增量写入，并通过原子回读与 D2 后检

#### Scenario: 重复的增量内容被丢弃留痕
- **WHEN** 计划项对已有表结构页执行 `action="update"`，但其待补充条目均已存在于原文件中
- **THEN** 系统不修改磁盘文件，并记录 `UPDATE_NO_NEW_CONTENT`

#### Scenario: 领域页路径使用已验证项目的 project_id 或唯一别名时规范化落点
- **WHEN** 候选项目目录名为 `alpha-orders`、`project_id` 为 `alpha`，模型在 `wiki_route.project` 声明 `alpha` 且将 `relative_path` 写为 `{项目根}/alpha/数据库结构/orders.md`
- **THEN** 路由校验将其规范化为 `{项目根}/alpha-orders/数据库结构/orders.md`，读取该规范路径上的既有文件并完成校验与落点返回

#### Scenario: 领域页路径指向其他项目、未知段或歧义别名时仍被拒绝
- **WHEN** 模型声明项目 `alpha`，但 `relative_path` 的项目段为另一项目的标识、不存在的项目名或被多个候选项目共用的别名
- **THEN** 路由校验 MUST 拒绝该项（`domain_path_mismatch`），不得改写为目标项目目录

#### Scenario: 增量只属于目标页兄弟模板的小节时在路由阶段即被拒绝
- **WHEN** 领域 `业务算法` 同时声明算法页与口径页两个模板，目标页是一张 `knowledge_kind: algorithm` 的算法页，增量只含口径页模板独有的小节
- **THEN** 路由校验 MUST 拒绝该项（`increment_invalid`）并指明该小节，不修改磁盘文件；写阶段对同一增量给出同样的拒绝，P03 与 P04 判定一致

#### Scenario: 增量属于目标页自身模板的小节时通过路由预检
- **WHEN** 同一算法页收到属于算法页模板小节的增量
- **THEN** 路由校验通过并返回 `incremental=True`，路由阶段不修改磁盘文件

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

### Requirement: 非项目正式页与挂载 Wiki 根索引原子登记
当 Schema 治理的挂载 Wiki 在 `core_contract.core_files` 中存在根分类索引（`type: index`），且 P04 写入的是 `formal_active` 范围内非项目分区（不在 `partition_contract.families.project` 内）且状态属于该页面类型 `indexable_status` 的正式页面（如 `incident` 事故卡）时，系统 SHALL 在同一受控补偿事务中确保该根索引正文包含指向该页面的路径限定 WikiLink（`- [[<相对路径去后缀>|<文件名>]]`）：

- P03 路由规划阶段 MUST 预计算该根索引副作用（`kind="wiki_index_entry"`）并记录在计划项 `side_effects` 中，同时计入单批物理写入路径上限；
- P04 写入前 MUST 核验该根索引副作用在已批准写入范围内，并通过跨进程文件锁串行执行读改写；同一页面已有路径限定链接时 MUST 视为已登记（`already_present`），不得重复插入；
- 写入成功时 MUST 将主文档与根索引一并传入 D2 后检的 `--write-set`；主文档写入、回读校验、topic lint 或 D2 后检任一步失败时，系统 MUST 将主文档与根索引同时回滚至写前字节（preimage），再执行回滚后索引重同步；
- 挂载 Wiki 不存在根 `type: index` 文件时，系统 MUST 视为无需根索引登记，保持既有写入行为不变；
- 直接以 `knowledge_doc` 指向根索引文件的写入 MUST 继续被前缀白名单与核心文件门禁（`CORE_FILE_BLOCKED`）阻断。

#### Scenario: 事故卡写入时原子登记到根索引并一并送入 D2 后检
- **WHEN** 挂载 Wiki 存在根 `type: index` 文件，且 P03 规划的两张事故卡经人工审批进入 P04
- **THEN** P03 为每张事故卡预览 `wiki_index_entry` 副作用；P04 串行向根索引对应分区追加两条路径限定 WikiLink，并将卡片与根索引路径一并传入 D2 后检；重复规划已登记卡片时返回 `already_present`

#### Scenario: D2 后检阻断时主文档与根索引双路径回滚
- **WHEN** 事故卡与根索引写入后 D2 后检返回阻断
- **THEN** 新建事故卡被删除且根索引恢复至精确写前字节，批次回退为 `FAILED`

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

### Requirement: 差分后检的写前基线
`knowledge_sink` MUST 提供开关 `postflight_baseline`（默认假，环境变量 `FLYWHEEL_POSTFLIGHT_BASELINE`）。为假时写后钩子的调用方式与判定 MUST 与未引入该开关前完全一致。

为真且门禁适用时，系统 MUST 在本次文档事务的第一笔原子写入之前，以同一个有效写后钩子执行一次只读的写前采集：追加参数 `--phase pre`，不传 `--write-set` 与 `--baseline`。采集结果 MUST 以退出码 0 且含 `issues` 列表的 JSON 为准，并落盘到门禁证据目录（文件名以 `d2-pre-` 开头）；该文件路径即为本次写入的基线。

写后调用 MUST 追加 `--baseline <基线路径>`。写后钩子以退出码 0 结束而诊断 `status` 为 `WARN` 时，系统 MUST 把它视为通过，并在门禁结果的 `warnings` 中如实记录放行原因（含 `fail_reason`、存量 error 条数与问题码），证据中的 `postflight` MUST 记录 `baseline` 路径与完整诊断。

写前采集失败（非 0 退出、超时、无法启动，或输出不含 `issues` 列表）时，系统 MUST NOT 猜测或复用其他基线：记一条说明原因的门禁 warning，并以不带 `--baseline` 的写后调用回退到严格的全库判定。

#### Scenario: 开关关闭时契约不变
- **WHEN** `postflight_baseline` 为假
- **THEN** 写后钩子只在写后被调用一次，参数不含 `--phase` 与 `--baseline`

#### Scenario: 写前采集并作为写后基线
- **WHEN** `postflight_baseline` 为真且写前采集成功
- **THEN** 钩子先以 `--phase pre` 被调用一次，其 `--json-out` 文件路径原样作为写后调用的 `--baseline`，证据 `postflight.baseline` 记录该路径

#### Scenario: 存量债放行并上浮 warning
- **WHEN** 写后钩子退出码为 0 且诊断 `status` 为 `WARN`（仅存量债）
- **THEN** 文档保留、`verified` 为真，门禁 `warnings` 含说明存量条数与问题码的条目

#### Scenario: 写前采集失败回退严格判定
- **WHEN** 写前采集以非 0 结束或未输出 `issues` 列表
- **THEN** 系统记录「写前基线不可用」warning，写后调用不带 `--baseline`，判定与开关关闭时一致

#### Scenario: 环境变量打开开关
- **WHEN** 设置 `FLYWHEEL_POSTFLIGHT_BASELINE=1` 加载配置
- **THEN** `postflight_baseline` 为真；设为 `0` 时为假

### Requirement: 多模板领域页通过 wiki_route 声明 knowledge_kind

系统 SHALL 允许 P03 在多模板项目领域页的 `wiki_route` 中显式声明 `knowledge_kind`，无需在无 frontmatter 正文中补写 YAML 头即可完成模板匹配。

- `_declared_route` MUST 解析可选 `wiki_route.knowledge_kind`；未声明时不得新增空键以保持既有声明结构。
- 多模板领域缺失 `knowledge_kind` 时，路由结果 MUST 返回原因码 `template_kind_missing` 并附带可读提示。
- 若正文 frontmatter 与 `wiki_route.knowledge_kind` 同时存在且互相冲突，路由 MUST 拒绝该写入项。

#### Scenario: 无 frontmatter 新建多模板领域页通过 wiki_route.knowledge_kind 路由成功
- **WHEN** P03 针对多模板领域提交无 frontmatter 的 `create` 草稿并在 `wiki_route` 中声明合法 `knowledge_kind`
- **THEN** 路由选中对应模板并生成合规页面，不再报缺失类型错误

#### Scenario: 多模板领域缺失 knowledge_kind 返回明确原因码
- **WHEN** P03 针对多模板领域提交既无 `wiki_route.knowledge_kind` 又无正文 frontmatter `knowledge_kind` 的草稿
- **THEN** 路由拒绝该草稿，原因码为 `template_kind_missing`

### Requirement: P04 合批 D2 Postflight 与全批逆序 Preimage 回滚

系统 SHALL 支持在 P04 多文档写入批次中以 1 次批前 preflight 与 1 次批末合批 postflight 替代逐文档 O(2N) 验收，并在任何验收失败时按逆序完整回滚本批所有文档与共享索引。

- `KnowledgeSinkConfig` MUST 提供 `batch_postflight: bool = True` 配置项并同步写入 `flywheel.yaml.example`。
- 启用 `batch_postflight` 且本批实际写入多篇 `knowledge_doc` 时，P04 MUST 仅在批前调用 1 次 `run_preflight()`、批末对合并后的 `write_set` 调用 1 次 `run_postflight()`；每篇文档写入时仍 MUST 独立执行隐私门禁、写前 schema 校验、原子写入、回读校验与 `topic_lint`。
- 当合批 `run_postflight()` 失败或批内出现未验证异常时，系统 MUST 按逆序恢复本批每篇文档及受影响索引文件的 preimage 字节，并调用 `resync_after_rollback()`。
- 回滚一个新建文档（`preimage_bytes` 为空、文档被删除，回滚结果 `document.state == "deleted_new_file"`）时，系统 MUST 同时删除该路径在 `knowledge_card_metrics` 中的台账行，并在该条回滚结果中记录 `freshness_ledger`（`deleted` / `kept` / `error`）；回滚已有文档（恢复 preimage）或删除失败（`rollback_failed`）时 MUST NOT 删除台账行——写入时因该文档变为私密凭据页而已被删除的行除外：回滚只恢复文件字节，MUST NOT 把该行写回；台账清理出错 MUST NOT 覆盖或中断回滚结果本身，仅在 `freshness_ledger` 记为 `error`。

#### Scenario: 多文档批次仅触发一次 preflight 与一次合批 postflight
- **WHEN** `batch_postflight=True` 且 P04 批准写入 3 篇知识文档（含共享笔记索引更新）
- **THEN** `run_preflight` 与 `run_postflight` 各仅调用 1 次，合批 postflight 路径集合包含全部 3 篇文档与索引文件，且落盘文件均为 LF 换行

#### Scenario: 合批 postflight 失败时逆序回滚全部文档与连续修改的共享索引
- **WHEN** 同一批更新 1 篇已有文档并新建 2 篇同项目实战笔记（连续两次追加同一 `笔记索引.md`），随后合批 postflight 返回阻断失败
- **THEN** 2 篇新建文档被删除，已有文档与共享 `笔记索引.md` 均逐字节恢复到批前 preimage，`resync_after_rollback` 被调用，批次终态为 `FAILED`

#### Scenario: 回滚新建文档时同步清理其台账行
- **WHEN** 批内新建的文档已登记台账行，随后批末合批 postflight 失败触发回滚（或直接调用 `rollback_deferred_writes`）
- **THEN** 新建文档被删除，其路径在 `knowledge_card_metrics` 中的行 MUST 不再存在，该回滚条目记录 `freshness_ledger.state == "deleted"`
- **AND** 同一批中被更新（恢复 preimage）的已有文档的台账行 MUST 保留

#### Scenario: 回滚把写入时变为私密页的已有文档恢复为 preimage 时不恢复台账行
- **WHEN** 一篇已有台账行的文档在批内被更新为私密凭据页（写入当次已删除其台账行），随后回滚把该文档恢复为批前 preimage（`sync_fts=False`）
- **THEN** 文件字节逐字节恢复为 preimage，该路径的台账行 MUST NOT 被回滚写回
- **AND** 下一次全量或增量同步按恢复后的文件内容重新登记（带 freshness 日期字段的页面重新得到 `fresh` 行）

### Requirement: Wiki 写门禁校验与扫描的扫描计数及目录缺失报错

Wiki 写门禁中会给出「通过 / 无问题」结论的校验、合并、构建与去重检查 SHALL 按 `repository-gate` 的集中阳性对照注册表登记必坏样本；会扫描目录或索引的检查在目标目录缺失时 MUST 显式报错，MUST NOT 返回干净或空结果。

- 项目实战卡扫描（`scan_project_practice_cards`）在目标项目目录不存在时 MUST 抛出 `WikiGateError`，不得返回空列表被读作「无重复实战卡」；
- 该扫描 MUST 支持回填扫描统计（实际项目目录、已扫描 Markdown 文件数、返回的卡片数），路由去重结论的 `evidence` MUST 记录 `practice_scan`（`project_dir`、`root`、`scanned_files`、`scanned_cards`）；
- validator、领域页校验、T5 适配、写后后检与去重 / 合并 / 构建检查器的每个问题码 MUST 在集中注册表中有对应的必坏样本，有干净样本的检查器同时登记干净样本；
- 门禁的 `normalize_planned_document` MUST 在返回规范化结果前再次校验：规范化后仍不合规的页面 MUST 返回 `None`（不交给审批），并在集中注册表中有必坏样本（映射器持续产出不合规页面 → 返回 `None`）与干净样本（真实映射器产出的落点通过校验）。

#### Scenario: 项目目录缺失时实践卡扫描报错

- **WHEN** 对不存在的项目目录调用 `scan_project_practice_cards`
- **THEN** 抛出 `WikiGateError`，不返回空列表

#### Scenario: 实践卡扫描回填并记录实际扫描数

- **WHEN** 路由去重对某项目执行实战卡扫描，目录内存在 2 篇笔记 Markdown 文件且其中 1 篇为有效实践卡
- **THEN** 扫描统计为 `scanned_files: 2`、`scanned_cards: 1` 并记录实际项目目录路径，路由证据 `practice_scan` 含项目目录名、扫描根路径与两个计数

#### Scenario: 每个 Wiki 校验问题码都有必坏样本

- **WHEN** 阳性对照自检运行
- **THEN** validator 与领域页校验源码中的每个 issue code、postflight 的每个问题码以及去重 / 合并 / 构建检查器都至少被其必坏样本命中 1 次

#### Scenario: 规范化后仍不合规的页面不返回落点

- **WHEN** 文档映射器产出的页面在规范化后仍不满足契约校验
- **THEN** `WikiGate.normalize_planned_document` 返回 `None`，注册表的必坏样本被拦截、干净样本返回通过校验的落点

