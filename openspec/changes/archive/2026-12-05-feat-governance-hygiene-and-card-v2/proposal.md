# Proposal: 治理降噪、规则验证闭环与卡片适配器 v2

## Why

基于真实运行库与源码审计，当前飞轮在流水线主干跑通后暴露出七类结构性噪音与闭环断点：

1. **规则晋升产生脏触发词与 UI 导流文案污染**：`promote_observation()` 使用定宽 `[一-鿿]{2,6}` 正则把连续中文机械切成碎片触发词，且 `promote_retro_to_observation()` 把 UI 操作提示直接写入 `thinking_root_cause`，晋升后污染预检匹配。
2. **预检策略卡每轮重复轰炸且长提问误升执行模式**：`determine_anti_laziness_mode()` 只要输入长度 `>= 80` 即强制切换 `execution`（导致 80%+ 轮次注入完整执行契约），且同会话后续轮次每轮重复注入偏好卡、反偷懒卡与已展示规则。
3. **硬门禁误报淹没实时异常队列**：只读浏览器观测与轮询工具未纳入良性豁免列表，制造大量 `retry_loop` 误报；`high_risk_patterns` 未限定于命令执行类工具，导致纯文本与结构化输出工具中的字面文本触发 `high_risk_tool`；且短词白名单的子串匹配可能误豁免命令工具。
4. **规则试运行验证闭环断裂且轻微小错撑爆观察池**：客户端很少显式回传带 `applied_rule_ids` 的 `record_outcome`，大量规则长期停留在 `unverified_active`；同时模型当场自纠的一次性 `green_minor` 持续入池稀释了既有根因键复用窗口。
5. **分歧记录存在孤儿目标与重复堆叠**：P04 落库未校验 `target_type="rule"` 是否指向真实存在的规则，且重复的开放分歧会不断新增多条记录。
6. **工作区项目映射缺失且派单审核子会话占满队列**：缺少可配置的工作区到项目映射与外部 profile 映射加载，多仓库会话大量落入 `generic`；派单只读审核子会话缺少前缀排除与分诊归类。
7. **实战经验卡适配器破坏草稿结构且未启用轻记卡与事故防重**：`t5_adapter.py` 会静默丢弃草稿代码块与表格、按 `facts[:4]` 机械切段、截断 180 字并塞入占位废话；未接入 `project-practice-lite`（T5b）；事故卡缺少自动递增编号与同会话防重。

## What Changes

1. **规则晋升净化**（`core/activation.py`、`core/governance.py`）：替换定宽中文切片为语义短语切分，避免重复标题前缀；实时线索转观察不再抄入 UI 操作提示文案。
2. **会话级增量预检与去噪**（`core/policies.py`、`core/activation.py`、`storage/db/session_repo.py`、`profile/policies/*.yaml`）：取消 80 字强制升执行模式；同会话续轮跳过已注入偏好卡、反偷懒卡（仅首次从基线升级执行时补注）与已展示规则，并瘦身默认公共策略模板。
3. **硬门禁误报根治**（`profile/policies/hard_gates.yaml`、`core/retro_advisory.py`、`core/hooks.py`）：扩充浏览器只读/轮询工具豁免；短词白名单采用精确或分隔符边界匹配；高危命令扫描前置且仅对命令执行类工具生效。
4. **P02 自动回溯规则验证与停录 `green_minor`**（`core/pipeline/stage_pre_approval.py`、`core/pipeline/stage_post_approval.py`、`adapters/runners/*`）：P02 只读读取本批会话命中过的活跃规则并输出 `rule_evaluations` 候选，P04 结算时推进 `natural_pass_count` 或触发复发降级；P02 提示词与 P04 落库均过滤 `green_minor`。
5. **分歧目标校验与幂等去重**（`storage/db/rule_repo.py`、`core/pipeline/stage_post_approval.py`）：开放分歧按 `(target_type, target_id, normalized_counter_claim)` 去重；P04 拒绝不存在的 `rule` 目标并写审计事件。
6. **配置化项目映射与派单过滤**（`config.py`、`flywheel.yaml.example`、`core/triage.py`、`core/hooks.py`、`core/queue_service.py`）：支持 `workspace_project_rules` 配置与外部 `override_dir/project_mappings.yaml` 合并加载；完善 `exclude_content_prefixes` 派单子会话排除。
7. **Wiki 卡片适配器 v2**（`adapters/wiki/t5_adapter.py`、`router.py`、`validator.py`、`routing_models.py`、`gate.py`、`adapters/runners/prompts.py`）：保留草稿代码块与表格、按 H2 语义段映射且去占位废话；注册 `project-practice-lite`（T5b）；事故卡自动补齐 `NNN-` 编号、按同会话防重并保留草稿元数据；P03 抬高独立建卡门槛。

## Capabilities

### Modified Capabilities
- `control-plane-console`: 规则晋升触发词净化、会话级增量预检、硬门禁命令类限定与浏览器只读工具豁免、开放分歧幂等去重。
- `session-review-contract`: P02 只读注入会话预检规则以产出 `rule_evaluations` 候选、P04 结算自动推进自然验证或复发降级、停录 `green_minor` 观察并拒绝孤儿规则分歧。
- `distill-queue-pipeline`: 配置化工作区到项目映射（支持外部 `override_dir/project_mappings.yaml`）与派单子会话前缀排除。
- `knowledge-write-gate`: T5 实战卡保留代码块/表格与语义分段、正式启用 T5b 轻记卡、事故卡自动递增编号与同会话防重、P03 建卡准入收紧。

## Impact

- 后端：`config.py`、`core/{activation,governance,hooks,policies,retro_advisory,triage,queue_service}.py`、`core/pipeline/{helpers,stage_pre_approval,stage_post_approval}.py`、`adapters/runners/*`、`adapters/wiki/{t5_adapter,router,validator,routing_models,gate}.py`、`storage/db/{rule_repo,session_repo}.py`
- 默认模板与配置示例：`profile/policies/{anti_laziness,user_preferences,hard_gates}.yaml`、`flywheel.yaml.example`
- 测试：新增 `tests/test_governance_hygiene_and_card_v2.py` 并更新受影响契约测试
- 数据库表结构 / HTTP 路由数 / MCP 工具数 / 前端：无破坏性变更
