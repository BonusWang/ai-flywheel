# 验证证据：fix-spec-feishu-channel-plugin-path

> 证据分级：**static**（代码、目录与规范阅读）+ **test**（openspec validate / 架构不变量与全量 pytest）。本变更是纯规范修正，不改业务代码，无需 real 运行。

## 1. 全仓引用核对

检索 `adapters.channels.feishu`、`adapters/channels/feishu`、`core.feishu_`、`core/feishu_`（排除 `.git`、`node_modules`、`dist`）：

| 类别 | 位置 | 结论 |
|---|---|---|
| 现行主规范（漂移源） | `openspec/specs/approval-card-channels/spec.md` L366、L370 | 仍写 `adapters.channels.feishu.*`；本变更 `MODIFIED` 块修正，归档时替换 |
| 现行代码与架构不变量 | `backend/ai_flywheel/plugins/feishu/`（`card` / `channel` / `check` / `listen` / `lark_cli` / `__init__`）；`backend/ai_flywheel/adapters/channels/` 仅 `webhook.py` 与 `__init__.py`；`tests/test_arch_invariants.py` L1041–1046（禁止回流旧路径列表）；`tests/test_approval_channel_abstraction.py` L6（规范导入 `plugins.feishu.*`） | 与修正后的规范一致，不改 |
| 本变更 delta | `openspec/changes/fix-spec-feishu-channel-plugin-path/specs/approval-card-channels/spec.md` | 旧路径仅作为已删除/禁止回流项出现，正确 |
| 历史决策记录 | `docs/architecture-governance/ADR.md` L38–41、L114–120、L168（ADR-003 / 009 / 013） | 当时决策背景，ADR-013 已记录迁入 `plugins/`；不改写历史 |
| 历史变更日志 | `CHANGELOG.md` L264–295、L402（及 L231 3+1 表述） | 历史条目，不改写 |
| 已归档变更 | `openspec/changes/archive/**`（2026-11-25 等多次变更的 proposal / design / specs / tasks） | 历史归档记录，不改写 |
| 测试夹具正文 | `tests/plugins/test_wiki_route_declaration.py` L4379、L4422 | 2026-12-14 原始草稿夹具的正文，用于验证归一化保留原意，不是路径声明；保留 |
| 活动变更 delta | `openspec/changes/feat-smart-approval-split-and-t5b-precheck/**`、`fix-p04-approved-plan-stability/**` | 未发现 `adapters.channels.feishu.*` / `core.feishu_*` 的现行位置声明 |

结论：现行规范中只有 `approval-card-channels` 一处漂移；其余命中均为历史记录、负向不变量或测试夹具文本。

## 2. 架构表述核对

| 表述 | 位置 | 结论 |
|---|---|---|
| `3+1` 生态边界 | `AGENTS.md` L5、「3+1 生态边界」小节；`README.md` L166–173；`docs/architecture.svg` L3 | 与现行四层边界（Client Gateway / AI Flywheel / External Profile / Mounted KB）一致 |
| `4 空间` 控制台 | `README.md` L29、L123；`docs/architecture.svg` L382–392；`openspec/specs/control-plane-console/spec.md` | 与现行 今日 / 沉淀 / 规则与规矩 / 设置 四空间一致 |
| `5+1` 控制台（过期） | `.cursor/skills/verify-ai-flywheel/SKILL.md`、`features/README.md`、`features/console-navigation-and-dicts.md`、`scripts/verify_harness.py` | 与现行 4 空间不一致；该目录是独立验证技能及配套脚本，需整体复核后单独变更，本次**只列出不改** |
| `ai_flywheel.plugins.feishu.*` 位置声明 | `AGENTS.md` L35、`README.md`、`docs/glossary.md` | 已与现行代码一致 |

## 3. OpenSpec 校验与归档演练（test）

- `openspec validate --all --strict`：19 个条目全部通过（最终结果见 §4）。
- 仓库外临时目录执行 `openspec archive fix-spec-feishu-channel-plugin-path --yes` 演练（**仓库内未归档**）：
  - `approval-card-channels`: `~ 1 modified`，场景计数 78 → 78；
  - 归档后基线 L365–370 为修正后的「通道实现的唯一权威位置」，场景 `实现只在插件层且旧路径已清理` 保留并更新断言为 `ai_flywheel.plugins.feishu.*` 与旧路径已删除。

## 4. 自动测试与门禁（test）

| 范围 | 结果 |
|---|---|
| 架构不变量与通道抽象定向套件（含 `tests/test_arch_invariants.py`、`tests/test_approval_channel_abstraction.py`） | `250 passed in 83.08s`（与 P04 修复共用一次定向运行） |
| 全量门禁 `scripts/verify_repo.py --frontend` | hygiene PASS（574 files clean）、openspec PASS（19 passed, 0 failed）、pytest `1563 passed in 380.46s`、frontend PASS；`OK: 4 check(s) passed.` |

## 5. 残余风险

1. 本变更只改 delta，主规范在归档前仍是旧文本；归档由负责人统一执行。
2. `.cursor/skills/verify-ai-flywheel` 的 `5+1` 过期表述仍在，未在本变更处理，属已知遗留。
3. 历史 ADR / CHANGELOG / 归档变更不追溯改写；若未来读者只读历史文档，仍会看到旧路径，需以现行主规范与架构不变量测试为准。
