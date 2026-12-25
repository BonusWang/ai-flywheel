# Proposal: 主管服务身份与主管接口（全权赋权口径）

## Why

1. **现象**：沉淀批次在 `smart` 模式下，只要含 Skill 变更、事故卡、项目配置页、私有页，或写入项数超过高写入阈值，就挂起等维护者批准，批次只能半自动运行。服务目前也不区分调用方：任何本机调用都以维护者的身份留痕，主管若直接调用门户接口，审计上与维护者本人无法区分。2026-12-15 维护者与主管就「由主管 Bot 跟踪批次并接管审批」达成共识，最初的方案只给主管一份受限的允许清单（私有页、事故卡之外的项、`always` 模式与局部批准都留给维护者，令牌带出主管接口一律 403）。
2. **口径变化**：维护者 2026-12-25 的决定把权限改为「主管全权赋权」：主管凭据携带维护者的全权——可以调用控制台能调用的每一个维护者接口，可以批准任何一项计划写入，任何审批模式、全部或其中几项都行。与维护者分开的只有三件事：主管用自己的服务凭据；主管专用接口的批准与取消记在 `orca-supervisor` 来源下；每一笔主管批准先落一条带权限版本、批准项、理由与证据的审查记录，主管凭据在维护者接口上的每一次写另记一条访问痕迹。
3. **根因层级**：缺少一个只给主管用的凭据、一个独立于门户与飞书的审批来源，以及一条把主管的批准与取消同维护者分开读出来的留痕。本变更补这三样，并给出主管跟踪批次所需的接口面；权限上与维护者同权，不再由服务端逐项设限。

## What Changes

- `config.py` 与 `flywheel.yaml.example`：新增 `supervisor.enabled`（默认 `false`）与 `supervisor.token_file`（默认数据目录下的 `supervisor.token`）。
- `core/supervisor.py`（新）：主管服务身份（令牌读取、凭据两条规则、全权访问的识别）、`orca-supervisor` 审批来源、写入项的描述性类别、批准请求自身的检查与权限版本号。
- `core/privacy.py`：`SECRET_PATTERNS` 认识主管令牌的形状，令牌紧贴中文也认得出。
- `app.py`：一条凭据中间件，作为请求经过的最外一层。主管自己的接口（`/api/supervisor/*`）只认 `Authorization: Bearer` 令牌（身份不可用 503，缺凭据 401）；其余所有路径一律放行，带主管令牌的写另记一条 `supervisor_access` 审计（方法、路径、凭据位置，不含取值），查询串里的令牌在判定之前从请求上取走。不再有越界 403。
- `routes/supervisor.py`（新）：`/api/supervisor` 下 6 个接口（状态、运行详情、启动批次、批准、取消、手动巡检）；请求体模型拒绝未声明字段，路由挂未知查询参数校验。
- `routes/query_guard.py`：未知查询参数校验同样覆盖 `/api/supervisor/`。
- `routes/__init__.py`：导出主管路由。
- 主管启动批次接受与门户 `POST /api/site/runs` 相同的一组参数（`phase`、`session_keys`、`queue_ids`、`auto_approve`），自动放行照样受安全阀约束。
- 主管批准：任何写入项、任何审批模式、全部或其中几项都可批准；只保留批次存在且等待审批、序号、至少一项、理由、证据、证据上限这几项请求自身的检查。批准前先落一条 `supervisor_review`，随后用与门户、飞书相同的原子认领，来源 `orca-supervisor`，提问卡选项「主管批准并写入」。
- 基线规格：`workflow-orchestration` 的「审批门」与「批准与取消的原子认领」、`knowledge-write-gate` 的敏感项目配置页与事故卡两条要求，改写为全权口径并带全原有场景。
- 前端：触发方式标签增加 `supervisor`（主管调度）与对应的筛选项。`scripts/guardrail_registry.py` 的凭据样例增加主管令牌形状。
- 路由表测试从 66 条增加到 72 条。

## Capabilities

### Added Capabilities
- `supervisor-integration`：主管服务身份、凭据规则、维护者接口上的访问留痕、主管接口面、写入项类别、全权审批与主管留痕。

### Modified Capabilities
- `workflow-orchestration`：审批门的放行来源增加主管；批准与取消的审计来源渠道增加主管。
- `knowledge-write-gate`：事故卡与项目配置页的审批门由「只等维护者」改为「维护者或主管服务身份皆可批准」。

## Impact

- 后端：`config.py`、`core/supervisor.py`（新）、`core/privacy.py`、`app.py`、`routes/__init__.py`、`routes/supervisor.py`（新）、`routes/query_guard.py`。
- 配置：`flywheel.yaml.example`。
- 前端：`frontend/src/lib/labels.ts`、`frontend/src/components/workflows/RunsPipelinePanel.tsx`（触发方式筛选的一个选项）。
- 脚本：`scripts/guardrail_registry.py`（凭据样例）。
- 测试：`tests/test_supervisor_service_identity.py`（新）、`tests/test_approval_channel_abstraction.py`（路由表 66 → 72）。
- 文档：`AGENTS.md`（总述、包图、单一事实来源表与跨层清单各补一处）。
- 新增 6 条 HTTP 路由。不改 SQLite schema，不改 `core/pipeline/*`、`storage/db/*`、`adapters/knowledge_*`、`plugins/*` 等热文件。
- 默认行为：`supervisor.enabled` 默认关闭，关闭时主管接口一律 503，其余请求在中间件里不被读取、行为与之前一致。开启后主管凭据与维护者同权，这是本变更的意图；本机以同一系统账号运行时不带凭据的请求仍与门户、Hook、CLI 无法区分，见 design.md「边界」。
- 迁移自快照分支 `archive/wip-supervisor-service-identity-20261215`（`7b79714`）：保留令牌文件、凭据位识别、查询串取走、隐私形状、游标与状态窗口、审查记录先于认领等设计；去掉逐项允许清单、`always` 保留、整批批准限制、越界 403 与正文扣留。未移植快照里已由 PR #2 落地的 P04 快照改动，也未抽出 `routes/run_launch.py`（主管路由直接调用编排器的 `start_run_async` / `approve_and_resume_async`）。
