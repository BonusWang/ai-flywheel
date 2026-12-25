# Evidence: 主管服务身份与主管接口（全权赋权口径）

变更 `feat-supervisor-service-identity`。验证日期 2026-12-25。代码在工作树里的变更分支上，
基于 `main` 的 `17e8374`，未提交、未归档，也没有上到正在运行的服务上。

环境：Windows 11，Python 3.11（仓库的虚拟环境），FastAPI / Starlette / Pydantic 2 / pytest；
前端 Node 与 npm 11.9.0。测试与门禁都从工作树运行，`PYTHONPATH` 指向工作树的 `backend`，
`PYTHONDONTWRITEBYTECODE=1`。工作树原先没有 `frontend/node_modules`，门禁前用 `npm ci` 装了一份（gitignored）。

## 1. 自动化测试【test】

`tests/test_supervisor_service_identity.py` 新增，124 条用例（72 个测试函数），分五组：

| 组 | 测试函数 | 钉住的契约 |
|---|---|---|
| 身份 | 19 | 默认关闭；令牌文件的路径、编码、长度与形状；凭据规则只有两条；换令牌与经站点配置打开都不用重启；隐私门禁认识令牌；令牌紧贴中文被掩码；导出不含令牌 |
| 全权访问 | 14 | 主管令牌可读 `/api/site/*`、`/health`、`/llms.txt`、`/api/events`，可写配置、调度与策略文件；写留 `supervisor_access`（方法、路径、位置），读不留痕；挂在路径前缀下；多个 `Authorization` 头；令牌放在别的凭据位与查询串；跨域预检；查询串不进访问日志；痕迹写不出不拒请求；走门户审批接口；路由面正好 6 条；未知查询参数 422 |
| 全权审批 | 14 | 8 个类别与敏感标记；私有页（10 种写法）、普通页（13 种写法）；私有页（草稿、磁盘目标页）可批且摘录照给；破坏性写入可批；局部批准；序号严格整数；理由、证据与上限；`always` 可批；锁被占用；写不出审查记录 |
| 留痕 | 7 | 审查记录先于认领；来源与选项；理由与证据清洗；真实批次批准后到达 `PASS`；取消与理由；判定次序；取消应答带摘录 |
| 接口 | 18 | 404；状态与生效审批模式；锁占用；空闲游标；每个结束只报一次；放行来源；长轨迹；短轨迹；窗口截断；无效游标；详情；主管启动；与门户同参数；自动放行与安全阀；锁占用；安全阀关闭；巡检；前端标签 |

与三个相邻的测试文件一起跑（`tests/test_approval_channel_abstraction.py`、`tests/test_guardrail_positive_controls.py`、
`tests/test_contract_ssot.py`）：**187 passed**（60.38s）。

## 2. 仓库门禁【real】

从工作树根运行 `python scripts/verify_repo.py --frontend`（2026-12-25）：

| 检查 | 结果 |
|---|---|
| guardrails（阳性对照 / 根守卫） | 132 个阳性对照全部保持（`supervisor-token` 样例已登记） |
| hygiene | 607 个文件干净 |
| openspec | 19 项通过，扫描干净 |
| pytest（全量，含 `tests/plugins`） | **1774 passed**（390.01s） |
| frontend | 构建通过（`tsc -b && vite build`，扫描 1650） |
| 合计 | **5 项检查全部通过** |

`openspec validate --all --strict`：19 passed, 0 failed（含本变更）。

归档演练（仓库外临时副本）：`openspec archive feat-supervisor-service-identity --yes` 成功，
`+7 added, ~4 modified, -0`；`knowledge-write-gate` 与 `workflow-orchestration` 的 `#### Scenario:` 标题
前后对比无丢失，仅新增「主管批准走同一认领原语」一条。任务 14（真实进程演练）未勾选，所以归档只作演练、未在仓库内执行。

## 3. 静态对齐【static】

- `AGENTS.md`：总述、包图（`routes/` 增加 `supervisor`、`app.py` 中间件、`core/` 增加 `supervisor`）、单一事实来源表新增一行、跨层清单两行。
- `tests/test_approval_channel_abstraction.py`：`EXPECTED_ROUTES` 66 → 72，新增 6 条 `/api/supervisor*`。

## 4. 与快照分支的差异

参考快照 `archive/wip-supervisor-service-identity-20261215`（`7b79714`）按受限允许清单实现。本变更按 2026-12-25
「主管全权赋权」重写：

- 去掉允许清单（`private_page`、`target_unreadable`、`destructive_action`、`contract_hold`、未知类型/动作）、
  `approval_mode_reserved`（`always`）、`partial_approval_unavailable`、`supervisor_credential_out_of_scope` /
  `supervisor_scope_refused` 与 `content_withheld`；主管令牌在维护者接口上放行并留 `supervisor_access`。
- 主管启动增加 `auto_approve`（与门户同名同义，照受安全阀约束）；`phase` 用 `str` 加校验器（避免 OpenAPI 里出现
  未导出的枚举，契约 SSOT 测试要求每个 enum 都是 `models.py` 的枚举）。
- 权限版本 `SUPERVISOR_AUTHORITY_VERSION = 2`。
- 未移植快照里由 PR #2 已落地的 P04 快照改动（`stage_post_approval.py`、`plugins/wiki_schema/gate.py`、
  `t5_adapter.py` 等），也未抽出 `routes/run_launch.py`（主管路由直接调用编排器）；未改 `models.py`
  （`declares_private_page` 在 main 上已覆盖测试列出的全部写法）；前端改的是 main 现存的
  `RunsPipelinePanel.tsx` 而非快照里的 `WorkflowsPage.tsx`。

## 5. 未覆盖与开放项

- **真实进程级证据（【real】）**：没有在隔离沙箱起 `flywheel serve` 走一遍；测试是进程内 `TestClient`
  （含 `root_path="/fw"` 与服务挂载前缀、真实 SSE 流第一行、直接调 ASGI 核对查询串被取走）。任务 14 留给负责人演练。
- 未在真实 8765 服务上启用主管身份、未改 `flywheel.yaml`、未重启服务、未触发批次。
- 未做浏览器检查（前端改动只是在触发方式筛选里加一个选项与一个标签）。
- 已知缺口（design.md §5）：审查记录不在认领事务内；认领的 `approved` 摘要措辞仍是「人工批准放行（来源=…）」；
  状态只读最近 500 个运行；经门户接口用主管令牌批准时来源记为 `portal`（靠 `supervisor_access` 看出位置）。

## 6. 任务 14：隔离沙箱真实 `flywheel serve` 进程演练【real】

演练由独立 worker 在隔离沙箱完成（worktree 等价 `a8659e7`，真实 uvicorn 进程 `127.0.0.1:8798`，全新临时 data 与空 SQLite DB，最小临时 Wiki 副本，进程内桩 runner 零模型调用，投递/调度/飞书全禁）。自动断言 49/49 通过；未发现需修复的代码缺陷；主仓、`E:/wiki`、`data/`、`flywheel.yaml` 与现役服务零改动。沙箱结束后已清理，令牌值全程未打印、证据与 DB 字节中命中 0 次。

| 步骤 | 实测（请求 → 状态码 → 关键证据） |
|---|---|
| 1 关闭 | `GET /api/supervisor/status` 无凭据 → **503** `supervisor_disabled`；`GET /api/site/overview`、`GET /api/site/automations` → **200** |
| 2 鉴权 | `PUT /api/site/config {"supervisor":{"enabled":true}}` → **200**（`restart_required=false`）；令牌文件缺失 → **503** `supervisor_credential_missing`；无 `Authorization` → **401** `supervisor_credential_required`；错 Bearer → **401** `supervisor_credential_invalid`；正确 Bearer → **200**（`source=orca-supervisor`、`authority_version=2`、`approval_mode=always`）；坏令牌文件（非 hex）→ **503** `supervisor_credential_malformed`，恢复后立刻 200（逐请求重读） |
| 3 全权访问与门禁 | Bearer `GET /api/site/overview`、`/api/site/automations` → **200**，`supervisor_access` 行数仍 0（读不记）；Bearer `PUT /api/site/automations/schedule {"daily_cron":"5 20 * * *"}` → **200**；audit `supervisor_access`（actor=`orca-supervisor`、`entity_type=supervisor`、`entity_id=access`、payload `{method:"PUT", target:"/api/site/automations/schedule", presented_as:"authorization"}`，无令牌）；`GET /api/supervisor/status?probe=1` → **422** `unknown=["probe"]`；`POST /api/supervisor/runs {"phase":"daily","bogus":1}` → **422** `extra_forbidden`；`since=not-a-timestamp` → **400** `invalid_cursor` |
| 4 启动 | 合成会话 2 个入队；Bearer `POST /api/supervisor/runs {"phase":"daily","session_keys":[...]}` → **200**（`run_id=run-f32b74d635`、`background=true`）；`workflow_runs.trigger_source=supervisor`、`runner_mode=api:sandbox-stub`；audit `run_started`（actor=`supervisor`）与 `planned_doc_routed`（`routed_docs=2`、`unrouted_docs=0`、`route.source=declared`） |
| 5 挂起 | `GET /api/supervisor/runs/{id}` → `AWAITING_APPROVAL`、`trigger=supervisor`；2 项 `routine_note` 带 `wiki_route` 与 `practice_index_entry` 副作用；`awaiting=[run]`、`work_pending=true`；批准前沙箱 Wiki 无新增文件 |
| 6 部分批准 | Bearer `POST /api/supervisor/runs/{id}/approve {"approved_indices":[0],"reason":"…","evidence":{…}}` → **200**；最终 `PASS`、`planned_writes[*].approved=[true,false]`、`lock_released=1`；只写出第 0 篇并更新索引，第 1 项目标文件不存在；audit 顺序 `planned_doc_routed` → `awaiting_approval` → **`supervisor_review`**（actor=`orca-supervisor`、`authority_version:2`、`approved_indices:[0]`、`not_approved_indices:[1]`、`approved_categories:{routine_note:1}`、reason、evidence）→ **`approved`**（actor=`orca-supervisor`、`lock_continuously_held:true`、`selected_option="主管批准并写入"`）→ `run_completed`；决策卡 `done`、`selected_option="主管批准并写入"` |
| 7 取消 | 会话 3 启动 `run-60dc1dfa5a` 挂起；`reject {"reason":"   "}` → **400** `reason_required`；`reject {}` → **422**；带理由 → **200**，最终 `CANCELLED`、P04–P07 `SKIPPED`、`lock_released=1`；audit `rejected`（actor=`orca-supervisor`、`source=orca-supervisor`、带 reason），无 `supervisor_review`/`approved`；Wiki 无变化，会话回 `pending`、队列项回 `queued` |
| 8 巡检与游标 | `POST /api/supervisor/recover` → **200** `{reaped_count:0, reaped_run_ids:[]}`；`GET /api/supervisor/status?since=<挂起前游标>` → `settled` 两条各报一次（`run-f32b74d635` PASS、`approval_source=orca-supervisor`；`run-60dc1dfa5a` CANCELLED、`approval_source=auto`），`awaiting=[]`；带上次 `next_cursor` 再取 → `settled=[]`、`work_pending=false`，后续调用不重复 |

观察与边界：

- `POST /api/supervisor/runs` 返回 200（非 202），响应 `run:null`、`background:true`、`status:"RUNNING"`，与实现一致。
- 单次取消的运行在 `settled` 里的 `approval_source="auto"`：实现从 `approved` 事件推导来源，取消事件自带 `source="orca-supervisor"`；符合规格，调用方需知悉。
- `next_cursor` 每次调用按服务器当前时间前进，「同一游标不重复上报」由 `since` 语义保证。
- 待审批时原始 detail 的 `planned_writes[*].approved` 默认全 `true`，认领后持久化为 `[true,false]`；`items` 视图不暴露该字段（既有行为，非本变更引入）。
- 沙箱边界：投递、调度、模型调用与门禁脚本后检（D2）禁用或空置，未覆盖真实 Wiki 的 D2 与飞书/Git 收口；去重保护在演练中真实触发（`practice_near_duplicate` → `unrouted_docs`），非缺陷。
- 证据等级：**real**（真实进程、HTTP 状态码、SQLite 工作流/决策卡/审计行、真实临时文件写入）；模型调用、外部投递与 D2 脚本部分不声称 real。

