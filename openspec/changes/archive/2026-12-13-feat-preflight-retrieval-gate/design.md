# Design: Preflight Knowledge Retrieval Silence & Relevance Gate

## 1. 为什么用 `preflight_mode=True` 而不是直接收紧 `search_knowledge_fts`

- **备选方案 A**：直接把 `search_knowledge_fts` 改成严格门控。缺点：人工在搜索框输入单词查找笔记或历史单测直调 `search_knowledge_fts("互斥锁")` 时会变严格甚至失召回。
- **备选方案 B（采用）**：保留 `search_knowledge_fts(..., preflight_mode=False)` 既有语义，仅 `preflight_activate` 传入 `preflight_mode=True`，专治自动上下文注入的噪声污染。

## 2. 为什么 BM25 阈值必须按 `log(N)` 缩放且对小语料豁免

- SQLite FTS5 的 `bm25()` 随 `log(corpus_docs)` 变化：在 800+ 篇真实 Wiki 下高相关文档为 `-15` 到 `-42`，而在 1～5 篇的冷启动或单测知识库下 IDF 接近 0，BM25 仅 `-0.5` 到 `-2.0`。
- 因此将 BM25 门控限定在 `corpus_docs >= 20` 且系数乘以 `log(corpus_docs)`，同时对命中元数据（`title`/`description`/`tags`）或精确 ASCII 技术标识符的短查询（如 `verify_repo`、`SQLite 写锁`）给予更友好的门槛，对纯正文命中要求更高重叠与更强 BM25。

## 3. 离线评测集设计

- `tests/test_preflight_retrieval_gate.py` 构造 28 篇完全脱敏的合成 Wiki（11 篇主题技术卡 + 17 篇含常见口语词的背景干扰卡），固化 15 条静音查询 + 15 条技术召回查询，确保后续任何检索或分词改动都有确定性回归保护。
- 实机验证：离线对比真实本地 `data/flywheel.db` 上 30 条脱敏查询，实测静音 15/15、召回 15/15，再重启 `flywheel serve` 通过真实 `/api/site/preflight` 验证。
