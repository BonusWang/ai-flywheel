# Change: 修正 approval-card-channels 主规范中的飞书通道路径漂移

## Why

1. **主规范与代码真实位置不一致**：`openspec/specs/approval-card-channels/spec.md` 的「通道实现的唯一权威位置」仍规定具体通道实现 MUST 唯一位于 `adapters.channels.feishu.*`。自 v1.0.0 起，飞书通道已随可选插件物理隔离迁入 `backend/ai_flywheel/plugins/feishu/`（`card.py`、`channel.py`、`check.py`、`listen.py`、`lark_cli.py`、`__init__.py`）；`backend/ai_flywheel/adapters/channels/` 仅保留厂商中立的 `webhook.py` 与 `__init__.py`。
2. **架构不变量与规范相互印证但仍有一处过期文本**：`tests/test_arch_invariants.py` 的 `test_the_kernel_reaches_the_plugins_only_through_the_assembly_points` 与 `test_no_production_code_imports_legacy_shims` 已把 `plugins.feishu` 作为唯一实现位置，并把 `adapters.channels.feishu`、`adapters/lark_cli.py`、`core.feishu_*` 列为禁止回流的旧路径；`README.md`、`AGENTS.md`、`docs/glossary.md` 也已写 `plugins/feishu/`。仅主规范仍写旧路径，会让规范与测试/代码分歧。

## What Changes

- **主规范路径修正（delta `MODIFIED`）**：`approval-card-channels` 的「通道实现的唯一权威位置」改为 `plugins/feishu.*` / `backend/ai_flywheel/plugins/feishu/`，明确 `adapters/channels/` 只剩 `webhook.py`，历史 `core.feishu_*` 与旧路径 `adapters.channels.feishu.*` / `adapters/lark_cli.py` 均已删除；完整保留原场景并按现状更新断言。
- **全仓引用核对**：核对 `openspec/specs/**`、活动变更、`AGENTS.md`、`README.md`、`docs/` 中的 `adapters.channels.feishu` / `adapters/channels/feishu` / `core.feishu_` 引用；无其他现行规范漂移。`docs/architecture-governance/ADR.md` 中 ADR-003 / ADR-009 / ADR-013 的旧路径属于历史决策记录（ADR-013 已记录迁入 `plugins/`），不改写历史；`CHANGELOG.md` 旧条目同理。测试夹具中保留的旧路径文本仅用于复现 2026-12-14 原始草稿。
- **架构表述核对**：「3+1 生态边界」与「4 空间控制台」表述在 `AGENTS.md`、`README.md`、`docs/architecture.svg` 与现行 `openspec/specs/control-plane-console/spec.md` 一致；另发现 `.cursor/skills/verify-ai-flywheel/` 仍写「5+1 console」及旧路由，但属独立验证技能内容，且需配套脚本/用例整体复核，本次只列出不改。

## Capabilities

### Modified Capabilities
- `approval-card-channels`: 飞书通道实现的唯一权威位置由 `adapters.channels.feishu.*` 更正为隔离插件层 `plugins.feishu.*`，并明确旧路径不得回流。

## Impact

- 规范：`openspec/changes/fix-spec-feishu-channel-plugin-path/specs/approval-card-channels/spec.md`（归档后更新 `openspec/specs/approval-card-channels/spec.md` 第 365–370 行）。
- 代码与测试：无代码改动；已有 `tests/test_arch_invariants.py` 与 `tests/test_approval_channel_abstraction.py` 约束与修正后的规范一致。
