## Context

两条 `graduate_to_code` 规则要求把「零结果必须有阳性对照与扫描计数」和「跨侧契约常量来自单一事实来源、未知键不静默丢弃」落成确定性护栏。仓库现状是：门禁没有任何检查器自检，也没有扫描数下限；Wiki 写门禁的校验函数没有集中登记的必坏样本；前后端共享枚举靠手抄；门户请求体与查询参数静默忽略未知键。

## Goals / Non-Goals

- Goals：门禁能证明自己的检查器仍会拦截；空扫描或错目录必失败；Wiki 写门禁的每个 problem code 与检查器有必坏样本；共享枚举从后端导出且漂移即红；门户未知请求键/查询参数显式 422，配置热更新未知段显式 400。
- Non-Goals：不退役两条文本规则（维护者决定）；不重构整个前端类型；不收紧 MCP 公开工具契约；不触碰数据库、规则状态、`flywheel.yaml`、真实 Wiki 或本机服务。

## Decisions

### D1. 自检既在 `verify_repo.py` 进程内每次运行，也由 pytest 强制覆盖注册表全量

两者都做。`verify_repo.py` 的 `check_guardrails()` 是首项检查，任何一次门禁调用都无法跳过（`--core-only` 也一样）；pytest 的 `tests/test_guardrail_positive_controls.py` 再对活清单做完整性断言（`PERSONAL_PATH_PATTERNS`、`_credential_patterns()` 标签、生产 sleep hook token、validator 源码中的全部 issue code、postflight code、检查器家族）。只跑 pytest 会被 `--core-only` / 直接跑脚本绕过；只跑注册表则新加的 validator code 或卫生模式可以不被登记。代价是每次门禁多一次进程内探针运行（约数秒），收益是两条绕行路径都被堵死。

### D2. 纯结构谓词抽取到 `scripts/arch_guards.py`（仅标准库）

注册表要在不安装包的情况下把必坏样本喂给每一条不变量谓词，因此把 `runtime_cycles`、层级方向、插件隔离、共享叶子向上依赖、重复方法、mixin 冲突、遗留 shim、ad-hoc frontmatter、敏感度解析重复、前端 `fetch` / `EventSource` / `catch (e: any)` / `as any` 这些纯函数搬到 `scripts/arch_guards.py`；`tests/test_arch_invariants.py` 改为委托同一实现（不再保留两份逻辑），并新增契约钉住 `DEFAULT_CONCRETE_PLUGINS == plugins.contracts.PLUGIN_NAMES`。样本全部是内存中的源码片段，不读真实 Wiki 或数据库。

### D3. 最小扫描数下限以当前树实测为准

2026-12-25 在 v1.0.0 公共树上实测：卫生扫描 565 个文件 → 下限 500；pytest 1557 通过（其中 `tests/plugins` 296）→ 全量 1500、`--core-only` 1200；OpenSpec 校验 17 项 → 下限 10；前端 Vite 转换 1650 模块 → 下限 1500。下限留在实测值下方但远高于「目录缺失 / glob 失效 / 过度排除」会得到的 0–几十。代价是大规模删文件或删测试时需要同步下调常量；这是有意的显式动作，并在常量注释写明依据。

### D4. 凭据形态失败关闭，且修复被阳性对照暴露的失效正则

`_credential_patterns()` 导入失败或没有任何凭据形态时抛 `GateError`，不再返回 `[]`。补阳性对照时发现 `PERSONAL_PATH_PATTERNS` 的私有知识库仓形态写成 f-string 里的 `[\\/]{1}`，被格式化成字面量 `1`，该正则从未命中；改为字符串拼接的 `[\\/]+` 并在注释标明由阳性对照发现。

### D5. `scan_project_practice_cards` 缺目录抛 `WikiGateError` 并回填扫描统计

去重守卫用这次扫描回答「这张卡是否已在磁盘上」；项目目录缺失若返回空列表，等于静默关掉去重。改为抛 `WikiGateError`（调用方 `_with_practice_dedup` 只在路由已确认项目目录后调用，因此正常路径不受影响）。函数接受可选 `stats` 字典回填 `root` / `scanned_files` / `scanned_cards`，`RouteContext.list_practice_cards` 签名放宽为 `Callable[..., ...]`，`router.evaluate_route` 把 `practice_scan` 写入路由证据。原有逐字比较 `decision.evidence == {...}` 的测试改为逐键断言并核对 `practice_scan`。选「报错」而不是「返回空 + 警告」是因为零结果不得被读作干净。

合并 main 后 `WikiGate.normalize_planned_document` 增加了规范化后校验（规范化结果仍不合规即返回 `None`）；注册表随之补两条控制：用持续产出不合规页面的映射器证明门禁返回 `None`（必坏样本），用真实映射器与合规草稿证明返回的落点通过校验（干净样本）。探针仅使用临时目录与内存中的映射器替换，并在 `finally` 中恢复原映射器。

### D6. 共享枚举用标准库脚本导出生成物，不引入新依赖

`scripts/export_frontend_enums.py` 读取 `ai_flywheel.models` 的全部字符串 `Enum`（13 个：`RuleStatus`、`VerificationKind`、`CheckResult`、`OutcomeStatus`、`OutcomeOrigin`、`UserConfirmationStatus`、`NodeStatus`、`RunStatus`、`SessionStatus`、`SignalKind`、`RetroStatus`、`QueueStatus`、`IngressChannel`），渲染成 `as const` 数组 + 派生联合类型写入 `frontend/src/generated/contract-enums.ts`（LF 行尾）；`--check` 与 pytest 重导出比对，漂移即红。`types.ts` 改为引用并重导出生成类型，手抄联合删除。OpenAPI 组件中出现的 8 个枚举必须与导出值逐一相等。备选方案（引入 `openapi-typescript` 之类生成器）被否：新增 dev 依赖且生成整份 schema 超出「只覆盖两侧共存的枚举」范围；备选（只加手写比对测试）仍保留手抄副本，漂移时测试只能发现不能消除。

### D7. 门户请求体 `extra="forbid"`，MCP 共用模型保持 `extra="ignore"`

`routes/{governance,runs,automations}.py` 中的 19 个 `/api/site/*` 请求体模型（覆盖 22 个端点绑定）改为继承本地 `_PortalBody`（`ConfigDict(extra="forbid")`），OpenAPI 组件出现 `additionalProperties: false`。`models.py` 中与 MCP 工具共用的 `RegisterSessionRequest`、`PreflightRequest`、`CreateRuleRequest`、`ReportSignalRequest`、`RecordOutcomeRequest` 保持 `extra="ignore"`：MCP 是公开契约，新增字段不能变成破坏性变更；且 P04 把 LLM 输出归一化成 `CreateRuleRequest`，收紧会改变模型输出容错语义。已核对 `frontend/src/api.ts` 所有门户请求体只发送已声明键，`npm run build` 与既有测试通过。

### D8. 未知查询参数由路由依赖按 FastAPI 声明表校验

`routes/query_guard.py` 提供 `reject_unknown_query_params`：只作用于 `/api/site/` 前缀；从 `request.scope["route"].dependant.query_params` 读取已声明别名（FastAPI 0.165.0 下依赖内可见路由），未知键 → 422，`detail` 含 `message`、`unknown`、`allowed`。备选（全局中间件手写路由匹配）在带路径参数的路由上易错；备选（逐路由手写参数清单）会随路由漂移。`/health`、`/llms.txt`、`/api/hooks/{client}` 不受影响。

### D9. 配置热更新拒绝未知顶层段与非映射段

`runtime.update_runtime_config` 在 `deep_merge` 前校验：patch 的每个顶层键必须存在于当前配置导出中、对应值是映射、patch 值也是映射，否则抛 `ValueError`（`PUT /api/site/config` 映射为 400）。`PUT /api/site/automations/schedule` 内部只传 `{"workflow": wf_patch}`，不受影响。残余风险已知并保留：每个 section 内部的未知键仍由 Pydantic 默认 `extra="ignore"` 丢弃，本次未收紧（需逐 section 模型化，超出范围）。

### D10. 真实运行与证据等级

任务约束禁止触碰本机数据库、`flywheel.yaml`、真实 Wiki 与 `serve`，不得触发真实批次。因此本变更的证据等级为 `test`：`TestClient` + 隔离临时目录验证 422/400、OpenAPI schema 与枚举导出；Wiki practice 扫描与路由证据用虚构项目 `demo` 的临时 Wiki 夹具。写路径相邻改动（practice 扫描与路由证据）的真实 Wiki 回归留待维护者在下一次授权批次验证，本变更不虚标 `real`。

## Risks / Trade-offs

- 每个 `/api/site/*` 路由若将来新增查询参数但未在 FastAPI 函数签名声明，会被 422 拦住——这是有意的显式失败，但要求新参数必须进入签名。
- 门户请求体收紧可能影响未入仓的外部脚本；`api.ts` 与既有测试已核对，CHANGELOG 中提示。
- 最小下限是实测常量，大规模删减需要同步下调并写明原因。
- 未收紧清单：MCP 共用 5 个请求体模型；`PUT /api/site/config` 各 section 内部的未知键；`gate.evaluate_route` / `gate.normalize_planned_document` / `practice_index.plan_wiki_index_registration` / `discover_practice_projects` / `list_ledger_documents` 等既有静默透传路径（已在报告的未决风险中列出）。

## Real-verification note

按任务约束未触发真实批次、未写真实 Wiki。若维护者需要 `real` 级证据，应在合并后对隔离 Wiki 沙箱执行一次带 practice 卡路由的 P03 回放，检查 `decision.evidence.practice_scan` 与缺失项目目录时的失败行为。
