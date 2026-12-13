# Change: 领域页增量在 P03 与 P04 按同一模板判定

## Why

真实沉淀批次（2026-11-30，`run-13874d1196`）在 D2 门禁放行后于 P04 失败：
`Domain increment cannot be merged without loss into …/业务算法/ai-flywheel核心机制与算法口径.md: 小节「机制/根因」…`。
同一批增量在 P03 路由校验时被判为可路由（`incremental=True`），到写阶段却被整体拒绝，批次 `FAILED`、会话退回 pending。

根因是两处取模板的口径不同：

1. P03 `_evaluate_deposit_route` 预检增量时，取领域内**全部模板**的小节并集（`业务算法` 领域同时持有算法页与口径页两个模板，并集 = 算法小节 ∪ 口径小节）；
2. P04 `KnowledgeSink._merge_domain_increment` 合并时，取**目标页自身**遵循的单一模板（由目标页 `type` + `knowledge_kind` 决定，经 `WikiGateAdapter.domain_page_template`）。

于是「给算法页补一个口径小节」在 P03 因并集里存在该小节而通过，到 P04 因算法页模板里没有该小节而被拒。P03 的职责正是在计划阶段拦住写阶段必然拒绝的项（"LLM 输出一律视为不可信：可预见的不合规不得留到写入阶段才暴露"），并集预检让这道门形同虚设。

## What Changes

- `adapters/wiki/router.py` 的 `update` 分支改为与写阶段同源：用 `_domain_template(domain, existing)` 取目标页自身模板的小节做增量预检；目标页确定不了模板（领域多模板而页面缺 `knowledge_kind`，或 `knowledge_kind` 不属于该领域）时 MUST 拒绝路由（`increment_invalid`），不再退回并集；
- 写阶段合并逻辑不变；`create` 分支（无既有页，按草稿 `knowledge_kind` 选模板）不变；
- 路径规范化、跨项目拒绝、敏感页与密钥门禁等既有边界不变。

## Capabilities

### Modified Capabilities
- `knowledge-write-gate`: 「Schema 四域路由解析与领域页路由校验」补充增量预检必须与写阶段合并取同一模板的契约与拒绝边界。

## Impact

- 影响文件：`backend/ai_flywheel/adapters/wiki/router.py`、`tests/test_wiki_route_declaration.py`。
- 无数据库 Schema 变更、无新增 HTTP 路由、无新增配置键、无前端类型变更、无提示词变更。
