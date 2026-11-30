# Change: 领域页路径中已验证项目标识的规范化落点

## Why

在真实运行中，多个连续批次的 P03 领域页计划项（数据库结构、项目配置、系统架构、业务算法）被路由门禁以 `domain_path_mismatch` 全部拦截，导致有价值的四域增量沉淀无法进入审批与落盘。

根因位于提示词与领域路由校验两处口径错位：

1. P03 路由提示词允许模型在 `wiki_route.project` 中填写候选项目的 `project`（目录名）或 `project_id`（简写标识），但领域页提示词只说明用 `{project}` 替换 `target_path`，未明确 `{project}` 必须是目录名而非 `project_id`；
2. 模型在 `wiki_route.project` 与 `relative_path` 中同时填入同一候选项目的 `project_id` 时，`_evaluate_deposit_route` 已将 `wiki_route.project` 唯一解析并通过工作区/内容冲突校验，但随后校验路径段 `parts[0]` 时仅比对 `dir_name`，直接拒绝了同一已验证项目的 `project_id` 或唯一别名路径。

## What Changes

- 在 `adapters/wiki/router.py` 的领域页路由校验中，当路径的项目段（`parts[0]`）与已通过唯一匹配和证据冲突校验的目标项目一致（等于目录名，或经 `declared_project` 唯一解析为同一项目）时，将其规范化为该项目的真实目录名路径（`canonical_rel`），并用规范路径执行后续既有文件读取、合并与写前校验；
- 在 `adapters/wiki/routing_models.py` 的 `RouteDecision` 增加 `resolved_path` 工作字段，并在 `adapters/wiki/gate.py` 的 `normalize_planned_document` 中为领域页返回规范路径；
- 在 `adapters/runners/prompts.py` 的领域页提示词中明确要求 `{project}` 填入候选项目的 `project` 目录名而非 `project_id`；
- 保持安全边界不变：其他项目标识、未知目录段或跨项目歧义别名仍严格拒绝（`domain_path_mismatch` / `content_mismatch`），绝不跨项目改判。

## Capabilities

### Modified Capabilities
- `knowledge-write-gate`: 补充领域页路由校验中「路径项目段命中同一已验证项目的 `project_id` 或唯一别名时规范化为项目目录名」的契约与拒绝边界。

## Impact

- 影响文件：`backend/ai_flywheel/adapters/wiki/routing_models.py`、`backend/ai_flywheel/adapters/wiki/router.py`、`backend/ai_flywheel/adapters/wiki/gate.py`、`backend/ai_flywheel/adapters/runners/prompts.py`、`tests/test_wiki_route_declaration.py`。
- 无数据库 Schema 变更、无新增 HTTP 路由、无新增配置键、无前端类型变更。
