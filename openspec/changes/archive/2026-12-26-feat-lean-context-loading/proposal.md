# Proposal: 精简预检上下文加载（知识范围过滤、派发收紧、分层预算与观测回执）

## Why

预检（`preflight_activate` → `compact_context`）是每轮任务注入规则、Skill 与知识指针的唯一入口，但当前组装既没有"范围契约"也没有"预算契约"：知识检索的 `project` 只参与排序不做过滤，知识 / 规则 / Skill 的数量上限是固定值，`compact_context` 没有总长预算，也没有 Token 与耗时回执。对运行库的只读盘点（2026-11-23 至 2026-12-26 快照，3148 条 `preflight_receipts`，证据 real）显示：

- 1002 篇索引知识中 582 篇 `project_id` 为空；7147 个知识指针中 1270 个指向与当前项目不同的文档，717/3148 条回执至少含 1 条跨项目指针（非 generic 回执中占 60.7%）；样例回执 `pf-ee550d4139db` 在 `ai-flywheel` 项目下推送的 4 条指针有 2 条属于其他项目文档。根因是 `storage/db/knowledge_repo.py` 的 `search_knowledge_fts` 把 `project` 只当排序键（static）。
- 1579/3148（50.2%）回执顶满固定 4 条指针；976 张卡中 105 张 `surface_count >= 15` 且 `helped_count == 0`、`cited_count == 0`（最高曝光 120 次），疲劳机制只抬门槛不淘汰。
- 2088/3148 回执携带 Skill 建议（合计 5512 次）；Skill 资格可仅凭描述词 token 达标，`fast` 模式对达线者全部返回（`core/activation.py` Skill 打分，static）；历史最高频 Skill 1272 次的归因 unknown。
- 规则按 trigger OR 命中取 top 5；当前 12 条 active 规则全部 `projects=["generic"]`，`max_active_rules=15` 只在 P03 新增闸检查，运行时没有收紧。
- `policy_card`（execution 约 442 字）与完整偏好卡（约 548 字）分别渲染并各自去重；`compact_context` 无总预算，客户端 Hook `additionalContextLimit=2400` 之后的裁剪行为 unknown。
- P02 提示词固定携带最多 60 条 Skill 摘要（约 5969 字）、30 条 observations、20 条 preflight rules；`p02_session_char_limit=24000` 因头尾常量 7800+7800 封顶而实际只产出 15624 字（static + 本地只读实测）。
- 当前没有 Token 计数、分层条目记账与 A/B 对比，无法量化"少加载了多少"。

## What Changes

1. **知识范围前置过滤**：`search_knowledge_fts(..., preflight_mode=True)` 在排序前按项目过滤，只保留 `project_id` 等于当前项目或 `generic` 的文档；`project_id` 为空的文档归为 `legacy-unscoped`，默认不进入预检（直调搜索不受影响），并提供只读清单供迁移。回执记录 `knowledge_scope`（过滤开关与各原因排除数）。
2. **知识数量从"固定 4 条"改为"最多 4 条且必须达阈值"**：沿用静音门与相关性门控；高曝光零帮助卡（`surface_count >= 15` 且 `helped_count == 0`、`cited_count == 0`）不再进入预检，回执记录排除数。
3. **Skill 派发收紧**：资格只认 rule-bound 或名称命中，描述词 token 只做同分排序；`fast` 与非 `fast` 统一受 `skill_max_per_turn`（默认 3）约束。
4. **规则派发收紧**：项目作用域规则优先于 generic 规则；generic 规则需至少 2 个信号命中（trigger 或标题 token）才注入。
5. **Policy 与 Preferences 归并为单一策略块**：`compact_context` 只渲染一个策略块，内部各段按原规则条件显示；续轮去重以整块内容哈希为准，回执记录 `policy_block_hash`。
6. **分层预算与总量裁剪**：新增 `activation.context_budget`（总预算默认 2400 字，分层 policy / rules / skills / knowledge / reminder），超预算按固定优先级裁剪并记录 `context_budget`（各层字数、裁剪项、估算 Token）；协作红线与硬门禁核心行不可裁剪。
7. **P02 输入 Top-K 化**：Skill 摘要改为按与本批会话文本的相关性取 Top-K（默认 15，描述截 60 字）、observations 默认 10、preflight rules 默认 10 且只含本批实际命中；修复 `p02_session_char_limit` 使配置值真实生效（头尾各按预算 50% 切分）。
8. **统一回滚开关**：`activation.lean_context.enabled`（默认 `true`）；为 `false` 时知识范围过滤、零帮助禁入、Skill / 规则收紧与预算裁剪全部回到变更前行为。
9. **观测与回放**：`preflight_receipts` 载荷新增 `context_budget`、`elapsed_ms`、`knowledge_scope`、`skills_considered`；提供只读回放脚本，对历史任务样本对比开关前后的指针数、跨项目数与上下文字数。

## Capabilities

### New Capabilities

（无）

### Modified Capabilities

- `control-plane-console`: 预检知识召回增加项目范围前置过滤、`legacy-unscoped` 排除、零帮助卡禁入与"最多 4 条且达阈值"的动态数量；会话级增量注入改为单一策略块并受分层预算与总量裁剪约束，回执记录预算与耗时。
- `workflow-orchestration`: 新增 Skill 与先例规则的派发收紧契约（资格、上限、generic 阈值、作用域优先）。
- `session-review-contract`: P02 输入预算 Top-K 化（Skill / observations / preflight rules）并使 `p02_session_char_limit` 真实生效。

## Impact

- 后端：`backend/ai_flywheel/storage/db/knowledge_repo.py`（预检范围过滤与零帮助禁入）、`backend/ai_flywheel/core/activation.py`（知识调用、Skill / 规则打分、策略块归并、预算裁剪、回执字段）、`backend/ai_flywheel/core/pipeline/prompts.py` 与 `stage_pre_approval.py`（P02 Top-K 与预算修复）、`backend/ai_flywheel/config.py`（新配置键）。
- 配置：`flywheel.yaml.example` 新增 `activation.lean_context.*` 与 `activation.context_budget.*` 键。
- 脚本：新增只读回放 / 度量脚本（不改库、不写知识库）。
- 测试：新增知识范围、零帮助禁入、Skill / 规则收紧、策略块哈希、预算裁剪、P02 Top-K 与 `p02_session_char_limit` 的回归测试；更新既有预检评测集的项目字段。
- 数据库表结构 / HTTP 路由 / MCP 工具签名 / 前端：无变更（回执载荷为 JSON 字段增量）。
