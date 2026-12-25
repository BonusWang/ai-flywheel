# Tasks: fix-p04-approved-plan-stability

- [x] 1. 移植快照的 5 条 P04 稳定性回归（忽略主管服务身份特性）并在当前 `main` 上执行，确认 4 failed / 1 passed 及每条的失败原因【test】
  - 基线证据：`test_p04_writes_the_approved_t5b_snapshot_after_the_date_rolls_over` 通过（仅因 P04 再次归一化命中 `validate_document.ok` 短路）；其余 4 条分别暴露 #01 原稿被升格为 30 行 T5、来源重复、入口不校验、P03 未记 unrouted（evidence.md §2）
- [x] 2. T5b 渲染按 20 行预算收敛（不提升原稿 H3 小标题、草稿已写来源不重复追加），仍超 20 行时保留自动升格 T5；同步 `_practice_card_body` 来源去重与 26→24 行边界断言【test】
  - 回归：`test_t5b_normalization_of_a_draft_with_subheadings_is_valid_and_idempotent`、`test_t5b_normalization_does_not_duplicate_a_source_the_draft_already_states`、`tests/plugins/test_t5b_auto_promote.py`（evidence.md §3）
- [x] 3. 在 `WikiGate.normalize_planned_document` 返回前校验规范化结果，仍不合规时返回 `None`；P03 将其记入 `unrouted_docs` 而不进入批准快照【test】
  - 回归：`test_normalize_planned_document_returns_none_when_the_normalized_page_is_still_invalid`、`test_p03_reports_an_unlandable_document_as_unrouted_instead_of_approving_it`（evidence.md §3）
- [x] 4. P04 对已批准 `knowledge_doc` 不再调用归一化入口，固定写入批准快照路径与正文，保留路由复核、增量合并标记与索引范围比对；新增 P04 不调用归一化的回归【test】
  - 回归：`test_p04_writes_the_approved_t5b_snapshot_after_the_date_rolls_over`、`test_p04_does_not_call_normalize_after_approval`（evidence.md §3）
- [x] 5. 刷新 `knowledge-write-gate` 与 `workflow-orchestration` delta（`MODIFIED` 块带全原场景，`workflow-orchestration` 新增 P04 批准快照需求），并更正 `feat-smart-approval-split-and-t5b-precheck` 中 P04 再次调用的过期表述【static】
  - 证据：`openspec validate --all --strict` 全部通过；原场景清点见 evidence.md §5（evidence.md §5）
- [x] 6. 运行定向套件与全量门禁 `python scripts/verify_repo.py --frontend`、`openspec validate --all --strict` 并记录真实数字【test】
  - 结果：定向套件 `250 passed in 83.08s`；门禁 hygiene PASS（574 files clean）、openspec PASS（19 passed, 0 failed）、pytest `1563 passed in 380.46s`、frontend PASS；evidence.md §4 与 §6
  - 现役真实批次补充（real，2026-12-25，serve 运行 `b987e09`，`run-9e747dc22e`）：daily 批次 8 项常规写入由 smart 分流自动放行、1 项敏感情项拆到 `run-9c0b3a98f3` 待审批；主批次 P04 写入 7 篇笔记 + 1 条规则后 PASS，P07 交付 `Webhook=PASS (200)`。跨日批准场景在新代码上仍未实机复现，本变更的 test 级结论不变。【real】
