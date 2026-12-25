# Tasks: 智能审批分层放行、同批常规与敏感分流及 T5b 自动升格写前预检

- [x] 1. 编写 OpenSpec 变更文档（`proposal.md`、`specs/workflow-orchestration/spec.md`、`specs/knowledge-write-gate/spec.md`、`design.md`、`tasks.md`）并通过 `openspec validate --all --strict` 校验 【static】
- [x] 2. 在 `plugins/wiki_schema/t5_adapter.py` 实现 T5b 超 20 行（`T5B_MAX_BODY_LINES`）自动升格为 T5（`project-practice-note`），并在 `tests/plugins/test_t5b_auto_promote.py` 覆盖短卡保留、超长卡升格及写前校验通过 【test】
- [x] 3. 在 `config.py` 与 `flywheel.yaml.example` 新增 3 个默认关闭的分层/分流配置项，扩展 `models.is_sensitive_write`、`PipelineContext.needs_manual_approval`、P03 规范化与飞书/Webhook 通道保持判定一致及私密/凭据硬护栏 【test】
- [x] 4. 在 `core/pipeline/stage_pre_approval.py` 实现 T5b 升格类型同步与归一化后只读 `validate_document` 静态预检（失败落入 `unrouted_docs` 且原因码为 `pre_write_validation_failed`） 【test】
- [x] 5. 在 `core/pipeline/coordinator.py` 实现 `smart` 模式下同批常规与敏感情项分流执行（主批落盘 `PASS` 后派生 `trigger="approval_split"` 仅含敏感情项的子运行，批准仅写敏感项、拒绝不回退主批已结算会话）并补全 `tests/test_smart_approval_split.py` 【test】
- [x] 6. 在 `core/automation.py` 与 `routes/automations.py` 通过既有 `GET /api/site/automations` 与 `PUT /api/site/automations/schedule` 暴露并校验 4 个智能审批分层字段 【test】
- [x] 7. 更新前端 `frontend/src/types.ts`、`frontend/src/lib/labels.ts`（`approval_split: '敏感情项分流'`）、`frontend/src/api.ts` 与 `frontend/src/pages/AutomationsPage.tsx`（`smart` 分层开关、阈值输入、策略摘要与硬护栏提示）并通过 `npm run build` 验证 【test】
- [x] 8. 合并全部变更后运行全仓门禁 `python scripts/verify_repo.py --frontend` 与形式化不变量检查（11/11 PASS） 【test】
- [ ] 9. 重启本地 `flywheel serve` 并完成真实运行验证：控制台配置持久化与热生效、超长 T5b 自动升格落盘及混合批次常规/敏感分流审批与取消回退核验 【real】
  - 进展（2026-12-25）：混合批次常规/敏感分流审批已由真实批次验证（real）——主批 `run-5ff6d2bc32` 的 3 项常规写入自动放行并 PASS，派生 `trigger=approval_split` 的 `run-47958210f7` 仅含敏感情项，负责人批准 3 项后于 12:03:11 PASS。控制台配置持久化与热生效全项、超长 T5b 自动升格落盘、取消回退尚未验证，未勾选；发版时拆到 `chore-smart-approval-followups` 继续跟踪。
