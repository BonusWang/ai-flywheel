# Tasks: Policy Studio v2 与协作契约

## Phase 2A —— 策略与后端

- [x] 1. `profile/policies/anti_laziness.yaml` 升至 `2.0.0`：基线 3 条 + 执行 4 条，触发词补齐为 22 个 【test】
- [x] 2. `profile/policies/user_preferences.yaml` 升至 `2.0.0`：拆为 `address_as` / `expression_style` / `thinking_framework` / `non_negotiables` 三维结构 【test】
- [x] 3. `profile/policies/hard_gates.yaml` 升至 `1.2.0`：`alert_at_attempt` 为唯一权威阈值，`outcome_gate` 只留唯一可配开关，移除幽灵键并注明固定不变量，补齐观测工具豁免清单 【test】
- [x] 4. `profile/policies/loop_contract.yaml` 迁出策略目录，改为 `docs/methodology.md` 人读参考，并核实无代码 / 测试 / 文档引用旧路径 【static】
- [x] 5. `core/policies.py`：统一所有目录的显式 `policy_id` 策略发现规则并排除 `project_mappings.yaml` / 无 ID 文件；新增 `list_public_default_policies()` 与 `load_public_site_profile()` 白名单元数据 【test】
- [x] 6. `core/publication.py`：公开快照与公开概览（HTTP `/api/v1/*`、`/llms.txt` 与 CLI）全面使用严格白名单，只读随包公有 `site.yaml` 与内置策略，剥离本地规则自由文本、来源文件名、会话键与锁持有者 【test】
- [x] 7. `core/policies.py::update_policy`：严格可编辑策略与字段路径白名单（含称呼非空、`alert_at_attempt` `[2, 10]`、拒绝只读键与未知键）、稀疏 patch、`_has_ui_override` / `_ui_override_fields`、覆盖写/迁移/重置与审计事件同事务原子提交（`BEGIN IMMEDIATE`）；`migrate_legacy_overrides()` 清理孤立/非法旧覆盖并记审计；`routes/governance.py` 返回 422 【test】
- [x] 8. `core/policies.py::render_user_preferences_card`：注入 `[思考判断]` 段并兼容结构化条目；`core/activation.py` + `storage/db/session_repo.py` 倒序查询真正最新一条偏好回执并支持 `A → B → A` 及 `>200` 轮补发 【test】
- [x] 9. `mcp_server.py`：`flywheel://policies/active` 标注每份策略的 `_runtime_consumers`，并说明该资源是配置视图 【test】
- [x] 10. `core/hooks.py`：消费顶层 `hard_gates.enabled`，阈值以 `alert_at_attempt` 为单一权威、仅旧键时按 `max + 1` 推导、读不出时回落默认值，`mode` 不构成拦截开关；`core/receipts.py`：可配开关受顶层控制、空证据 real pass 与必填项未过标 success 始终受检 【test】
- [x] 11. `core/retro_advisory.py`：不再接收用户偏好，`matched_preference` 恒为空；按信号类型与证据字段分级，普通摘要关键词只提示人工核对 【test】
- [x] 12. 激活回执记录规则内容版本与展示检查项；P02 提示词透传版本并要求证据充分；P04 核对规则版本一致才结算且空证据 `violated` 不阻断同批其他会话有效 `passed` 【test】
- [x] 13. `adapters/runners/contracts.py`、`adapters/runners/heuristic.py`、`core/governance.py`、`core/activation.py`、`core/core_card.py`：移除口号式检查项兜底，根因待查或无具体检查项时禁止晋升（保留观察并返回 422 缺项），核心卡如实显示"缺检查项，查看规则详情" 【test】
- [x] 14. 口径校准：`storage/db/dict_repo.py` 的 `processed` 标签、核心卡 Skill 计数文案、`storage/seed.py` 演示回执的非自然演示标识、P03 提示词的类型专属结构 【test】
- [x] 15. 新增 `tests/test_policy_studio_v2.py` 全量边界回归测试，并同步更新 `tests/test_retro_advisory.py` 【test】
- [x] 16. 运行 `python -m pytest tests -q`、`openspec validate --all --strict`、`python scripts/verify_repo.py`，三者退出码均为 0 【test】
- [x] 17. 在隔离真实 `flywheel serve` 进程上验证：HTTP 公开快照零私有标记、网页稀疏覆盖的保存 / 继承 / 持久层 SQLite 验证 / 重置与 422 拦截 【real】

## Phase 3 —— 前端 A+C 三维工作台与 5+1 控制台体验优化

- [x] 18. `PolicyStudioTab.tsx` / `PolicyDisciplineView.tsx` / `PolicyCollabView.tsx` / `PolicyPreviewModal.tsx`：A+C 分层展示与编辑（执行纪律 + 可折叠运行护栏与只读工具名单 / 协作方式三维分区），支持字段级来源微标、实时注入预览与保留未编辑结构化思考条目 【real】
- [x] 19. `PolicyStudioTab.tsx` / `RulesRetroPage.tsx`：按策略稀疏保存、按 `_has_ui_override` 判定重置、防迟到 GET 与重置并发覆盖、修复暗色危险按钮对比度、`Modal` 绑定 `aria-labelledby`、`AutoGrowTextarea` 卸载清理全局监听 【real】
- [x] 20. `frontend/src/lib/labels.ts`、`StatusBadge.tsx`、`WorkflowsPage.tsx`、`RunPipelineRow.tsx`、`QueueRow.tsx`、`HomePage.tsx`、`AutomationsPage.tsx`、`AboutPage.tsx` 与 `types.ts`：队列 `processed` 标签同步为"已回顾结算"，补齐策略来源元数据并完成 5+1 页面轻量体验与对比度修正 【real】
- [x] 21. `frontend/src/components/rules/CluesRetrosSubView.tsx`：复盘建议按新的分级与标签展示，移除废弃的个人红线展示分支 【static】
- [x] 22. `cd frontend && npm run build` 与 `python scripts/verify_repo.py --frontend` 全绿 【test】
- [x] 23. 真实无头 Chrome CDP 端到端验证：三维偏好编辑、稀疏落库、跨重载回显、三端缩放零截断、暗色模式与重置恢复基线 【real】
