## 实施与验收

- [ ] 9. 每类至少十对可比自然交付的长期效果复核【real】
- [ ] 10. 经验写入声明不成立时只去掉声明、按普通写入保留并留痕（计划诊断、摘要、`experience_binding_dropped` 审计事件），批次不失败；单测与真实批次验证【test】【real】
  - 进展（2026-12-25）：实现与整批回归已通过（`tests/test_feedback_loop.py`，P03 诊断、摘要、审计事件均断言）；真实批次 `run-ed36a13ac6` PASS（7 项常规写入，1 项经验写入绑定，6 项普通写入原样通过，`unbound_experience_items=[]`）。后续真实批次 `run-5ff6d2bc32`（4 个有效 correction 候选全部绑定，8 项常规写入自动放行，`unbound_experience_items=[]`）与拆分批次 `run-47958210f7`（1 项经验写入绑定，`unbound=[]`）同样未自然触发。「声明不成立→去掉声明、保留普通写入」分支尚未在真实批次自然触发，待下一批次观察后再勾选。
