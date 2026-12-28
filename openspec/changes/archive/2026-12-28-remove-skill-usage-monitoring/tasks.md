# Tasks — remove-skill-usage-monitoring

每个任务行末标注证据方式：`【test】` 自动化测试 / `【real】` 真实运行或浏览器 / `【static】` 代码与文档核对。数字与明细见 `evidence.md`。

## 1. 提议

- [x] 1.1 写 `proposal.md`、`design.md`、`tasks.md` 与 `specs/{control-plane-console,rule-lineage}/spec.md` 增删改，`openspec validate remove-skill-usage-monitoring --strict` 通过 【static】

## 2. 后端

- [x] 2.1 `core/receipts.py`：删除 `record_outcome` 的 `record_skill_usage` 归因调用，`used_skills` 仍写入 outcome 与回执载荷 【test】
- [x] 2.2 `core/dream.py`：删除 `_preview_skill_health_sync`、`_collect_skill_alerts`、`_build_proposals` 的 Skill 提案、`skill_days` / `stale_skill_days` 参数链与 `skill_alerts` / `skill_health_sync` / `stale_skill_count` 输出，更新 docstring 与 `__all__` 【test】
- [x] 2.3 `storage/db/asset_repo.py`：删除 `record_skill_usage`、`sync_skill_health_states`、`reconcile_skill_usage_from_outcomes`；`upsert_skill_asset` 健康态 CASE 去掉 `fail_count < 3`；保留 `classify_skill_health`、`SKILL_HEALTH_STATES`、`aggregate_skill_usage_from_outcomes`（v5 迁移在模块顶层导入其中两个，`SKILL_HEALTH_STATES` 是 `classify_skill_health` 的依赖）并注明用途；保留 `reconcile_missing_local_skills` 【test】
- [x] 2.4 `storage/db/knowledge_repo.py`、`routes/governance.py`、`core/governance.py`、`config.py`：`compute_live_growth_metrics` 去 `stale_skill_days` 与 `stale_skill_count`；快照读取方（`save_metrics_snapshot` 返回值、`get_latest_metrics_snapshot`、`list_metrics_snapshots`）不再输出 `stale_skill_count`，写入固定为 0 且不改表结构；删除 `GET /api/site/skills` 与 `list_merged_skills`；删除 `governance.stale_skill_days`；保留 `/api/site/skills/{skill_name}/preview` 【test】
- [x] 2.5 `core/core_card.py`：删除「活跃 Skill 与实效账本」一节与 `MAX_CARD_SKILLS`，后续章节顺延，页头保留「已登记 Skill：N 个」 【test】
- [x] 2.6 `core/publication.py` 的 `flywheel://core-card` 资源说明与 `mcp_server.py` 的 `used_skills` 说明去掉 Skill 使用监控措辞 【static】
- [x] 2.7 改写受影响的后端测试（控制台、治理、跨模块卫生、演化与蒸馏、Skill 资产对账、策略 YAML、存储回归、迁移与设置、审批通道路由表、策略覆盖与契约），新增快照读取方与「回执带 `used_skills` 不改台账」的用例，记录改动前（基线代码）反证的失败用例数与失败断言 【test】

## 3. 前端

- [x] 3.1 `AssetsFreshnessTab.tsx` 更名 `KnowledgeFreshnessTab.tsx`：删除 Skill 这一栏（筛选、计数、列表、分页、详情抽屉）与 Skill 类型/标签引用；导出 `countPendingKnowledgeDocs`；面板改为「知识笔记保鲜期」单栏占满整行；顶部摘要只统计待复核笔记 【test】
- [x] 3.2 `pages/GovernancePage.tsx`、`App.tsx`、`components/rules/useGovernanceData.ts`：页签更名「知识保鲜」，数字与提示点只由待复核笔记 / `expired_card_count` 决定；删除 `skills` 状态与 `api.listSkills()` 调用；删除 `assetsSkillFilter` 与 `skill` 查询参数读写 【test】
- [x] 3.3 `api.ts`、`types.ts`、`lib/labels.ts`、`AutomationsDreamCard.tsx`、`DocumentReaderModal.tsx`：删除 `listSkills`、`SkillAssetRecord` / `SkillHealthState` / `SkillOrigin`、`stale_skill_count`、`skill_alerts`、`SKILL_HEALTH_LABELS` / `SKILL_ORIGIN_LABELS`、「Skill 提醒」与 Skill 文案；保留 `skillPreview` 与 `SkillPreview` 【test】
- [x] 3.4 改写前端测试：`KnowledgeFreshnessTab.test.tsx` 只测知识笔记筛选并断言无 Skill 栏，另钉住点击笔记以阅读弹窗打开、`Esc` 关闭；`GovernancePage.test.tsx` 去 `stale_skill_count` / `listSkills` 并断言页签名「知识保鲜」、页签计数只算待复核笔记、旧载荷里的 Skill 计数不影响数字与提示点、`?tab=assets&doc=` 深链带筛选进入；新增 `AutomationsDreamCard.test.tsx` 断言无「Skill 提醒」 【test】

## 4. 文档与规格

- [x] 4.1 同步 `flywheel.yaml.example`、`README.md`、`AGENTS.md`（含 P05 阶段矩阵）、`docs/data-model.md`、`docs/glossary.md`、`openspec/config.yaml` 中「资产保鲜」与 Skill 使用监控的表述 【static】

## 5. 验证

- [x] 5.1 运行 `python scripts/verify_repo.py --frontend`（护栏 / 卫生 / openspec / pytest / 前端）全绿 【test】
- [x] 5.2 `openspec validate --all --strict` 通过；在仓外临时副本试运行 `openspec archive` 确认增删改与基线对齐（不在仓内归档） 【test】
- [x] 5.3 写 `evidence.md`（门禁原始数字、反证数字、测试增删明细、偏差与未验证项），按证据等级勾选第 1–5 阶段任务（6.1–6.2 留给维护者） 【static】
- [x] 5.4 在隔离端口沙箱打开 `/rules`「知识保鲜」页签：无 Skill 栏与 Skill 计数、页签名与计数正确、`?tab=assets&skill=stale` 被忽略；同一沙箱用真实 HTTP 核对退役接口与输出字段（不碰 8765 现役服务与真实数据库） 【real】

## 6. 维护者收尾

- [x] 6.1 合并到 main，重启现役 serve 后核对 `/rules`「知识保鲜」页签与旧链接行为 【real】
  - 合并提交 `abeb69b`（`--no-ff`，树与分支头 `7ea619f` 完全相同），已推送；主检出完整门禁 `scripts/verify_repo.py --frontend` 5/5：guardrails 132、hygiene 705 files clean、openspec scanned 20 / hits 0、pytest 1897 passed、frontend built（合并后先由这次门禁重建了 `frontend/dist`，再重启）。
  - 重启前 `doctor`：PASS 7 / WARN 0 / FAIL 0，`knowledge_sink` PASS；`/health` 的 `lock` 为 null。重启后 `/health`：`status ok`、`version 1.2.0`、`lock null`、`started_at 2026-12-28T12:43:13+08:00`；启动日志无 `knowledge_fts rebuild skipped`、无 WARNING / ERROR。
  - 现役 HTTP：`GET /api/site/skills` → 404；`GET /api/site/growth-metrics` 的 `live`、`latest_snapshot` 与 4 行 `history` 均不含 `stale_skill_count`；`GET /api/site/connect` 仍返回 `probed_skills` 48 个；`GET /api/site/dream` 的 `preview` 不含 `skill_alerts` / `skill_health_sync`（`recent_events` 里 2026-12-25 那次真实蒸馏的历史 payload 仍含，属历史记录，下一次真实蒸馏后刷新）；`GET /api/site/core-card` 不含「活跃 Skill」节，页头「已登记 Skill」保留。
  - 现役浏览器（真实 Chromium）：`/rules` 页签为「避坑规则 / 执行规矩 / 待拍板 / 知识保鲜」，「资产保鲜」不存在；「知识保鲜」面板只有「知识笔记保鲜期」一个标题（待复核 0 / 943），整页无「Skill 使用效果」「待检修」字样；旧链接 `/rules?tab=assets&skill=stale` 正常打开「知识保鲜」、无弹窗，`skill=` 被忽略。
- [x] 6.2 Verify 通过且真实运行证据齐全后归档本变更 【static】
  - 独立审核（第 1 轮）通过、无阻塞项。`openspec archive` 后逐 Requirement 对账：`control-plane-console` 的 5 条 MODIFIED、3 条 REMOVED、4 条 ADDED 与 `rule-lineage` 的 1 条 REMOVED、1 条 ADDED 全部落到基线；`openspec validate --all --strict` 通过。
