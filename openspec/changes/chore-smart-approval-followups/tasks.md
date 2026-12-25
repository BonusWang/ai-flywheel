## 实施与验收

- [ ] 1. 控制台配置持久化与热生效全项验证：通过 `PUT /api/site/automations/schedule` 保存 `smart_auto_approve_incidents`、`smart_auto_approve_project_config`、`split_routine_and_sensitive`、`high_write_count_threshold`，核对 `GET /api/site/automations` 的 `policy` 透出、重启与热重载后取值一致且生效【real】
- [ ] 2. 超长 T5b 自动升格落盘真实验证：声明为 `project-practice-lite` 且归一化后超过 20 行的草稿在 P03 自动升格为 `project-practice-note`，项目笔记索引按重卡登记并写入落盘通过【real】
- [ ] 3. 分流子运行取消回退真实验证：拒绝 `trigger="approval_split"` 的敏感情项子运行后，子运行终态为 `CANCELLED`、零写入副作用，且主运行已结算的准入会话状态不变【real】
  - 进展（2026-12-25）：原任务 9 中「混合批次常规/敏感分流审批」已由真实批次验证（real）：主批 `run-5ff6d2bc32` 的 3 项常规写入自动放行并 PASS，派生 `trigger="approval_split"` 的 `run-47958210f7` 仅含敏感情项，负责人批准 3 项后于 12:03:11 PASS；上述 1–3 尚未验证，未勾选。
