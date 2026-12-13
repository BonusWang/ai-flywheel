# 预检知识检索静音门与相关性门控增量规格

## ADDED Requirements

### Requirement: 预检自动知识召回执行短闲聊静音门与相关性门控
系统 SHALL 将自动预检知识召回（`preflight_activate`）与直调搜索解耦，通过 `search_knowledge_fts(..., preflight_mode=True)` 执行两层门控：
- **短闲聊静音门**：对纯确认词、数字编号回复及不含有效技术实体的口语提示词，`extract_preflight_signal_terms` MUST 返回空列表，预检直接跳过 FTS 查询并返回 0 篇卡片，同时在回执载荷记录 `knowledge_retrieval_silenced: true`；
- **相关性门控**：使用过滤高频口语停用词后的信号词检索，并结合元数据（`title`/`description`/`tags`）命中、技术 ASCII 标识符命中与按语料规模 `log(N)` 缩放的 BM25 阈值过滤低相关正文偶发命中（小语料库 `< 20` 篇不强卡 BM25 绝对值，保持单测与冷启动兼容）；
- **向后兼容**：`search_knowledge_fts(query, limit=...)` 默认 `preflight_mode=False` MUST 保持原有直调检索行为不变。

#### Scenario: 短闲聊、确认句与离题提问在预检中静音不注入卡片
- **WHEN** `preflight_activate` 收到“好的 谢谢”“继续”“1.授权 2.继续开第三步”“今天天气怎么样”等短闲聊或离题提问
- **THEN** `knowledge_hits` MUST 为空列表，`compact_context` MUST 不包含 `[关联知识指针]`

#### Scenario: 长短技术提问在预检中准确召回关联知识卡片
- **WHEN** `preflight_activate` 收到完整技术排查句或短技术词（如“SQLite 写锁”“verify_repo”“飞书审批卡片”）
- **THEN** 对应主题知识卡片 MUST 出现在 Top-4 `knowledge_hits` 中，且不包含已归档卡片
