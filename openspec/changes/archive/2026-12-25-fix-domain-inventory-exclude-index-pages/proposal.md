# Change: 领域目录盘点排除非领域索引页并补全 P03 阶段读边界

## Why

1. **非领域索引页混入 `domain_inventory` 导致规划期无效选中**：`plugins/wiki_schema/router.py` 的 `discover_domain_pages()` 扫描领域目录时仅排除了隐藏文件与 `archive-*` 前缀，未校验页面 frontmatter 的 `type`。当配置或算法目录下存在 `project-config-index`（如 `配置索引.md`）或 `project-knowledge-index`（如 `算法索引.md`）等索引页时，它们会进入 P03 的 `domain_inventory`；模型一旦选中其作为领域更新目标，会在路由阶段因 `update_target_type_mismatch` 被拒收，造成无效规划名额浪费。
2. **阶段副作用矩阵漏记 P03 只读版面扫描**：`AGENTS.md` §3 的 `P03_ROUTE_PLAN`「May read」未列明 P03 读取既有领域页小节名与表头行（`domain_page_sections`），与实际只读边界存在文档缺口。

## What Changes

- **领域盘点按契约允许类型过滤（`plugins/wiki_schema/router.py`、`gate.py`）**：`discover_domain_pages()` 新增可选 `allowed_types` 参数；`WikiGate._routing_candidates()` 从 `deposit_routing` 传入各领域子目录允许的 `page_types`，扫描时读取 frontmatter `type`，显式声明为非该域允许类型的页面（如 `project-config-index`、`project-knowledge-index`）不进入 `domain_inventory`。路由门的 `update_target_type_mismatch` 硬校验保持不变。
- **阶段读边界对齐（`AGENTS.md`）**：在 `P03_ROUTE_PLAN` 的「May read」补全 `existing domain page outlines`。
- **审批模式边界确认**：`auto` 审批模式对敏感配置页的放行语义保持既有契约（由 `test_workflow_orchestration.py` 钉住，`smart` 模式与默认关闭的 `safety_valves.auto_approve_writes` 兜底拦截配置页，仅事故卡在 `auto` 模式下强制人工审批）。

## Capabilities

### Modified Capabilities
- `knowledge-write-gate`: `domain_inventory` 盘点在排除隐藏文件与归档目录的同时，排除 frontmatter `type` 不属于该领域声明 `page_types` 的索引页。

## Impact

- 后端：`backend/ai_flywheel/plugins/wiki_schema/router.py`、`backend/ai_flywheel/plugins/wiki_schema/gate.py`
- 治理文档：`AGENTS.md`
- 测试：`tests/plugins/test_wiki_route_declaration.py`
