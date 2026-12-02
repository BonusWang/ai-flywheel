# write-plan-contract Delta Specification

## ADDED Requirements

### Requirement: P03 Skill 提案节流、全量技能清单与规则键透出

系统 SHALL 为 P03 写入计划提供可配置的 Skill 提案节流与单批上限控制，扩大已有 Skill 清单可见范围，并在 `existing_rules` 中透出 `root_cause_key` 以防止重复建规。

- `WorkflowConfig` MUST 提供 `max_skill_writes_per_run: int = 0`（0 表示不限制）与 `skill_create_weekly_only: bool = False`，并同步写入 `flywheel.yaml.example`。
- 启用 `skill_create_weekly_only=True` 时，日常批（`phase="daily"`）中的 `skill_improvement` `action="create"` 项 MUST 被延后至 `PlanDiagnostics.deferred_skill_candidates`（原因 `SKILL_CREATE_WEEKLY_ONLY`），周复盘（`phase="weekly"`/`"both"`）仍允许新建。
- 当 `max_skill_writes_per_run > 0` 时，超出上限的合法 `skill_improvement` 项 MUST 记入 `PlanDiagnostics.deferred_skill_candidates`（原因 `SKILL_WRITE_CAP_REACHED`），不得触发 `PlanUnavailableError`。
- `_build_p03_prompt` 的 `existing_skill_names` 上限 MUST 提升至 120；对非空 `root_cause_key` 的已有规则 MUST 在 `existing_rules` 中透出 `root_cause_key`。

#### Scenario: 日常批延迟新建 Skill 并限制单批 Skill 写入数
- **WHEN** 配置 `skill_create_weekly_only=True` 且 `max_skill_writes_per_run=1`，P03 返回 1 项新建 Skill 与 2 项更新 Skill
- **THEN** 日常批仅保留第 1 项更新 Skill，其余 2 项分别以 `SKILL_CREATE_WEEKLY_ONLY` 与 `SKILL_WRITE_CAP_REACHED` 记录在 `deferred_skill_candidates`；周复盘批允许保留新建 Skill
