# Tasks: Fix Signal and Archive Hygiene

- [x] 1. 在 `storage/db/knowledge_repo.py` 的 `search_knowledge_fts` / `_search_knowledge_like` 中排除台账 `archived` / `superseded` 卡片，并在 `adapters/knowledge.py` 的 `sync_fts_index` 重建前按台账过滤 【test】
- [x] 2. 在 `adapters/channels/feishu/listen.py` 抑制 `backoff -> starting` 与同类重复 `backoff` 的 `listener_state` 审计刷屏，保留实时状态回调与类别切换/恢复审计 【test】
- [x] 3. 在 `core/receipts.py` 使用 `normalize_retro_summary` 归一化 `report_signal` 去重键，并在 `core/retro_advisory.py` 增补良性编排工具模式 【test】
- [x] 4. 在 `tests/test_wiki_gate_and_metrics.py`、`tests/test_feishu_group1.py`、`tests/test_retro_advisory.py` 补充回归测试 【test】
- [x] 5. 运行 `python scripts/verify_repo.py --frontend`（卫生 + openspec + 全量 pytest + 前端构建）并验证全绿 【test】
- [x] 6. 重启本地 `flywheel serve` 后在真实运行环境验证已归档卡片退出召回且 `listener_state` 不再刷屏 【real】
