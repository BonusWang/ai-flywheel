# 控制面知识检索与线索去噪增量规格

## ADDED Requirements

### Requirement: 台账归档或替代的知识卡片退出全文检索召回
系统 SHALL 确保在 `knowledge_card_metrics` 台账中处于 `archived` 或 `superseded` 状态的知识卡片立即退出全文检索与预检召回：
- `search_knowledge_fts` 与 `_search_knowledge_like` MUST 过滤掉 `knowledge_card_metrics.freshness_state IN ('archived', 'superseded')` 的文档，使周五蒸馏自动归档与控制台手动归档在下次全量重建索引前即刻生效；
- `sync_fts_index` MUST 在构建 `knowledge_fts` 前读取既有台账状态，排除仍保持 `archived` / `superseded`（且源文档 `last_verified` 未严格晚于台账记录）的卡片；
- 当卡片通过控制台 `restore` 或源文档 `last_verified` 严格更新恢复为 `fresh` 时，系统 MUST 恢复其全文检索召回。

#### Scenario: 周五蒸馏或控制台归档后立即退出检索，恢复后立即可召回
- **WHEN** 一篇活跃知识卡片被台账归档（手动 `archive` 或周五蒸馏 `auto_archive_stale_zero_help_cards`）
- **THEN** 即使尚未执行 `sync_fts_index`，`search_knowledge_fts` 与 `preflight_activate` MUST 不再返回该卡片
- **AND** 执行 `sync_fts_index` 后 `knowledge_fts` 中不再保留该卡片记录；若随后在台账 `restore` 或磁盘 `last_verified` 严格更新并重同步，该卡片 MUST 恢复可检索

### Requirement: 同轮重试线索按归一化摘要去重且豁免良性编排工具
`core/receipts.py` 的 `report_signal` SHALL 在计算 `dedupe_key` 时使用 `normalize_retro_summary(summary)` 消除动态尝试次数差异，使同一会话同一轮同一工具的连续重试告警折叠为单条 `retro_queue` 记录（客户端 Hook 每次仍正常返回提示）。`core/retro_advisory.py` 的 `BENIGN_TOOL_PATTERNS` SHALL 涵盖目标跟踪、子代理等待与工具检索类良性工具（`update_goal`、`wait_agent`、`listagents`、`toolsearch`）。

#### Scenario: 同一轮连续第 3/4/5 次 Bash 重试折叠为单条复盘线索
- **WHEN** `PreToolUse` 在同一会话同一轮收到 5 次相同 `Bash` 输入
- **THEN** 第 3/4/5 次调用均向客户端返回死循环提示，但 `retro_queue` 中 MUST 仅产生 1 条对应记录

#### Scenario: 良性编排工具不触发死循环告警
- **WHEN** `PreToolUse` 在同一轮连续收到 4 次 `update_goal`、`multi_agent_v1wait_agent`、`ListAgents` 或 `ToolSearch` 调用
- **THEN** Hook MUST 直接放行且 `retro_queue` 保持为空
