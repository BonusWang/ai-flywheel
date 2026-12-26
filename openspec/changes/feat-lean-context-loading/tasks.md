# Tasks: 精简预检上下文加载

## 阶段 0：提案与共享脚手架（维护者）

- [x] 1. 创建 OpenSpec 变更 `feat-lean-context-loading`（proposal / specs / design / tasks）并通过 `openspec validate feat-lean-context-loading --strict` 【static】
- [x] 2. 在 `config.py` 新增 `LeanContextConfig` / `ContextBudgetConfig` 与 `FlywheelConfig.lean_context`，在 `flywheel.yaml.example` 同步新增 `lean_context` 段，`tests/test_arch_invariants.py` 配置模板双向对齐通过 【test】

## 阶段 1A：知识范围与召回（Worker A）

- [x] 3. `storage/db/knowledge_repo.py`：`preflight_mode=True` 时在排序前按项目过滤（当前项目 + `generic`），空 `project_id` 归为 `legacy-unscoped` 排除，零帮助高曝光卡禁入，`limit` 作为上限；返回按原因排除的计数 【test】
- [x] 4. `core/activation.py` 知识检索调用段：读取 `lean_context` 配置传入检索，使用 `knowledge_max_pointers`，回执写入 `knowledge_scope`（`enabled`、`project`、`cross_project_excluded`、`unscoped_excluded`、`zero_help_excluded`、`returned`） 【test】
- [x] 5. 提供 `legacy-unscoped` 文档只读清单（既有知识列表按空 `project_id` 过滤），不自动回填 【test】
- [x] 6. 新增 `tests/test_lean_knowledge_scope.py`：跨项目排除、无项目排除、零帮助禁入、直调搜索不受影响、开关关闭回到旧行为 【test】
- [x] 7. 更新 `tests/test_preflight_retrieval_gate.py` 夹具的项目字段，保证 15 条技术提问在开关开启时仍召回目标卡、15 条闲聊仍静音 【test】
- [x] 8. 新增只读回放脚本 `scripts/replay_knowledge_scope.py`：读取最近 N 条回执的项目与 `knowledge_pointers`，对照索引与卡片台账分类，输出开关开启时会被跨项目 / 无项目 / 零帮助规则排除的指针数与归零回执数（回执只存任务指纹，不存原文） 【real】
- [x] 9. 运行 `python scripts/verify_repo.py` 全绿，并把回放脚本在本地运行库上的输出摘录进报告 【test】【real】

## 阶段 1B：派发收紧、策略块、预算与 P02（Worker B）

- [x] 10. `core/activation.py` Skill 打分：主要命中（rule-bound / 名称）决定资格，描述词只排序，所有模式统一截取 `skill_max_per_turn`，回执写 `skills_considered` 【test】
- [x] 11. `core/activation.py` 规则匹配：项目作用域规则优先，generic 规则需 `rule_generic_min_hits` 个信号命中，回执写 `rules_generic_excluded` 【test】
- [x] 12. `core/activation.py` 策略块：策略卡与偏好卡归并为单一策略块，段落按原条件输出，回执写 `policy_block_hash`，响应体 `policy_card` / `user_preferences_card` 与既有偏好哈希不变 【test】
- [x] 13. `core/activation.py` 分层预算：按 `context_budget` 组装，固定顺序裁剪，核心行与收尾提醒不可裁剪，回执写 `context_budget` 与 `elapsed_ms`；开关关闭时只记账不裁剪 【test】
- [x] 14. `config.py` `ApiRunnerConfig` 与 `flywheel.yaml.example` `runner.api` 新增 `p02_max_skills`（15）、`p02_max_observations`（10）、`p02_max_preflight_rules`（10） 【test】
- [x] 15. `core/pipeline/prompts.py` 与 `stage_pre_approval.py`：Skill 摘要按与本批会话文本重合度 Top-K（描述截 60 字）、observations 与 preflight rules 截取 Top-K 且规则只含本批实际命中 【test】
- [x] 16. `core/pipeline/prompts.py`：头尾摘录预算改为 `p02_session_char_limit` 各 50%，移除 7800 / 7800 常量封顶 【test】
- [x] 17. 新增 `tests/test_lean_dispatch_budget.py` 与 `tests/test_p02_lean_context.py`，并更新受影响的既有 `compact_context` / P02 断言 【test】
- [x] 18. 新增只读度量脚本 `scripts/measure_context_budget.py`：对任务样本文件（默认内置脱敏样本）在本地运行库上以开关开 / 关组装 `compact_context`，输出字数分位数、各层字数与裁剪项 【real】
- [x] 19. 运行 `python scripts/verify_repo.py` 全绿，并把度量脚本在本地运行库上的输出摘录进报告 【test】【real】

## 阶段 2：集成（维护者）

- [x] 20. 在集成分支合并 Worker A / B 的任务分支，解决 `core/activation.py` / `config.py` / `flywheel.yaml.example` / 既有测试的冲突，核对无个人路径与私有名 【static】
- [x] 21. 运行 `python scripts/verify_repo.py`、`openspec validate --all --strict` 与两个回放脚本，记录集成后数字 【test】【real】

## 阶段 3：独立审核（Codex）

- [x] 22. Codex 独立审核：范围与 specs 一致、过滤与预算真实生效、审批 / 写入 / 回执证据门槛无回归、证据等级不虚标、公仓无个人路径；被打回则整改后最多再审一轮 【static】

## 阶段 4：落地与归档（维护者）

- [x] 23. 落地到 `main`，重启本地 `serve`，用真实 preflight 请求核验 `knowledge_scope`、`context_budget`、`elapsed_ms` 出现在新回执中且注入内容符合预期 【real】
- [ ] 24. 归档变更并更新基线 specs 【static】
