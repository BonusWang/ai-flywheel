# Tasks: Preflight Knowledge Retrieval Silence & Relevance Gate

- [x] 1. 在 `storage/db/schema.py` 新增 `extract_preflight_signal_terms` 与闲聊/停用词表 【test】
- [x] 2. 在 `storage/db/knowledge_repo.py` 为 `search_knowledge_fts` 新增向后兼容 `preflight_mode: bool = False` 及 `_search_knowledge_fts_preflight` 两层门控 【test】
- [x] 3. 在 `core/activation.py` 的 `preflight_activate` 启用 `preflight_mode=True` 并记录 `knowledge_retrieval_silenced` 回执字段 【test】
- [x] 4. 新增 30 条脱敏离线评测回归集 `tests/test_preflight_retrieval_gate.py` 【test】
- [x] 5. 运行 `python scripts/verify_repo.py --frontend`（卫生 + openspec + 全量 pytest + 前端构建）全绿 【test】
- [x] 6. 重启本地 `flywheel serve` 并通过实机只读/预检接口验证短闲聊 0 召回与技术提问正常召回 【real】
