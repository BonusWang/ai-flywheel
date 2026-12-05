# Tasks: 治理降噪、规则验证闭环与卡片适配器 v2

- [x] 1. 修复 `promote_observation` 中文切片与 `promote_retro_to_observation` UI 提示误抄，补充单测 【test】
- [x] 2. 移除 80 字强制升级执行模式，实现同会话 `preflight_activate` 增量注入并瘦身默认策略模板 【test】
- [x] 3. 扩充浏览器/只读工具良性名单、收紧短词边界匹配、将高危命令扫描限定于命令执行类工具且置于重试豁免之前 【test】
- [x] 4. 实现 P02 只读注入会话预检规则产出 `rule_evaluations` 候选、P04 自动结算验证状态，并停录 `green_minor` 观察 【test】
- [x] 5. 实现开放分歧幂等去重与 P04 孤儿规则目标拦截校验 【test】
- [x] 6. 支持 `workspace_project_rules` 配置与外部 `override_dir/project_mappings.yaml` 合并加载，完善派单子会话前缀排除 【test】
- [x] 7. 升级 `t5_adapter` 保留代码块/表格与语义分段、接入 `project-practice-lite`（T5b）、实现事故卡自动编号与同会话防重、更新 P03 建卡门槛提示词 【test】
- [x] 8. 运行 `python scripts/verify_repo.py --frontend` 与 `openspec validate --all --strict` 全量通过 【test】
- [x] 9. 基于真实配置与外部 `override_dir` 实测首轮/续轮 `preflight`、项目映射、硬门禁与服务接口冒烟 【real】
