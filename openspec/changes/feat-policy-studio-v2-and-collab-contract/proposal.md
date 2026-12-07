# Proposal: Policy Studio v2 与协作契约（公私统一、诚实消费）

## Why

一次跨仓只读审计（Codex，2026-12-07）在公仓确认了 1 个 P0、6 个 P1、3 个 P2。它们的共同根因有三层：

1. **公开出口的边界是"排除一个 ID"，不是白名单。** `core/publication.py::export_public_snapshot()` 只排除 `user_preferences`，而 `core/policies.py::list_policies()` 又把外部覆盖根目录下的任意 `*.yaml` 当成策略候选。结果：私有身份块、项目映射文件与经过个人覆盖的门禁名称会原样进入公开快照（HTTP `/api/v1/public-snapshot` 与 CLI 导出共用同一函数）。内存回放已复现（test 级）。
2. **配置层比消费层"宽"：写了没人读的键、存了整份快照的覆盖、靠字面词做的关联。** 网页保存把合并后的完整策略写进 SQLite，最高优先级遮住后续 YAML 更新；`hard_gates` 里 `reject_static_as_real` / `allow_empty_applied_rules` / `require_readback_verify` 没有任何消费者；`loop_contract.yaml` 写着 `enabled: true` 却没有运行时读者；复盘建议按"根因/证据/验证"等字面词判"高价值"；P02 提示词声称先例是"运行前注入"，P04 依据空证据的 `violated` 降级规则；晋升与归一化把通用口号补成检查项。
3. **口径把"流程完成"说成"产物完成"。** 队列 `processed` 显示"已沉淀"，而 P05 只按"已回顾"结算；核心卡把 `status == success` 的回执叫"实测通过"；演示种子用固定字符串写入 `NATURAL / REAL / PASS` 并走正式晋升，污染自然验收统计。

影响：公开快照可能泄露个人数据（一旦发布不可撤回）；私有 YAML 的后续更新被旧网页覆盖遮住；界面与卡片上的"已沉淀 / 实测通过 / 高价值"无法被证据支持；规则检查项无法回答"何时做、检查什么、怎样算过"。

## What Changes

1. **公仓策略统一升级（`profile/policies/`）**
   - `anti_laziness.yaml` 升至 `2.0.0`：基线 3 条 + 执行 4 条的极简刹车主干，触发词补齐到 22 个。
   - `user_preferences.yaml` 升至 `2.0.0`：正式拆为 `address_as` / `expression_style` / `thinking_framework`（新增）/ `non_negotiables` 三维可执行结构。
   - `hard_gates.yaml` 升至 `1.2.0`：`alert_at_attempt` 为唯一权威阈值（保留 `max_same_cause_retries` 兼容旧读者），`outcome_gate` 只留唯一可配开关，移除无消费者的幽灵键并把固定不变量写进注释。
   - `loop_contract.yaml` 迁出策略目录，改为 `docs/methodology.md` 人读方法论参考。
2. **策略加载边界与公开快照白名单（P0-01）**
   - `core/policies.py`：外部覆盖根目录的 `*.yaml` MUST 声明 `policy_id` 且 MUST NOT 是 `project_mappings.yaml`；新增 `list_public_default_policies()` 只返回内置默认公开策略的白名单元数据。
   - `core/publication.py`：`export_public_snapshot()` 改用该白名单，不再读取合并后的策略集合。
3. **稀疏、类型受检的网页覆盖与三维偏好卡（P1-02 / P1-03）**
   - `core/policies.py::update_policy()` 校验字段类型（畸形类型抛 `ValueError` → HTTP 422），只保存稀疏 patch，网页保存与重置各记一条审计事件；策略引擎打开存储时把旧整份覆盖一次性迁移为稀疏覆盖（逐字段比对、只保留确有差异的字段、逐条记审计事件并保留迁移前的原值）。`render_user_preferences_card()` 注入 `[思考判断]` 段并兼容结构化条目。
   - `core/activation.py`：续轮去重把偏好卡摘要哈希纳入变化判定，偏好内容变化后补发最新偏好卡。
   - `mcp_server.py`：`flywheel://policies/active` 标明每份策略的 `_runtime_consumers`。
4. **硬门禁诚实消费（P1-04）**：`core/hooks.py` 消费顶层 `enabled` 并以 `alert_at_attempt` 为单一权威阈值；提醒永远是 fail-open，`mode` 只是说明而不是开关；`core/receipts.py` 只把 `require_evidence_for_applied_rules` 当可配开关，空证据 real pass 与必填项未过标 success 作为固定不变量始终受检。
5. **复盘建议按信号与证据（P1-05）**：`core/retro_advisory.py::advise_retro_item` 不再接收用户偏好，`matched_preference` 恒为空（线索里没有能确认适用哪条偏好的字段）；只有 `missing_evidence` / 带规则或证据字段的 `rule_recurrence` 才建议留存，普通摘要关键词只提示人工核对。
6. **审查与晋升证据纪律（P1-06 / P1-07）**：P02 提示词如实说明先例来自当次预检回执并要求证据充分才给 `passed` / `violated`；P04 对无证据的 `violated` 不降级规则；规则归一化、错题晋升与核心卡不再伪造口号式检查项（"什么算通用口号"的判定收在 `adapters/runners/contracts.py` 一处）。
7. **口径校准（P2-01 / P2-02 / P2-03）**：队列 `processed` 标签改为"已回顾结算"；核心卡 Skill 计数改为"成功回执"；演示种子回执改用非自然演示标识；P03 提示词区分 Wiki 类型专属结构与通用笔记结构。
8. **Phase 3 前端（A+C 三维工作台与 5+1 控制台体验优化）**：纳入本变更同批交付——在 `RulesRetroPage` 下重建 `PolicyStudioTab`（`执行纪律` 行为契约与可折叠运行护栏 / `协作方式` 三维编辑、保留未改结构化思考条目、字段级网页覆盖来源微标、实时注入预览、按持久层 `_has_ui_override` 重置、竞态请求序号保护），清理 `CluesRetrosSubView` 废弃个人红线分支，并完成 5+1 其余页面轻量视觉/无障碍修正（含暗色危险按钮对比度、Modal `aria-labelledby`、`AutoGrowTextarea` 卸载清理）。

## Capabilities

### New Capabilities
- `policy-studio`: 策略引擎的加载边界、公开快照白名单、稀疏且类型受检的网页覆盖、三维偏好卡与续轮重注入、硬门禁的诚实消费、基于信号与证据的复盘建议，以及策略工作室前端工作台（A+C 三维）。

### Modified Capabilities
- `session-review-contract`: P02 先例规则检查的提示词如实说明证据来源与证据充分性要求。
- `workflow-orchestration`: P04 只依据有证据的 `violated` 降级规则；演示种子回执不再冒充自然验收。
- `write-plan-contract`: P03 知识文档按 Wiki 页面类型专属结构生成；规则载荷归一化不再补口号式检查项。
- `rule-lineage`: 错题晋升与核心索引卡不再伪造检查项，存量缺检查项的规则如实显示。
- `data-modeling-foundation`: 内置字典的队列 `processed` 状态标签校准为"已回顾结算"。
- `distill-queue-pipeline`: 增量水位线要求中的 `processed` 口径同步为"已回顾结算"，不再表述为已生成沉淀产物。

## Impact

- 策略：`profile/policies/anti_laziness.yaml`、`profile/policies/user_preferences.yaml`、`profile/policies/hard_gates.yaml`、`profile/policies/loop_contract.yaml`（迁出）→ `docs/methodology.md`（新增）
- 后端：`backend/ai_flywheel/core/policies.py`、`core/publication.py`、`core/activation.py`、`core/hooks.py`、`core/receipts.py`、`core/retro_advisory.py`、`core/governance.py`、`core/core_card.py`、`core/pipeline/stage_pre_approval.py`、`core/pipeline/stage_post_approval.py`、`adapters/runners/prompts.py`、`adapters/runners/contracts.py`、`adapters/runners/heuristic.py`、`mcp_server.py`、`routes/governance.py`、`storage/db/dict_repo.py`、`storage/db/session_repo.py`、`storage/seed.py`
- 测试：`tests/test_policy_studio_v2.py`（新增）、`tests/test_retro_advisory.py`（随 `advise_retro_item` 不再接收偏好而更新）；其余既有测试未改动
- 数据库表结构：无变更（`policy_overrides` 仍是键值 JSON）。行为变化：引擎打开存储时把带 `policy_id` 的旧整份覆盖改写为稀疏覆盖，并记审计事件 `policy_override_sparsified`（载荷保留迁移前的原值）；网页保存与重置分别记审计事件 `policy_override_updated` / `policy_override_reset`（载荷保留保存或清除前的覆盖原值）
- 前端：`frontend/src/components/rules/{PolicyStudioTab,PolicyDisciplineView,PolicyCollabView,PolicyEditableList,PolicyPreviewModal,PolicyTagList,policyStudioModel,CluesRetrosSubView}.tsx`、`frontend/src/components/ui/{AutoGrowTextarea,Modal}.tsx`、`frontend/src/pages/{RulesRetroPage,HomePage,WorkflowsPage,AutomationsPage,AboutPage}.tsx`、`frontend/src/components/workflows/{QueueRow,QueueGroupRow,RunPipelineRow}.tsx`、`frontend/src/components/StatusBadge.tsx`、`frontend/src/{api,types,index.css}`、`frontend/src/lib/{labels,errors}.ts`
- HTTP 路由数 / MCP 工具数：无变更；`PUT /api/site/policies/{policy_id}` 严格执行可编辑策略与字段路径白名单（含 `address_as` 去空白非空、`alert_at_attempt` 范围 `[2, 10]`、拒绝只读键与未知键），违规返回 422；策略文档新增 `_override_fields` / `_has_ui_override` / `_ui_override_fields` / `_override_legacy` 只读元数据；覆盖写/迁移/重置与审计事件在同一 `BEGIN IMMEDIATE` SQLite 写事务内提交；观察晋升缺具体根因或检查项时拒绝晋升并返回 422；公开快照 `/api/v1/overview`、`/api/v1/about`、`/api/v1/public-snapshot`、`/llms.txt` 与 CLI 导出全面采用严格字段白名单，只读随包公有 `profile/site.yaml` 与内置策略元数据，剥离本地自由文本与来源文件名
