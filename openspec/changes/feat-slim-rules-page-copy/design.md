# Design: 精简规则与规矩页说明文案与内置反偷懒策略文案

## Context

本次涉及两类可独立计数的可见文案：前端三个组件内的 68 条固定字符串，以及内置默认策略 `profile/policies/anti_laziness.yaml` 的 `description`、规则与触发词。公开仓库的干净默认页面基线为 1057 字（策略 402 + 前端 655），前端基线取自已合入 `remove-skill-usage-monitoring` 的 main。实际运行实例若通过 `profile.override_dir` 挂载外部覆盖包，生效策略文本来自该覆盖包；公开仓库不得写入该覆盖包的内容或路径，该覆盖包一侧只精简文案、触发词未改（execution 32 / deep 24 与精简前完全相等，路由变化 0），本变更未单独落盘私有侧报告。

「规则与规矩」页面的可见文案分散在：
- `frontend/src/pages/GovernancePage.tsx`：页标题、副标题、四个页签、页签角标提示；
- `frontend/src/components/rules/PolicyYamlTab.tsx`：策略/来源标签、保存与重置反馈、状态、加载/空态、覆盖信息、工具提示、拒绝与未生效提示、图例；
- `frontend/src/components/rules/PolicyPreviewPane.tsx`：预览标题、模式标签、空态、路由说明、复制与错误提示。

## Goals / Non-Goals

**Goals:**
- 以固定脚本口径把前端 68 条计数字符串从 655 字压到 346 字（降 47.2%），同时保留全部功能提示、状态、空态、错误与覆盖说明。
- 把内置默认策略从 402 字压到 343 字（降 14.7%），保持 3 条基线、4 条执行规则与 22 个触发词不变，逐条语义保留。
- 公开默认页面合计 1057 → 689 字（降 34.8%），在变更目录留下可复算的脚本、前后清单与计数结果。
- 不改任何交互行为、API、状态迁移、字段名、`policy_id`、结构键、后端状态值、按钮文案与可访问名称；来源标签与保存状态等可见文案只缩短措辞，逐条映射见 `mapping.md`。

**Non-Goals:**
- 不修改后端策略引擎、路由逻辑、渲染函数、HTTP 路由、SQLite、MCP 工具与配置键。
- 不修改外部个人覆盖包的内容到公开仓库；该覆盖包一侧只精简文案、触发词未改（execution 32 / deep 24 与精简前完全相等，路由变化 0），本变更未单独落盘私有侧报告，仅按最终文件记录私有侧计数：策略 923 → 799（降 13.4%）、实际生效页 1578 → 1128（降 28.5%）。
- 不删除任何功能反馈路径或把提示文案移入未计数位置来规避统计。
- 不追求把页面文案压到基线的 50%；语义完整优先，报告如实给出百分比。

## Decisions

### 1. 固定统计口径与前后清单

- **采用**：`evidence/count_copy.py` 对策略 `description`、所有 `rules[]` 与 `trigger_keywords[]` 逐条取 `len()`（含标点与内部空格）；前端按 `frontend_baseline.json` / `frontend_after.json` 的 68 条清单逐条取 `len()`；模板字符串按 N=1 计；渲染预览是同一策略规则的投影，不重复计；字段名、结构键、`policy_id`、tag、后端状态值、按钮文案与 aria-only 标签不计。
- **备选：按渲染后页面全文逐字计数**。拒绝：渲染结果随预览模式、面板折叠与实例覆盖变化，无法在同一基线上复算；且预览会与源规则重复计数。
- **好处**：前后使用同一脚本与同一组清单 id；清单文件本身可由 reviewer 逐条核对；`evidence/counts_baseline_public.json` 与 `evidence/counts_after_public.json` 保留计数明细。

### 2. 前端保留全部 68 条功能文案，只压缩措辞

- **采用**：67 条保留原功能类别并缩短措辞；`GovernancePage.subtitle` 只保留四个视图的概括，删去评价性尾句。按钮文案（保存/放弃修改/恢复默认/新增规则等）、aria 标签、字段名与后端状态值不动；来源标签与保存状态等可见文案只缩短措辞（`profile_override`「个人配置覆盖」→「个人覆盖」、「与服务器一致」→「一致」等，逐条见 `mapping.md`）；工具提示保留但缩短，空态/错误/toast 均保留原因与后果；预览开关的 `title` 保留「预览」二字，窄屏下可访问名称不丢对象。
- **备选：删除低价值 tooltip 或合并 toast**。拒绝：会减少可发现的操作说明，且把文案从清单中移除会改变计数口径；本次以缩短措辞达到压缩目标。
- **取舍**：极简措辞依赖上下文（例如预览面板的“未命中触发词/命中”对应下方触发路由说明），但 `mapping.md` 逐条记录原意映射；测试覆盖页面标签、模式切换与预览文本渲染。

### 3. 内置默认策略保持结构与触发词不动

- **采用**：`description` 与 7 条规则按原文约束逐条改写精简，保留 `version`、`name`、`enabled`、`tag`、3/4 条规则与 22 个触发词原值；`execution.trigger_keywords` 一项不改，因此模式路由前后完全一致。
- **备选：合并相近触发词以压缩字符数**。拒绝：公开默认策略被 `test_the_public_policies_are_the_unified_three_plus_four_backbone` 钉住 22 个触发词与唯一性，且合并会改变边界任务的路由。
- **语义保留核对**：47 条样例（22 正例 + 10 负例 + 15 边界）用真实内核 `PolicyEngine._keyword_matches` 对比，变化 0 条；预览文本字符数 baseline 127→99、execution 313→264，段落与条数不变。

### 4. 不宣称达到 50%

公开默认页面由 1057 降至 689 字，降幅 34.8%；前端单项降 47.2%，内置策略降 14.7%。剩余字符中固定 token（`real/test/static/unknown`、22 个中英文触发词）与全部功能提示构成压缩下限；语义完整优先，报告按实际数字写明，不写成“达 50%”。本变更未单独落盘私有侧报告；外部覆盖包最终版只精简文案、触发词未改，按最终文件计数，私有侧策略 923 → 799（降 13.4%）、实际生效页 1578 → 1128（降 28.5%）。

### 5. 迁到已下线 Skill 调用监控的 main 后，黄点提示只留「待复核笔记」

- **采用**：知识保鲜黄点 `title` 取「待复核笔记」。`remove-skill-usage-monitoring` 之后该页签只统计待复核知识笔记，提示与统计口径一致；清单与计数按该 main 的实际文案重算。
- **备选：沿用迁移前精简稿的「检修/复核」两类提示**。拒绝：会把已下线的 Skill 检修提示带回页面。
- **取舍**：与迁移前精简稿相比，黄点提示少 1 字、基线少 9 字，前端单项降幅为 47.2%，如实记录；不扩大精简范围，不追加压缩其他文案。

## 验证方式与证据等级

- 计数复算：`evidence/count_copy.py` 对基线/新清单与策略文件输出公开默认 1057→689 字（策略 343 + 前端 346）【test】；`tests/test_policy_overrides_and_contracts.py::test_slimmed_rules_page_copy_matches_the_recorded_counts` 执行该脚本并断言 68 条 346 字、策略 343 字、合计 689 字，文案回涨即失败【test】。
- 预览开关可访问名称：`GovernancePage.test.tsx` 钉住预览开关的 `title` 为「收起预览」/「显示预览」，窄屏下对象「预览」不丢【test】。
- 清单与源码一致：`frontend_baseline.json` 68 条逐条见于 main 的三个组件源码，`frontend_after.json` 68 条逐条见于迁移后的源码【static】。
- 黄点文案：`GovernancePage.test.tsx` 钉住黄点 `title` 为「待复核笔记」，且页面文本不含已退役的 Skill 检修提示【test】。
- 改前反证：黄点 `title` 退回 main 旧值或换成迁移前精简稿的提示时，该用例失败；页签文字带入已退役提示时，「页面文本不含」断言失败【test】。
- 退役词扫描：分支相对 main 的新增行里，已退役词只出现在该用例的否定断言中【static】。
- 后端测试：`tests/test_policy_overrides_and_contracts.py`、`test_governance_hygiene_and_core_card.py`、`test_tiered_preflight_routing.py`、`test_policy_yaml_and_rule_apis.py`、`test_arch_invariants.py`【test】。
- 前端：`GovernancePage.test.tsx` 与 `npm run build`【test】。
- 仓库门禁：`python scripts/verify_repo.py --frontend`【test】。
- 浏览器视觉排版与运行中 8765 实例未重启核对：本次未验证【unknown】。
