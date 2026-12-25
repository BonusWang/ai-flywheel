# Tasks: 主管服务身份与主管接口（全权赋权口径）

证据见同目录的 `evidence.md`。

- [x] 1. 新增 `supervisor.enabled` 与 `supervisor.token_file` 配置键，同步 `flywheel.yaml.example` 【test】
- [x] 2. `core/supervisor.py`：令牌读取（容忍 BOM 与首尾空白、按请求读取，别的编码与过长的文件不认）、身份状态、凭据两条规则、全权访问的识别 【test】
- [x] 3. `core/privacy.py` 的 `SECRET_PATTERNS` 认识 `fwsp_` 令牌形状；`scripts/guardrail_registry.py` 补凭据样例 【test】
- [x] 4. `app.py` 凭据中间件：按去挂载前缀的路由路径判定；主管接口 401 / 503，其余路径放行，带主管令牌的写留 `supervisor_access`，查询串里的令牌在判定前取走，写不出痕迹不拒请求 【test】
- [x] 5. 写入项类别与批准请求自身的检查；权限版本号为 2；不再有允许清单、`always` 保留与整批批准限制 【test】
- [x] 6. `routes/query_guard.py` 的未知查询参数校验覆盖 `/api/supervisor/`；主管路由的请求体模型拒绝未知字段 【test】
- [x] 7. `routes/supervisor.py`：状态（含游标与窗口）、运行详情、启动批次（与门户同参数，含自动放行与安全阀）、手动巡检 【test】
- [x] 8. 主管批准：私有页、事故卡、项目配置页、Skill、规则、破坏性写入任何模式可批，局部批准生效，`supervisor_review` 先于认领，`orca-supervisor` 来源，认领被拒与记录写不出各有交代 【test】
- [x] 9. 主管取消：`orca-supervisor` 来源、可落库的理由、判定次序、应答带正文摘录 【test】
- [x] 10. 路由表从 66 条增至 72 条；前端触发方式标签与筛选项增加 `supervisor` 【test】
- [x] 11. `AGENTS.md` 包图、单一事实来源表与跨层清单同步 【static】
- [x] 12. 基线规格三个 `MODIFIED` 块带全原场景、按全权口径改写，并在仓库外做一次归档演练 【static】
- [x] 13. 从工作树跑 `python scripts/verify_repo.py --frontend` 与 `openspec validate --all --strict` 并留证据 【real】
- [x] 14. 在隔离沙箱用真实 `flywheel serve` 进程走通关闭、鉴权、全权访问、启动、挂起、批准、取消、巡检与游标（留给负责人演练；本变更不在真实服务上启用） 【real】
