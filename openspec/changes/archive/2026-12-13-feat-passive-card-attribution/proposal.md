# Proposal: Passive Card Attribution and Execution Reminder

## Why

真实运行库的漏斗审计给出两个相互关联的现象：

- 289 个独立会话触发了 894 次 preflight，知识卡片被推送 3,448 次，但只有 20 个会话（6.9%）调用过 `flywheel_record_outcome`。知识卡片的 `cited_count` / `helped_count` 因此长期缺失，`record_knowledge_usage` 只在显式回执里被调用，绝大部分“卡片确实被读过”的证据没有进入台账。
- 规则的验证状态完全依赖显式回执。没有回执，规则就永远停在 `unverified_active`；而把转正门槛放宽成“被推送过就算验证过”会把“模型看到了卡片”和“卡片真的起作用”混为一谈，违反显式证据门槛。

根因不在回执服务本身，而在归因入口只有一条：会话上下文里已经存在“本会话被推送过哪些卡片”和“会话正文里实际引用了哪些路径”，但结算阶段没有读取它们。收尾提醒同样缺位：命中先例规则的任务结束后，没有任何轻量提示引导执行者补交结构化回执。

## What Changes

1. `backend/ai_flywheel/core/pipeline/helpers.py`：新增纯函数 `extract_cited_knowledge_paths(transcript_text, surfaced_paths)`，按完整相对路径（兼容 `/` 与 `\`）或唯一且具体的文件名（含 `.md`、stem 长度 ≥ 6、排除 `README` / `index` / `CHANGELOG` / `SKILL` / `AGENTS` 等泛化名、同名文件不唯一时不回退）识别真实引用，保序去重，绝不把短词或泛化名当成引用。
2. `backend/ai_flywheel/storage/db/knowledge_repo.py`：只读新增 `list_session_preflight_knowledge_pointers(session_key)`（按 `client:session_id` 读取 `preflight_receipts.payload_json` 中推送过的知识指针，保序去重）与 `list_session_explicit_knowledge_paths(session_key)`（读取 `outcomes` 对应不可变回执里的 `used_knowledge_paths`）。不改表结构、不改既有 `search_knowledge_fts` / `_search_knowledge_like`。
3. `backend/ai_flywheel/core/pipeline/stage_post_approval.py`：在 P05 结算阶段，对本批结算为 `processed` 的会话做被动归因：读取会话正文/transcript 与本轮认领的队列文本，命中 preflight 推送过、且未在显式 outcome 中上报过的卡片时，幂等补记一次 `record_knowledge_usage(..., cited_paths=...)`；以 `session` + `passive_knowledge_attributed` 审计事件作为幂等标记；节点载荷记录 `passive_cited_cards`，摘要仅在大于 0 时注明；任何单条读取或写入失败都不阻塞 P05 正常结算。
4. `backend/ai_flywheel/core/activation.py`：`preflight_activate` 仅在生效模式为 `execution` 且 `matched_rules` 非空时，在 `compact_context` 末尾追加一行收尾提醒，引导执行者在完成真实验证后调用 `flywheel_record_outcome`。不改 `ReceiptService` 的显式证据门槛，也不改变规则转正条件。

## Capabilities

### Modified Capabilities
- `workflow-orchestration`: P05 结算新增“已结算会话被动知识卡片归因”，在不放松显式证据门槛的前提下补齐卡片引用台账，并保证二次结算幂等与结算不被归因失败阻塞；preflight 在 execution 模式命中先例规则时追加收尾提醒。

## Impact

- 后端：`backend/ai_flywheel/core/pipeline/helpers.py`、`backend/ai_flywheel/storage/db/knowledge_repo.py`、`backend/ai_flywheel/core/pipeline/stage_post_approval.py`、`backend/ai_flywheel/core/activation.py`
- 测试：新增 `tests/test_passive_attribution_and_reminder.py`
- OpenSpec：`openspec/changes/feat-passive-card-attribution/`
- 数据库表结构 / HTTP 路由数 / MCP 工具数 / 前端：无变更
