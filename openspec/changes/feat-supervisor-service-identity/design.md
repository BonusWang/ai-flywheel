# Design: 主管服务身份与主管接口（全权赋权口径）

## 1. 目标与范围

目标：让外部主管能用自己的身份启动、查看、批准与取消沉淀批次；主管凭据携带维护者的全权（控制台能调用的每个维护者接口、任何一项计划写入、任何审批模式、全部或其中几项）；每一笔主管的批准与取消都能与维护者的分开读出来，每一笔主管批准有理由与证据在先。

本变更做「身份、凭据规则、访问留痕、主管接口面、全权审批、留痕」六件事。明确不在本变更里：

- 不改 P00–P07 状态机，不改认领事务，不改 SQLite schema，不改 `core/pipeline/*`、`storage/db/*`、`adapters/knowledge_*`、`plugins/*`；
- 不做主管的飞书卡片、不关闭内置调度、不创建任何 Orca Bot 或 automation（仓库外的事）；
- 不做未批准项的分流（局部批准沿用门户今天的语义：未批准的项不写入，运行带着被批准的项继续）。

## 2. 口径：从受限允许清单到全权赋权

快照分支（`7b79714`，2026-12-15）按「主管只接管非重大审批」实现：私有页、读不出声明的目标页、契约挂起以外的非常规项、`always` 模式、局部批准都留给维护者，令牌出现在主管接口之外一律 403 并留 `supervisor_scope_refused`，被扣留的正文摘录不出现在主管接口。2026-12-25 维护者改为「主管全权赋权」，本变更据此重写：

| 面 | 快照口径 | 全权口径（本变更） |
|---|---|---|
| 审批范围 | 允许清单；私有页、`delete`/`overwrite_core`、未知目标类型等不可批 | 任何一项计划写入都可批；类别只作描述与计数 |
| 审批模式 | `always` 拒绝（`approval_mode_reserved`） | `always` 可批 |
| 批准范围 | 必须覆盖全部写入项（`partial_approval_unavailable`） | 可只批其中几项，语义同门户 `approved_indices` |
| 越界访问 | 403 `supervisor_credential_out_of_scope` + `supervisor_scope_refused` | 放行，与维护者同权；写另记 `supervisor_access` |
| 私有正文 | 私有页与读不出声明的项的 `content_preview` 扣留（`content_withheld`） | 照常给出 |
| 主管启动 | 只有 `phase`、`session_keys`、`queue_ids` | 增加 `auto_approve`，与门户同名同义，照受安全阀约束 |
| 权限版本 | 1 | 2（规则已换，旧审批记录仍可读） |

保留不变的：令牌放文件、默认关闭、请求到来时读取、主管接口只认 Bearer、每一个凭据位都读（为了留痕与查询串清理）、查询串里的令牌在判定前取走、挂在路径前缀下按去前缀的路径判定、多个 `Authorization` 头逐个检查、主管接口 6 条路由的形状与状态/游标语义、审查记录先于认领、`orca-supervisor` 来源、取消需要可落库的理由、`approved_indices` 用严格整数、`since` 读不出来答 400、`declares_private_page` 按 Wiki 契约的读法读 frontmatter。

## 3. 决策

### D1 令牌放文件，不放 YAML

令牌文件默认在数据目录下（`<data_dir>/supervisor.token`），数据目录不入库。配置里只有路径，导出里天然没有令牌。`enabled` 与令牌都在请求到来时才读，所以经站点配置打开这个身份、或更换令牌文件，都不用重启。读取时容忍 UTF-8 BOM 与首尾空白。别的编码不猜：Windows PowerShell 的重定向默认写成 UTF-16，这样的文件按 `supervisor_credential_malformed` 拒绝，响应里提示写成 UTF-8，示例配置里给的生成命令走 Git Bash。文件只读到 `TOKEN_FILE_MAX_CHARS + 1` 个字符为止，更长的一律按不合规拒绝，不把截出来的开头当成令牌。

- 备选：写进 `flywheel.yaml`——配置导出、设置表单、回写都要加脱敏分支，漏一处就泄漏。备选：环境变量——易被诊断脚本与子进程带出，且与环境变量不干预流水线的既有取向不一致。

### D2 凭据规则只有两条，中间件按路由路径判定

一条纯函数 `credential_refusal(path, presentation, identity)` 放在 `core/supervisor.py`，`app.py` 里一个很薄的 HTTP 中间件调用它。规则：

1. 路径在 `/api/supervisor` 下：必须带 `Authorization: Bearer <token>` 且与令牌一致；身份不可用 503；否则 401；
2. 其余所有路径：一律放行。带主管令牌的写（`GET`/`HEAD`/`OPTIONS` 之外的方法）另记一条 `supervisor_access`（方法、路径、凭据位置），读不记。

「主管令牌出现在哪里」按取值认：`Authorization` 与 `Proxy-Authorization` 的整个取值与去方案词后的取值（`Basic` 另含解码出的用户名与口令）、其他请求头的整个取值与去方案词后的取值、每个 Cookie 的取值、查询串每个参数的取值。每个取值与令牌恒定时间比较。这样做的理由在报错与留痕两侧：

- 报错侧（主管接口）：只有 `Authorization: Bearer` 被接受，客户端不会在「到底哪种带法算数」上猜。
- 留痕侧（维护者接口）：令牌被放进 `X-Api-Key`、Cookie、查询串或 `Basic` 时写照样生效，`presented_as` 写明位置，对账时看得出是主管凭据而非维护者本人。
- 查询串：服务器在应答之后按请求的路径与查询串写访问日志。查询串里带令牌的请求在判定之前把查询串从请求上去掉，访问日志里只有路径；去掉之后控制台的未知参数校验也不会因为它答 422。与令牌无关的查询串原样保留。
- 路径前缀：判定读的路径与路由匹配用的是同一个值（`route_path`，应用拿到的路径去掉 `root_path`）。挂在 `/fw` 下时拿原始路径做前缀判定会漏掉主管接口，而路由照样应答。
- 多值头：请求带几个 `Authorization` 头就读几个。只读第一个，「别的凭据在前、主管令牌在后」的主管请求会在主管接口上被放过或漏记访问痕迹。
- 最外层：中间件最后添加。CORS 中间件会替预检直接应答，请求到不了它里面的层。代价是它的拒绝应答不带 CORS 头，浏览器里的门户不会发这种请求。
- 痕迹写不出来：`supervisor_access` 写入失败只记日志，不拒请求。请求已经生效，一条痕迹不该把生效的配置修改变成错误。

- 备选（越界 403，快照口径）：被维护者否决——主管需要调用控制台能调用的一切。备选（不认错位的令牌）：错位的令牌照样生效却看不出来，对账时会被记成维护者的操作。

### D3 写入项类别只作描述，不再设限

`item_category(write)` 按「破坏性动作 → 目标类型 → 私有 → 事故卡 → 项目配置页 → 常规」给出 `destructive` / `skill` / `rule` / `private_page` / `incident_card` / `project_config` / `routine_note` / `other`；`sensitive` 并行地取 `models.is_sensitive_write(write)`（审批门、控制台与卡片用的同一个判定）。两者都只读存储的写入计划，不采信调用方自述。审查记录的 `approved_categories` 按它们计数，让审计读得出「主管这一批批了哪些种类的东西」。

私有声明仍按 Wiki 契约的读法读（`models.declares_private_page`，经 `core.markdown_utils.parse_frontmatter`，不合 YAML 退回逐行读），门户审批门与 Wiki 门禁读同一个函数。不再读磁盘上的目标页：那一眼在快照里只服务于「私有页不能交给主管」的拒绝；全权口径下它不再改变任何决定，也就不读。

### D4 批准请求只检查自身

`approval_refusal(run, approved_indices, reason, evidence)` 只看请求：序号在计划内（`invalid_index`）、至少选一项（`nothing_approved`）、理由洗净后仍有内容（`reason_required`）、证据是非空对象（`evidence_required`）且序列化后不超过上限（`evidence_too_large`）。序号类型由请求体模型保证（`StrictInt`；布尔、字符串与浮点 422）。不再有 `approval_mode_reserved`、`supervisor_boundary`、`partial_approval_unavailable`、`private_page`、`target_unreadable`、`destructive_action`、`contract_hold`、`target_kind_not_delegated`、`action_not_delegated`。

- 备选：保留日期或种类相关的例外。维护者的口径是「任何项、任何模式、可以只批几项」；服务端私下留一条例外会让接口的应答与维护者的决定相反。
- `approved_indices: null` 与不传都表示批准全部，与门户 `ApprovalBody` 一致；局部批准里未批准的项由既有认领原语标为未批准、不写入（门户今天的行为）。

### D5 审查记录先于放行认领

顺序：批次存在且在等待审批（404 / 409）→ 批准请求自身的检查（400）→ 写 `supervisor_review` → 原子认领（来源 `orca-supervisor`，选项「主管批准并写入」）→ 起线程续接。

- 备选：先认领再写记录。进程若死在两步之间，会留下一条执行方为主管的 `approved`，却找不到理由与证据。
- 备选：把记录并进认领事务。最干净，但要改 `storage/db/workflow_repo.py` 的 `claim_approval`，那是热文件。

选「先记录」：只要出现主管的 `approved`，它前面一定有一条带权限版本、批准项、未批准项、类别计数、理由与证据的审查记录。记录写不出去就不认领（500 `supervisor_review_not_recorded`）；认领被拒时补一条 `supervisor_approval_refused`（`lock_busy` / `not_awaiting` / `resume_not_started`）。

理由与证据先过 `core/privacy.py` 的同一套门禁再落库。理由洗净之后必须仍有内容：一段只有 `<private>` 片段的理由落库后只剩一个占位符，将来的审计读不出任何东西，所以按「没有理由」拒绝。

### D6 主管启动批次接受与门户相同的参数

`SupervisorStartBody` 是 `phase`、`session_keys`、`queue_ids`、`auto_approve`，与 `RunTriggerBody` 同名同义，直接传给 `orchestrator.start_run_async(trigger="supervisor", auto_approve_override=body.auto_approve)`。安全阀 `auto_approve_writes` 照旧有最后一句：`auto_approve = true` 而安全阀关闭时降到 `smart`，并由编排器写一条 `auto_approve_vetoed`。触发方式记为 `supervisor`。

- 备选（快照口径：主管不接受自动放行）：全权口径下自动放行是门户参数的一部分，安全阀已经守住了边界，没有必要在主管这一侧再拆一遍。
- 备选（复用 `routes/runs.py` 的后台闭包）：那里的触发方式写死为 `api`、没有自动放行参数。直接调用编排器的 `start_run_async` 比抽出一个共用模块改动更小，也不动热路径之外的 `routes/runs.py`。
- `phase` 用普通 `str` 加校验器而不是 `Literal`：OpenAPI 里的每个 enum 都必须是 `backend/ai_flywheel/models.py` 的模型枚举并导出到 `frontend/src/generated/contract-enums.ts`（`tests/test_contract_ssot.py`）；门户的路由模型也没有 phase 枚举。清单外的取值照样 422。

### D7 主管接口 6 条路由

状态、运行详情、启动、批准、取消、巡检，形状见规格「主管接口面」。请求体模型 `extra="forbid"`，路由挂 `reject_unknown_query_params`（`routes/query_guard.py` 的受保护前缀加了 `/api/supervisor/`），所以未知字段与未知查询参数都是 422。

- `GET /status` 的游标按运行记录的 `updated_at`：不改 schema，一次调用回答「现在有没有事、上次之后结束了什么」。等待审批每次全量；不带游标不翻旧账；下一游标取「已报出批次的更新时间、数据库当前时间、传入的游标」的最大值，空闲服务也有可用的游标且不倒退。
- 窗口：`list_workflow_runs(limit=RUN_WINDOW + 1)` 一次读出「正好装满」与「装不下」的区别，应答带 `window: {runs, truncated}`。
- 详情：`events` 是最近一页（50 条），`events_truncated` 说明后面还有；这一页读满时把整条轨迹读到上限 2000 条，从中取决定事件按时间正序给全；`approval_source` 取自 `approved` 事件的来源，轨迹再长也不会被读成 `auto`。
- 取消与批准的判定次序一致：批次不存在 404 → 不在等待审批 409 → 理由 / 其余检查 400。
- 取消的应答带回运行记录（含正文摘录）；不再有 `content_withheld`。
- 巡检直接调 `rt.automation.run_recovery_now()`，与门户 `POST /api/site/automations/recover` 同一个入口，返回 `reaped_count`、`reaped_run_ids`、`checked_at`。

### D8 走门户接口的主管：来源按门户口径，位置靠访问痕迹

带主管令牌调用 `POST /api/site/runs/{id}/approve` 或 `reject` 时，路由把来源记为 `portal`（它不知道调用方是谁；`supervisor_access` 记下了方法和路径）。要让审计一眼看出主管来源，用主管自己的批准与取消接口。两条路径的认领原语与效果相同。

### D9 前端与护栏注册

`TRIGGER_LABELS`（`frontend/src/lib/labels.ts`）与 `RunsPipelinePanel.tsx` 的触发方式筛选增加 `supervisor`（主管调度）。`TRIGGER_LABELS` 是自由映射，后端没有对应枚举，`contract-enums.ts` 不需要重新生成。`scripts/guardrail_registry.py` 的凭据样例按 `SECRET_PATTERNS` 的每一条凭据注册：新增的 `Supervisor Service Token` 要有一个样例，否则阳性对照注册表测试变红。

## 4. 边界：服务端能强制什么，不能强制什么

主管与维护者在本机以同一系统账号运行。服务端强制的是：

- 主管自己的接口只认主管令牌（Bearer 形式）；
- 每一笔经由主管接口的批准与取消记 `orca-supervisor`，每一笔批准先有带理由与证据的审查记录；
- 主管凭据在维护者接口上的每一次写留一条 `supervisor_access`（方法、路径、位置）。

服务端不能强制的是：一个以维护者账号运行、不带主管凭据的进程与门户、Hook、CLI 的请求无法区分（本机优先、无鉴权、只绑定回环地址的既有设计）；令牌只写在请求体或路径里不会出现在访问痕迹里，写进路径的还会照常进服务器访问日志——主管客户端应把令牌放在 `Authorization` 头里。

## 5. 与热文件的关系：已知缺口

本变更不改 `core/pipeline/*` 与 `storage/db/*`。代价：

1. 认领事务写的 `approved` 摘要固定是「人工批准放行（来源=…）」；主管批准时措辞不准，但执行方与来源是对的，紧随其前的 `supervisor_review` 说明了真实情况。
2. 审查记录与认领不在同一个事务里（D5）。
3. 状态只在最近一窗运行里找等待审批的批次；窗口装不下时应答以 `window.truncated` 如实说明。
4. 主管经门户审批接口批准时来源记为 `portal`（D8）。

## 6. 验证方式

- **自动化测试**：`tests/test_supervisor_service_identity.py`（五组：身份、全权访问、全权审批、留痕、接口），连同路由表（`tests/test_approval_channel_abstraction.py` 66 → 72 条）、隐私与契约 SSOT、护栏阳性对照与全量 pytest。
- **静态**：路由表与 `AGENTS.md` 对齐；`openspec validate --all --strict`。
- **门禁**：`python scripts/verify_repo.py --frontend` 全绿（从工作树运行，`PYTHONPATH` 指向工作树 `backend`）。
- 不在真实的 8765 服务上启用主管身份、不换其配置、不重启它、不触发批次。真实进程级验证（隔离沙箱起 `flywheel serve`）留给后续的演练；本变更的证据等级见 `evidence.md`。
