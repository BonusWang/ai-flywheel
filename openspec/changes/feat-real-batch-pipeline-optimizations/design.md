# Design: 真实批次闭环吞吐、门禁与召回全链路优化

## Architecture & Invariants

- 严格遵守 P00–P07 副作用矩阵：P00–P03 对知识库、规则、错题观察池与 Skill 保持只读；P04 为唯一受控写入阶段；P05 仅结算会话、待复盘项、核心索引卡与批量 FTS 重建。
- 不修改 SQLite 表结构 DDL（`docs/schema.sql` 保持一致），仅在 `MigrationsMixin._init_schema` 中执行幂等数据收敛。
- 所有新增配置项同时落盘 `config.py` 与 `flywheel.yaml.example`，且默认值保持对既有测试与部署的向后兼容。

## Key Technical Decisions

### 1. 多模板领域页 `wiki_route.knowledge_kind`
- `_declared_route()` 解析可选 `knowledge_kind`，仅非空时写入字典，保持未声明时字典结构不变。
- `_domain_template(domain, content, *, declared_kind="")` 保持 2-tuple 返回签名兼容 `gate.py` 等调用方，在 `_evaluate_deposit_route` 中为缺失类型发射独立原因码 `template_kind_missing`。

### 2. Preflight 去重与低价值卡收敛
- `preflight_activate` 读取 `db.list_session_preflight_knowledge_pointers(session_key)` 并传入 `search_knowledge_fts(..., exclude_paths=..., project=...)`，避免单会话多轮重复推送同一卡片。
- `PREFLIGHT_GENERIC_TECH_ASCII` 仅限制通用技术词触发单字阈值放宽或充当低行动价值/高曝光零帮助卡的 distinctive 元数据命中，不剥夺其正常搜索词资格。
- `is_expired` 警告路径保持不变，确保到期卡片在强相关场景下仍能按契约附带提醒。

### 3. P00 零写快路径与 WAL 调优
- `_open_connection()` 对每条连接执行 `PRAGMA synchronous=NORMAL;`，匹配 WAL 模式官方最佳实践。
- `_on_archive_locked()` 在校验 `existing.opt_out`、项目未升级、文件 `(path, mtime_ns, size)` 一致且 `_is_unchanged()` 为真时直接返回 `unchanged`，跳过 `upsert_session` 与全文读取；任何文件变更、撤回或重建均使快路径自动失效。

### 4. P04 合批 D2 Postflight 与逆序全批回滚
- `KnowledgeAdapter` 提供 `DeferredWriteRollback`、`rollback_deferred_writes` 与 `finalize_batch_postflight`。
- 当 `batch_postflight=True` 且本批 `knowledge_doc` 数量 > 1 时，P04 在循环前执行 1 次 `run_preflight()`，每篇文档仍独立完成隐私门禁、写前 schema 校验、原子写入、回读校验与 `topic_lint` 并记录 preimage；循环结束后统一执行 1 次 `run_postflight(batch_gate, all_paths, baseline=...)`。
- 失败时按**逆序**恢复每条记录的文档与索引 preimage，确保同一批内连续修改同一共享索引（如 `笔记索引.md`）也能逐层精确回退到批前字节，随后调用 `resync_after_rollback`。

### 5. P01/P02 容量、碎片底线与相关性召回
- `P02_MAX_SESSIONS` 调高至 12，使 `workflow.max_sessions_per_run`（默认 10）与 `max_chars_per_run` 成为真实治理边界。
- `triage_session` 为 `has_open_retro=True` 增加 `min(150, cfg.min_chars)` 硬底线。
- `select_relevant_observations` 在保留高优先级槽位的前提下，用当前批次会话的 token 重合度对全量 observing 池排序，取前 30 条传入提示词，不破坏既有 4 字段隐私白名单。

### 6. P03 Skill 节流与上限
- `_plan_from_items` 在启用 `skill_create_weekly_only`（且 `phase == "daily"`）或 `max_skill_writes_per_run > 0` 时，将超出或延后的合法 `skill_improvement` 写入 `PlanDiagnostics.deferred_skill_candidates` 而非按格式错误失败整批。
