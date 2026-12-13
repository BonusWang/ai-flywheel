# Proposal: Preflight Knowledge Retrieval Silence & Relevance Gate

## Why

对运行库最近 200 次 `preflight_receipts` 做只读分布统计后发现：
- **199 / 200（99.5%）** 的预检请求均顶满 `limit=4` 塞入 4 篇知识卡片，平均每次 3.98 篇；
- 拿 6 条短确认/闲聊（如“好的 谢谢”“继续”“帮我看看这个问题”）离线回放当前 `search_knowledge_fts`，**6/6 全部命中 4 篇无关卡片**。

根因在于 `storage/db/knowledge_repo.py` 的 `search_knowledge_fts` 同时服务人工搜索与自动预检注入，但自动预检缺少两层保护：
1. 没有短闲聊/确认句静音门，导致无技术实体的口语回复也触发检索；
2. 没有中文高频口语二字词过滤与按语料规模缩放的元数据/BM25 相关性门控，正文偶发命中一两个常见词就能塞满 4 篇卡片，造成上下文噪声（Context Rot）。

## What Changes

1. `backend/ai_flywheel/storage/db/schema.py`：新增纯函数 `extract_preflight_signal_terms()` 及停用词/闲聊词表，剥离纯确认语、高频口语二字词和通用英文虚词，识别无有效技术信号的提示词并返回空列表。
2. `backend/ai_flywheel/storage/db/knowledge_repo.py`：`search_knowledge_fts` 增加向后兼容的可选关键字参数 `preflight_mode: bool = False`（默认 `False` 保持人工/既有直调搜索不变）；`preflight_mode=True` 时走 `_search_knowledge_fts_preflight`，先过短闲聊静音门，再对语料库规模 `>= 20` 篇的场景执行按 `log(N)` 缩放的元数据/ASCII 标识符/正文 BM25 相关性门控。
3. `backend/ai_flywheel/core/activation.py`：`preflight_activate` 改为调用 `search_knowledge_fts(req.task, limit=4, preflight_mode=True)`，并在回执 `payload` 中记录 `knowledge_retrieval_silenced` 标记以便观测静音率。
4. `tests/test_preflight_retrieval_gate.py`：新增 30 条脱敏离线回归评测集（15 条短闲聊/离题确认必静音 + 15 条长短技术提问必召回目标卡片），并覆盖小语料库与直调搜索向后兼容。

## Capabilities

### Modified Capabilities
- `control-plane-console`: 自动预检知识召回具备短闲聊静音门与语料规模自适应的相关性门控，无相关卡片时宁缺毋滥返回空列表，并沉淀脱敏离线评测回归集。

## Impact

- 后端：`backend/ai_flywheel/storage/db/schema.py`、`backend/ai_flywheel/storage/db/knowledge_repo.py`、`backend/ai_flywheel/core/activation.py`
- 测试：`tests/test_preflight_retrieval_gate.py`
- 数据库表结构 / HTTP 路由数 / MCP 工具数 / 前端：无变更
