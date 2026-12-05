# control-plane-console Delta Specification

## ADDED Requirements

### Requirement: 规则晋升触发词净化与客观根因
系统 SHALL 在错题观察晋升为试运行规则时提取完整短语触发词，并在实时异常线索转观察时记录客观根因待查描述，防止机械切片碎片与界面导流文案污染规则库。

#### Scenario: 连续中文标题不产生定宽碎片触发词
- **WHEN** `promote_observation` 晋升一条标题为连续中文的错题观察
- **THEN** 生成的规则 `triggers` 只包含语义短语或技术标识符，不出现定宽切片产生的残缺中文词，且标题不重复拼接 `避坑规则：`

#### Scenario: 实时线索转观察不抄入界面导流文案
- **WHEN** `promote_retro_to_observation` 将一条实时异常线索转入错题观察池
- **THEN** 写入的 `thinking_root_cause` 为客观待核查描述，不包含界面点击操作引导提示

### Requirement: 会话级增量预检注入与执行模式去噪
系统 SHALL 仅在显式请求或命中执行关键词时进入 `execution` 模式，并在同一会话后续轮次跳过已注入的偏好卡、已覆盖策略卡与已展示规则。

#### Scenario: 长文本普通提问不强制升为执行模式
- **WHEN** 用户发送超过 80 字但未命中执行触发词的讨论类提示
- **THEN** `determine_anti_laziness_mode` 返回 `baseline` 而非 `execution`

#### Scenario: 同会话续轮仅增量注入新增内容
- **WHEN** 同一 `session_id` 在同一模式下再次调用 `preflight_activate`
- **THEN** `compact_context` 不重复输出偏好卡、反偷懒卡与前序轮次已展示的相同规则，并在回执载荷记录去重标记；当 `session_id` 为空时仍输出完整卡片

### Requirement: 硬门禁良性豁免边界与命令类高危限定
系统 SHALL 将浏览器只读观测与轮询工具豁免于重试循环告警，限制短词白名单采用边界匹配，并仅对命令执行类工具执行高危模式观察（且优先级高于重试豁免）。

#### Scenario: 浏览器观测工具重复调用不触发重试告警
- **WHEN** 同一轮连续 3 次以上调用 `browser_snapshot` 或 `browser_wait_for`
- **THEN** Hook 不产生 `retry_loop` 异常线索

#### Scenario: 纯文本工具含高危字面文本不触发高危观察
- **WHEN** `StructuredOutput` 或文档编辑工具参数包含 `rm -rf` 或 `DELETE FROM`
- **THEN** Hook 不产生 `high_risk_tool` 信号

#### Scenario: 短词白名单不误匹配无关命令且不屏蔽高危观察
- **WHEN** 私有配置将短词 `Read` 放入 `ignore_tools`，或将某命令工具放入 `ignore_tools`
- **THEN** `thread_exec_command` 不被判定为良性工具，且命令工具携带高危模式时仍触发 `high_risk_tool` 观察

### Requirement: 开放分歧幂等去重
系统 SHALL 在记录 `open` 状态分歧时按 `(target_type, target_id)` 与标准化声明文本去重，防止重复反例反复堆叠。

#### Scenario: 同一目标的重复开放分歧复用既有记录
- **WHEN** 对同一 `(target_type, target_id)` 再次写入空白或标点差异的相同开放分歧声明
- **THEN** 系统复用既有 `dissent_id` 而不新增重复行；若原分歧已关闭，则允许新建
