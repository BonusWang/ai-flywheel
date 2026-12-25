# control-plane-console Specification

## ADDED Requirements

### Requirement: 门户 API 拒绝未知请求体键与未知查询参数

控制面 `/api/site/*` 接口 SHALL 对发送方传入的未知请求体键与未知查询参数显式报错（HTTP 422），MUST NOT 返回 200 并静默丢弃。

- 门户请求体模型（列表过滤、排程更新、知识保鲜、批量状态、启动批次、审批 / 拒绝、队列操作、分歧、规则迁移、策略预览与保存、蒸馏、飞书自检）MUST 设置 `extra="forbid"`，OpenAPI 对应组件 schema MUST 体现 `additionalProperties: false`；未知请求体键 MUST 返回 422 且 `detail` 指明该键；
- `/api/site/*` 路由 MUST 校验查询参数：未知查询参数返回 422，`detail` 包含 `message`、`unknown` 列表与 `allowed` 列表；已声明的查询参数照常生效；
- 非 `/api/site/` 前缀的公开接口（如 `/health`）与 MCP 工具和门户共用的请求模型（`RegisterSessionRequest`、`PreflightRequest`、`CreateRuleRequest`、`ReportSignalRequest`、`RecordOutcomeRequest`）MUST 保持原有开放语义（`extra="ignore"`），新增字段不得成为破坏性变更。

#### Scenario: 未知请求体键返回 422

- **WHEN** 客户端向任一门户请求体端点提交包含未知键（如 `unknown_filter`）的 JSON
- **THEN** 返回 HTTP 422，响应 `detail` 指明该未知键，且对应 OpenAPI 请求体 schema 标记 `additionalProperties: false`

#### Scenario: 未知查询参数返回 422 并列出允许值

- **WHEN** 客户端请求 `GET /api/site/queue?proejct=alpha`（拼错筛选键）
- **THEN** 返回 HTTP 422，`detail.unknown` 包含 `proejct`，`detail.allowed` 包含已声明的 `project`；以 `?project=alpha` 请求照常返回 HTTP 200

#### Scenario: 声明过的查询参数与公开接口不受影响

- **WHEN** 客户端用已声明查询参数请求门户端点，或请求 `/health` 时附带任意查询参数
- **THEN** 照常返回 HTTP 200

#### Scenario: MCP 共用请求模型保持开放

- **WHEN** 检查 MCP 工具与门户共用的请求模型配置
- **THEN** 其 `extra` 保持 `ignore`，新增字段不会因未知而被拒绝

### Requirement: 配置热更新拒绝未知顶层配置段与非映射段

`update_runtime_config` SHALL 在合并前校验补丁的顶层结构：补丁中出现当前配置不存在的顶层段、把非映射配置段作为补丁传入、或补丁段的取值不是映射时 MUST 抛出 `ValueError`，`PUT /api/site/config` 相应返回 HTTP 400 且不修改配置；已声明的顶层段与合法取值 MUST 照常更新并返回 HTTP 200。

#### Scenario: 未知配置段返回 400 而非静默 200

- **WHEN** 客户端向 `PUT /api/site/config` 提交 `{"no_such_section": {"enabled": true}}` 或把 `workflow` 赋为字符串
- **THEN** 返回 HTTP 400 且 `detail` 指明未知段或非映射段；提交 `{"workflow": {"approval_mode": "smart"}}` 照常返回 HTTP 200
