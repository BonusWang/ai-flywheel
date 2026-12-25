# Design: 修正 approval-card-channels 主规范中的飞书通道路径漂移

## 架构决策与取舍

### 1. 只改规范文本，不动代码与不变量测试
- 代码、测试与架构不变量均已是 `plugins/feishu.*` 唯一实现；漂移只在主规范的过期句子。采用：新增本 `docs-` 类变更的 `MODIFIED` delta，按现状重述「通道实现的唯一权威位置」，不改任何后端模块。
- 备选：同时重命名 `plugins/feishu` 或把代码搬回 `adapters/channels/feishu`。拒绝：v1.0.0 的可选插件隔离（ADR-013）与 AST 硬门禁以 `plugins/` 为边界，搬迁会破坏分层并回退已验收架构。

### 2. 规范措辞以现行边界为准
- 飞书实现位于 `ai_flywheel.plugins.feishu.*`（`card` / `channel` / `check` / `listen` / `lark_cli`），受插件层规则约束：`storage/` 不得导入 `plugins/`，`core/` 不得导入 `plugins.feishu`，具体插件仅显式装配点可导入。
- `adapters/channels/` 仅保留厂商中立的 `webhook.py`；`core/approval_channel.py` 仍是编排器与运行时依赖的审批通道契约。
- 旧路径 `core.feishu_*`（PD-001 / ADR-009 删除）与迁入插件后的 `adapters.channels.feishu.*`、`adapters/lark_cli.py` 均不得回流；由 `tests/test_arch_invariants.py::test_no_production_code_imports_legacy_shims` 与 `test_the_kernel_reaches_the_plugins_only_through_the_assembly_points` 钉住。

### 3. 历史文档与前向引用的边界
- `docs/architecture-governance/ADR.md` 的 ADR-003 / ADR-009 / ADR-013 中旧路径是当时决策与变更背景，ADR-013 已明确记录迁入 `plugins/`；ADR 是历史记录，不改写正文。`CHANGELOG.md` 同理。
- `tests/plugins/test_wiki_route_declaration.py` 中的 `adapters.channels.feishu.*` 字符串是 2026-12-14 原始草稿夹具的正文（用于验证归一化保留原意），不是路径声明。
- `.cursor/skills/verify-ai-flywheel/` 的「5+1」控制台表述与现行 4 空间控制台不一致，但该技能包含脚本路由与验收配方，需单独评审更新；本次不越权修改，仅在报告与 proposal 列出。

### 4. 验证方式
- `openspec validate --all --strict` 校验 delta 结构；`openspec archive` 演练（仓库外临时目录）确认归档后主规范只替换目标需求且场景不丢。
- 架构不变量与通道测试作为静态对照：`pytest tests/test_arch_invariants.py tests/test_approval_channel_abstraction.py -q`。
