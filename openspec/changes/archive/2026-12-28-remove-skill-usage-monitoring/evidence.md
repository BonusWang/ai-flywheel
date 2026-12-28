# 验证证据：remove-skill-usage-monitoring

> 证据分级：**test**（自动测试 / openspec / 仓库门禁）、**static**（代码与规范核对）、**real**（隔离沙箱、隔离端口的真实组件与真实浏览器，不是现役服务）。
> 本轮约束：不合并、不归档、不写实库、不重启现役 `serve`；沙箱在仓库之外的临时目录（`<scratch>`）里运行，用独立端口、独立 SQLite 库、独立知识根与 Skill 目录，启动脚本核对过运行的代码包指向本 worktree、端口不是现役端口、运行器为 `dry_run`；浏览器只访问沙箱端口。现役收敛证据（6.1）与仓内归档（6.2）留给维护者。

## 1. 范围与基线（static）

- 基线：`origin/main` = `89022e0`；分支 `task/remove-skill-usage-monitoring`（worktree `<worktree>`）。
- 提交：`e99c041` propose；`0254abb` fix（36 文件，+859 / −1628）；`6223ac3` docs 对齐（9 文件，+33 / −28）；`748a46d` test 补钉（2 文件，+86 / −3）；本提交（verify 文档：`design.md` / `specs/control-plane-console/spec.md` 的核实订正、`tasks.md` 勾选、本文件）。
- 用例规模（实测）：后端 `pytest --collect-only` 基线 1896 → 1897；前端 `vitest run` 基线 14 文件 92 用例通过 → 15 文件 100 用例通过。基线提交上的完整门禁没有单独重跑；改动前对照用 §2 的反证与 §4.1 的基线沙箱。

## 2. 改动前反证（test）

### 2.1 后端

方法：`git archive 89022e0 backend tests docs profile pyproject.toml flywheel.yaml.example` 导出基线树到仓外临时目录，再把本变更最终的 11 个改动测试文件覆盖进去，`PYTHONPATH` 指向基线导出树（运行前核对 `ai_flywheel.__file__` 指到导出树），运行这 11 个文件：

```
19 failed, 129 passed in 50.87s
```

11 个新增用例全部失败，9 个同名改写用例里 8 个失败（另一个是 v5/v6 迁移夹具改写，基线上同样通过），其余 128 个原有未改用例通过。19 个失败与断言：

| 基线失败的用例 | 基线上的失败断言 |
|---|---|
| `test_approval_channel_abstraction.py::test_every_application_route_survives_the_split` | 路由全集比对不等：基线仍注册 `GET /api/site/skills` |
| `test_control_plane_console.py::test_site_skills_endpoint_retired_and_knowledge_freshness_enrichment` | `assert 200 == 404` |
| `test_console_governance_ux.py::test_skills_list_endpoint_retired_while_local_probe_still_works` | `assert 200 == 404` |
| `test_cross_module_hygiene.py::test_governance_stale_observation_days_default_and_no_skill_monitor_key` | `'stale_skill_days' not in {…FieldInfo…}`：基线模型仍有该字段 |
| `test_cross_module_hygiene.py::test_core_card_has_no_skill_usage_ledger_section` | `'活跃 Skill 与实效账本' not in …`：基线卡上仍有该节 |
| `test_cross_module_hygiene.py::test_core_card_knowledge_section_drops_archived_absolute_and_non_markdown` | `IndexError`：基线该节是 `## 4.`，按新节号 `## 3.` 切片取不到 |
| `test_cross_module_hygiene.py::test_core_card_knowledge_section_caps_at_18` | 同上 `IndexError` |
| `test_cross_module_hygiene.py::test_live_growth_metrics_drop_stale_skill_count` | `'stale_skill_count' not in {…}`：基线 `live` 仍有该键 |
| `test_cross_module_hygiene.py::test_dream_leaves_skill_assets_untouched_and_closes_retired_rule_dissents` | `'skill_alerts' not in {…}`：基线蒸馏结果仍有该键 |
| `test_flywheel_evolution_and_dream.py::test_friday_dream_freshness_expiry_renewal_and_no_skill_attribution` | `'skill_alerts' not in {…}` |
| `test_flywheel_evolution_and_dream.py::test_outcome_used_skills_are_recorded_but_never_attributed_to_skill_assets` | 提交回执前后 `skill_assets` 行不相等：基线仍归因 `used_skills` |
| `test_flywheel_evolution_and_dream.py::test_startup_migration_repairs_legacy_partial_inflated_skill_failures_idempotently` | `assert not True`：基线 DB API 仍有 `record_skill_usage` / `sync_skill_health_states` / `reconcile_skill_usage_from_outcomes` |
| `test_skill_assets_reconcile.py::test_missing_local_skill_retires_and_restores_cleanly` | `assert 'retired' == 'active'`：基线 `upsert_skill_asset` 的 `fail_count < 3` 让冻结 `fail_count = 5` 的目录恢复后回不到 `active` |
| `test_policy_yaml_and_rule_apis.py::test_growth_metrics_route_stops_passing_stale_skill_days` | `'stale_skill_count' not in {…}`：基线 `live` 仍有该键 |
| `test_policy_yaml_and_rule_apis.py::test_growth_metrics_snapshots_stop_exposing_the_retired_skill_column` | `'stale_skill_count' not in {…}`：同上 |
| `test_storage_and_lock_regressions.py::test_flywheel_yaml_example_covers_all_config_keys_and_drops_dead_keys` | 示例配置的 `governance` 仍有 `stale_skill_days` |
| `test_storage_and_lock_regressions.py::test_compute_live_growth_metrics_excludes_superseded_and_drops_stale_skill_count` | `'stale_skill_count' not in {…}` |
| `test_policy_overrides_and_contracts.py::test_the_core_card_shows_a_missing_check_as_missing` | `'成功回执' not in …`：基线卡上仍渲染 Skill 实效账本 |
| `test_high_order_rule_governance.py::test_governance_example_config_and_cross_layer_parked_status` | 模型 `model_fields` 仍有 `stale_skill_days` |

### 2.2 前端

方法：基线前端树（`git archive 89022e0 frontend`，`node_modules` 以目录联接指向 worktree 已安装依赖，不入库），覆盖进本变更最终的 3 个测试文件，`npx vitest run`：

```
Test Files  3 failed (3)
     Tests  6 failed | 5 passed (11)
```

| 文件 | 基线上的结果 | 失败原因 |
|---|---|---|
| `components/rules/KnowledgeFreshnessTab.test.tsx`（3 用例） | 0 用例运行，整个文件失败 | `Failed to resolve import "./KnowledgeFreshnessTab"`：基线没有该组件 |
| `components/automations/AutomationsDreamCard.test.tsx`（2 用例） | 2 失败 | 基线读 `activeDream.skill_alerts.length` 抛 `TypeError`；基线渲染「…与长期未用的 Skill」与「Skill 提醒 1 个」 |
| `pages/GovernancePage.test.tsx`（9 用例） | 4 失败 / 5 通过 | 第四个页签是「资产保鲜」不是「知识保鲜」；找不到 `role="group"` 名为「笔记保鲜状态筛选」的筛选组 |

## 3. 实现（apply）

### 3.1 改动内容（static）

**后端**（`0254abb`）：

| 文件 | 改动 | 对应需求 |
|---|---|---|
| `core/receipts.py` | `record_outcome` 不再调用 `record_skill_usage`；`used_skills` 仍写入 outcome 记录与回执载荷 | 回执 Skill 归因停记与存量计数冻结 |
| `core/dream.py` | 删 `_preview_skill_health_sync`、`_collect_skill_alerts`、Skill 清理/检修提案、`skill_days` / `stale_skill_days` 参数链、`skill_alerts` / `skill_health_sync` / `stale_skill_count` 输出与摘要措辞；`__all__` 同步 | 控制面 Skill 使用监控接口与周五蒸馏输出退役 |
| `storage/db/asset_repo.py` | 删 `record_skill_usage`、`sync_skill_health_states`、`reconcile_skill_usage_from_outcomes`；`upsert_skill_asset` 健康态 CASE 去掉 `fail_count < 3`（保留 `external` / `retired` → `active` 回退）；保留 `classify_skill_health`、`SKILL_HEALTH_STATES`、`aggregate_skill_usage_from_outcomes` 供历史 v5 启动修复（注释注明「仅服务历史迁移」）；保留 `reconcile_missing_local_skills` 的退役/恢复生命周期 | 回执…；控制面…退役；本地 Skill 探测与退役生命周期不受影响 |
| `storage/db/knowledge_repo.py` | `compute_live_growth_metrics(today_ymd=None)` 去 `stale_skill_days` 形参与 `stale_skill_count` 键；`save_metrics_snapshot` 写该列固定 `0`，返回值与 `get_latest_metrics_snapshot` / `list_metrics_snapshots` 统一经 `_metrics_snapshot_row` 去掉 `_RETIRED_SNAPSHOT_COLUMNS` 里的键（表结构不动） | 增长指标不再输出 Skill 闲置数；存量快照行不再输出且不被修复 |
| `routes/governance.py` | 删 `GET /api/site/skills`；`growth-metrics` 路由调用 `compute_live_growth_metrics()` 不带 `stale_skill_days`；保留 `GET /api/site/skills/{skill_name}/preview` | Skill 列表接口退役而预览接口保留 |
| `core/governance.py` | 删 `list_merged_skills` | 同上 |
| `config.py` | 删 `GovernanceConfig.stale_skill_days`；Pydantic 默认忽略未知键，旧 `flywheel.yaml` 带着该键照常加载（临时配置实测：加载成功，`hasattr(cfg.governance, "stale_skill_days") == False`） | 配置与文档 |
| `core/core_card.py` | 删 `MAX_CARD_SKILLS` 与「活跃 Skill 与实效账本」一节（调用 / 成功回执 / 失败计数）；关键经验卡与时效提醒顺延为 `## 3.`；页头 `已登记 Skill：N 个` 保留 | 核心索引卡如实显示缺检查项且不显示 Skill 使用计数 |
| `core/publication.py` | `flywheel://core-card` 资源说明去掉「活跃 Skill 实效账本 / skill effectiveness ledger」措辞 | 文档与资源说明 |
| `mcp_server.py` | `used_skills` 参数说明改为 `used_skills lists local Skills actually invoked during this task; stored with the outcome for traceability only.`（不再提 anti-Skill-theater 统计） | 同上 |

**前端**（`0254abb`）：

| 文件 | 改动 |
|---|---|
| `components/rules/AssetsFreshnessTab.tsx` → `KnowledgeFreshnessTab.tsx`（由旧文件更名重写，788 → 314 行） | 删 Skill 栏（筛选、计数、列表、分页、详情抽屉、`SkillAssetFilter`、`skillHealthState`、`countAttentionSkills`、`SKILL_HEALTH_DOT` 等）；导出 `countPendingKnowledgeDocs` 取代 `countAssetAlerts`；单栏「知识笔记保鲜期」占满整行；顶部摘要只统计待复核笔记；保留 `DocumentReaderModal` 阅读弹窗 |
| `pages/GovernancePage.tsx` | 页签文案「资产保鲜」→「知识保鲜」；数字取 `countPendingKnowledgeDocs(gov.knowledgeDocs)`；未加载提示点只取 `growth.expired_card_count > 0`，title「存在待复核知识笔记」；副标题改「…与知识保鲜」；不再传 `skills` / `initialSkillFilter` |
| `App.tsx` | `RouteIntent` 删 `assetsSkillFilter`；`parseLocation` / `buildUrl` 不再读写 `skill`；`assetsDocFilter` 与 `?tab=assets` 保留 |
| `components/rules/useGovernanceData.ts` | 删 `skills` 状态与 `api.listSkills()` 请求；该页签懒加载只取 `api.listKnowledge()` |
| `api.ts` / `types.ts` / `lib/labels.ts` | 删 `listSkills`、`SkillOrigin`、`SkillHealthState`、`SkillAssetRecord`、`SKILL_HEALTH_LABELS`、`SKILL_ORIGIN_LABELS`、`GrowthMetricsLive.stale_skill_count`、`DreamResult.skill_alerts`；保留 `skillPreview` 与 `SkillPreview` |
| `components/automations/AutomationsDreamCard.tsx` | 删「Skill 提醒 N 个」与 `activeDream.skill_alerts` 读取；说明文案去掉「与长期未用的 Skill」 |
| `components/ui/DocumentReaderModal.tsx` | 注释里的组件名改为 `KnowledgeFreshnessTab` |

**配置与文档**（`6223ac3`）：`flywheel.yaml.example` 删 `stale_skill_days`；`README.md`、`AGENTS.md`（P05 阶段矩阵）、`docs/data-model.md`、`docs/glossary.md`、`openspec/config.yaml` 把「资产保鲜」改「知识保鲜」，并把周五蒸馏 / 回执 / `skill_assets` / 快照列等表述改为退役口径。`CHANGELOG.md` 未改。

### 3.2 测试增删改明细（test）

**后端删除并替代（10 对）**：

| 删除的用例 | 替代用例 | 原因 |
|---|---|---|
| `test_console_governance_ux.py::test_skills_api_merges_locally_probed_skills` | `test_skills_list_endpoint_retired_while_local_probe_still_works` | `GET /api/site/skills` 退役（404）；同一用例继续钉住 `probe_local_skills()` 仍返回本地 Skill、预览接口仍 200 |
| `test_control_plane_console.py::test_site_skills_and_knowledge_freshness_enrichment` | `test_site_skills_endpoint_retired_and_knowledge_freshness_enrichment` | 同上；知识保鲜的过期补全不变 |
| `test_cross_module_hygiene.py::test_governance_stale_thresholds_default_to_14_and_21` | `test_governance_stale_observation_days_default_and_no_skill_monitor_key` | `stale_skill_days` 已删；`stale_observation_days = 14` 默认值保留 |
| `test_cross_module_hygiene.py::test_core_card_skills_only_invoked_with_a_local_source_sorted_and_capped` | `test_core_card_has_no_skill_usage_ledger_section` | 卡片不再有 Skill 计数节；改钉「无该节、无成功回执、章节 `## 3.`、页头登记数保留」 |
| `test_cross_module_hygiene.py::test_live_growth_stale_skill_count_covers_flywheel_variants_and_health` | `test_live_growth_metrics_drop_stale_skill_count` | `live` 不再有 `stale_skill_count`；`expired_card_count` 仍正确 |
| `test_cross_module_hygiene.py::test_dream_syncs_skill_health_and_closes_retired_rule_dissents` | `test_dream_leaves_skill_assets_untouched_and_closes_retired_rule_dissents` | 周五蒸馏不再同步/改写 `skill_assets`（`stale` / `failing` 行原样），退休规则的分歧照常关闭，快照无退役键 |
| `test_flywheel_evolution_and_dream.py::test_friday_dream_freshness_expiry_renewal_and_skill_theater` | `test_friday_dream_freshness_expiry_renewal_and_no_skill_attribution` | 鲜度过期/续期逻辑不变；蒸馏结果不再含 `skill_alerts` / `skill_health_sync` / Skill 提案 |
| `test_flywheel_evolution_and_dream.py::test_skill_usage_only_counts_explicit_failed_not_partial_or_unverified` | `test_outcome_used_skills_are_recorded_but_never_attributed_to_skill_assets` | 停记后该计数口径不再存在；改钉 `success` / `failed` / `partial` / `unverified` 四种回执都保留 `used_skills` 却不改台账、未知 Skill 不建档、DB API 无 `record_skill_usage` |
| `test_policy_yaml_and_rule_apis.py::test_growth_metrics_route_forwards_configured_stale_skill_days` | `test_growth_metrics_route_stops_passing_stale_skill_days` | 路由不再向 `compute_live_growth_metrics` 传 `stale_skill_days` |
| `test_storage_and_lock_regressions.py::test_compute_live_growth_metrics_excludes_superseded_and_accepts_stale_skill_days` | `test_compute_live_growth_metrics_excludes_superseded_and_drops_stale_skill_count` | 方法不再接收 `stale_skill_days`，返回值无 `stale_skill_count` |

**后端新增（1 个，非替代）**：`test_policy_yaml_and_rule_apis.py::test_growth_metrics_snapshots_stop_exposing_the_retired_skill_column`——存量行在库里保留原值，`latest_snapshot` / `history` 不带该键，新写入存 0。

**后端同名改写（9 个）**：

| 用例 | 改动 | 原因 |
|---|---|---|
| `test_approval_channel_abstraction.py::test_every_application_route_survives_the_split` | `EXPECTED_ROUTES` 去掉 `("GET", "/api/site/skills")`，计数 72 → 71 | 路由退役，期望路由全集同步 |
| `test_cross_module_hygiene.py::test_core_card_knowledge_section_caps_at_18` | 章节切片 `## 4.` → `## 3. 关键经验卡与时效提醒` | 节号顺延 |
| `test_cross_module_hygiene.py::test_core_card_knowledge_section_drops_archived_absolute_and_non_markdown` | 同上 | 同上 |
| `test_flywheel_evolution_and_dream.py::test_startup_migration_repairs_legacy_partial_inflated_skill_failures_idempotently` | 夹具改用 `upsert_skill_asset` + `UPDATE` 造旧口径行（不再经 `record_outcome(used_skills=…)` 归因）；尾部断言 DB API 已无 `record_skill_usage` / `sync_skill_health_states` / `reconcile_skill_usage_from_outcomes`；v5 修复断言不变 | 停记后不能再靠回执造台账行；v5 修复必须保持 |
| `test_high_order_rule_governance.py::test_governance_example_config_and_cross_layer_parked_status` | 断言 `model_fields` 与示例配置都没有 `stale_skill_days` | 配置键删除 |
| `test_policy_overrides_and_contracts.py::test_the_core_card_shows_a_missing_check_as_missing` | 直接种一行带冻结计数的 Skill；断言「缺检查项」仍在，卡上没有「执行前真实验证」「成功回执」「活跃 Skill 与实效账本」，页头 `已登记 Skill：1 个` | 卡片口径变化 |
| `test_schema_migrations_and_settings.py::test_one_shot_repair_migrations_v5_and_v6_record_and_skip_subsequent_opens` | 夹具改用 `upsert_skill_asset(origin="observed", source_dir="")` + `UPDATE` 种旧口径计数（不再靠回执归因自动建档）；v5/v6 一次性修复断言不变 | 同 v5 修复用例 |
| `test_skill_assets_reconcile.py::test_missing_local_skill_retires_and_restores_cleanly` | 重写夹具：直接 SQL 造 `external` 行与 `beta-skill` 冻结计数 `invoke_count = 5, fail_count = 5`；断言目录移除 → `retired`、蒸馏后仍 `retired`、目录恢复 → `active`（尽管 `fail_count = 5` 冻结） | 停记后不能再靠 `record_skill_usage` 造行；健康态 CASE 去掉 `fail_count < 3` |
| `test_storage_and_lock_regressions.py::test_flywheel_yaml_example_covers_all_config_keys_and_drops_dead_keys` | 断言示例配置 `governance` 无 `stale_skill_days` | 配置键删除 |

**前端删除（1 个）**：`AssetsFreshnessTab.test.tsx::renders the skill and document filters as pressed-button groups, not tabs`——随组件更名删除，由 `KnowledgeFreshnessTab.test.tsx` 的 3 个用例取代。

**前端新增（9 个）**：

| 文件 | 用例 | 钉住的行为 |
|---|---|---|
| `KnowledgeFreshnessTab.test.tsx` | `renders only the knowledge freshness column with pressed-button filters, not tabs` | 只有「知识笔记保鲜期」一栏，无「Skill 使用效果」/ Skill 筛选组 / 成功回执 / tablist；笔记筛选是 `role="group"` + `aria-pressed`，默认聚焦待复核 |
| `KnowledgeFreshnessTab.test.tsx` | `keeps the summary focused on pending notes when none are pending` | 无待复核时显示「所有知识笔记状态良好」，无任何 Skill 字样 |
| `KnowledgeFreshnessTab.test.tsx` | `opens a note in a reading dialog and closes it with Escape` | 点击笔记以 `role="dialog"` 阅读弹窗打开全文，打开时 `body.overflow = hidden`，`Esc` 关闭后恢复 |
| `GovernancePage.test.tsx` | `names the fourth tab 知识保鲜 and renders only the knowledge freshness column` | 页签名「知识保鲜」，无「资产保鲜」，面板无 Skill 栏 |
| `GovernancePage.test.tsx` | `counts only pending knowledge notes on the 知识保鲜 tab` | 页签数字 = 待复核笔记数（已归档的过期笔记不计），未加载时无数字、无提示点 |
| `GovernancePage.test.tsx` | `ignores legacy Skill ledger counts in the 知识保鲜 tab count and alert dot` | `growth-metrics.live` 仍带 `stale_skill_count: 3` 时不产生提示点与数字；加载后数字只算待复核（0） |
| `GovernancePage.test.tsx` | `opens 知识保鲜 from the doc deep link with that filter pressed` | `intent = { rulesTab: 'assets', assetsDocFilter: 'expired' }` 打开知识保鲜并按下「待复核」筛选 |
| `AutomationsDreamCard.test.tsx` | `summarizes the weekly dream without Skill alerts or Skill wording` | 周五蒸馏卡片无「Skill 提醒」、无 Skill 字样 |
| `AutomationsDreamCard.test.tsx` | `ignores a legacy payload that still carries Skill alerts` | 旧载荷仍带 `skill_alerts` 时不渲染 |

`GovernancePage.test.tsx` 原有的 5 个用例保留不变；模块级 mock 去掉 `listSkills` 与 `stale_skill_count`。

### 3.3 与盘点、提案不一致或 Apply 阶段的新决定（static）

- **保留 `classify_skill_health` 与 `SKILL_HEALTH_STATES`（盘点 B 建议删）**：`storage/db/migrations.py` 在模块顶层导入 `aggregate_skill_usage_from_outcomes` 与 `classify_skill_health` 并在 v5 启动修复里调用，`SKILL_HEALTH_STATES` 是 `classify_skill_health` 的依赖；按要求迁移文件不改，所以三个符号都留在 `storage/db/asset_repo.py`，只删掉仅测试调用的 `reconcile_skill_usage_from_outcomes`。
- **快照读取方去键（提案只写 `live`）**：`get_latest_metrics_snapshot` / `list_metrics_snapshots` 用 `SELECT *`，会把 `stale_skill_count` 原样回显到 `GET /api/site/growth-metrics` 的 `latest_snapshot` / `history` 与蒸馏结果的 `snapshot`；因此读取方统一经 `_metrics_snapshot_row` 去掉该键，写入固定 0，DDL 不动。
- **`upsert_skill_asset` 去掉 `fail_count < 3`**：计数冻结后若保留该条件，历史上 `fail_count >= 3` 的 `retired` 行目录恢复后永远回不到 `active`。
- **核心索引卡删整节**（盘点 D 的备选是列出全部已登记 Skill）：见 `design.md` Decision 8；已列入留给维护者的确认项。
- **`GET /api/site/skills` 连端点删除**：仓内唯一消费者 `useGovernanceData` 已删，无其他调用方；`/api/site/skills/{skill_name}/preview` 保留。
- **旧链接里的 `skill=` 只忽略、不清地址栏**：控制台只对重定向的旧路由做原地 URL 规范化（`App.tsx`），`/rules?tab=assets&skill=stale` 不是重定向；页面忽略它，下一次站内导航生成的 URL 不含 `skill`。要清地址栏需要新增重定向逻辑与用例，本变更不做（列入留给维护者的确认项）。
- **规格基线的一处失真订正**：基线「控制台统一工作台层级…」写「待拍板与资产保鲜统一采用紧凑列表与右侧详情抽屉」，实际只有 Skill 栏用抽屉，知识笔记一直用阅读弹窗；Skill 栏删除后该句在 MODIFIED 块里改为「沉淀队列、避坑规则与待拍板用抽屉，知识保鲜用阅读弹窗」。
- **规格里的 `probed_skills` 位置订正**：`probed_skills` 在设置页使用的 `GET /api/site/connect` 里，不在 `overview`（初稿写错，核实后已改）。

## 4. 验证（verify）

### 4.1 隔离沙箱真实 HTTP（real）

沙箱：`<scratch>/sandbox`，独立配置（端口 18763、`data_dir` / `skills_dirs` / 内置知识根都在沙箱内、`runner.mode = dry_run`、调度关闭、所有 `safety_valves` 关闭、`supervisor.enabled = false`、`process_role = "cli"`），3 个本地 Skill（`sandbox-skill-a/b/c`）与 5 篇笔记（`notes/note-1..5.md`），运行 worktree 的代码（启动时核对 `ai_flywheel.__file__` 指向 worktree）。检查脚本 `check_sandbox.py`（22 项）与 `check_dream_run.py`（11 项，执行一次 `POST /api/site/dream/run {"dry_run": false}`）。

| 检查 | 本变更（worktree） | 基线（`<scratch>/sandbox-base`，端口 18764，基线导出树） |
|---|---|---|
| `GET /health` | `status: ok`，`version: 1.2.0` | 同 |
| `GET /api/site/connect` 本地探测 | 探测到 3 个 Skill | 同 |
| `config.governance` 的键 | 5 个键，无 `stale_skill_days` | **有 `stale_skill_days`** |
| `GET /api/site/skills` | **404** `{"detail":"Not Found"}` | **200**，返回 3 个 Skill 的账本行 |
| `GET /api/site/skills/sandbox-skill-a/preview` | 200，8 个字段 | 同 |
| 未知 Skill 的预览 | 404 `Skill not found` | 同 |
| `GET /api/site/knowledge` | 5 篇；经 API 归档 `note-4`、SQL 把 `note-1/2` 置过期后：待复核 2 篇，`note-4` 不计 | 同 |
| `GET /api/site/growth-metrics` 的 `live` | 12 个键，**无 `stale_skill_count`**；`expired_card_count = 2 = expired_total` | **有 `stale_skill_count`**；`expired_card_count = 2` |
| 存量快照行（SQL 预置 `snap-legacy`，`2026-W01`，`stale_skill_count = 3`） | `latest_snapshot` 与 `history` 都不带该键；库里的值仍是 3（不修复） | **响应里带 `stale_skill_count`** |
| `GET /api/site/dream` 预览 | 无 `skill_alerts` / `skill_health_sync`；无 Skill 提案 | **两者都在** |
| `POST /api/site/dream/run`（`dry_run: true`） | 无退役键 | **有**（`skill_alerts` / `skill_health_sync` 随预览返回） |
| 预览与 dry run 对 `skill_assets` 的影响 | 未改动 | 未改动 |
| `GET /api/site/core-card` | 无「活跃 Skill 与实效账本」，`## 3.` 是知识节，页头「已登记 Skill：3 个」 | **有账本节** |
| `POST /api/site/outcomes`（`used_skills = ["sandbox-skill-a", "never-registered-skill"]`） | 201，outcome 与回执保留 `used_skills`；`skill_assets` 不变，也不新建 `never-registered-skill` 行 | **新建 `never-registered-skill` 行并改写 `sandbox-skill-a`** |
| SQL 预置 `sandbox-skill-b` `stale`、`sandbox-skill-c` `failing / fail_count 5` 后的回执 | 两行保持原样 | 被改写 |
| **小计** | **22/22 通过** | **14/22 通过**（8 个失败恰好是上表加粗的退役行为） |

执行一次真实周五蒸馏（`dry_run: false`，`check_dream_run.py`）：

| 检查 | 本变更 | 基线 |
|---|---|---|
| 执行结果 | 200，`dry_run: false`，`period_key: 2026-W53`，无 `skill_alerts` / `skill_health_sync` / Skill 提案，`snapshot` 无 `stale_skill_count` | **结果带三个退役键** |
| 新写入的快照行 | 库里 `stale_skill_count` 存 `0`；存量 `2026-W01` 行仍存 3；每周一行（2 行 = 预置 1 + 新 1） | 新行存 `1` |
| 执行后 `skill_assets` | 未被改动 | **被改写** |
| 执行后 `GET /api/site/growth-metrics` | `latest` 与 `history` 都无退役键 | **`history` 仍带 `stale_skill_count`（3 处）** |
| `dream_completed` 审计事件 | 1 条，摘要与 payload 无 Skill 字样 | **提及 Skill** |
| 执行后核心卡 | 无账本节，登记数保留 | **有账本节** |
| **小计** | **11/11 通过** | **4/11 通过** |

### 4.2 浏览器核验（real）

真实 Chromium（ego-browser，真实页面 = 沙箱端口 18763 提供的 worktree 构建产物 `frontend/dist`，模拟视口 1440×900 @2x），在沙箱仍有 `sandbox-skill-b` `stale`、`sandbox-skill-c` `failing / fail_count 5` 两行冻结数据与 2 篇待复核笔记时：

| 检查 | 观察 |
|---|---|
| 打开 `/rules?tab=assets&skill=stale` | 主标签栏四个页签：`避坑规则 0`、`执行规矩`、`待拍板`、`知识保鲜 2`（选中）；页签数字 2 = 待复核笔记数，与 `skill_assets` 的两条旧行无关 |
| 面板内容 | 唯一标题「知识笔记保鲜期」；面板内 Skill 相关文本节点 0、Skill 相关 `aria-label` / `title` 0；面板宽度 1164 px = 内容区最宽 section 宽度（占满整行） |
| 网络请求 | `/api/site/overview`、`/api/site/automations`、`/api/site/queue`、`/api/site/dicts`、`/api/site/growth-metrics`、`/api/site/knowledge`；**无 `/api/site/skills`** |
| 地址栏 | 仍是 `?tab=assets&skill=stale`（非重定向 URL 不做原地改写，`skill` 被页面忽略）；从「待拍板」页签切回「知识保鲜」仍是同一状态 |
| `/rules?tab=assets&skill=failing` | 同样打开「知识保鲜」，`skill` 被忽略 |
| `/rules?tab=assets&doc=all` | 「全部」按下，列出 5 篇笔记；筛选「有效」→ 2 篇、「已归档」→ 1 篇（`note-4`）、「待复核」→ 2 篇；搜索「沙箱笔记 2」→ 1 行；「重置筛选」→ 回待复核 2 行 |
| 点击笔记行 | 打开 `role="dialog"` 阅读弹窗（路径 `notes/note-1.md`、正文、复核/归档按钮与提示文案），`document.body.style.overflow = hidden`；`Esc` 关闭后恢复；未点击弹窗里的任何台账写入按钮 |
| 浅色 / 深色主题 | 两张截图在 `<scratch>/sandbox/shots/`（未入库）：页头副标题「管理避坑规则、执行规矩、待拍板异常与知识保鲜，保持规则少而精、始终有效。」，摘要「默认聚焦待复核知识笔记：待复核笔记 2」+「查看全部笔记」 |
| 页签提示点 | 本次待复核 2 篇已加载，数字显示 2；未加载时的提示点行为由 `GovernancePage.test.tsx` 的两个用例钉住（旧载荷 `stale_skill_count: 3` 不产生提示点） |

### 4.3 需求 ↔ 代码 ↔ 测试（static）

| 需求 / 场景 | 代码 | 证据 |
|---|---|---|
| **控制台知识保鲜视图与 Skill 使用监控退役**（ADDED，3 场景） | | |
| 知识保鲜页签只有知识笔记一栏且计数只算待复核笔记 | `KnowledgeFreshnessTab.tsx`、`GovernancePage.tsx`（`countPendingKnowledgeDocs`） | `GovernancePage.test.tsx::names the fourth tab 知识保鲜…`、`::counts only pending knowledge notes…`；`KnowledgeFreshnessTab.test.tsx::renders only the knowledge freshness column…`；§4.2 浏览器 |
| 旧 Skill 台账行不再影响页签计数与提示点 | `GovernancePage.tsx`（提示点只取 `expired_card_count`） | `GovernancePage.test.tsx::ignores legacy Skill ledger counts…`；`KnowledgeFreshnessTab.test.tsx::keeps the summary focused on pending notes…`；§4.2 浏览器（冻结 `stale` / `failing` 行下页签数字仍为 2） |
| skill 查询参数退役而 doc 参数继续生效 | `App.tsx`（`RouteIntent` / `parseLocation` / `buildUrl`） | `GovernancePage.test.tsx::opens 知识保鲜 from the doc deep link…`（intent 层）；§4.2 浏览器（`skill=stale` / `skill=failing` 被忽略、`doc=all` 生效、站内导航 URL 不再带 `skill`）。`parseLocation` / `buildUrl` 是 `App.tsx` 模块私有函数，无直接单测，靠静态核对与浏览器 |
| 周五蒸馏卡片无「Skill 提醒」 | `AutomationsDreamCard.tsx` | `AutomationsDreamCard.test.tsx` 两个用例 |
| **控制面 Skill 使用监控接口与周五蒸馏输出退役**（ADDED，5 场景） | | |
| Skill 列表接口退役而预览接口保留 | `routes/governance.py`、`core/governance.py` | `test_console_governance_ux.py::test_skills_list_endpoint_retired_while_local_probe_still_works`、`test_control_plane_console.py::test_site_skills_endpoint_retired_and_knowledge_freshness_enrichment`、`test_approval_channel_abstraction.py::test_every_application_route_survives_the_split`；§4.1 |
| 增长指标不再输出 Skill 闲置数 | `knowledge_repo.py::compute_live_growth_metrics`、`routes/governance.py` | `test_cross_module_hygiene.py::test_live_growth_metrics_drop_stale_skill_count`、`test_policy_yaml_and_rule_apis.py::test_growth_metrics_route_stops_passing_stale_skill_days`、`test_storage_and_lock_regressions.py::test_compute_live_growth_metrics_excludes_superseded_and_drops_stale_skill_count`；§4.1 |
| 存量快照行不再输出 Skill 闲置数且不被修复 | `knowledge_repo.py::_RETIRED_SNAPSHOT_COLUMNS` / `_metrics_snapshot_row` / `save_metrics_snapshot` | `test_policy_yaml_and_rule_apis.py::test_growth_metrics_snapshots_stop_exposing_the_retired_skill_column`；§4.1 两种接口 + §4.1 执行后的快照 |
| 周五蒸馏不输出也不改写 Skill 监控字段 | `core/dream.py` | `test_cross_module_hygiene.py::test_dream_leaves_skill_assets_untouched_and_closes_retired_rule_dissents`、`test_flywheel_evolution_and_dream.py::test_friday_dream_freshness_expiry_renewal_and_no_skill_attribution`；§4.1 预览 / dry run / 执行 |
| 本地 Skill 探测与退役生命周期不受影响 | `asset_repo.py::reconcile_missing_local_skills` / `upsert_skill_asset` | `test_skill_assets_reconcile.py::test_missing_local_skill_retires_and_restores_cleanly` 及同文件未改用例；§4.1 `/api/site/connect` 3 个探测 + 预览 200 |
| **回执 Skill 归因停记与存量计数冻结**（ADDED，3 场景） | | |
| 带 `used_skills` 的回执不再改写 Skill 台账 | `core/receipts.py` | `test_flywheel_evolution_and_dream.py::test_outcome_used_skills_are_recorded_but_never_attributed_to_skill_assets`；§4.1 `POST /api/site/outcomes` |
| 未知 Skill 不再因回执自动建档 | 同上 | 同上用例；§4.1 |
| 存量旧口径计数在启动时仍幂等回正 | `storage/db/migrations.py`（未改） | `test_flywheel_evolution_and_dream.py::test_startup_migration_repairs_legacy_partial_inflated_skill_failures_idempotently`、`test_schema_migrations_and_settings.py::test_one_shot_repair_migrations_v5_and_v6_record_and_skip_subsequent_opens`（只有 test 级证据；沙箱没有带旧口径行的重启） |
| **经验卡保鲜口径与探测/健康卡一致**（ADDED，1 场景） | `routes/governance.py`（知识补全未改） | `test_control_plane_console.py::test_site_skills_endpoint_retired_and_knowledge_freshness_enrichment`（知识段）；§4.1 `expired_card_count = 2 = expired_total` |
| **核心索引卡如实显示缺检查项且不显示 Skill 使用计数**（ADDED，2 场景） | `core/core_card.py` | `test_policy_overrides_and_contracts.py::test_the_core_card_shows_a_missing_check_as_missing`、`test_cross_module_hygiene.py::test_core_card_has_no_skill_usage_ledger_section`；§4.1 `GET /api/site/core-card` |
| **5 条 MODIFIED**（只改措辞：资产保鲜 → 知识保鲜、去掉 Skill 实效告警、抽屉句订正） | 对应既有代码路径 | 场景标题与顺序不变（归档演练逐条核对），由既有用例与全量门禁覆盖 |

### 4.4 完整性、一致性与卫生（static）

- 退役残留核对（`git grep`，排除 `CHANGELOG.md` 历史行、`openspec/changes/archive/` 与既有归档目录）：`record_skill_usage`、`sync_skill_health_states`、`reconcile_skill_usage_from_outcomes`、`list_merged_skills`、`listSkills`、`assetsSkillFilter`、`SkillAssetRecord`、`SKILL_HEALTH_LABELS`、`SKILL_ORIGIN_LABELS`、`_collect_skill_alerts`、`_preview_skill_health_sync`、`MAX_CARD_SKILLS`、`stale_skill_days`、`countAssetAlerts` 在 `backend/`、`frontend/src/`、`flywheel.yaml.example` 中 **0 命中**；仅测试里的否定断言还提到这些名字。`stale_skill_count` 后端只剩 `knowledge_repo.py`（读取去键与写入 0）与 `schema.py`（DDL 列）两处。
- 构建产物（门禁构建的 `frontend/dist/assets/*.js`）中 `资产保鲜`、`Skill 使用效果`、`skill=stale`、`Skill 提醒`、`疑似闲置`、`连续失败`、`listSkills`、`stale_skill_count` 均 0 命中。
- 保留项核对：`GET /api/site/skills/{skill_name}/preview`、`SkillPreview`、`skillPreview`、`SkillUpdatePanel` 仍在；`GET /api/site/connect` 的 `probed_skills` 仍在（§4.1）；`storage/db/migrations.py`、`storage/db/schema.py`、`docs/schema.sql` 与 `CHANGELOG.md` 相对基线无改动（`git diff 89022e0 --stat` 未列出）。
- 跨层清单：无新配置键（删了一个，`config.py` 与 `flywheel.yaml.example` 同删）；无新节点或写目标；无新密钥形状；无新审批来源或路由（路由表少一条，`EXPECTED_ROUTES` 同步）；无新公开产物类型。
- 卫生：变更目录 grep 个人路径、个人用户名、owner handle、PR 链接、仓库 URL 与现网事故数字均无命中；`verify_repo.py` 的 hygiene 覆盖全部被跟踪文件（§4.6）。本文件里的临时目录用 `<scratch>` 代替、worktree 用 `<worktree>` 代替。
- 边界：未触碰现役配置、运行库与知识根；未重启现役服务；浏览器只访问沙箱端口且未点击写入按钮；未跑真实批次；`frontend/tsconfig.tsbuildinfo` 在 `--frontend` 后未改动（工作树干净）。
- 非阻塞观察：`GovernancePage.tsx` 总行数 306 → 301（非空行 287 → 282）；规格里的「< 300 行」口径未被测试强制，本变更使行数下降，未新增偏差。

### 4.5 归档演练（在仓库外临时副本）

把 `openspec/` 整份复制到 `<scratch>/archive-dry-2`，在副本里运行 `openspec archive remove-skill-usage-monitoring --yes`：

```
Task status: 17/19 tasks
Warning: 2 incomplete task(s) found. Continuing due to --yes flag.

Specs to update:
  control-plane-console: update
  rule-lineage: update
Applying changes to openspec/specs/control-plane-console/spec.md:
  + 4 added
  ~ 5 modified
  - 3 removed
Applying changes to openspec/specs/rule-lineage/spec.md:
  + 1 added
  - 1 removed
Totals: + 5, ~ 5, - 4, → 0
Specs updated successfully.
Change 'remove-skill-usage-monitoring' archived as '2026-12-28-remove-skill-usage-monitoring'.
```

- 非阻塞提示：归档工具对 `proposal.md` 的 `### Modified Capabilities` 段打印 8 条「Requirement must contain SHALL or MUST keyword / at least one scenario」与「Consider splitting changes with more than 10 deltas」——既有归档提案都是同一格式，不影响归档；2 个未勾任务是留给维护者的 6.1–6.2。
- 副本归档后 `openspec validate --all --strict`：`Totals: 19 passed, 0 failed (19 items)`（基线 19 + 本变更 1 − 已归档 1）。
- 合并后的基线与增量逐条比对：
  - `control-plane-console`：37 → 38 条要求，场景 107 → 113。删除 3 条（「Skill 实效账本只读查询接口」1 个场景、「Skill 实效账本与经验卡保鲜口径与探测/健康卡一致」2 个、「Skill 使用实效仅将显式失败计入失败次数」3 个）；新增 4 条（「控制台知识保鲜视图与 Skill 使用监控退役」3 个场景、「控制面 Skill 使用监控接口与周五蒸馏输出退役」5 个、「回执 Skill 归因停记与存量计数冻结」3 个、「经验卡保鲜口径与探测/健康卡一致」1 个）；5 条 MODIFIED 的场景标题与顺序逐条保持（2/2/1/1/5），改动的行数分别是 1/1/1/1/2，等于预期的措辞行；其余 31 条要求逐行不变。
  - `rule-lineage`：6 → 6 条要求，场景 14 → 14。删除「核心索引卡如实显示缺检查项与回执口径」（2 个场景），新增「核心索引卡如实显示缺检查项且不显示 Skill 使用计数」（2 个场景）；其余 5 条逐行不变。
  - 未改动其他规格文件。

### 4.6 最终树上的门禁（test）

在最终提交的树上运行 `python scripts/verify_repo.py --frontend`（`PYTHONPATH=<worktree>/backend;<worktree>/tests`，`PYTHONDONTWRITEBYTECODE=1`，`python -u`；运行前核对 `ai_flywheel.__file__` 指到 `<worktree>/backend/ai_flywheel/__init__.py`；`frontend/node_modules` 为 worktree 内 `npm ci` 安装，不入库）：

| 检查 | 原始数字 |
|---|---|
| guardrails | `[PASS] guardrails: 132 positive control(s) / root guard(s) held`；`repo-hygiene: 24/24 ok`、`arch-structure: 25/25 ok`、`wiki-validator: 52/52 ok`、`wiki-postflight: 6/6 ok`、`wiki-checker: 16/16 ok`、`root-guard: 9/9 ok`；`scanned: 132 \| hits: 0` |
| hygiene | `[PASS] hygiene: 705 file(s) clean`；`scanned: 705 \| hits: 0` |
| openspec | `[PASS] openspec: - Validating...`；`scanned: 20 \| hits: 0` |
| pytest | `[PASS] pytest: 1897 passed`（计时行省略） |
| frontend | `[PASS] frontend: the frontend built`；`scanned: 1661 \| hits: 0` |
| 总结 | `OK: 5 check(s) passed.`，退出码 0 |

- `openspec validate --all --strict`：`Totals: 20 passed, 0 failed (20 items)`。
- 配套：`npm test`（vitest）= 15 文件 / 100 用例通过；`npx tsc -b` 退出码 0（`748a46d` 的测试改动后运行；之后无 TypeScript 改动）。
- hygiene 705 = 实现提交门禁时的 704 + 本文件。
- 用例数：后端 1896 → 1897；前端 92 → 100。
