# supervisor-integration Specification

## Purpose
外部主管以自己的服务身份跟踪并审查沉淀批次。按维护者 2026-12-25 的决定，主管凭据携带维护者的全权：它可以调用控制台能调用的每一个维护者接口，可以批准任何一项计划写入，包括私有页、事故卡、项目配置页、Skill、规则与破坏性写入，任何审批模式、全部或其中几项都行。与维护者分开的是留痕：主管的批准与取消记在 `orca-supervisor` 来源下，每一次主管批准先落一条带权限版本、批准项、理由与证据的审查记录，再用与门户、飞书相同的原子认领放行；主管凭据在维护者接口上的每一次写另记一条访问痕迹。

## ADDED Requirements

### Requirement: 主管服务身份默认关闭
系统 SHALL 提供一个只给外部主管用的服务身份。只有 `supervisor.enabled` 开启，且 `supervisor.token_file` 指向的文件持有一枚合规令牌时，这个身份才可用；默认关闭。

令牌的形状固定为 `fwsp_` 前缀加不少于 32 位小写十六进制。关闭时全部 `/api/supervisor/*` 接口 MUST 返回 503 与原因码 `supervisor_disabled`，其余接口的行为 MUST 与引入该身份之前逐项一致，包括带任意 `Authorization` 头的请求。已开启而令牌文件缺失、为空或读不出来时，主管接口 MUST 返回 503 与 `supervisor_credential_missing`；令牌文件的内容不是规定形状时 MUST 返回 503 与 `supervisor_credential_malformed`，包括存成了别的编码，或长过 `TOKEN_FILE_MAX_CHARS` 个字符。服务 MUST NOT 把过长的文件截出一段来当令牌。两种情况都 MUST 说明怎么修（令牌文件缺失或不合规时带上令牌文件的路径），且 MUST NOT 输出令牌内容。服务 MUST NOT 关闭或删掉令牌文件来修复：身份不可用只关主管自己的接口，维护者接口照常应答。

`supervisor.enabled` 与令牌都在请求到来时读取，所以经站点配置打开这个身份、或更换令牌文件，都立即生效，MUST NOT 要求重启服务。打开这个身份走的是控制台既有的配置修改入口，留一条 `config_updated` 审计，并写进配置文件；两者都不含令牌。

令牌 MUST NOT 进入配置导出、设置表单、审计载荷、回执、接口响应与异常文本。`core/privacy.py` 的 `SECRET_PATTERNS` MUST 认识主管令牌的形状并把它当作凭据：带令牌的写入被拒绝，对外文本中的令牌被掩码。认形状 MUST NOT 要求令牌前后是词边界：中文正文不分词，紧贴汉字的令牌同样 MUST 被认出、被拒绝、被掩码。

#### Scenario: 默认关闭
- **WHEN** 配置未开启 `supervisor.enabled`
- **THEN** 请求 `/api/supervisor/status` 得到 503 与 `supervisor_disabled`，其余接口（包括带着主管令牌访问 `/api/site/runs`）的行为与引入该身份之前一致

#### Scenario: 开启但令牌文件缺失
- **WHEN** `supervisor.enabled` 为真而令牌文件不存在或为空
- **THEN** 主管接口返回 503 与 `supervisor_credential_missing`，响应指明令牌文件路径，没有令牌内容，维护者接口照常应答

#### Scenario: 令牌形状不合规
- **WHEN** 令牌文件的内容不是 `fwsp_` 前缀加不少于 32 位小写十六进制
- **THEN** 主管接口返回 503 与 `supervisor_credential_malformed`，不接受任何请求

#### Scenario: 令牌文件存成了别的编码
- **WHEN** 令牌文件里的令牌是对的，但文件是 UTF-16 之类的别的编码
- **THEN** 主管接口返回 503 与 `supervisor_credential_malformed`，响应指明要写成 UTF-8，不输出文件内容

#### Scenario: 令牌文件过长
- **WHEN** 令牌文件长过 `TOKEN_FILE_MAX_CHARS` 个字符，哪怕它的开头正好是一枚合规令牌
- **THEN** 主管接口返回 503 与 `supervisor_credential_malformed`，带着那一段开头来的请求不被接受

#### Scenario: 令牌文件按编辑器的写法读
- **WHEN** 令牌文件带 UTF-8 字节序标记、首尾有空白或 CRLF 行尾
- **THEN** 文件里的令牌照常被接受

#### Scenario: 更换令牌不用重启
- **WHEN** 服务运行期间令牌文件被换成一枚新的合规令牌
- **THEN** 旧令牌随即得到 401，新令牌随即被接受，全程没有重启服务

#### Scenario: 经站点配置打开立即生效
- **WHEN** 服务运行期间维护者经站点配置把 `supervisor.enabled` 改为真，再写入令牌文件
- **THEN** 主管接口随即从 `supervisor_disabled` 变为按令牌判定，全程没有重启服务；这次配置修改留在 `config_updated` 审计里，保存后的配置文件里没有令牌

#### Scenario: 令牌形状被隐私门禁识别
- **WHEN** 一段待写入文本含有一枚形状合规的主管令牌
- **THEN** 写入门禁按凭据命中拒绝这段文本，对外文本中的令牌被掩码

#### Scenario: 令牌紧贴中文
- **WHEN** 主管批准的理由与证据里、以及带主管凭据的写请求路径里，有一枚前后紧贴汉字的主管令牌
- **THEN** 落库的 `supervisor_review` 与 `supervisor_access` 里不出现这枚令牌，它所在的位置是一个掩码，批准与写请求照常生效

#### Scenario: 配置导出不含令牌
- **WHEN** 主管服务身份已开启，维护者打开或导出站点配置
- **THEN** 导出里只有 `supervisor.enabled` 与令牌文件路径，没有令牌内容

### Requirement: 主管凭据的规则只有两条
主管凭据的规则 MUST 只有两条，由同一个纯函数判定并在请求经过的最外层中间件里执行：

1. **主管自己的接口面**（`/api/supervisor` 及其下的路径）MUST 要求 `Authorization: Bearer <token>`，且每一个 `Authorization` 头里的令牌都与配置的令牌一致；比较 MUST 不随令牌内容提前返回。身份关闭或不可用时得到 503 与上一条需求的原因码。未携带凭据的请求 MUST 得到 401 与 `supervisor_credential_required`；带了凭据而其中一个头没有 Bearer 形式、或令牌不一致的请求 MUST 得到 401 与 `supervisor_credential_invalid`（没有 Bearer 形式时是 `supervisor_credential_required`）。令牌放在别的位置（别的请求头、Cookie、查询串、只有 `Basic` 形式）MUST NOT 打开主管接口。
2. **其余所有路径**（`/api/site/*`、`/health`、`/llms.txt`、`/api/events`、Hook、静态页面、跨域预检、`/mcp`）MUST 一律放行，与不带这个身份时逐项一致：主管令牌在那里携带维护者的全权，带着它——或者把它放错了位置——MUST NOT 成为拒绝的理由。不带主管令牌的请求 MUST 与开启身份之前完全一致。

「主管令牌出现在哪里」按取值认，不按位置认。请求里每一个能放下一个完整凭据取值的位置都读：`Authorization` 与 `Proxy-Authorization` 的取值（整个的，以及去掉开头方案词之后的；`Basic` 方案还包括它解码出的用户名与口令）、其他每一个请求头的整个取值及去掉方案词之后的取值、每个 Cookie 的取值、查询串里每个参数的取值。只出现在请求体或路径里的令牌不在凭据位之列。

「路径是否在主管接口面上」MUST 按路由实际匹配的路径判定，也就是应用拿到的路径去掉挂载前缀（`root_path`）之后的那个，与路由自己的判定 MUST 一致。一个请求带了多个 `Authorization` 头时 MUST 逐个检查：在主管接口上每一个头都必须与令牌一致。

查询串里带着主管令牌的请求，MUST 在凭据判定之前把查询串从请求上去掉：服务器在应答之后按请求的路径与查询串写访问日志，令牌不能落到那里；去掉之后控制台的未知参数校验也不会因为它答 422。与令牌无关的查询串 MUST 原样保留。

判定 MUST 是请求经过的最外一层：跨域中间件替预检直接应答，请求到不了它里面的层。主管自己的接口面上连跨域预检也要求令牌。

#### Scenario: 无凭据访问主管接口
- **WHEN** 请求 `/api/supervisor/status` 时没有带 `Authorization` 头
- **THEN** 得到 401 与 `supervisor_credential_required`

#### Scenario: 凭据错误
- **WHEN** 请求携带的 Bearer 令牌与配置的令牌不一致
- **THEN** 得到 401 与 `supervisor_credential_invalid`

#### Scenario: 主管令牌访问配置接口
- **WHEN** 请求携带有效的主管令牌调用 `PUT /api/site/config`
- **THEN** 得到 200，配置被更新，并留下一条主管访问痕迹

#### Scenario: 主管令牌访问门户的审批接口
- **WHEN** 请求携带有效的主管令牌调用 `POST /api/site/runs/{run_id}/approve`
- **THEN** 得到 200，与维护者走门户批准一样生效，并留下一条主管访问痕迹

#### Scenario: 不带主管令牌的既有请求不受影响
- **WHEN** 主管服务身份已开启，请求不带主管令牌（不带头、带别的客户端自己的凭据、带 `Basic` 凭据）调用既有接口
- **THEN** 行为与开启之前一致，没有主管访问痕迹

#### Scenario: 服务挂在路径前缀下
- **WHEN** 服务挂在 `/fw` 前缀下：不带凭据请求主管接口，再带正确的令牌请求一次，然后带着主管令牌请求同一前缀下的 `PUT /api/site/config`
- **THEN** 依次得到 401 与 `supervisor_credential_required`、200、200
- **AND** 主管访问痕迹里记的路径是 `/api/site/config`（去掉挂载前缀）

#### Scenario: 一个请求带多个凭据头
- **WHEN** 一个请求同时带两个 `Authorization` 头，一个带主管令牌、另一个带别的凭据（或没有 Bearer 形式）
- **THEN** 访问主管接口得到 401；访问维护者接口得到 200，并留下一条主管访问痕迹

#### Scenario: 主管接口只认 Bearer 形式
- **WHEN** 把同一枚令牌放进 `X-Api-Key` 这样的请求头、别的请求头的 Bearer 取值、Cookie、查询串的参数，或者写成 `Authorization: Basic …`（原样，或经 Base64 编码），去调用主管接口
- **THEN** 得到 401 与 `supervisor_credential_required`，应答说明要带成 Bearer 凭据，没有主管访问痕迹

#### Scenario: 别的客户端把取值放在同样的位置
- **WHEN** 与主管令牌不相干的取值出现在这些凭据位
- **THEN** 请求照常通过，没有主管访问痕迹

#### Scenario: 跨域预检
- **WHEN** 浏览器发出不带凭据的跨域预检（带 `Access-Control-Request-Method` 的 `OPTIONS` 请求）访问维护者接口
- **THEN** 它照旧由跨域中间件应答，没有访问痕迹
- **AND** 同样的预检带着主管令牌访问维护者接口时得到 200 与跨域应答头，没有访问痕迹
- **AND** 同样的预检访问主管接口时得到 401 与 `supervisor_credential_required`

#### Scenario: 查询串里的令牌不进访问日志
- **WHEN** 一个请求把主管令牌放在查询串的参数里
- **THEN** 访问主管接口得到 401 与 `supervisor_credential_required`，访问维护者接口照常生效并留一条位置为 `query token` 的访问痕迹
- **AND** 应答之后这个请求的查询串已为空，服务器的访问日志里只有路径，控制台的未知参数校验不因它答 422；与令牌无关的查询串原样保留

#### Scenario: 未知查询参数被拒绝
- **WHEN** 带有效主管令牌请求主管接口时带上未声明的查询参数
- **THEN** 得到 422，请求没有生效；没有令牌时先答 401

### Requirement: 主管令牌在维护者接口上的写留痕
带主管令牌的请求在维护者接口上 MUST 照维护者的权限生效，并且 MUST 为每一次可能改变状态的请求（`GET`、`HEAD`、`OPTIONS` 之外的每一个方法）追加一条 `supervisor_access` 审计事件：执行方为 `orca-supervisor`，载荷写方法、路径与令牌出现的位置（头名、`cookie`、`query <参数名>`、`authorization (basic)`），不写取值。一次请求只在维护者接口上记一条，哪怕带了多个凭据头；位置只记名字，重复的合并。读（`GET` / `HEAD` / `OPTIONS`）MUST NOT 留下访问痕迹：控制台一直在轮询。

访问痕迹 MUST NOT 决定请求本身：写不出这条痕迹时（例如审计写入失败）请求照常生效并继续应答，失败只记日志。

走门户自己的审批接口时，认领原语的来源仍按门户的口径记为门户，这次写由 `supervisor_access` 看得出是主管凭据发出的；主管专用接口上的批准与取消记 `orca-supervisor`。

#### Scenario: 带主管令牌的写留下访问痕迹
- **WHEN** 带有效主管令牌调用 `PUT /api/site/config`、`PUT /api/site/automations/schedule`、`PUT /api/site/policies/{id}`、`DELETE /api/site/policies/{id}`
- **THEN** 每一次都生效，并各有一条 `supervisor_access` 事件，写方法、路径与凭据位置 `authorization`，不含令牌

#### Scenario: 读不留下访问痕迹
- **WHEN** 带有效主管令牌读取 `/api/site/*`、`/health`、`/llms.txt` 或订阅 `/api/events`
- **THEN** 都照常应答，没有 `supervisor_access` 事件

#### Scenario: 令牌放在别的凭据位访问维护者接口
- **WHEN** 主管把令牌放进别的请求头、Cookie、查询串或 `Basic` 凭据去调用 `PUT /api/site/config`
- **THEN** 配置更新生效，访问痕迹的 `presented_as` 写明令牌出现的位置，不含令牌内容

#### Scenario: 访问痕迹写不出来
- **WHEN** `supervisor_access` 审计事件写入失败
- **THEN** 带主管令牌的写请求照常生效并得到正常应答

#### Scenario: 走门户接口批准与取消
- **WHEN** 带有效主管令牌调用门户的 `POST /api/site/runs/{run_id}/approve` 与 `reject`
- **THEN** 批准与取消照常生效，`approved` / `rejected` 的来源按门户口径记为 `portal`，两次调用各有一条 `supervisor_access` 事件

### Requirement: 主管接口面
主管接口 SHALL 由 6 个接口组成，均位于 `/api/supervisor` 下：

- `GET /status`：版本、权限版本、生效审批模式与执行器、调度配置、独占锁、正在运行的批次、等待审批的批次（含逐项类别与敏感标记）、游标之后结束的批次、队列概览、`work_pending`、状态窗口与下一游标；
- `GET /runs/{run_id}`：运行全量（含每项写入的正文摘录）、节点（不含载荷）、最近一页审计事件、完整的决定事件与逐项类别与敏感标记；
- `POST /runs`：以后台方式启动一个批次，请求体为 `phase`、`session_keys`、`queue_ids`、`auto_approve`，与门户的 `POST /api/site/runs` 同名同义；
- `POST /runs/{run_id}/approve`：主管批准；
- `POST /runs/{run_id}/reject`：主管取消本次写入；
- `POST /recover`：收尾没有执行者的运行，与门户的手动巡检是同一个入口。

主管接口的请求体模型 MUST 拒绝未声明的字段（422）。`phase` MUST 是 `auto`、`daily`、`weekly`、`both` 之一，其余取值得到 422。`auto_approve` 的优先级与门户一致：`false` 即 `always`，`true` 在安全阀 `auto_approve_writes` 开启时是 `auto`、关闭时降到 `smart` 并由安全阀留一条 `auto_approve_vetoed` 审计，未传时按配置的生效审批模式。主管的启动 MUST NOT 绕过安全阀。

由主管启动的批次，其触发方式 MUST 记为 `supervisor`，`run_started` 审计事件的执行方 MUST 是 `supervisor`，MUST NOT 记成门户或维护者。启动时的并发与安全阀语义 MUST 与门户的后台触发一致：另一个批次持有未过期的独占锁时得到 409 且不创建运行记录；`safety_valves.workflow_enabled` 为假时得到 400 且不创建运行记录。

`work_pending` MUST 在有批次等待审批、或游标之后有批次结束时为真。只有结束的批次按游标增量返回：不带游标时 `settled` 为空，只返回下一游标；带了游标时 `settled` 按结束时间由早到晚排列，只含游标之后结束的批次。下一游标 MUST 非空且不早于传入的游标。`since` 不是带时区的 ISO 8601 时间时 MUST 得到 400 与 `invalid_cursor`，MUST NOT 悄悄当成没带游标；只有空的 `since` 等于没带。

状态与游标 MUST 只看最近的一窗运行（`RUN_WINDOW` 个）。窗口之内 `awaiting_approval` MUST 是全量；运行多过一窗时应答 MUST 以 `window.truncated` 如实说明，此时 `awaiting_approval` 与 `settled` 只含窗口内的批次。

运行详情的 `events` MUST 是最近的一页（50 条），`events_truncated` MUST 说明是否还有更早的事件；`decision_events` MUST 给全的决定事件（启动、挂起、自动放行与否、主管审查、放行、取消、认领被拒），不论这条轨迹之后又记了多少条，放行与取消的事件 MUST 带 `source`。结束批次的 `approval_source` MUST 取自它的 `approved` 事件的来源，批次记了多少条别的审计事件都 MUST NOT 把它读成 `auto`。

主管接口 MUST NOT 返回令牌、模型密钥或 Webhook 密钥；节点的载荷与事件的载荷 MUST NOT 出现在应答里。

#### Scenario: 主管启动批次
- **WHEN** 主管调用 `POST /api/supervisor/runs`
- **THEN** 响应带 `run_id`、`background = true`，该运行的触发方式为 `supervisor`，`run_started` 审计事件的执行方为 `supervisor`，批次随后停在审批门（默认 `always`）

#### Scenario: 主管启动接受与门户相同的参数
- **WHEN** 主管以 `phase = "weekly"`、`session_keys` 只取一个会话、`auto_approve = false` 启动
- **THEN** 批次的阶段、准入会话与审批模式（`always`）与门户同样取值时一致

#### Scenario: 自动放行参数照安全阀的裁决
- **WHEN** 安全阀 `auto_approve_writes` 关闭时主管以 `auto_approve = true` 启动，然后安全阀开启后再启动一次
- **THEN** 第一次的批次审批模式是 `smart` 并有一条 `auto_approve_vetoed` 审计；第二次是 `auto`，不经审批门直接走到 `PASS`

#### Scenario: 未知字段被拒绝
- **WHEN** 主管的请求体里带上 `auto_approve_override`、`trigger` 或清单外的 `phase`
- **THEN** 得到 422，不创建任何运行记录，不取锁

#### Scenario: 锁被占用
- **WHEN** 另一个批次持有未过期的独占锁，主管调用 `POST /api/supervisor/runs`
- **THEN** 得到 409，不创建运行记录，那个批次的锁保持不动

#### Scenario: 安全阀关闭
- **WHEN** `safety_valves.workflow_enabled` 为假，主管调用 `POST /api/supervisor/runs`
- **THEN** 得到 400，不创建运行记录，状态的 `workflow.enabled` 为假

#### Scenario: 状态读取
- **WHEN** 主管调用 `GET /api/supervisor/status`
- **THEN** 响应列出等待审批的批次、正在运行的批次、独占锁、生效审批模式与 `work_pending`，等待审批的批次带项的类别与敏感标记、不带正文摘录，不含任何令牌或密钥

#### Scenario: 状态游标增量
- **WHEN** 主管带着上次返回的游标再次调用 `GET /api/supervisor/status`
- **THEN** 结束的批次里只有游标之后结束的那些，等待审批的批次仍是当前全量，并返回新的游标；空闲的服务也给出可用的游标；每个结束只报一次

#### Scenario: 结束批次带放行来源
- **WHEN** 一个结束的批次的 `approved` 事件来源是 `orca-supervisor`，之后又记了很多别的审计事件
- **THEN** 状态里的 `approval_source` 是 `orca-supervisor`；详情里 `events_truncated` 为真，`decision_events` 按时间先后含带 `source` 的 `approved` 事件

#### Scenario: 状态窗口装不下全部运行
- **WHEN** 运行多过一窗，最早的一个批次还在等待审批
- **THEN** 应答的 `window.truncated` 为真，`awaiting_approval` 里没有它，`work_pending` 只反映窗口内的批次
- **AND** 运行正好装满一窗时 `window.truncated` 为假，等待审批的批次仍在列表里

#### Scenario: 游标无效
- **WHEN** 主管传入的 `since` 不是带时区的 ISO 8601 时间，包括只有空白
- **THEN** 得到 400 与 `invalid_cursor`

#### Scenario: 手动巡检
- **WHEN** 主管调用 `POST /api/supervisor/recover`
- **THEN** 效果与门户的手动巡检一致（同一个入口），响应带收尾数量、批次编号与检查时间

#### Scenario: 运行不存在
- **WHEN** 主管读取、批准或取消一个不存在的运行
- **THEN** 得到 404 与 `run_not_found`；取消时理由即使是空白的，也先报 404，批次已不在等待审批时先报 409 与 `run_not_awaiting_approval`

#### Scenario: 详情给出每项的正文摘录
- **WHEN** 主管读取一个等待审批批次的详情
- **THEN** 每一项带 `content_preview`（私有页的摘录照常给）、`category` 与 `sensitive`，不存在 `allowed` 或 `content_withheld` 字段；响应里没有节点载荷与事件载荷

### Requirement: 写入项的类别与敏感标记
主管接口 MUST 为每一项计划写入给出两个只读标签，由服务端按存储的写入计划算出，MUST NOT 采信调用方的自述：

- `category`：`destructive`（动作是 `delete` 或 `overwrite_core`）、`skill`（`skill_improvement`）、`rule`（`flywheel_rule`）、`private_page`（草稿 frontmatter 声明了 `sensitivity: private_sensitive` 或 `contains_credentials` 为真）、`incident_card`（事故卡：路由声明的页面类型是 `incident`，或路径在事故目录里）、`project_config`（路由声明的页面类型是 `project-config`）、`routine_note`（其余 `knowledge_doc`）、`other`（其余目标类型）。判定按这个次序：破坏性动作 → 目标类型 → 私有 → 事故卡 → 项目配置页 → 常规；
- `sensitive`：`models.is_sensitive_write(write)`，即审批门、控制台与卡片共同使用的那一个判定。

私有声明 MUST 按 Wiki 契约的读法读：拆分与解析走 `core/markdown_utils.parse_frontmatter`，所以流式写法、冒号前的空格、带引号的键、块前的空行与空格都算声明；frontmatter 不合 YAML 时仍 MUST 逐行读出声明。这份读法 MUST NOT 比改动前的逐行读法更松：改动前算作私有页的草稿，现在 MUST 仍然算作私有页。门户的审批门与 Wiki 门禁 MUST 用同一个判定（`models.declares_private_page`）。

两个标签是描述性的：全权口径下没有任何一个类别被留着等维护者，任何类别、任何审批模式、全部或其中几项都可由主管批准。

#### Scenario: 常规笔记与规则
- **WHEN** 写入项是常规的 `knowledge_doc`，或 `flywheel_rule`
- **THEN** 类别分别是 `routine_note` 与 `rule`

#### Scenario: 私有页
- **WHEN** 草稿的 frontmatter 声明了 `sensitivity: private_sensitive` 或 `contains_credentials` 为真
- **THEN** 类别是 `private_page`，`sensitive` 为真；声明写成流式写法、冒号前带空格、带引号的键、块前有空行或空格，或 frontmatter 不合 YAML 时同样如此

#### Scenario: 事故卡与项目配置页
- **WHEN** 路由声明把页面类型定为 `incident` 或 `project-config`，或路径在事故目录里
- **THEN** 类别分别是 `incident_card` 与 `project_config`

#### Scenario: 破坏性写入
- **WHEN** 写入项的动作是 `delete` 或 `overwrite_core`，不论目标类型
- **THEN** 类别是 `destructive`，`sensitive` 为真

#### Scenario: 私有声明与事故卡或项目配置页重叠
- **WHEN** 草稿声明私有，路由声明又是 `incident` 或 `project-config`
- **THEN** 类别是 `private_page`

#### Scenario: 普通页面不被读成私有
- **WHEN** 草稿没有私有声明，或 `contains_credentials` 为假（`false` / `no` / `0` / `"false"`）
- **THEN** 类别是 `routine_note`，`sensitive` 为假

### Requirement: 全权审批：任何计划写入都可由主管批准
系统 SHALL 接受主管对任何一项计划写入的批准，MUST NOT 因为某项写入的类别、敏感标记或批次的审批模式而拒绝，与维护者走门户批准时一样：常规笔记、Skill 的新建与追加、规则的登记与更新、事故卡、项目配置页、草稿或磁盘上的目标页声明私有的私有页、`delete` 与 `overwrite_core` 等破坏性写入，在 `smart`、`always`、`auto` 任一审批模式下都可由主管批准；可以批准全部写入项（`approved_indices` 不传或为 `null`），也可以只批准其中几项，语义与门户的 `POST /api/site/runs/{run_id}/approve` 相同：未批准的项不写入，运行带着被批准的项继续 P04–P07。

批准之前 MUST 只检查请求自身：

1. 批次存在（404 与 `run_not_found`），且仍在等待审批（409 与 `run_not_awaiting_approval`）；
2. `approved_indices` 的每一项 MUST 是整数（布尔、数字字符串与浮点被请求体模型拒绝为 422），且落在写入计划的范围内（否则 400 与 `invalid_index`）；
3. 至少要批准一项（`approved_indices` 为空列表时 400 与 `nothing_approved`；要整批不写请用取消）；
4. 理由非空，证据是非空对象，否则 400 与 `reason_required` 或 `evidence_required`。理由洗掉私密片段与凭据之后必须仍有内容；证据序列化后超过上限返回 400 与 `evidence_too_large`。

任一条不满足时整次请求被拒绝：运行保持等待审批，没有任何写入，没有 `supervisor_review`，也没有 `approved` 审计事件。

#### Scenario: 私有页可由主管批准
- **WHEN** 批次含一项草稿声明私有的 `knowledge_doc`，另一个批次往磁盘上已声明私有的目标页做 `update`，主管分别批准
- **THEN** 两次都得到 200 并被认领，认领后的写入项 `approved` 为真，审查记录里 `approved_categories` 含 `private_page`，这两个批次的详情与状态都带该私有页的正文摘录

#### Scenario: 事故卡、项目配置页、Skill、规则与破坏性写入都可批准
- **WHEN** 批次含事故卡、项目配置页、Skill 更新、新规则与一项 `delete`
- **THEN** 主管批准全部写入项得到 200，各项都进入 P04，审查记录的 `approved_categories` 逐类计数

#### Scenario: always 模式可由主管批准
- **WHEN** 批次记录的生效审批模式是 `always`，主管提交理由与证据批准
- **THEN** 得到 200，认领生效，审查记录的 `approval_mode` 为 `always`，`approved` 事件的来源为 `orca-supervisor`

#### Scenario: 局部批准
- **WHEN** 一个三项写入的批次（常规、常规、删除）由主管以 `approved_indices = [0, 2]` 批准
- **THEN** 认领后第一与第三项 `approved` 为真、第二项为假，审查记录 `approved_indices` 为 `[0, 2]`、`not_approved_indices` 为 `[1]`、`approved_categories` 为 `{"routine_note": 1, "destructive": 1}`

#### Scenario: 什么都不批不是批准
- **WHEN** 主管提交 `approved_indices = []`
- **THEN** 得到 400 与 `nothing_approved`，运行仍为等待审批

#### Scenario: 序号越界
- **WHEN** 主管提交的 `approved_indices` 含小于 0 或不小于写入项数的序号
- **THEN** 得到 400 与 `invalid_index`，运行仍为等待审批

#### Scenario: 项序号必须是整数
- **WHEN** 主管提交的 `approved_indices` 是布尔、数字字符串或浮点，或整个不是列表
- **THEN** 得到 422，没有任何一项被批准，运行仍为等待审批

#### Scenario: 缺理由或缺证据
- **WHEN** 主管提交的批准请求只有空白理由，或理由只有一段 `<private>` 片段，或证据为空对象，或缺少理由或证据字段，或带上未声明的字段
- **THEN** 前三种得到 400 与对应的原因码，后两种得到 422，运行仍为等待审批

#### Scenario: 证据过长
- **WHEN** 证据序列化后超过 `MAX_EVIDENCE_CHARS`
- **THEN** 得到 400 与 `evidence_too_large`，运行仍为等待审批

#### Scenario: 主管批准把真实批次带到 PASS
- **WHEN** 一个等待审批的真实批次由主管带上理由与证据批准
- **THEN** 批次继续 P04–P07 并到达 `PASS`，`approved` 事件标明锁为连续持有，结束后锁被释放

#### Scenario: 主管取消
- **WHEN** 主管对一个等待审批的批次（含私有页）提交非空理由取消
- **THEN** 没有任何写入，知识库文件不变，准入会话回到待沉淀，运行置为 `CANCELLED`，投保的锁被释放，提问卡关闭，`rejected` 审计事件的执行方与来源都是 `orca-supervisor`，应答的运行记录带着各项的正文摘录

#### Scenario: 取消需要可落库的理由
- **WHEN** 主管提交的取消理由是空白或只有一段 `<private>` 片段，或缺字段、多字段
- **THEN** 前两种得到 400 与 `reason_required`，后两种得到 422，运行仍为等待审批

#### Scenario: 取消已结束的批次
- **WHEN** 主管取消一个已不在等待审批的批次，或再次取消已经取消的批次
- **THEN** 得到 409 与 `run_not_awaiting_approval`，不作第二次取消，不追加 `rejected` 事件

### Requirement: 主管批准留痕
审查记录 MUST 先于放行认领落库，是一条独立的 `supervisor_review` 审计事件：执行方为 `orca-supervisor`，载荷带权限版本 `SUPERVISOR_AUTHORITY_VERSION`、决定（`approve`）、批准的项序号、未批准的项序号、计划项数、按类别计数的批准项（`approved_categories`）、理由、证据、批次记录的审批模式与执行器。理由与证据 MUST 经 `core/privacy.py` 的同一套门禁清洗（私密片段替换为占位符，凭据形状掩码）。审查记录写入失败时 MUST NOT 认领，MUST NOT 执行：得到 500 与 `supervisor_review_not_recorded`，运行仍为等待审批，提问卡不变，不取锁。

随后的放行认领 MUST 走与门户、飞书相同的原子认领，来源为 `orca-supervisor`，提问卡记录的所选选项为「主管批准并写入」。认领被拒（锁被其他批次占用得到 409 与 `supervisor_approval_lock_busy`；运行已不在等待审批得到 409 与 `run_not_awaiting_approval`；续跑线程起不来得到 500 与 `supervisor_approval_not_started`）MUST 追加一条 `supervisor_approval_refused` 审计事件说明原因（`lock_busy` / `not_awaiting` / `resume_not_started`），运行保持原状。

主管取消 MUST 以 `orca-supervisor` 为来源并带非空理由（洗净后仍有内容，与批准的理由是同一条规则），效果与门户取消一致：没有任何写入，准入会话回到待沉淀，运行置为 `CANCELLED`，提问卡关闭。

主管对同一批次的第二次批准 MUST 被认领拒绝（运行已不在等待审批）：得到 409，不产生第二条 `approved`。

#### Scenario: 主管批准常规批次
- **WHEN** 主管对一个等待审批的批次提交理由与证据批准全部写入项
- **THEN** 审计中依次出现带权限版本、批准项、未批准项、类别计数、理由与证据的 `supervisor_review`，以及执行方与来源为 `orca-supervisor` 的 `approved` 事件（所选选项「主管批准并写入」）
- **AND** 运行回到运行中并继续 P04–P07

#### Scenario: 审查记录写入失败
- **WHEN** `supervisor_review` 审计事件写入失败
- **THEN** 得到 500 与 `supervisor_review_not_recorded`，运行仍为等待审批，提问卡未决定，没有取锁，P04–P07 没有执行

#### Scenario: 认领时锁被占用
- **WHEN** 主管的批准通过了全部检查，但另一个批次此时持有未过期的独占锁
- **THEN** 得到 409 与 `supervisor_approval_lock_busy`，运行与提问卡不变，审计中有 `supervisor_review` 与说明锁被占用的 `supervisor_approval_refused` 事件，批次没有写入

#### Scenario: 理由与证据里的密钥样式内容被掩码
- **WHEN** 主管提交的理由里有一段 `<private>` 片段，证据里有一枚密钥样式的字符串
- **THEN** 落库的 `supervisor_review` 载荷里不出现这段内容，密钥样式被掩码，批准照常生效

#### Scenario: 并发批准只生效一次
- **WHEN** 主管的批准已让运行离开等待审批之后，再对同一批次提交一次批准
- **THEN** 第二次得到 409 与 `run_not_awaiting_approval`，`approved` 事件恰有一条
