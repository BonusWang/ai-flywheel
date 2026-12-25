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
