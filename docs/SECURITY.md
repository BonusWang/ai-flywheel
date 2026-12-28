# AI Flywheel 安全与威胁模型（SECURITY）

> 本文是人读的威胁模型与安全判断基准，不是运行时策略：没有任何代码读取它。可判定的安全契约见 [`AGENTS.md`](../AGENTS.md) §3、§6 与 `openspec/specs/`（写入、审批、主管身份、仓库门禁）。

## 1. 可信边界（Trust Boundaries）

- **可信操作者 = 本机维护者**：运行 `flywheel serve`、拥有本机配置、数据目录、挂载知识库与客户端配置读写权的账户。维护者可经门户 / 飞书批准任意计划写入；可选的主管服务身份默认关闭，启用后以 `Authorization: Bearer` 携带文件中的令牌，等同维护者全权，其批准记 `orca-supervisor` 来源并留审计（`AGENTS.md` §1；`openspec/specs/supervisor-integration/`）。
- **只在本机回环的入口**：默认监听 `127.0.0.1:8765`，Web 控制台、REST/SSE API、MCP HTTP `/mcp`、`/llms.txt`、客户端 Hook 入口 `/api/hooks/<client>` 与 MCP stdio 都由本机回环或本机进程提供（`backend/ai_flywheel/config.py:50-51`；`README.md`「3 分钟快速开始」；`app.py`、`routes/overview.py`）。维护者接口没有内建账号体系，只有主管自己的 `/api/supervisor/*` 面校验令牌；因此默认信任边界是「谁能在本机访问回环端口与本地文件」（`app.py`、`core/portal_security.py`）。门户入口对除 `/mcp` 外的每个请求先校验 `Host`（默认仅回环主机名任意端口，可用 `server.allowed_hosts` 追加），再校验 `Origin`（无 `Origin` 放行；同源或 `server.allowed_origins` 显式允许的来源放行；其他来源与 `null` 拒绝）；`/mcp` 子应用保留自己的 DNS 重绑定保护与允许列表，并与门户共用 `server.allowed_hosts` / `server.allowed_origins` 两项配置。
- **会写仓外目录或外部状态的路径**（均需配置显式开启或指向，括号内为默认）：
  - 知识落点 `knowledge_sink.root`（默认 `./data/knowledge`，可指向任意本地 Markdown 目录；`config.py:145-147`、`README.md`）；
  - Skill 目录 `capabilities.skills_dirs`（默认 `<data_dir>/skills`；P04 仅尾部追加 `SKILL.md`；`config.py` `primary_skills_dir`、`openspec/specs/skill-write-gate/`）；
  - 运行时数据 `server.data_dir`（默认 `./data`，存 SQLite、回执与审计；`config.py:52`）；
  - 客户端配置：`flywheel init-client --apply` 默认 dry-run，写前留 `.bak` 备份并原子合并 `~/.claude.json` / `~/.codex/config.toml`（`core/onboarding.py`、`cli.py`）；
  - 可选外发通知：Webhook 默认关闭（启用才外发，先脱敏、可签名）与飞书卡片交互模式默认关闭（`openspec/specs/approval-card-channels/`、`config.py` `WebhookDeliveryConfig` / `FeishuCliConfig`）；
  - 可选本地 Git 提交 `knowledge_sink.auto_git_commit`：默认关闭，只提交本批写出的文件，绝不 `git push`（`openspec/specs/workflow-orchestration/`）。
- **只读挂载面**：`profile.override_dir` 是严格只读的个人策略覆盖包，不写回；挂载知识库与 Skill 目录的写入受路径白名单约束（`AGENTS.md` §1；`core/policies.py`；`openspec/specs/knowledge-write-gate/`）。
- **非回环监听超出默认边界**：`flywheel serve --host` 可改绑其他地址，此时没有内建账号体系的维护者接口会被暴露；默认威胁模型以仅监听回环为前提（`cli.py` `--host`；`app.py`）。绑到非回环地址而 `server.allowed_hosts` 为空时，门户 Host 校验照常生效（非回环 Host 返回 400），启动日志会打印一条 WARNING 指明该配置键；需要远程访问时须显式把客户端使用的主机名或 IP 写入 `server.allowed_hosts`，并按本机可信网络边界自行承担暴露风险。

## 2. 必须严防的资产与红线

**资产**：公开仓库本身（公开且历史永久）、私有策略包与本地挂载知识库及其内容、凭据与令牌、引擎状态库与审计 / 回执、客户端配置。

| 红线 | 必须做到 | 现有兜底（出处） |
|---|---|---|
| 隐私 / 私有路径 / 公司信息 / 凭据进入公开仓 | 公开文档、代码、配置模板、SVG 与提交信息不得出现个人绝对路径、个人标识、私有仓 / 私有知识库路径、公司或业务名、凭据；只用泛称 | `scripts/verify_repo.py` 卫生扫描（个人路径、私有仓 / 私有知识库 / 本地 checkout 路径、操作者昵称、仅 LICENSE/README 可出现的 owner handle、凭据形态、BOM、死代码、生产 hold token），带最小扫描数与阳性对照 `scripts/guardrail_registry.py`；`.gitignore` 忽略 `flywheel.yaml` 与 `data/` |
| 凭据与敏感内容落盘 / 外发 | 写知识 / Skill / 规则前统一过 `core/privacy.py`：`<private>` 脱敏、凭据形态拒绝写入；外发 Webhook、飞书、写入预览与审批理由 / 证据走同一套掩码；公开快照只投影白名单字段 | `core/privacy.py::SECRET_PATTERNS`（唯一事实源）、`openspec/specs/knowledge-write-gate/`、`openspec/specs/approval-card-channels/`、`core/publication.py`、`openspec/specs/policy-studio/` |
| 未授权跨仓写 | 只有 P04 可在 `knowledge_sink.allowed_write_prefixes`（默认 `lessons/`、`topics/`、`projects/`）内写入；路径穿越拒绝，单批物理路径上限 `max_write_set=8`；P02 / P03 只读 | `openspec/specs/knowledge-write-gate/`、`openspec/specs/workflow-orchestration/`、`AGENTS.md` §3、`config.py:148-150` |
| 破坏性删改与越权审批 | `skill_improvement`、`delete` / `overwrite_core`、私密或含凭据页永远判敏感；Skill 更新只追加并逐字节保留原文；`approval_mode` 代码默认 `always`，`auto_approve_writes=false` 把 `auto` 降级为 `smart`；模型 / CLI 执行受安全阀控制；拒绝即 `CANCELLED` 零写入 | `models.py::is_sensitive_write`、`config.py:229-237`、`config.py` `SafetyValvesConfig`、`openspec/specs/workflow-orchestration/`、`openspec/specs/skill-write-gate/` |
| 写入或后检失败留下半截状态 | 临时文件 → 原子替换 → 回读校验；lint / D2 后检失败恢复写前字节；合批后检失败按逆序回滚全批并重同步索引；本地 Git 失败不回滚已验证写入也不失败批次 | `openspec/specs/knowledge-write-gate/`（原子写入、写后回滚、合批回滚）、`openspec/specs/workflow-orchestration/`（P04 本地 Git 提交） |
| 主管身份与历史改写 | `/api/supervisor/*` 仅 Bearer 令牌可入；令牌不进配置导出 / 审计 / 日志 / 异常文本；禁止未经维护者批准对已发布历史 `--force`、rebase 或 amend，提交与推送是维护者动作 | `openspec/specs/supervisor-integration/`、`AGENTS.md` §6 |

## 3. 明确不需过度设防的项（Explicit Non-Threats）

- **本机回环隔离的边界与残余风险**：默认只监听 `127.0.0.1:8765` 能挡住其他机器的直接访问。门户（`/mcp` 除外）现在由 `core/portal_security.py` 的最外层中间件先校验 `Host`：默认只放行回环主机名（`127.0.0.1`、`localhost`、`[::1]`，任意端口）及 `server.allowed_hosts` 追加的主机名，其余 `Host` 返回 400 且请求不进任何路由；再校验 `Origin`：无 `Origin` 的本机调用（CLI、Hook、本机脚本）放行，同源（协议、主机、端口一致，默认端口归一化）或 `server.allowed_origins` 显式列出的精确来源放行，其余来源（含 `null`）的实际请求返回 403、预检返回 400 且不带 `Access-Control-Allow-Origin`，均不进入路由或产生状态变化。CORS 仅对 `server.allowed_origins` 中的来源回显允许头；`/mcp` 子应用保留 DNS 重绑定保护、允许的 host/origin 列表与其既有的 CORS 行为，并与门户共用上述两项配置（`app.py`、`core/portal_security.py`）。残余风险按设计保留：不带 `Origin` 的同机进程（受操作系统账户隔离约束）仍可按信任边界调用回环端口；显式写入 `server.allowed_hosts` / `server.allowed_origins` 的主机与来源被部署者视为可信；`server.allowed_hosts` 未配置且绑定非回环地址时请求会被 400 拒绝并打启动 WARNING，不会静默放行；不内建账号体系或 CSRF 令牌（`docs/PRODUCT.md` 取舍顺序：安全红线优先于兼容性）。
- **配置默认值已是安全默认**：代码默认 `approval_mode="always"`、`auto_approve_writes=false`、主管服务身份默认关闭、Webhook 默认关闭、飞书交互默认关闭、`auto_git_commit` 默认关闭、模型 / CLI 执行由 `safety_valves.model_execution_enabled` 门控、Schema 门禁在脚本缺失时失败关闭（`config.py`；`openspec/specs/workflow-orchestration/`、`approval-card-channels/`、`knowledge-write-gate/`）。不要为正常功能重复加「确认开关」或恒真校验。
- **现有门禁作为唯一收口**：凭据形态只看 `SECRET_PATTERNS`，写入敏感度只看 `is_sensitive_write()`，公开仓卫生只看 `scripts/verify_repo.py`，跨层契约由 `tests/test_arch_invariants.py` 钉住。新增检查器要登记阳性对照（`openspec/specs/repository-gate/`），不要复制第二套模式清单或在业务代码里再写局部扫描。
- **已审定的自动化路径属设计意图**：`smart` 模式下非敏感常规笔记与规则自动放行、P03 零信号短路、Hook 转发失败开放输出 `{"continue": true}` 且不阻断工具调用，都是已审定行为，不是需要补拦截的漏洞（`openspec/specs/workflow-orchestration/` 审批门；`openspec/specs/hook-ingress/`）。
- **平台边界假定成立**：运行依赖操作系统账户隔离与本机文件权限，不在此之上再造容器 / 沙箱隔离；LLM 输出一律视为不可信，进入 P04 前已统一做确定性归一化与校验（`openspec/config.yaml` 项目上下文）。
- **判断边界留给仓主**：某条风险该算红线还是不需过度设防存在歧义时，不替仓主拍板，写入变更提案的「待拍板判断点」逐条给出两种选择的后果。

## 4. 变更校验底线

- **触碰红线目录 / 接口的改动必须触发人工确认（决策卡片）**，拍板前不合入、不归档：
  - 写入链路与门禁：`adapters/knowledge_*`、`adapters/skills.py`、`plugins/wiki_schema/*`、`core/privacy.py`、`models.py::is_sensitive_write`；
  - 审批、凭据与交付：`core/supervisor.py`、`routes/supervisor.py`、`core/approval_channel.py`、`adapters/delivery.py`、`adapters/channels/webhook.py`、主管令牌与配置；
  - 状态机与数据：`core/pipeline/*`、`core/queue_*`、`storage/db/*`、`docs/schema.sql`；
  - 门禁与公开面：`scripts/verify_repo.py`、`scripts/guardrail_registry.py`、`profile/`、`openspec/specs/`、`AGENTS.md`、配置默认值与安全阀（`config.py`、`flywheel.yaml.example`）。
- 依据：热文件必须串行落地（`AGENTS.md` §4「Hot-file discipline」）；归档与合入是维护者决定，提交与推送是维护者动作（`AGENTS.md` §4、§6）；运行时写入的人工确认载体是审批决策卡 `decision_cards`（`docs/glossary.md`、`openspec/specs/workflow-orchestration/`）。
- **同一变更内对齐跨层契约**：新增写入目标、密钥形态、审批来源、阶段副作用或公开文本产物，按 `AGENTS.md` §4「跨层核对清单」一次改齐并补测试；声称修复至少需要 `test` 级证据，触及写入链路、API 或脚本需要 `real` 级证据（`AGENTS.md` §5）。

## 依据

- 边界与护栏：`AGENTS.md` §1–§6、`README.md`
- 默认值与配置来源：`backend/ai_flywheel/config.py`、`flywheel.yaml.example`、`.gitignore`
- 安全契约：`openspec/specs/knowledge-write-gate/`、`openspec/specs/workflow-orchestration/`、`openspec/specs/supervisor-integration/`、`openspec/specs/approval-card-channels/`、`openspec/specs/skill-write-gate/`、`openspec/specs/repository-gate/`、`openspec/specs/hook-ingress/`、`openspec/specs/policy-studio/`
- 代码事实源：`core/privacy.py`、`models.py`、`core/supervisor.py`、`core/publication.py`、`scripts/verify_repo.py`、`core/onboarding.py`
