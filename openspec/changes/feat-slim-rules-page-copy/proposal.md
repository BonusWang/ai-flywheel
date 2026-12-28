## Why

「规则与规矩」页面的页头、执行规矩工作台与注入预览存在较多重复修饰语：说明、状态、空态、错误与提示文案偏长，用户需要扫过更长的句子才能看到约束与操作反馈；内置默认反偷懒策略的说明与规则也有可压缩的冗词。文案精简只降低阅读负担，不改变规则语义、模式路由、字段与任何交互行为。

## What Changes

- 精简 `frontend/src/pages/GovernancePage.tsx`、`frontend/src/components/rules/PolicyYamlTab.tsx`、`frontend/src/components/rules/PolicyPreviewPane.tsx` 的 68 条计数字符串（655 → 346 字，降 47.2%）；全部功能提示、状态、空态、错误与覆盖说明保留原意，页面标题、页签名称、策略名、预览模式标签、字段名、`policy_id`、结构键、后端状态值、按钮文案与 aria 标签不变；来源标签与保存状态等可见文案只缩短措辞并保留原意（如 `profile_override` 来源标签「个人配置覆盖」→「个人覆盖」、保存状态「与服务器一致」→「一致」，逐条见 `mapping.md`）。
- 精简内置 `profile/policies/anti_laziness.yaml` 的 `description`、3 条 `baseline.rules` 与 4 条 `execution.rules` 文案（402 → 343 字，降 14.7%）；`policy_id`、`name`、`version`、`enabled`、`tag`、规则条数与 22 个 `execution.trigger_keywords` 不变，逐条约束见 `mapping.md`。
- 固定同口径计数脚本与前后清单（见 `evidence/`）：公开默认页面（内置策略 343 + 前端 346）由 1057 → 689 字，降 34.8%；实际实例挂载外部个人覆盖包时页面文案由该覆盖包自行维护，不在本仓公开计数内，也不按 50% 宣称。
- 仅改文案与计数证据；不改后端、数据库、HTTP 路由、MCP 工具、配置键、字段契约与运行中配置。

## Capabilities

- `control-plane-console`: ADDED Requirement「规则与规矩页精简文案且交互语义不变」，钉住精简后的文案范围、功能提示保留、预览文本一致性与固定口径计数。
- `policy-studio`: ADDED Requirement「内置反偷懒策略文案精简且触发契约不变」，钉住默认策略的结构、22 个触发词、规则语义与渲染/路由不变。

## Impact

影响前端三个展示组件、内置默认策略 YAML 与变更目录证据文件；无数据模型、接口或运行时行为变化；公开仓库不写入个人路径、私有名称、外部覆盖包内容或凭据。
