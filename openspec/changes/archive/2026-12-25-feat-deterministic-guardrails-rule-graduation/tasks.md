## 实施与验收

- [x] 1. 仓库门禁扫描根校验、实际扫描根/数量/命中数输出与最小扫描数下限（`scripts/verify_repo.py`）【test】
- [x] 2. 凭据形态清单失败关闭，并修复被阳性对照发现的 `private-home-repo` 失效正则【test】
- [x] 3. 纯结构谓词抽取到 `scripts/arch_guards.py`，`tests/test_arch_invariants.py` 改为委托同一实现并新增扫描数断言与插件清单契约【test】
- [x] 4. 集中阳性对照注册表与根守卫（`scripts/guardrail_registry.py`），`verify_repo.py` 每次调用先跑自检并输出家族明细与失败检查器 id【test】
- [x] 5. pytest 覆盖注册表活清单：卫生模式、凭据标签、生产 hook token、validator/postflight 全部问题码与检查器家族（`tests/test_guardrail_positive_controls.py`）【test】
- [x] 6. Wiki 写门禁 `scan_project_practice_cards` 缺目录抛 `WikiGateError`、回填扫描统计、路由证据记录 `practice_scan`，并同步相关测试断言；合并 main 后补 `WikiGate.normalize_planned_document` 规范化后校验的必坏 / 干净样本【test】
- [x] 7. 契约枚举单一事实来源：导出脚本、生成物 `frontend/src/generated/contract-enums.ts`、`types.ts` 引用生成物、漂移与 OpenAPI 对齐测试（`tests/test_contract_ssot.py`）【test】
- [x] 8. 门户 19 个请求体模型（22 个端点绑定）`extra="forbid"`（OpenAPI `additionalProperties: false`）与 `/api/site/*` 未知查询参数 422（`routes/query_guard.py`）【test】
- [x] 9. `update_runtime_config` 拒绝未知顶层配置段与非映射段（HTTP 400）【test】
- [x] 10. 全量门禁 `scripts/verify_repo.py --frontend` 与 `openspec validate --all --strict` 全绿【test】
  - 进展（2026-12-25，合并 `origin/main` b987e09 后）：`verify_repo.py --frontend` 全 PASS——guardrails 131/131（repo-hygiene 23、arch-structure 25、wiki-validator 52、wiki-postflight 6、wiki-checker 16、root-guard 9）、hygiene 592 文件 0 命中、openspec 21 项、pytest 1650 passed、frontend 1650 模块；`openspec validate --all --strict` 21 passed。合并后首次全量跑的 3 个失败已修（两处旧 `trigger_source` 测试载荷、一处 `types.ts` 字面量断言改为读生成枚举）。
- [x] 11. 真实批次 / 真实 Wiki 下 practice 扫描统计与缺目录报错回归（本变更按约束不触发批次、不写真实 Wiki，留待维护者授权后验证）【real】
  - 进展（2026-12-25，v1.1.0 合并后授权验证）：隔离沙箱（真实 `flywheel serve` 进程，独立端口与全新临时 DB；真实 Wiki 的只读副本；模型 runner 为进程内桩、零模型/外部调用；不写真实 Wiki 与真实数据目录）回放新建 `project-practice-lite` 实战卡路由，P03 `planned_doc_routed` 的 `route.evidence.practice_scan` 为 `scanned_files=133`、`scanned_cards=124`，与独立脚本按同一规则扫描副本磁盘的计数逐项一致（`project_dir` 为项目目录名、`root` 指向副本内该项目目录）；P04 未执行、副本未写入。缺目录回归：目录改名后 `scan_project_practice_cards` 与 `WikiGate.evaluate_route` 均抛 `WikiGateError`（"practice scan root … does not exist; refusing to report zero practice cards"），未被吞掉；进程级在规划期间移走目录时 P03 节点 FAILED、会话回 pending、锁释放；若目录在 P03 候选发现前已缺失，则在更早的项目候选匹配阶段以 `declaration_invalid` 显式拒绝、无写入（不经过 practice 扫描，如实列为边界）。沙箱进程已停、临时副本与临时数据已删，真实 Wiki 与真实库核对无改动。线上真实批次（模型产出计划）另在 2026-12-25 20:00 定时批次观察。
