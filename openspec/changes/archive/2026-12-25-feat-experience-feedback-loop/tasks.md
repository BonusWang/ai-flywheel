## 实施与验收

- [x] 1. 只读基线、接口约定和受保护路径核对【static】
- [x] 2. 纠偏、成功经验与候选去重和规划回归【test】
- [x] 3. 逐项知识归因、旧数据、版本重放及保鲜回归【test】
- [x] 4. 推荐对照、复发定位与治理建议【test】
- [x] 5. 结果工具、概览与前端联调【test】
- [x] 6. 交叉审查、仓库及前端门禁【test】
- [x] 7. 隔离审批、写入、拒绝及原文和索引回读【real】
- [x] 8. 真实客户端、分发及结果验证【real】
- [ ] 9. 每类至少十对可比自然交付的长期效果复核【real】
- [ ] 10. 经验写入声明不成立时只去掉声明、按普通写入保留并留痕（计划诊断、摘要、`experience_binding_dropped` 审计事件），批次不失败；单测与真实批次验证【test】【real】
  - 进展（2026-12-25）：实现与整批回归已通过（`tests/test_feedback_loop.py`，P03 诊断、摘要、审计事件均断言）；真实批次 `run-ed36a13ac6` PASS（7 项常规写入，1 项经验写入绑定，6 项普通写入原样通过，`unbound_experience_items=[]`）。后续真实批次 `run-5ff6d2bc32`（4 个有效 correction 候选全部绑定，8 项常规写入自动放行，`unbound_experience_items=[]`）与拆分批次 `run-47958210f7`（1 项经验写入绑定，`unbound=[]`）同样未自然触发。「声明不成立→去掉声明、保留普通写入」分支尚未在真实批次自然触发，待下一批次观察后再勾选。
- [x] 11. 经验写入由引擎绑定结构化候选快照（`PlannedWrite.experience`），模型只需 `experience_id` 与匹配的 `source_session_keys`；不再要求正文/载荷逐字携带；单测（含端到端 P03 回归）验证【test】，真实批次验证已补【real】
  - 进展（2026-12-25）：真实批次 `run-5ff6d2bc32` PASS——P02 产出 4 个有效 correction 候选，P03 的 3 项常规写入各带 `experience` 快照自动放行（`unbound=[]`、`dropped=[]`），第 4 个候选随敏感项拆分到 `run-47958210f7` 的 `doc-polish` Skill 写入绑定并在批准后落盘；4/4 候选全部绑定（改造前 `run-ed36a13ac6` 为 1/5），快照可见于 `workflow_runs.planned_writes_json`。
