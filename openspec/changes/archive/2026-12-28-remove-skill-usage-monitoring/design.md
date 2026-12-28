# Design — remove-skill-usage-monitoring

## Context

「资产保鲜」页签同时回答两个问题：知识笔记是否需要复核，以及 Skill 是否还在被用、是否连续失败。第二个问题是「Skill 使用情况监控」：它的数据来自 `record_outcome` 的自报 `used_skills`，经 `skill_assets` 的 `invoke_count` / `verified_pass_count` / `fail_count` 累计，周五蒸馏再据此派生 `stale` / `external` / `active` 健康态并产出「疑似闲置 / 连续失败」告警，核心索引卡也按调用量渲染「活跃 Skill 与实效账本」一节。

维护者拍板（Item 87）：删除整个「Skill 使用情况监控」块，而 Skill 本身（登记、本地目录探测、正文预览、退役生命周期、写入）不动；页签更名「知识保鲜」，计数只算待复核笔记。本设计记录实现时的取舍，以及盘点与代码核实之间的偏差。

## Goals / Non-Goals

**Goals:**

- 控制台「`/rules` → 知识保鲜」只展示「知识笔记保鲜期」，页签名、数字与提示点只由待复核笔记决定；`?tab=assets` 深链继续可用，`skill` 查询参数退役。
- 控制面不再暴露 Skill 使用情况：`GET /api/site/skills` 退役；`growth-metrics.live` 无 `stale_skill_count`；dream 预览 / 执行结果无 `skill_alerts`、`skill_health_sync` 与 Skill 清理提案；`record_outcome` 不再写 `skill_assets` 的计数与健康态。
- 核心索引卡不再出现任何 Skill 调用 / 成功回执 / 失败计数或健康态。
- 删除只为监控而存在的配置键、辅助函数、前端类型与文案。
- 不新增表、列、迁移；不改 `storage/db/migrations.py`；不修存量数据。

**Non-Goals:**

- 不删除 Skill 注册、`reconcile_missing_local_skills` 的 `retired` / 恢复生命周期、`upsert_skill_asset` 元数据同步、`GET /api/site/skills/{skill_name}/preview` 与 `SkillUpdatePanel`。
- 不清理 `skill_assets` 的既有计数 / `health_state` 值，也不改 `skill_assets` 或 `flywheel_metrics_snapshots` 的 DDL。
- 不改知识笔记保鲜（待复核 / 有效 / 已归档，复核 / 归档 / 恢复 / 调档）。
- 不改 `CHANGELOG.md`，不发版。
- 不把 Skill 使用统计搬去别处或另起新表。

## Decisions

1. **组件更名 `KnowledgeFreshnessTab.tsx`（由 `AssetsFreshnessTab.tsx` `git mv`），导出 `countPendingKnowledgeDocs(knowledgeDocs)` 取代 `countAssetAlerts(skills, knowledgeDocs)`。** 删除 `SkillAssetFilter`、`skillHealthState`、`SKILL_HEALTH_DOT`、Skill 分页与详情抽屉；面板从两栏网格改为单栏，顶部摘要只统计待复核笔记数。代价：`GovernancePage.tsx` 与测试同步改引用。为什么不保留旧文件名：名字里的「Assets」正是要退役的语义，留着会让下一个读者以为 Skill 仍在面板里。

2. **页签键与 URL 参数：保留键 `'assets'` 与 `?tab=assets`，退役 `?skill=`。** `App.tsx` 的 `RouteIntent` 删 `assetsSkillFilter`，`parseLocation` / `buildUrl` 不再读写 `skill`；`resolveIntentTab` 只看 `assetsDocFilter`。旧链接 `?tab=assets&skill=stale` 仍落到「知识保鲜」页签，`skill` 被静默忽略。为什么不改键名：键进了 `RouteIntent`、`useGovernanceData` 的懒加载切片与既有书签，改名对用户零收益。地址栏细节（Verify 阶段真实浏览器核实）：控制台只对「重定向的旧路由」做原地规范化，`/rules?tab=assets&skill=stale` 不是重定向，所以地址栏里的 `skill=stale` 不会被改写——它对页面没有任何作用，下一次站内导航生成的 URL 不再带它。本变更不新增「加载时顺手清掉未知参数」的逻辑。

3. **页签数字与提示点只算待复核知识笔记。** 已加载时数字取 `countPendingKnowledgeDocs(gov.knowledgeDocs)`；未加载时提示点取 `growth.expired_card_count > 0`。两者口径与「知识笔记保鲜期」标题右侧的 `待复核 N / M` 一致。为什么不沿用 `expired_card_count + stale_skill_count`：`stale_skill_count` 已随接口退役，且该提示的含义从「有待检修 Skill 或待复核笔记」收窄为「存在待复核笔记」。

4. **`GET /api/site/skills` 退役（返回 404），`GET /api/site/skills/{skill_name}/preview` 保留，`core/governance.py::list_merged_skills` 随列表接口一起删除。** 公开仓内该列表接口只有 `useGovernanceData` 一个消费者；预览接口由 Skill 更新面板使用，属于「Skill 本身」。代价：外部脚本再调 `/api/site/skills` 得 404（仓内无此调用）。

5. **`record_outcome` 只删归因调用，`used_skills` 字段保留。** outcome 记录、回执载荷与指纹继续包含 `used_skills`（可追溯、可离线汇总），`mcp_server.py` 的 `used_skills` 说明去掉 anti-Skill-theater 措辞。为什么不连字段一起删：删字段会改 outcome 回执指纹与 `RecordOutcomeRequest`，违背「不改写历史回执口径」。

6. **`storage/db/asset_repo.py`：删 `record_skill_usage`、`sync_skill_health_states`、`reconcile_skill_usage_from_outcomes`；保留 `classify_skill_health`、`SKILL_HEALTH_STATES` 与 `aggregate_skill_usage_from_outcomes` 供历史迁移使用。** 核实发现 `storage/db/migrations.py` 的 v5 一次性启动修复在模块顶层导入 `classify_skill_health` 与 `aggregate_skill_usage_from_outcomes`，并在 `_run_reconcile_partial_skill_failures` 中使用（`SKILL_HEALTH_STATES` 是 `classify_skill_health` 的依赖）；迁移文件按要求不动，因此这三个符号必须留在原模块，只在注释里标明「仅服务于历史 v5 启动修复」。`reconcile_skill_usage_from_outcomes` 只有测试调用，随监控一并删除。`reconcile_missing_local_skills`（退役 / 恢复生命周期）保留。

7. **`upsert_skill_asset` 的健康态 CASE 去掉 `fail_count < 3` 条件，保留两个来源态的回退。**
   ```sql
   health_state = CASE
       WHEN skill_assets.health_state IN ('external', 'retired') AND excluded.source_dir != '' THEN 'active'
       ELSE skill_assets.health_state
   END
   ```
   停记后 `fail_count` 冻结在历史值，若保留 `fail_count < 3`，一条历史上 `fail_count >= 3` 的 `retired` 行即使目录恢复也永远回不到 `active`。停记后唯一读取 `health_state` 的代码是 `reconcile_missing_local_skills`（只判断 `!= 'retired'`）与 v5 修复，所以 CASE 只保证「目录回来 → `active`」这一条生命周期即可。

8. **核心索引卡删除第 3 节「活跃 Skill 与实效账本」，后续章节顺延（关键经验卡与时效提醒变为 `## 3.`）；页头 `已登记 Skill：N 个` 保留；删 `MAX_CARD_SKILLS`。** 备选是改为列出全部已登记 Skill（不放计数）——被否决：索引卡有 200 行 / 24 KB 硬上限，零调用登记是清单不是指导，且登记清单已在控制台设置页（`GET /api/site/connect` 的 `probed_skills`）。保留页头数量只是登记总数，不含调用 / 成功 / 失败 / 健康态。代价：既有测试按 `## 4.` 切片的断言需随节号改。

9. **`compute_live_growth_metrics(today_ymd=None)`：删 `stale_skill_days` 形参、`stale_cutoff` 与 `stale_skill_count` 查询与返回键；快照读取方不再输出该列。** `flywheel_metrics_snapshots.stale_skill_count` 是 NOT NULL 列，DDL 不动（删列需要结构迁移，违背约束），因此：写入方 `save_metrics_snapshot` 固定写 0（不再从入参取值）；读取方 `save_metrics_snapshot` 的返回值、`get_latest_metrics_snapshot` 与 `list_metrics_snapshots` 统一经 `_metrics_snapshot_row` 去掉该键。这一点是 Apply 阶段核实出来的：这些读取方用 `SELECT *`，列会原样回显到 `GET /api/site/growth-metrics` 的 `latest_snapshot` / `history` 和 `POST /api/site/dream/run` 结果的 `snapshot`，只删 `live` 会让退役的指标继续出现在同一份响应里。存量行里的历史值不修复，只是不再输出。备选「只删 `live`、让快照行继续回显」被否决：读取它的只有这条 HTTP 响应，留着就是一个无人消费的退役口径。

10. **删除 `governance.stale_skill_days` 配置键及 `flywheel.yaml.example` 对应键。** `FlywheelConfig` / `GovernanceConfig` 没有 `extra="forbid"`，旧 `flywheel.yaml` 带着这个键照常加载（被忽略）；`flywheel.yaml.example` 与 `FlywheelConfig().model_dump()` 的叶子路径双向对齐测试随之收紧为「不存在该键」。

11. **周五蒸馏的 `stale_skill_days` 参数链一并删除。** `_plan_dream_actions`、`preview_dream_consolidation`、`run_dream_consolidation`、`_select_tier1_preview`、`_execute_tier1` 不再接受 `stale_skill_days` / `skill_days`；`__all__` 去掉 `_collect_skill_alerts`；`_build_proposals` 去掉 `skill_alerts` 形参与对应提案；审计摘要、payload 与返回结果去掉 `skill_health_sync` / `skill_alerts` / `stale_skill_count`。

12. **文档与资源说明同步。** `core/publication.py` 的 `flywheel://core-card` 描述去掉「活跃 Skill 实效账本 / skill effectiveness ledger」；`mcp_server.py` 的 `used_skills` 说明改为「仅随 outcome 留痕」；`docs/data-model.md` 把 `skill_assets` 的作用改为「Skill 登记与生命周期」并注明计数 / 健康态列冻结，给 `flywheel_metrics_snapshots` 注明 `stale_skill_count` 列冻结；`docs/glossary.md` 的 `dream` 行去掉「同步 21 天 Skill 健康态」，核心索引卡行去掉「Skill 实效」；`README.md`、`AGENTS.md`、`openspec/config.yaml` 的「资产保鲜」改「知识保鲜」，并删除「周五蒸馏更新 Skill」「回执记录 Skill 真实调用」等 Skill 调用监控表述（P05 阶段矩阵同步）。规格基线另有一句随本变更失真、在 MODIFIED 块里一并订正：基线写「待拍板与资产保鲜统一采用紧凑列表与右侧详情抽屉（`SlideOverDrawer`）」，实际只有 Skill 这一栏用右侧抽屉，知识笔记一直用阅读弹窗（`DocumentReaderModal`，`role="dialog"`，共享滚动锁与 LIFO `Esc` 栈）；Skill 栏删除后「知识保鲜」不再有任何抽屉，所以改为「沉淀队列、避坑规则与待拍板用抽屉，知识保鲜用阅读弹窗」。其余 MODIFIED 块只把「资产保鲜 / Skill 与保鲜」改成「知识保鲜」，原场景标题与顺序全部保留。

## Risks / Trade-offs

- **外部消费者**：若仓外脚本调用 `GET /api/site/skills` 会得到 404。仓内无其他调用者；`/api/site/skills/{name}/preview` 保留。回滚只需 revert 代码。
- **存量数据**：`skill_assets` 行上历史的 `failing` / `stale` / `external` 值与 `flywheel_metrics_snapshots.stale_skill_count` 的历史值原样冻结，不再有界面或蒸馏读取它们，也不做修复。若将来要复用这份台账，需要先从 `outcomes.used_skills_json` 重新汇总（`aggregate_skill_usage_from_outcomes` 仍在）；`stale_skill_count` 列的删除留到下一次开迁移时处理。
- **旧配置键**：`governance.stale_skill_days` 被静默忽略，不影响任何行为；如果维护者的 `flywheel.yaml` 里有它，不会报错，也不会被读。
- **测试夹具**：多处后端测试原先靠 `record_skill_usage` 或 `record_outcome(used_skills=...)` 造台账行；停记后改为直接 `upsert_skill_asset` 或 SQL 构造行。v5 迁移测试原依赖 `record_outcome(used_skills=...)` 自动建档，改为先 `upsert_skill_asset` 再 `UPDATE` 旧口径计数。
- **核心索引卡节号**：`## 4.` → `## 3.` 会改派生卡文本；下游若按节号解析索引卡需同步（仓内只有测试按节号切片）。
- **快照读取方**：`GET /api/site/growth-metrics` 的 `latest_snapshot` / `history` 与蒸馏结果的 `snapshot` 少一个键；仓内前端类型（`GrowthMetricsPayload` 只有 `live`、`DreamResult` 没有 `snapshot`）不读它们，外部脚本若取该键需自行停止。

## Migration Plan

无数据库结构变更、无数据迁移、不修存量数据。上线后：旧 `skill_assets` 计数与健康态保持原值；下一次周五蒸馏写出的周快照 `stale_skill_count` 为 0，且任何接口都不再输出该列；`record_outcome` 不再触碰 `skill_assets`。回滚：revert 本次提交即可。回滚后仍会留下两类本次上线期间产生的持久状态：一是新写入的周快照行里 `stale_skill_count` 为 0（列本身未动，回滚后会继续输出这个 0）；二是启动探测的 `upsert_skill_asset` 已把带本地目录的 `retired` / `external` 行改回 `active`（这是本变更的预期行为，回滚不会改回去）。两者都不需要修复。

## Open Questions

- 无阻塞项。留给维护者确认的取舍：
  - 核心索引卡删除整节「活跃 Skill 与实效账本」，而不是改成列出全部已登记 Skill（理由见 Decision 8）。
  - 旧链接里的 `skill=` 参数只被忽略，地址栏不做原地清掉（理由见 Decision 2）；若希望加载后地址栏立即变干净，需要把带 `skill` 的深链标成重定向并补一个用例，属于新增逻辑，本变更不做。
