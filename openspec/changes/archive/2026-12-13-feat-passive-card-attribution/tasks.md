# Tasks: Passive Card Attribution and Execution Reminder

- [x] 1. 在 `core/pipeline/helpers.py` 新增纯函数 `extract_cited_knowledge_paths`，覆盖完整相对路径、`/` 与 `\` 兼容、唯一文件名回退、泛化名/短词/同名歧义防误报、保序去重 【test】
- [x] 2. 在 `storage/db/knowledge_repo.py` 只读新增 `list_session_preflight_knowledge_pointers` 与 `list_session_explicit_knowledge_paths`，不改表结构、不动既有 FTS 查询 【test】
- [x] 3. 在 `core/pipeline/stage_post_approval.py` 的 P05 结算中做被动归因：只归因 `processed` 会话、显式回执路径不重复、审计事件幂等、失败不阻塞结算，并在节点载荷/摘要记录 `passive_cited_cards` 【test】
- [x] 4. 在 `core/activation.py` 的 `preflight_activate` 中，仅 `execution` 模式且命中规则时追加一行收尾提醒，不放水 `ReceiptService` 的显式证据门槛 【test】
- [x] 5. 新增 `tests/test_passive_attribution_and_reminder.py`，覆盖路径匹配、只读查询、P05 归因与二次结算幂等、显式回执去重、提醒开/关条件 【test】
- [x] 6. 运行 `python -m pytest tests/test_passive_attribution_and_reminder.py tests/test_workflow_orchestration.py tests/test_flywheel_core.py tests/test_arch_invariants.py -q` 与 `openspec validate --all --strict` 并保持全绿 【test】
- [ ] 7. 在隔离数据目录做一次真实批次：preflight 推送卡片 → 会话引用卡片 → P05 被动归因 → 二次结算不重复；核对节点载荷、`knowledge_card_metrics` 与审计事件 【real】
