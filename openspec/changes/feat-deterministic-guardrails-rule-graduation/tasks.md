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
- [ ] 11. 真实批次 / 真实 Wiki 下 practice 扫描统计与缺目录报错回归（本变更按约束不触发批次、不写真实 Wiki，留待维护者授权后验证）【real】
