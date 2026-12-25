# Change: P04 批准快照稳定、T5b 规范化收敛与坏正文拦截

## Why

1. **现象**：2026-12-14 的每日批次在 20:02 挂起等待审批，次日 08:15 批准后，P04 于 08:15:35 失败：`Practice index registration is not in the approved write scope for '.../实战笔记/笔记索引.md'. Re-plan and approve it.`。第一篇笔记已写入并读回成功，随后整批失败并回滚。
2. **影响**：一次正常跨日审批的批次无法完成；P04 已写入内容需要回滚，用户必须重新审批整批。
3. **根因分层与当前事实**：
   - 批准快照失效的直接触发点是 P04 在审批后再次调用归一化入口（`stage_post_approval.py`），跨日会按当天日期重算路径、`record_id`、`event_date` 与索引条目，与批准快照的 `relative_path` / 索引副作用不一致。
   - 根因之一是 T5b 规范化器把带小标题的短草稿扩到 20 行硬限之外。当前 `main` 已有 `6980109`（T5b 超 20 行自动升格为 T5）与 `3e94fbf`（P03 归一化后只读 `validate_document` 预检），能覆盖「超长导致 `BODY_TOO_LONG`」与「坏正文进入审批」的大部分路径，但仍是**部分覆盖**：P04 的审批后再次归一化仍在；T5b 渲染仍把原稿 H3 小标题提升为额外标题行并把来源重复追加；`WikiGate.normalize_planned_document` 自身不校验返回结果，P03 预检只覆盖非增量、非透传分支。
   - 基线 `knowledge-write-gate` 的「通用计划文档归一化为 T5 经验卡」仍要求「在 P04 写入前再次调用」归一化入口，与「P04 不得改写已批准路径/日期/正文」的目标相反。

## What Changes

- **P04 只写已批准快照**（`backend/ai_flywheel/core/pipeline/stage_post_approval.py`）：对已批准的 `knowledge_doc`，P04 仍用 `route_knowledge_doc(..., allow_renumber=False)` 复核路由，并保留索引副作用范围比对，但不再调用 `normalize_planned_document`；写入路径与正文固定为批准时的 `item.relative_path` 与 `item.content_preview`。
- **T5b 规范化为 20 行预算收敛**（`backend/ai_flywheel/plugins/wiki_schema/t5_adapter.py`）：T5b 正文不再把原稿 H3 小标题提升为标题行，保留其下要点与顺序；草稿已写出的来源行不重复追加（T5 与 T5b 一致）。渲染后的 T5b 正文若仍超过 `T5B_MAX_BODY_LINES`（20 行，按 `validator._body_lines` 口径），保留现行自动升格为 `project-practice-note`（T5 新版 v5）的行为。
- **归一化入口返回前校验**（`backend/ai_flywheel/plugins/wiki_schema/gate.py`）：`WikiGate.normalize_planned_document` 在返回前用 `validate_document` 校验规范化结果；仍不合规时返回 `None`，由 P03 记入 `unrouted_docs`（`landing_failed`），不进入批准快照。P03 既有的只读静态预检（`pre_write_validation_failed`）继续作为第二道拦截。
- **回归测试**（`tests/plugins/test_wiki_route_declaration.py`、`tests/plugins/test_t5b_auto_promote.py`）：移植 #01 原稿、来源去重、坏正文拒绝、P03 不可落地与跨日批准 5 条回归，并新增 1 条「P04 不调用归一化入口」回归；按现行自动升格语义收敛两条坏正文测试的注入点，T5b 紧凑渲染后的 26→24 行边界断言同步更新。
- **规范同步**：并以 `MODIFIED` 更新 `knowledge-write-gate` 的「通用计划文档归一化为 T5 经验卡」与「经验卡正文保真映射」（带全原场景），在 `workflow-orchestration` 新增「P04 使用已批准快照，不重新生成日期路径」；同时修正活动变更 `feat-smart-approval-split-and-t5b-precheck` 中「P04 写入前再次调用」的过期表述，避免归档顺序回流。

## Capabilities

### Modified Capabilities
- `knowledge-write-gate`: T5b 规范化收敛与幂等、来源去重、归一化结果返回前校验，以及 P04 不得再次调用归一化入口。
- `workflow-orchestration`: P04 只写已批准快照的路径与正文，复核路由与索引范围但不改写批准快照。

## Impact

- 后端：`backend/ai_flywheel/core/pipeline/stage_post_approval.py`、`backend/ai_flywheel/plugins/wiki_schema/t5_adapter.py`、`backend/ai_flywheel/plugins/wiki_schema/gate.py`。
- 测试：`tests/plugins/test_wiki_route_declaration.py`、`tests/plugins/test_t5b_auto_promote.py`。
- 规范：`openspec/changes/fix-p04-approved-plan-stability/specs/{knowledge-write-gate,workflow-orchestration}/spec.md`、`openspec/changes/feat-smart-approval-split-and-t5b-precheck/specs/knowledge-write-gate/spec.md`。
- 不新增 HTTP 路由或 MCP 工具，不改 SQLite schema，不改配置键。
