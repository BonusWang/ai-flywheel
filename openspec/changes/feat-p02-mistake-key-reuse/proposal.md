# Proposal: P02 错题复用时复用既有 root_cause_key

## Why

错题观察池按 `root_cause_key` 聚簇：同一根因再次出现时，P04 的 `upsert_mistake_observation` 会累加 `occurrence_count`，累计到 3 次才触发 `yellow_caught` 的「事不过三」晋升，`red_silent` 则一次直通。但 P02 的提示词从不让审查方看到池子里已有的根因键，模型每批都自由生成新键。

现象（真实运行库统计）：观察中的错题记录 191/192 条 `occurrence_count = 1`。同一类老毛病每次都被写成一条新记录，聚簇与升级规则事实上从未触发，观察池只增不减，规则晋升也失去依据。

根因层级：不是 P04 的 upsert 写错，也不是归一化不一致，而是 **P02 缺少复用输入**——模型没有机会知道「这个根因已经有键了」。要修的是提示词输入，而不是在写库时做模糊合并：按标题或语义相似度自动归并无法确定、也无法审计，会把不同根因错误合并。

P02 的只读契约必须保持：读取观察池是只读操作，候选仍只留在运行记录里，落库仍由 P04 在审批通过后执行。

## What Changes

1. `BaseWorkflowRunner.review_sessions`（以及 API/CLI 共用的 `_CachedModelRunner`、`DryRunHeuristicRunner`）新增向后兼容的可选关键字参数 `existing_observations: list[dict[str, Any]] | None = None`。
2. `_build_p02_prompt()` 仅在 `existing_observations` 非空时追加区块：
   - 输入 JSON 增加 `existing_observations`，最多 30 条，每条只含 `root_cause_key`、`title`（脱敏并截断至不超过 60 字）、`severity_grade`、`occurrence_count`；
   - 追加复用指令：本次发现的错题若与既有条目根因一致，必须精确复用该 `root_cause_key`；确属全新根因才新建短 kebab-case key。
   - `None` 或空列表时提示词与改造前逐字节一致（不改动提示词缓存键的既有语义）。
3. `_run_p02_review` 以 `status="observing"`、`limit=30` 读取错题观察池，并在 runner 支持该关键字时传入；不支持该参数的旧版 / 测试用 runner 仍按原方式调用。
4. P02 仍为只读：不写观察池；不修改数据库表结构、HTTP 路由数与 MCP 工具数。
5. 回归测试覆盖：无既有错题时提示词完全不变；有既有错题时的清单上限、字段白名单、脱敏与复用指令；端到端复用后 P04 将 `occurrence_count` 从 1 累加到 2；旧版 runner stub 照常跑通。

## Capabilities

### Modified Capabilities
- `session-review-contract`: 新增「P02 错题根因键复用输入」需求（观察池只读注入、精简清单、复用指令与空输入零破坏）。

## Impact

- 后端：`adapters/runners/contracts.py`、`adapters/runners/prompts.py`、`adapters/runners/clients.py`、`adapters/runners/heuristic.py`、`core/pipeline/stage_pre_approval.py`
- 测试：`tests/test_p02_review_contract.py` 新增 4 例
- 配置 / 数据库 / HTTP 路由 / MCP 工具 / 前端：无变更
- 运行影响：提示词随观察池内容变化，`api_cache` 键随之变化；观察池为空时缓存键与行为保持原样。模型仍可能不遵从复用指令，此时按新键落库，不在引擎侧做相似度归并。
