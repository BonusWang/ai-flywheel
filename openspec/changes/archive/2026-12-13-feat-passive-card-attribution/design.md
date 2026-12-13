# Design: Passive Card Attribution and Execution Reminder

## 1. 被动归因放在 P05，而不是 P02 / P04 / 回执服务

- **备选方案 A（维持现状）**：只靠显式 `record_outcome` 归因。实测 289 个会话只有 20 个（6.9%）交回执，卡片引用台账长期失真，方案被否。
- **备选方案 B（P02 审查阶段归因）**：P02 是只读阶段，且归因需要写 `knowledge_card_metrics`；把写入塞进 P02 会直接违反 P00–P07 副作用矩阵。方案被否。
- **备选方案 C（P04 写入阶段归因）**：P04 是受控写入阶段，但零写入批次也会产生真实引用；且归因对象是“会话是否引用卡片”，与 P04 写不写文档无关。方案被否。
- **采用方案 D（P05 结算阶段）**：P05 本来就是会话终态的结算点，只有结算为 `processed` 的会话才归因，语义与“本批真正审查并沉淀过”一致。归因只更新卡片台账（`knowledge_card_metrics`）与审计事件，不触碰知识文档、规则、Skill、错题或分歧，属于结算记账而非知识写入。P05 的既有副作用（会话状态、`retro_queue`、核心索引卡）不变，归因顺序放在核心索引卡刷新之前，使派生视图读到同一份台账。

## 2. 归因文本与截断

- 文本来源两条：`SessionAdapter.load_session_text(session, max_chars=24000)`（会话 `content` 优先，其次 `transcript_path`）与本轮 `run_id` 认领的队列项 `DistillQueueService.load_queue_item_text(item)`（已含结构化简报与分片文本）。
- 两者都只读且已有脱敏；合并后按 48,000 字符截断，避免一个超长 transcript 拖慢 P05。读取失败按会话隔离，只记 `logger.warning`，不改变 P05 的结算结果。
- 不引入新的 transcript 解析器：复用会话适配器与队列服务已有的读取路径，保证“审查读到的文本”和“归因读到的文本”同源。

## 3. 路径匹配规则

- **完整相对路径**：`transcript_text.replace("\\", "/")` 后按边界匹配。前缀允许路径分隔符（Windows 绝对路径以相对路径结尾），后缀不允许字母、数字、`_`、`-`、`.` 或 `/`，避免把更长路径或更长文件名的一部分当成命中。
- **唯一文件名回退**：仅当文件名以 `.md` 结尾、stem 长度 ≥ 6、stem 不在泛化名集合（`README`、`index`、`CHANGELOG`、`SKILL`、`AGENTS`、`CLAUDE` 等）、且该文件名在本次推送集合中只出现一次时启用。同名卡片不唯一时不回退，避免一次文件名命中同时给两张卡记账。
- 不做大小写折叠、不做模糊匹配、不做子串裸词匹配：宁可漏记，也不把无关短词记成引用。
- 结果按 `surfaced_paths` 的顺序输出并去重；同一路径在正文出现多次只记一次。

## 4. 幂等与显式回执去重

- `outcomes` 表当前没有 `used_knowledge_paths_json` 列，`record_outcome` 只把 `used_knowledge_paths` 写进不可变回执。为不改表结构，只读方法 `list_session_explicit_knowledge_paths` 按 `outcomes` 行的 `outcome_id` + `receipt_hash` 读回 `data/receipts/outcomes/` 下的回执 payload；回执缺失或损坏时返回空集合，不失败。
- 二次结算去重不依赖回执：每次成功归因写一条 `entity_type=session`、`entity_id=<session_key>`、`event_type=passive_knowledge_attributed` 审计事件；P05 看到既有事件就跳过该会话。这样即使回执目录不可读，同一会话也不会被重复累加。
- 显式回执优先：匹配结果先减去 `list_session_explicit_knowledge_paths`，再写台账；被减掉的路径计入 `passive_explicit_paths_skipped`，便于审计口径核对。

## 5. 收尾提醒

- 只改 `preflight_activate` 的 `compact_context` 组装：`mode == "execution"` 且 `matched_rules` 非空时追加一行 `[收尾提醒] ...`。
- 提醒是纯文本，不新增字段、不改 `PreflightResponse`、不改 `ReceiptService.validate_outcome_request` 的任何门槛，也不改变规则状态机；没有回执时规则仍停在原状态。
- 选择“最后一行”而不是插入规则块中间，保证现有按行解析或按子串断言的调用方不受影响。

## 验证方式

- **自动测试**：`tests/test_passive_attribution_and_reminder.py` 覆盖路径匹配（分隔符、唯一文件名、泛化名、短词、同名歧义、保序去重）、只读查询方法、P05 归因与二次结算幂等、显式回执去重、execution/baseline/未命中三种提醒条件。
- **回归**：`python -m pytest tests/test_passive_attribution_and_reminder.py tests/test_workflow_orchestration.py tests/test_flywheel_core.py tests/test_arch_invariants.py -q` 与 `openspec validate --all --strict`。
- **真实验证（待维护者授权后执行）**：在隔离的数据目录启动真实 `serve`，让一个会话先经过 preflight 推送卡片、再在正文中引用该卡片并完成一次真实批次；核对 P05 载荷的 `passive_cited_cards`、`knowledge_card_metrics` 的 `helped_count` / `cited_count` 与 `passive_knowledge_attributed` 审计事件各增加一次，且第二次结算不再增加。真实运行不得直接改写生产 Wiki；按仓库既有真实运行流程执行。
