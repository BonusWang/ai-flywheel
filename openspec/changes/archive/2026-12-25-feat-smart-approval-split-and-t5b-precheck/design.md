# Design: 智能审批分层放行、同批常规与敏感分流及 T5b 自动升格写前预检

## Architecture & Invariants

- **P00–P07 副作用契约零破坏**：P03 的 T5b 自动升格、类型同步与 `validate_document` 预检全部为纯内存/只读校验，不触碰知识库、规则表、错题观察池或 Skill 目录；P04 仍为唯一受控写入阶段；P05 仍按既有契约结算准入会话。
- **默认安全向后兼容**：新增的 3 个 `WorkflowConfig` 开关（`smart_auto_approve_incidents`、`smart_auto_approve_project_config`、`split_routine_and_sensitive`）全部默认为 `False`，同步写入 `flywheel.yaml.example`，保证现有配置与全部测试无需改动即可维持既有严格行为。
- **单一事实源（SSOT）**：敏感度判定集中在 `models.is_sensitive_write(write, *, allow_auto_incidents=False, allow_auto_project_config=False)`，并在 P03 规范化 `requires_approval` / `approval_reason` 后驱动审批门、控制台、飞书审批卡片与 Webhook，杜绝跨层漂移。
- **零表结构与零路由膨胀**：不修改 SQLite DDL（`docs/schema.sql` 不变），不新增 HTTP 路由或 MCP 工具；复用既有 `GET /api/site/automations` 与 `PUT /api/site/automations/schedule`。

## Key Technical Decisions

### 1. T5b 超 20 行自动升格为 T5 重卡（`t5_adapter.py` + P03 类型同步）

- **决策**：在 `plugins/wiki_schema/t5_adapter.py::normalize_planned_document` 中，当 `route.page_type == "project-practice-lite"` 时先渲染 `_practice_lite_body`，并复用 `validator.py::_body_lines`（去首尾空行）以与 `validate_document` 完全一致的口径判断 `len(_body_lines(body)) > T5B_MAX_BODY_LINES`；若超过 20 行，自动改用 `_practice_card_body` 渲染 T5 新版 v5 正文并将 frontmatter `type` 置为 `project-practice-note`（且不修改入参 `route` 对象）。P03 在归一化返回 `(new_rel, new_md)` 后读取 frontmatter `type`，若与 `decision.page_type` 不同则在 `plan_practice_index_registration` 与 `apply_route_decision` 之前同步 `decision.page_type`（及声明中的 `page_type`）。
- **备选方案与取舍**：
  - 方案 A（硬截断至 20 行）：会截断代码块、表格或证据指针，违背「经验卡正文保真映射」与原子性要求，放弃。
  - 方案 B（超长直接丢弃）：会无端丢失本来内容充实的实战经验卡，放弃。
  - 方案 C（自动升格 T5 + P03 同步类型）：既不牺牲正文完整性，又保证 `validate_document` 与项目笔记索引（重卡条目）一次通过。

### 2. P03 归一化后的静态 `validate_document` 写前预检

- **决策**：P03 在完成归一化与类型同步后，立刻调用只读 `wiki_gate.validate_document(new_rel, new_md)`；若 `not precheck.ok`，将该项移出 `planned_writes` 并记入 `unrouted_docs`（`reason_code="pre_write_validation_failed"` 及精确问题码/消息），进入既有的 `planned_doc_unrouted` 审计路径。
- **备选方案与取舍**：
  - 方案 A（留到 P04 写前门禁拦截）：P04 一旦抛 `WikiGateError` 会按 fail-run 契约让同批全部文档与会话失败回退，且让用户先审了一份根本写不进去的卡片，放弃。
  - 方案 B（P03 静态预检 + P04 写前二次复核）：P03 提前剔除不可写草稿，P04 继续保留完整写前/写后门禁作为最终防线，兼顾稳定性与纵深防御。

### 3. `smart` 模式可配置豁免与双源私密硬护栏

- **决策**：`models.is_sensitive_write` 新增默认 `False` 的关键字参数 `allow_auto_incidents` 与 `allow_auto_project_config`；`skill_improvement`、`SENSITIVE_ACTIONS`（`delete`、`overwrite_core`）及 `declares_private_page(content_preview)` 永远返回 `True`。P03 在规范化 `requires_approval` 时，对 `project-config` 同时检查草稿与磁盘既有页（`wiki_gate.read_domain_page`）的 `declares_private_page`，只有两者均非私密且非破坏性写入时才按 `smart_auto_approve_project_config` 清除 `requires_approval`。`PipelineContext.needs_manual_approval` 与飞书/Webhook 通道同步使用同一事实源。
- **备选方案与取舍**：
  - 方案 A（仅检查草稿 frontmatter）：对 `action="update"` 的增量片段（通常不带完整 frontmatter）会漏判磁盘上原本标记 `sensitivity: private_sensitive` 或 `contains_credentials: true` 的既有配置页，存在安全漏洞，放弃。
  - 方案 B（草稿 + 磁盘既有页双源检查）：堵死增量更新绕过私密护栏的路径，同时允许非涉密普通配置页按配置自动放行。

### 4. 同批常规与敏感情项分流执行（主批 `PASS` + `approval_split` 后续运行）

- **决策**：在 `WorkflowOrchestrator.start_run` 完成 P03 后，当 `init_approval_mode == "smart"` 且 `split_routine_and_sensitive == True` 时，用 `is_sensitive_write` 拆分 `routine_writes` 与 `sensitive_writes`。若两者均非空且 `len(routine_writes) <= high_write_count_threshold`，主运行仅保留 `routine_writes`，记 `approval_split_routine_pass` 审计并正常走完 P04–P07。仅在主运行达到 `RunStatus.PASS`（锁已释放、会话与错题/分歧已落库结算）后，再由 `_spawn_sensitive_followup_run` 申请锁创建子运行（`trigger="approval_split"`、`admitted_sessions=[]`、P00–P03 为 `PASS`、P02 错题/分歧候选清空防重入、P03 载荷记录 `parent_run_id`），进入 `handle_approval_gate` 挂起等待人工审批，并在主运行追加 `approval_split_followup_created` 审计。
- **备选方案与取舍**：
  - 方案 A（在单次运行内实现“部分已落盘 + 部分待审批”状态）：破坏 P00–P07 固定 8 节点终态与单次独占锁语义，取消与崩溃恢复语义难以自洽，放弃。
  - 方案 B（主批完整闭环 + 独立 `approval_split` 子运行）：完全复用既有原子认领、决策卡、飞书交互卡片与恢复巡检；子运行 `admitted_sessions=[]` 保证拒绝子运行时不会误把主运行已结算会话退回 `pending`。

### 5. 复用自动化调度 API 与控制台设置面板

- **决策**：在 `core/automation.py::get_snapshot()` 的 `policy` 对象增加 4 个字段，在 `routes/automations.py::AutomationScheduleBody` 与 `PUT /api/site/automations/schedule` 接收并校验（`high_write_count_threshold >= 1`）后透传 `rt.update_runtime_config({"workflow": wf_patch})` 热生效；前端 `labels.ts` 增加 `approval_split: '敏感情项分流'`，`AutomationsPage.tsx` 在 `smart` 模式下提供分层开关、1–32 阈值输入、当前策略摘要与硬护栏说明，通过一次 `PUT /api/site/automations/schedule` 联合保存。
- **备选方案与取舍**：
  - 方案 A（新增独立 `/api/site/approval-policy` 接口）：打破既有最小路由集不变量，且把审批模式与分层参数拆在两处保存，放弃。
  - 方案 B（复用 `/api/site/automations/schedule`）：零新增路由、与热重载调度配置共用一套持久化与校验路径。

## Real-Run Verification Plan

涉及 P03/P04 写入链路与自动化配置接口，合并后须在真实本地服务上完成以下 `real` 级验证再勾选 `tasks.md` 末项：

1. **服务与控制台热配置实测**：重启本地 `flywheel serve`，验证 `/health` 正常、`GET /api/site/automations` 的 `policy` 返回全部 4 个新字段；在控制台「自动化调度」页切换 `smart` 模式及分层开关/阈值，验证 `PUT /api/site/automations/schedule` 持久化到 `flywheel.yaml` 且刷新后回显一致。
2. **T5b 自动升格与写前预检实测**：在隔离沙箱或真实挂载 Wiki 环境下运行含超 20 行 T5b 草稿的批次，核验 P03 自动升格为 `project-practice-note`、索引副作用按重卡预览、`validate_document` 预检通过且 P04 与 D2 后检落盘成功（LF 行尾）。
3. **同批分流闭环实测**：在 `smart` + `split_routine_and_sensitive = True` 下运行同时包含常规笔记与 Skill/私密项的混合批次，核验主批次 `PASS` 落盘常规项并结算会话、自动派生 `trigger="approval_split"` 待审批子运行（仅含敏感情项），分别实测批准写入与取消不回退主批次会话。
