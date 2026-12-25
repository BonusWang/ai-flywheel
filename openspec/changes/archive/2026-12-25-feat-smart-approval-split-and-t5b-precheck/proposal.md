# Proposal: 智能审批分层放行、同批常规与敏感分流及 T5b 自动升格写前预检

## Why

在真实沉淀批次运行与台账复核中，当前 P03–P04 写入与审批链路暴露出两类可复现的工程摩擦：

1. **T5b 轻记卡超长导致 P04 整批失败**：当规划器将知识文档声明为 `project-practice-lite`（T5b 轻记卡，正文硬上限 20 行）而实际草稿归一化后超过 20 行（例如实测批次中产出 26 行正文触发 `BODY_TOO_LONG`）时，P03 未自动升格为 T5 重卡，也未执行只读静态 `validate_document` 预检。缺陷延迟到 P04 写入门禁才暴露，触发 fail-run 契约使整批其它合规文档一并失败、已审查会话被迫回退重试。
2. **`smart` 模式审批粒度过粗且混合批次整批阻塞**：在 `approval_mode = "smart"` 下，非私密协作事故卡（`incident`）与非涉密项目配置页（`project-config`）缺乏可配置的自动放行开关；更关键的是，当同一批次同时包含常规笔记/规则与高敏感变更（如 Skill 新建/追加、私密页）时，整批都会挂起在审批门，常规知识沉淀与会话结算被迫等待人工确认重大项。

## What Changes

1. **T5b 超 20 行自动升格为 T5 重卡与索引类型同步**：在 `plugins/wiki_schema/t5_adapter.py::normalize_planned_document` 中，当 `project-practice-lite` 渲染后的正文行数（复用 `validator.py::_body_lines` 去除首尾空行后的口径）超过 `T5B_MAX_BODY_LINES`（20 行）时，自动升格为 `project-practice-note`（T5 新版 v5，80 行上限），重写 frontmatter `type: project-practice-note` 与 v5 正文；短于或等于 20 行时保持 T5b 不变。P03 在项目笔记索引副作用预览与路由结果回填前同步升格后的 `type`，确保索引按重卡准确登记。
2. **P03 静态写前门禁预检**：P03 在 `normalize_planned_document` 完成归一化与类型同步后，立即调用只读 `wiki_gate.validate_document(new_rel, new_md)`；校验未通过的草稿在审批前移出写入计划并记入 `unrouted_docs`（原因码 `pre_write_validation_failed`，附完整错误码与明细），避免不可写草稿进入审批卡或拖垮 P04。
3. **`smart` 审批分层豁免配置与不可绕过硬护栏**：
   - 在 `WorkflowConfig`（同步 `flywheel.yaml.example`）新增 3 个默认关闭的配置项：`smart_auto_approve_incidents: bool = False`、`smart_auto_approve_project_config: bool = False`、`split_routine_and_sensitive: bool = False`，确保既有默认行为与安全边界 100% 向后兼容；
   - 扩展唯一事实源 `models.is_sensitive_write(..., allow_auto_incidents=False, allow_auto_project_config=False)` 与 `PipelineContext.needs_manual_approval(...)`，并保持 P03 规范化、审批门、控制台、飞书卡片与 Webhook 判定完全一致；
   - 不可豁免硬护栏：`skill_improvement`（新建/追加）、`delete`/`overwrite_core` 破坏性动作、以及草稿或磁盘既有文件声明 `sensitivity: private_sensitive` 或 `contains_credentials: true` 的私密/凭据页，无论开关如何配置都始终强制人工审批。
4. **同批常规与敏感情项分流执行**：当 `approval_mode == "smart"` 且 `split_routine_and_sensitive = True`，混合批次同时包含常规项与敏感情项且常规项数不超过 `high_write_count_threshold` 时，主运行仅保留常规项并自动放行完成 P04–P07（记 `approval_split_routine_pass` 审计并正常结算会话）；仅在主运行终态为 `PASS` 后，派生一条仅含敏感情项的后续运行（`trigger="approval_split"`、`admitted_sessions=[]`、P00–P03 为 `PASS` 且 P02 候选为空以免重复写错题/分歧、P03 载荷记录 `parent_run_id`）挂起等待人工审批（主运行记 `approval_split_followup_created` 审计）。批准子运行仅写入敏感情项；拒绝子运行终态为 `CANCELLED` 且不回退主运行已结算会话。
5. **自动化调度 API 与控制台 UI 联动**：复用既有 `GET /api/site/automations`（在 `policy` 中透出 `high_write_count_threshold`、`smart_auto_approve_incidents`、`smart_auto_approve_project_config`、`split_routine_and_sensitive`）与 `PUT /api/site/automations/schedule`（接收并校验上述 4 个可选字段，不新增路由）；前端在 `TRIGGER_LABELS` 新增 `approval_split: '敏感情项分流'`，在 `AutomationsPage` 的 `smart` 模式下提供分层开关、条数阈值输入、策略摘要与硬护栏提示。

## Capabilities

### Modified Capabilities
- `workflow-orchestration`: 可配置 `smart` 审批分层豁免与私密/凭据硬护栏、同批常规与敏感情项分流执行（`trigger="approval_split"` 后续运行）、P03 归一化后的静态 `validate_document` 写前预检。
- `knowledge-write-gate`: T5b（`project-practice-lite`）正文超 20 行时在 P03 归一化阶段自动升格为 T5（`project-practice-note`）并同步 frontmatter 与项目笔记索引登记；项目配置页与事故卡在保持默认强制审批的前提下支持显式配置豁免（私密/凭据硬护栏永不豁免）。

## Impact

- 后端配置与模型：`backend/ai_flywheel/config.py`、`flywheel.yaml.example`、`backend/ai_flywheel/models.py`
- Wiki 归一化插件：`backend/ai_flywheel/plugins/wiki_schema/t5_adapter.py`
- 流水线与审批通道：`backend/ai_flywheel/core/pipeline/{context,coordinator,stage_pre_approval,helpers}.py`、`backend/ai_flywheel/plugins/feishu/{card,channel}.py`、`backend/ai_flywheel/adapters/channels/webhook.py`
- 自动化调度与路由：`backend/ai_flywheel/core/automation.py`、`backend/ai_flywheel/routes/automations.py`
- 前端控制台：`frontend/src/types.ts`、`frontend/src/lib/labels.ts`、`frontend/src/api.ts`、`frontend/src/pages/AutomationsPage.tsx`
- 测试：`tests/plugins/test_t5b_auto_promote.py`、`tests/test_smart_approval_split.py`
- 数据库 DDL / HTTP 路由数量 / MCP 工具数量：零变更
