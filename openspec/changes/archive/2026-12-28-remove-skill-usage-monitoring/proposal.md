# Change: remove-skill-usage-monitoring

## Why

「资产保鲜」页签与周五蒸馏目前维护一套 **Skill 使用情况监控**：`record_outcome` 按任务回执把 `used_skills` 计入 `skill_assets` 的调用 / 成功 / 失败计数与健康态，周五蒸馏据此同步健康态、生成「疑似闲置 / 连续失败」告警，控制台「资产保鲜」页签并排展示「Skill 使用效果」与「知识笔记保鲜期」，核心索引卡也按调用量列出「活跃 Skill 与实效账本」。

这套监控站不住：调用与成败来自回执里的自报字段而非可核验的调用，低样本下的 `failing` 与「疑似闲置」会把正常在用的 Skill 误标；它与 Skill 的登记、本地目录探测、正文预览和退役生命周期也无关，却让「资产保鲜」页签同时指向两件不同的事。维护者已拍板（Item 87）：去掉的是「Skill 使用情况监控」这一整块，不是 Skill；「资产保鲜」更名「知识保鲜」，页签计数只算待复核的知识笔记。

## What Changes

- **控制台「知识保鲜」**：`/rules` 第四个页签更名「知识保鲜」（页签键与深链 `?tab=assets` 保留），页签数字与未加载时的提示点只由待复核知识笔记决定；面板只保留「知识笔记保鲜期」单栏并占满整行，删除「Skill 使用效果」栏、Skill 计数、Skill 筛选、Skill 详情抽屉与顶部 Skill 摘要；`/rules` 深链不再产生或消费 `skill` 查询参数；周五蒸馏卡片删除「Skill 提醒」与说明里的 Skill 字样；前端去掉 `api.listSkills()` 及相关类型与标签。
- **控制面接口**：退役 `GET /api/site/skills`；`GET /api/site/growth-metrics` 的 `live` 不再返回 `stale_skill_count`，其快照行（`latest_snapshot` / `history`）与周五蒸馏执行结果里的 `snapshot` 也不再输出该列（`flywheel_metrics_snapshots.stale_skill_count` 列保留：新快照写 0，存量行不修复）；`GET /api/site/dream` 预览与 `POST /api/site/dream/run` 结果不再包含 `skill_alerts`、`skill_health_sync` 与「Skill 清理/检修建议」提案，周五蒸馏不再改写 `skill_assets`。
- **回执 Skill 归因**：`record_outcome` 继续在 outcome 与回执里保存 `used_skills`（可追溯），但不再写入 `skill_assets` 计数、`last_used_at` 或 `health_state`，也不再为未知 Skill 建 `observed` 行。
- **核心索引卡**：删除「活跃 Skill 与实效账本」一节（调用 / 成功回执 / 失败计数与健康态），后续章节顺延为 3；页头「已登记 Skill：N 个」保留；删除 `MAX_CARD_SKILLS`。
- **配置与文档**：删除 `governance.stale_skill_days`（旧 `flywheel.yaml` 里的该键被忽略、不报错）与 `flywheel.yaml.example` 对应键；同步 MCP 资源说明、README、AGENTS.md、`docs/data-model.md`、`docs/glossary.md`、`openspec/config.yaml` 与 OpenSpec 基线（周五蒸馏不再更新 Skill，相关表述一并删除）。

明确不动：`skill_assets` 表结构、`flywheel_metrics_snapshots` 表结构与既有迁移（含 v5 一次性启动修复）；Skill 登记、本地目录探测、`retired` / 恢复生命周期、`GET /api/site/skills/{skill_name}/preview`、`SkillPreview` 类型与 Skill 更新面板；知识笔记保鲜（待复核 / 有效 / 已归档）与复核 / 归档操作；存量 `skill_assets` 计数与健康态（不修复、不迁移）；`CHANGELOG.md`。

## Capabilities

### Modified Capabilities
- `control-plane-console`: 「资产保鲜」改为「知识保鲜」；退役 Skill 使用监控接口与周五蒸馏输出；`record_outcome` 停记 Skill 归因并冻结存量计数；保留经验卡保鲜一致性与 v5 启动修复。
- `rule-lineage`: 保留核心索引卡的缺检查项显示；删除「成功回执」文案要求，并约定卡上不出现 Skill 调用计数与健康态。

## Impact

- 后端：`core/receipts.py`、`core/dream.py`、`core/core_card.py`、`core/governance.py`、`core/publication.py`、`routes/governance.py`、`storage/db/asset_repo.py`、`storage/db/knowledge_repo.py`、`config.py`、`mcp_server.py`（仅 `used_skills` 说明文案）。
- 前端：`components/rules/KnowledgeFreshnessTab.tsx`（由 `AssetsFreshnessTab.tsx` 更名）、`pages/GovernancePage.tsx`、`App.tsx`、`components/rules/useGovernanceData.ts`、`api.ts`、`types.ts`、`lib/labels.ts`、`components/automations/AutomationsDreamCard.tsx`、`components/ui/DocumentReaderModal.tsx`（注释）。
- 配置与文档：`flywheel.yaml.example`、`README.md`、`AGENTS.md`、`docs/data-model.md`、`docs/glossary.md`、`openspec/config.yaml`、OpenSpec 基线规格。
- 无数据库结构变更、无数据迁移、无新增接口；旧 `flywheel.yaml` 中的 `governance.stale_skill_days` 仍可加载（被忽略）。
