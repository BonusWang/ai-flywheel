# AI Flywheel 术语表 · Engineering Glossary

> 面向新接入工程师的一页高频术语速查（中英对照）。架构与包分层见 [`AGENTS.md`](../AGENTS.md) §2，数据表结构见 [`data-model.md`](./data-model.md)。

---

## 1. 核心机制与专有代号（Core Mechanisms & Code Names）

| 术语 / Term | 含义与作用 / Definition | 权威代码位置 / Owner |
|---|---|---|
| **`T5` / `T5b`** | 挂载 Wiki 的经验卡（Practice Card）模板：`T5`（`project-practice-note`，正文 ≤ 80 行）为标准四段式 v5 结构（`可执行做法` / `避坑红线` / `关键事实与边界` / `证据指针`；兼容旧五段 v4 但同页不混用）；`T5b`（`project-practice-lite`，正文 ≤ 20 行）为轻量三段式结构（`结论` / `适用范围` / `来源`）。 | `plugins/wiki_schema/validator.py`、`t5_adapter.py` |
| **`D2`** | 两个**完全不同**的历史/运行概念，请勿混淆：<br>1. **Wiki D2 写后校验钩子（现役）**：`SchemaWriteGate` 在 P04 原子落盘后调用的外部后检脚本（配置键 `knowledge_sink.postflight_hook_script`，兼容旧别名 `wiki_d2_postflight_script`）；支持整批合并后检与 `--phase pre` 差分基线，失败（`D2_FAILED`）按写前字节（preimage）逆序回滚全批文件与索引。<br>2. **飞书设计文档 D2 节（历史编号）**：`plugins/feishu/listen.py` 头部注释引用的 `feat-feishu-approval-card-loop` 设计节号，仅指飞书卡片点击监听线程，与 Wiki 写后脚本无关。 | `plugins/wiki_schema/postflight.py`、`adapters/knowledge_write.py`（钩子）；`plugins/feishu/listen.py`（历史注释） |
| **`Proto C`** | 经验卡入口两阶段近重与同会话去重门禁（Hybrid Two-Stage Ingress Near-Duplicate Guard，纯确定性、零网络）：<br>· **Stage 1（召回初筛）**：实体槽保护（不同 `ddl` / `service-card` 实体不碰撞）+ 同 `session_key` 候选 + 可选 FTS5 BM25 Top-K。<br>· **Stage 2（相似度判定）**：归一化字符 4-gram Jaccard / Containment + 强实体重合；拦截同会话近重（Jaccard ≥ 0.06，保留同会话不同主题多卡）与跨会话近重（Jaccard ≥ 0.22 且 Containment ≥ 0.40，或混合分 ≥ 0.50）。 | `plugins/wiki_schema/practice_dedup.py`、`router.py` |
| **`pstack`** | 借鉴高阶规则纪律的**规则理性与准入门禁**：限制全局活跃规则硬上限（`governance.max_active_rules = 15`），要求规则携带 `why` / `apply_when` / `sunset_condition` 三元组理由，默认拦截单项目专属规则进入全局规则库（`block_single_project_rules = True`），并配套 `parked` 盲测淘汰，防止规则膨胀。 | `models.py`、`config.py`（`GovernanceConfig`）、`core/dream.py`、`adapters/runners/contracts.py` |
| **`dream`** | 周期性抗熵增蒸馏 + 只读规则审计：<br>· **每周蒸馏（`run_dream_consolidation`）**：P05 在 `phase in {"weekly", "both"}` 时自动运行（或经 `/api/site/dream` 预览/触发）。Tier 1 可逆自动减法：休眠 14 天零命中试运行规则、停放 60 天未命中活跃规则（`park_after_days`）、退役 14 天无复发盲测规则（`park_retire_days`）、归档 14 天低危单次错题（`stale_observation_days`）与 30 天超期零助益经验卡、同步 21 天 Skill 健康态、关闭停用规则分歧并写周指标快照；Tier 2 仅提建议不自动删。<br>· **只读规则审计（`audit_rules_readonly` / `flywheel audit-rules [--json]`）**：零写库输出五类处置建议：`keep` / `merge` / `demote_to_card` / `suggest_park` / `graduate_to_code`。 | `core/dream.py`、`core/pipeline/stage_post_approval.py`、`cli.py` |
| **`preflight`** | 两个不同阶段的「预检」：<br>1. **执行期预检（MCP `flywheel_preflight_activate`）**：任务开工前注入反偷懒策略卡、协作偏好、命中规则与知识指针，并签发不可变回执（`preflight_receipts`）。<br>2. **P04 写前差分基线预检（D2 `--phase pre`）**：开启 `knowledge_sink.postflight_baseline = True` 时，P04 落盘前先只读采集现有 Wiki 问题基线 JSON，使写后钩子仅阻断新增或本次触碰文件的问题，不被历史存量债卡死。 | `core/activation.py`（执行期）；`adapters/knowledge_write.py`（P04 基线） |

---

## 2. 六种「卡 / Card」变体辨析（`card` Variants）

代码与文档中常简称「卡片」，对应六类完全不同的产物与存储边界：

| 卡片变体 / Variant | 形态与存储 | 作用与关键特征 |
|---|---|---|
| **核心索引卡 / Core Index Card** | `data/FLYWHEEL-CORE.md`（派生文件，MCP `flywheel://core-card`） | ≤ 200 行 / ≤ 24 KB 跨工具热态摘要（活跃规则、错题池、Skill 实效、过期提醒），由 `core/core_card.py` 在状态变更及 P05 刷新。 |
| **策略卡 / Policy Card** | 内存渲染文本（源为 3 层纯 YAML：`profile/policies/` → `override_dir` → `data/policies/*.yaml`） | 反偷懒契约与三维协作偏好文本（`core/policies.py`），在 `preflight_activate` 时随任务上下文注入。 |
| **审批决策卡 / Approval Decision Card** | SQLite `decision_cards` + `card_deliveries` | P03 挂起审批或 P07 摘要通知卡，经 Web 控制台、Webhook 或飞书交互卡片（`plugins/feishu/card.py`）投递与回写。 |
| **经验卡・实战卡 / Practice Card** | 挂载 Wiki Markdown（`T5` / `T5b`）+ SQLite `knowledge_card_metrics` | 从会话沉淀的可复用工程实践笔记；跟踪展示/引用/助益次数与 30/90/180 天新鲜度衰减，`real + pass` 回执自动续期。 |
| **服务卡 / Service Card** | 项目领域增量页（`service_cards` / `service_id`） | 按服务粒度增量归档仓库、数据库、依赖与踩坑点（`plugins/wiki_schema/domain_pages.py`）；含密钥即严格丢弃，不覆盖已有章节。 |
| **事故卡 / Incident Card** | 挂载 Wiki Markdown（`type: incident` / `ai-incidents/`） | 受控生产/工程事故台账页，恒由 `models.is_sensitive_write()` 判为敏感写入——**即使 `approval_mode="auto"` 也强制人工审批**，并原子登记根索引。 |

---

## 3. 四类负向信号载体对比（Negative-Signal Stores）

| 载体 / Store | 物理位置 | 写入时机 | 语义与生命周期 |
|---|---|---|---|
| **`retro_queue`** | SQLite 表 | 执行期实时写入（`flywheel_report_signal` / Hooks / 失败 `outcome`） | 原始运行异常线索（`retry_loop`、`high_risk_tool`、`missing_evidence`、`rule_recurrence`、`blocker`、`custom`）；P05 随会话结案，或经 `/api/site/retro/promote` 手动升入错题池。 |
| **`mistake_observations`** | SQLite 表 | **仅 P04 审批后首次落库**（P02 只产候选）或手动 promote | 按 `root_cause_key` 聚类的错题观察池（分 `red_silent` / `yellow_caught` / `green_minor`）；普通错题满 **3 次（事不过三）** 晋升规则，高危沉默错误可首次直通试运行；低危单次满 14 天由 Dream 自动归档。 |
| **`dissent_records`** | SQLite 表 | **仅 P04 审批后**或 `outcome` 规则复测失败 | 针对既有规则 / 知识 / Skill 的反例与例外条件（绝不静默覆盖原规则）；Dream 提示收敛，目标规则退役时联动结案。 |
| **`incident`** | 挂载 Wiki Markdown（非 SQLite 表） | P03 受控路由 → 强制人工审批 → P04 落盘 | 面向人读与 Git 审计的完整事故复盘台账（`type: incident`），作为敏感文档受隐私门、Schema 门与 D2 后检保护。 |

---

## 4. 三个 MCP 会话工具辨析（MCP Session Tools）

| MCP Tool | 写 `sessions` 主档 | 写 `distill_queue` 队列 | 典型用途 |
|---|---|---|---|
| **`flywheel_register_session`** | 是（upsert 元数据） | **否**（仅登记） | 向引擎登记会话元数据（`client` / `session_id` / `workspace` / `transcript_path` / `summary`），由后续归档同步或显式意图决定是否入队。 |
| **`flywheel_ingest_session`** | 是（含正文/摘要） | **是**（`channel=mcp_explicit` 立即入队） | 直接推送完整会话内容或结构化摘要（支持 `structured_brief`，经 `core/privacy.py` 深度脱敏并置顶送入 P02），适合 Claude Desktop 等无本地归档扫描的纯 MCP 客户端。 |
| **`flywheel_session_intent`** | 按需补建/更新标记 | **是**（按 `action` 驱动状态机） | 对当前会话（建议传入 Hook 注入的 `session_key`）声明显式生命周期意图：`enqueue`（高优绕过噪音筛立即入队）、`hand_distilled`（手工沉淀回调，`governance_only=true` 只提炼治理项不重写 Wiki，`false` 完全跳过）、`opt_out`（永久退出并清队列）、`withdraw`（撤回排队项）。 |

---

## 5. 运行与协作领域术语（Domain Terms）

| 术语 / Term | 含义与作用 / Definition | 权威上下文 / Context |
|---|---|---|
| **运行 / Run** | 引擎执行的一次过程，从开始到结束形成完整状态与结果。 | 领域术语 |
| **批次 / Batch** | 一次集中处理的内容集合，作为统一复核和交付的单位。 | 领域术语 |
| **待处理项 / Pending Item** | 需要人工介入的界面入口，带类型、严重程度与可执行动作。 | 领域术语 |
| **审批 / Approval** | 对计划写入或高风险动作做出决定（允许、拒绝或部分允许）。 | 领域术语 |
| **回执 / Receipt** | 可以核对的结果和证据，说明发生了什么、结果如何以及何时完成。 | 领域术语 |
