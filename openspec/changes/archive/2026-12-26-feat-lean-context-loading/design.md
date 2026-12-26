# Design: 精简预检上下文加载

## Context

预检链路为 Hook / MCP → `ActivationEngine.preflight_activate`（`core/activation.py`）→ `search_knowledge_fts(..., preflight_mode=True)`（`storage/db/knowledge_repo.py`）→ `match_rules` / Skill 打分 → 策略卡与偏好卡 → `compact_context` → 回执（`preflight_receipts`）。现状的事实与数字见 proposal。

约束：

- 公开仓库：产物与代码不得出现个人路径、私有项目名、昵称、账号与凭据。
- 热文件纪律：`storage/db/*` 与 `core/pipeline/*` 是热文件；本变更把这两组文件分给不同 worker，在各自工作树并行，由维护者串行集成落地。
- 证据等级：声明"生效"至少 test；涉及检索 / 接口 / 脚本的改动需要 real。回执里的 Token 数只能标为估算。
- 不改 DDL、不改 HTTP 路由、不改 MCP 工具签名、不改前端；回执载荷只做 JSON 字段增量。

## Goals / Non-Goals

**Goals:**

- 预检只注入"在项目范围内 + 达相关性阈值 + 在预算内"的规则、Skill 与知识指针。
- 每个 preflight 回执能回答：注入了哪几层、各多少字、裁了什么、花了多少毫秒。
- P02 提示词的辅助上下文按需 Top-K，且 `p02_session_char_limit` 真实生效。
- 一行配置（`lean_context.enabled: false`）回到变更前行为。

**Non-Goals:**

- 不自动回填 `project_id`；`legacy-unscoped` 文档的迁移是知识库侧的数据任务，本变更只提供只读清单与计数。
- 不新增规则 `scope` 列或任何 DDL；"通用核心规则 vs 有范围规则"用既有 `projects` 字段表达。
- 不改客户端 Hook 配置（`additionalContextLimit`），不引入 tokenizer 依赖，不建 A/B 框架。
- 不改审批、写入、回执证据门槛与 P04–P07。

## Decisions

### 1. 一个总开关 + 一个配置段

`lean_context.enabled` 统一门控知识范围过滤、零帮助禁入、Skill / 规则收紧、策略块归并与预算裁剪；阈值全部放在 `lean_context` 段，P02 的 Top-K 放在 `runner.api`（与 `p02_session_char_limit` 同处）。

备选：每个特性一个开关（回滚要改 5 处、测试矩阵翻倍）；不提供开关（无法回滚）。选总开关是因为本变更的目标是"同一策略下的精简"，回滚也应是一件事。开关关闭时回执仍记录 `used_chars` 与 `elapsed_ms`，以便在旧模式下也能积累基线。

### 2. 知识范围过滤放在 `search_knowledge_fts(preflight_mode=True)` 内、排序之前

过滤规则：`project_id == 当前项目` 或 `project_id == "generic"` 保留；`project_id` 为空视为 `legacy-unscoped`，在预检中排除；直调搜索（`preflight_mode=False`）不变。各排除原因计数（`cross_project_excluded` / `unscoped_excluded` / `zero_help_excluded`）从同一次检索返回，避免在 `activation.py` 再做一遍后过滤。回执的 `knowledge_scope.returned` 只计预算裁剪后实际进入 `compact_context` 的指针，`knowledge_scope.retrieved` 计通过检索门控、预算裁剪前的数量；`knowledge_pointers`、`knowledge_shadow` 与 `record_knowledge_surfaces` 同样只记实际注入的指针。

备选：

- 仍只排序不过滤——1270/7147 跨项目指针的事实已证明不够。
- 把空 `project_id` 当 `generic`——58% 的索引文档没有项目，等于保留大部分噪音。
- 在 `activation.py` 后过滤——逻辑重复且丢失"按原因计数"。

`legacy-unscoped` 清单：复用既有知识列表查询按空 `project_id` 过滤，只读；不写回填。

### 3. 零帮助高曝光卡从"抬门槛"改为"禁入"

现状对 `surface_count >= 15` 且零帮助的卡要求 2 个元数据命中，105 张卡仍持续曝光（最高 120）。本变更在开关开启时直接排除，并以 `zero_help_excluded` 计数。恢复路径不变：控制台 `restore`、源文档 `last_verified` 更新，或经直调搜索被使用后 `helped_count > 0`。

备选：把门槛降到 10 次（更早生效但仍会漏）；维持 2 个元数据命中（已证明无效）。

### 4. Skill：主要命中决定资格，描述词只排序，统一上限

资格 = rule-bound 命中 或 名称 token 命中；描述词 token 分（封顶 12）只参与同组排序；`fast` 与非 `fast` 都截取 `skill_max_per_turn`（默认 3）。历史最高频 Skill 1272 次的归因是 unknown，所以不做针对性白名单，只收紧资格并记录 `skills_considered`。

备选：只提高 `fast` 的 `min_score`（描述词堆分仍可过线）；保留 `fast` 全返（无上限）。

### 5. 规则：作用域优先 + generic 阈值，不改 schema

`projects` 含当前项目的规则排在全部 generic 规则之前；generic 规则需 `rule_generic_min_hits`（默认 2）个信号命中（trigger 或标题 token）才注入；每轮最多 5 条不变。被 generic 阈值排除的数量记为 `rules_generic_excluded`。

备选：新增 `scope: core|project` 列（需要 DDL、前端类型与迁移，且 `projects` 已承载同样信息，推迟）；把 trigger OR 改为 AND（会漏掉单 trigger 的真实命中）。

### 6. 策略卡与偏好卡归并为一个策略块，段落仍按原条件输出

`compact_context` 只渲染一个块级标题；块内 `[协作对象]` / `[表达偏好]` / `[思考判断]` / `[协作红线]` 与反偷懒段各自按"内容是否变化 / 模式是否已覆盖"决定是否输出。新增 `policy_block_hash` 用于整块去重，既有偏好哈希字段与响应体 `policy_card` / `user_preferences_card` 保持不变。续轮以会话最新回执记录的 `policy_block_hash` 判断整块是否已过期：整块变化时，偏好段按 `user_preferences_hash` 补发、反偷懒段按新增的 `policy_card_hash`（回执按模式记录）补发，两段都未变则只走既有的"模式升级才补发"逻辑；旧回执没有 `policy_block_hash` 时按"未知"处理，该会话下一轮输出一次完整策略块后恢复按哈希去重。开关关闭时不做这套哈希判断，沿用两张独立卡片与既有去重。

备选：保留两张卡（无法对策略层做统一预算与去重）；把两卡合并成新格式并改响应字段（破坏 policy-studio 的偏好补发契约与既有调用方）。

### 7. 预算用字符数，分层上限 + 总上限 + 固定裁剪顺序

默认总预算 2400 字与客户端 `additionalContextLimit=2400` 对齐，使服务端预算成为真正的契约，而不再依赖客户端未知的截断行为。分层上限：policy 900 / rules 700 / skills 400 / knowledge 300 / reminder 120。裁剪顺序固定：知识指针（从相关性最低处起裁）→ Skill 描述（保留名称）→ 规则（至少保留 1 条）→ 偏好细节段 → 策略非核心行。`[协作红线]`、硬门禁与反偷懒核心行、收尾提醒永不裁剪；若核心已超预算，全部输出并记 `over_budget_core: true`。`estimated_tokens` 按字符数除以 4 估算并在回执中标注 `estimated: true`。

备选：用 tokenizer 做真实 Token（新依赖、每次 preflight 多一次分词）；不设预算（现状）。

### 8. P02：Top-K 由与本批会话文本的重合度决定，头尾预算按配置值切分

Skill 候选按名称 / 描述词与本批会话文本的 token 重合数排序取前 `p02_max_skills`（默认 15），描述截 60 字；observations 取前 `p02_max_observations`（默认 10）；preflight rules 取本批回执实际命中并去重后的前 `p02_max_preflight_rules`（默认 10）。`excerpt_session_text` 的头尾预算改为 `p02_session_char_limit` 各 50%，不再用 7800 / 7800 常量。

备选：删除 `p02_session_char_limit`（配置已被使用且有范围约束，删除是破坏性变更）；Skill 按最近使用频率（没有可靠的调用账本）。

### 9. 回执记账只做 JSON 字段增量，不建新表

`preflight_receipts.payload_json` 新增 `context_budget`、`elapsed_ms`、`knowledge_scope`、`skills_considered`、`rules_generic_excluded`、`policy_block_hash`、`policy_card_hash`。好处是零 DDL、零路由变更；代价是无法用 SQL 对 JSON 内字段建索引，当前规模（3 千级）可接受。`knowledge_pointers`、`knowledge_shadow`、`injected_rules` 与 `knowledge_scope.returned` 只记录裁剪后实际进入 `compact_context` 的内容（`injected_rules` 的检查项与禁用路线与渲染行一致），`matched_rule_ids` 保持"命中规则"语义；被裁剪的指针与规则不进入会话的"已展示"状态，后续轮次可再次注入。

### 10. 只读回放脚本提供 before / after 数字

两个脚本都只读运行库（只读连接）与索引，不写库、不写知识库。`preflight_receipts` 只存任务指纹不存原文，所以：

- 知识脚本读取最近 N 条回执的 `project` 与 `knowledge_pointers`，对照 `knowledge_fts.project_id` 与 `knowledge_card_metrics` 把每个历史指针分类为同项目 / generic / 跨项目 / 无项目 / 零帮助，统计开关开启时会被排除的指针数与归零回执数。这是对历史注入的"若当时已开启会怎样"的真实回放。
- 上下文脚本对任务样本文件（默认内置脱敏样本，可传 `--tasks-file`）在本地运行库上以开关开 / 关组装 `compact_context`，统计字数分位数、各层字数与裁剪项。任务样本是人工挑选而非历史原文，报告里要如实标注。输出只用占位符：运行库显示为 `<runtime-db>`，裁剪项把知识指针与规则 id 显示为 `knowledge#n` / `rules#n`（Skill 名与策略段标签保留），默认项目自动取库中文档最多的命名项目并显示为 `project#1`，`--project` 可显式指定。知识回放脚本的汇总表只输出聚合计数，不打印路径与项目名；`--list-unscoped` 的清单是迁移用途，按文档路径列出。

### 11. 并行分工与文件归属

| 归属 | 文件 |
|---|---|
| Worker A（知识） | `storage/db/knowledge_repo.py`、`core/activation.py` 中知识检索调用与 `knowledge_scope` 回执段、`scripts/replay_knowledge_scope.py`、`tests/test_lean_knowledge_scope.py`；既有测试夹具的必要邻接改动：`tests/test_preflight_retrieval_gate.py`、`tests/test_flywheel_evolution_and_dream.py`、`tests/test_tiered_preflight_routing.py`、`tests/plugins/test_wiki_gate_and_metrics.py`（夹具补 `project_id` / 项目名） |
| Worker B（派发 / 预算 / P02） | `adapters/runners/prompts.py`、`adapters/runners/clients.py`、`adapters/runners/__init__.py`、`core/pipeline/stage_pre_approval.py`、`core/activation.py` 其余段（Skill / 规则打分、策略块、预算、回执）、`config.py` 的 `runner.api` Top-K 键、`flywheel.yaml.example` 的 `runner.api` 段、`scripts/measure_context_budget.py`、`tests/test_lean_dispatch_budget.py`、`tests/test_p02_lean_context.py`；既有测试夹具的必要邻接改动：`tests/test_p02_review_contract.py`、`tests/test_preflight_retrieval_gate.py`、`tests/test_preflight_cache_and_llm_perf.py`、`tests/test_policy_overrides_and_contracts.py`、`tests/test_tiered_preflight_routing.py`、`tests/test_db_and_session_invariants.py`、`tests/test_flywheel_evolution_and_dream.py`、`tests/test_governance_hygiene_and_core_card.py`、`tests/test_passive_attribution_and_reminder.py` |
| 维护者 | OpenSpec 产物、`LeanContextConfig` 配置脚手架、集成合并（`core/activation.py` 两路合并）、独立审核第 1 轮修复（`core/activation.py` 裁剪后注入记账与 `policy_block_hash` 续轮去重、`storage/db/session_repo.py` 会话状态读取、`scripts/measure_context_budget.py` 自动项目与占位符输出、规格与设计同步）、`verify_repo.py`、落地与归档 |

`core/activation.py` 为共享文件，按段划分；`config.py` 与 `flywheel.yaml.example` 两路改动的区域互不相邻。集成时由维护者合并并解决冲突。上表列出的是实际落地的文件：审核第 1 轮修复把会话状态的读取放进 `storage/db/session_repo.py`（`get_session_preflight_state`），并把它与 `core/activation.py` 的续轮去重一起列为维护者改动。

## Risks / Trade-offs

- [582 篇无项目文档在预检中消失] → 只读清单 + `unscoped_excluded` 计数 + 总开关；迁移作为独立数据任务跟进，观察 7 天计数。
- [既有 30 条评测集的夹具没有 `project_id`，过滤后技术提问召回失败] → 夹具补项目字段或声明 `generic`，15 条技术提问必须继续召回目标卡。
- [零帮助卡里仍有有用文档] → 直调搜索不受影响、控制台 `restore` 可恢复，`zero_help_excluded` 可观测。
- [仅凭描述词命中的 Skill 不再被推荐] → `skills_considered` 与 `suggested_skills` 对比可观测；开关可回滚。
- [2400 总预算对长策略卡偏紧] → 分层上限可配；`trimmed` 回执暴露实际裁剪；上线后按分位数调整。
- [合并策略块破坏既有测试] → 响应字段不变，更新 `compact_context` 相关断言；policy-studio 偏好补发契约保持。
- [两路并行在 `activation.py` 产生冲突] → 段落归属 + 维护者集成；冲突只应由维护者解决。
- [`estimated_tokens` 被当成真实 Token] → 回执标注 `estimated: true`，验收报告只引用字符数与耗时。
- [热文件纪律] → 本变更是一次变更、两路并行实现、一次串行落地；落地前后不并行开启第二个触及同一热文件组的变更。

## Migration Plan

1. 提案与配置脚手架随 OpenSpec 提交到 `main`。
2. 两路 worker 在各自 `task/*` 工作树实现并自测；维护者在集成分支合并，运行 `python scripts/verify_repo.py`、`openspec validate --all --strict` 与两个回放脚本。
3. Codex 独立审核（最多两轮）；通过后由维护者落地到 `main`，开关默认开启。
4. 回滚：本机 `flywheel.yaml` 设 `lean_context.enabled: false` 并重启 `serve`；无数据迁移、无回滚脚本。
5. 跟进（独立任务）：`legacy-unscoped` 文档回填项目归属；观察 7 天回执计数后再决定是否收紧默认值。

## Open Questions

- 客户端 `additionalContextLimit=2400` 超限后的裁剪行为（unknown）；服务端预算生效后此问题不再影响注入内容。
- 历史最高频 Skill 1272 次的成因（unknown）。
- 2400 / 900 / 700 / 400 / 300 / 120 的默认值是否合适，需上线后按 `context_budget` 分位数调整。
