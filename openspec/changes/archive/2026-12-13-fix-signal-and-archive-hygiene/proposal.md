# Proposal: Fix Signal and Archive Hygiene

## Why

对运行库与源码做只读漏斗审计后，确认存在三处低耦合、高噪音的运行期缺陷：

1. **台账已归档的知识卡片仍持续进入全文检索召回**：`knowledge_card_metrics` 中经周五蒸馏自动归档或控制台手动归档的卡片（`freshness_state IN ('archived', 'superseded')`），既未被 `storage/db/knowledge_repo.py` 的 `search_knowledge_fts` / `_search_knowledge_like` 过滤，也未被 `adapters/knowledge.py` 的 `sync_fts_index` 从 `knowledge_fts` 中移除（实测运行库中仍有 30 篇台账已归档卡片停留在 `knowledge_fts` 内并累计召回 110 次，单篇最高达 61 次）。
2. **飞书点击监听器的退避重试循环淹没审计表**：`adapters/channels/feishu/listen.py` 在 `_set_state()` 中对每次 `backoff -> starting` 与重复同类的 `starting -> backoff`（如 `occupied`）都写一条 `listener_state` 审计事件；实测运行库中 `audit_events` 有 43.9% 为 `listener_state`，其中 93.3% 是重复的 `starting <-> backoff: occupied` 往返刷屏。
3. **死循环告警按尝试次数分裂重复入队，且部分良性编排工具误触发告警**：`core/receipts.py` 的 `report_signal()` 在计算 `dedupe_key` 时直接使用含动态次数（`已连续尝试 3/4/5 次`）的原始 `summary`，导致同一轮单次重试循环在 `retro_queue` 中产生多条重复线索（实测 58.8% 的 `retry_loop` 为第 4 次及以上重复条目）；同时 `update_goal`、`wait_agent`、`ListAgents`、`ToolSearch` 未纳入 `BENIGN_TOOL_PATTERNS`，产生大量误报。

## What Changes

1. `backend/ai_flywheel/storage/db/knowledge_repo.py`：`search_knowledge_fts` 与 `_search_knowledge_like` 过滤掉 `knowledge_card_metrics` 中 `freshness_state IN ('archived', 'superseded')` 的文档，确保归档即时生效、恢复即时回归。
2. `backend/ai_flywheel/adapters/knowledge.py`：`sync_fts_index` 先读取台账新鲜度映射再过滤 `fts_docs`，排除台账仍处于 `archived` / `superseded`（且磁盘 `last_verified` 未严格更新激活）的卡片。
3. `backend/ai_flywheel/adapters/channels/feishu/listen.py`：保留实时 `state` 与 `on_state` 回调语义不变，但抑制 `backoff -> starting` 探活与同类连续 `backoff` 的重复 `listener_state` 审计写入；仅在首次进入退避、失败类别切换、恢复 `ready` 或转入 `stopped` 时记录审计事件。
4. `backend/ai_flywheel/core/receipts.py`：`report_signal()` 计算 `dedupe_key` 时通过 `normalize_retro_summary()` 归一化动态次数，使同一轮同一工具的连续重试告警折叠为单条 `retro_queue` 记录。
5. `backend/ai_flywheel/core/retro_advisory.py`：`BENIGN_TOOL_PATTERNS` 增补 `update_goal`、`wait_agent`、`listagents`、`toolsearch`。

## Capabilities

### Modified Capabilities
- `control-plane-console`: 台账归档/替代的知识卡片立即退出全文检索召回并在 `sync_fts_index` 时移出 FTS 索引，恢复或磁盘 `last_verified` 刷新后恢复召回；同类重试线索按归一化摘要去重，良性编排工具免于误报。
- `approval-card-channels`: 飞书点击监听器在退避重试循环中抑制重复的 `listener_state` 审计刷屏，仅对有效状态迁移与失败类别变化写审计。

## Impact

- 后端：`backend/ai_flywheel/storage/db/knowledge_repo.py`、`backend/ai_flywheel/adapters/knowledge.py`、`backend/ai_flywheel/adapters/channels/feishu/listen.py`、`backend/ai_flywheel/core/receipts.py`、`backend/ai_flywheel/core/retro_advisory.py`
- 测试：`tests/test_wiki_gate_and_metrics.py`、`tests/test_feishu_group1.py`、`tests/test_retro_advisory.py`
- 数据库表结构 / HTTP 路由数 / MCP 工具数 / 前端：无变更
