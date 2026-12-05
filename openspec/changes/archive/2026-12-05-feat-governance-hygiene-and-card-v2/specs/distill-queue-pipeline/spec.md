# distill-queue-pipeline Delta Specification

## ADDED Requirements

### Requirement: 配置化工作区项目映射与外部覆写加载
系统 SHALL 支持通过 `sessions.triage.workspace_project_rules` 与外部 `profile.override_dir/project_mappings.yaml` 映射工作区路径到具体项目名，同时保持公开仓库默认配置零私有业务泄露。

#### Scenario: 外部项目映射准确归类多仓库会话
- **WHEN** `profile.override_dir/project_mappings.yaml` 声明了项目路径匹配规则，扫描器或 Hook 收到对应子仓库工作区路径
- **THEN** 会话被准确归类为目标项目名而非回落到 `generic`

#### Scenario: 缺失或损坏的外部映射文件安全回退
- **WHEN** `project_mappings.yaml` 不存在或格式无效
- **THEN** 配置加载不崩溃并保持默认分诊行为

### Requirement: 派单只读审核子会话前缀排除
系统 SHALL 在分诊阶段结合配置与外部映射中的 `exclude_content_prefixes` 排除派单只读子会话，不占用日均沉淀配额。

#### Scenario: 命中派单只读审核前缀的会话被排除
- **WHEN** 会话首条消息或标题命中配置的 `exclude_content_prefixes`
- **THEN** 分诊返回排除决定并映射为 `SUBAGENT_FRAGMENT` 原因码，不进入待处理队列
