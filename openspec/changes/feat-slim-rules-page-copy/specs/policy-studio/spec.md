# policy-studio Delta Specification

## ADDED Requirements

### Requirement: 内置反偷懒策略文案精简且触发契约不变
内置 `profile/policies/anti_laziness.yaml` SHALL 保持策略结构与触发契约不变，仅精简 `description` 与规则文案：
- `policy_id`、`name`、`version`、`enabled` 与 `tag` MUST 保持原值；`baseline.rules` MUST 仍为 3 条，`execution.rules` MUST 仍为 4 条；
- `execution.trigger_keywords` MUST 保持原 22 个、唯一且集合不变；
- 精简后的每条规则 MUST 保留原约束语义：权威源与实现、四档证据等级（`real`/`test`/`static`/`unknown`）与缺证/冲突/阻塞暴露；改前验收与消费者终点行为验真、真实调用与授权、同因失败停试/换路、写改清边界与替换语义/资产隔离/回读；
- `render_anti_laziness_text` 与 `render_anti_laziness_card` 的段落标签、模式分流与空策略行为 MUST 不变；`determine_anti_laziness_mode` MUST 继续按既有触发词与优先级路由。

#### Scenario: 内置策略结构与触发词不变
- **WHEN** 读取内置 `anti_laziness` 策略
- **THEN** `version` 为 `2.0.0`，`baseline.rules` 长度为 3、`execution.rules` 长度为 4，`execution.trigger_keywords` 为 22 个唯一值且包含 `沉淀`、`构建`、`压测`、`导入`

#### Scenario: 执行路由与注入段落不变
- **WHEN** 任务命中执行触发词（如「修复登录超时」或 `fix the login timeout`），或任务为未命中触发词的普通长文本
- **THEN** `determine_anti_laziness_mode` 分别返回 `execution` 与 `baseline`，`render_anti_laziness_text` 仍输出原段落标签与对应规则条数，执行模式包含基线段与执行段

#### Scenario: 固定口径统计不超过基线
- **WHEN** 对变更目录 `evidence/policy_baseline.yaml`、当前 `profile/policies/anti_laziness.yaml` 与 `evidence/frontend_after.json` 运行 `evidence/count_copy.py`
- **THEN** 内置策略总长度 MUST 不高于基线 402 字（本次 343 字），公开默认页面合计 MUST 不高于基线 1066 字（本次 673 字）
