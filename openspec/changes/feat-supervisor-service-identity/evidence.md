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
