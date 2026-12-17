# AI Flywheel

> **面向多 AI 编码工具的本地优先「治理与进化控制面」**
>
> *开工查规矩 · 完工交证据 · 沉淀经审批 · 经验抗腐烂*

**AI Flywheel** 是一个本地优先、方法论策略与知识存储彻底解耦的 **AI 协作治理与进化控制面（Governance & Evolution Control Plane）**。它通过标准 **MCP**（及可选极薄转发 Hook）旁路接入 **Claude Code、Codex、Claude Desktop、Antigravity** 等 AI 编码工具，用**执行期证据门禁 + 后台 P00–P07 受控沉淀流水线 + 抗熵增蒸馏机制**，把日常会话转化为可审计、可复用、不会越攒越乱的规则、本地 Markdown 知识与 `SKILL.md`。

---

## 为什么需要 AI Flywheel？

如果你已经重度使用 AI 编码工具，大概率遇到过这三个真实痛点：

1. **AI 总是反复犯同一个错，而且爱「口头宣称已完成」**
   - 上周刚踩过的坑，换个会话或换个工具照样重犯；交付时没有真实测试/运行证据就敢报 `done`。
   - **飞轮的解法**：任务前通过 `flywheel_preflight_activate` 下发反偷懒契约、命中规则与历史反例；交付时通过 `flywheel_record_outcome` 做提交期证据硬门禁（`real / test / static / unknown`），没证据不给过。
2. **自动记忆工具用几个月就成垃圾场，规则越攒越冲突**
   - 很多 AI 记忆工具只管“往里塞”：闲聊也记、一次性报错也记、旧经验永不过期、新例外静默覆盖旧规则，最后上下文越喂越脏。
   - **飞轮的解法**：两级噪音初筛（先硬筛再 AI 价值判定）+ 错题观察池（普通失误满 3 次才晋升规则）+ 分歧反例保留 + 30/90/180 天新鲜度衰减 + 周五自动蒸馏淘汰僵尸规则与表演型 Skill。
3. **不敢让后台模型静默改写你的知识库和 `SKILL.md`**
   - 怕密钥写进笔记、怕模型乱塞目录、怕覆盖掉辛苦写好的 Skill、怕坏输出静默污染资产。
   - **飞轮的解法**：P02/P03 严格只读、审批后 P04 唯一受控写入；Schema 路由契约找不到归属宁可不写；写前密钥硬拦截；Skill 更新永远只追加不重写；安全阀对自动审批拥有最终否决权。

---

## 与上下文数据库 / AI Memory 工具（如 OpenViking、Mem0）的区别

**AI Flywheel 不是另一个向量库或黑盒记忆数据库，而是站在它们上游/侧面的「治理与进化控制面」。两者是正交互补关系，不是替代关系：**

| 维度 | 上下文数据库 / Memory 引擎（如 OpenViking、Mem0） | AI Flywheel（治理与进化控制面） |
|---|---|---|
| **核心问题** | 解决「记性问题」：怎么存得全、查得准、省 Token | 解决「守规矩 + 长记性问题」：怎么防复发、控写入、抗腐烂、验真伪 |
| **核心抽象** | 向量库 / 虚拟文件系统（如 `viking://`）+ 分层检索 | 执行期证据契约 + P00–P07 受控状态机 + 规则/经验生命周期 |
| **写入哲学** | 低摩擦、异步自动抽取写入内部存储 | 高门槛受控写入：初筛 → 路由校验 → 隐私拦截 → 人机审批 → 原子落盘 |
| **抗熵增治理** | 偏增量沉淀 | 事不过三晋升、反例不覆盖、时效衰减、周五蒸馏、Skill 实效账本 |
| **执行期约束** | 只提供上下文召回，不约束交付质量 | 任务前强制预检（Preflight），任务后证据门禁（Outcome Gate） |
| **资产归属** | 收敛在引擎内部库 | 零锁定：直接写入人类可读、可进 Git 的 Markdown / Obsidian / `SKILL.md` |

```mermaid
flowchart LR
    Agents["AI 编码工具\n(Claude Code / Codex / Antigravity)"]
    FW["AI Flywheel\n(治理与进化控制面)"]
    Assets["人类可读资产\n(本地 Markdown / Obsidian / SKILL.md)"]
    Search["可选语义检索引擎\n(如 OpenViking / 本地向量库)"]

    Agents -- "1. 开工预检 & 完工证据 (MCP)" --> FW
    Agents -- "2. 会话入队 / 扫盘" --> FW
    FW -- "3. 初筛 · 路由 · 审批 · 蒸馏后受控写入" --> Assets
    Assets -. "4. 只读建索引 / 语义召回 (可选)" .-> Search
    Search -. "检索候选" .-> Agents
```

---

## 3+1 通用生态架构

![AI Flywheel 3+1 Ecosystem Architecture](./docs/architecture.svg)

AI Flywheel 采用「**3+1**」通用生态定位：最外层是一个不持有事实源的**客户端网关与分发层**（Model Routing `/v1` · MCP Hub · Static Asset Sync，明确标注 **Non-SSOT**），面向 Claude Code、Codex、Claude Desktop、Antigravity 等 AI 客户端；其内是三个可独立治理的内核角色：

- **AI Flywheel（治理与进化引擎）**：MCP 7 Tools + 4 Resources、执行期证据门禁、显式沉淀队列（`distill_queue` + 统一字典表 + 通用轨迹）、P00–P07 受控流水线、高位格规则治理（15 条活跃上限 + `parked` 盲测淘汰）、SQLite FTS5 增量索引、**4 空间异常决策控制台**（今日 / 沉淀 / 规则与规矩 / 设置）与多通道审批——所有决策事实源的唯一归属；Wiki Schema 与飞书通道作为可选内置插件物理隔离于 `backend/ai_flywheel/plugins/`。
- **外部策略与装备仓（可选覆盖）**：通过 `profile.override_dir` 只读挂载 policies / triggers、`skills/` 与 `agents/`；本机策略覆盖以纯 YAML 文件存放在 `data/policies/*.yaml`；P04 对 `SKILL.md` 只做追加式更新（旧文件逐字节为新文件前缀）。
- **挂载知识库（本地 Markdown / Obsidian Wiki）**：人类可读、可进 Git 的知识资产；`.wiki-schema.md` 写入门禁（`plugins/wiki_schema/`）、FTS5 增量回读索引与 P04 审批后受控写入。

> **v1.0.0 正式版亮点**：完成全栈瘦身、控制台工作台升级与内核/插件解耦封板——① **热路径提速与 LLM 降耗**（预检内存缓存 + 单事务批量计数、增量 FTS5 同步、P03 零信号短路、P02/P03 前缀缓存分段与 `runner.api.json_mode`）；② **高位格规则治理**（`max_active_rules=15` 硬上限、规则必填 `why` / `apply_when`、单项目规则准入拦截、`parked` 盲测自动淘汰、只读 `flywheel audit-rules` 与规则停放/恢复 API）；③ **纯文件策略覆盖与零风险瘦身**（策略覆盖迁移至 `data/policies/*.yaml` 零数据库写锁、新增只读 `flywheel config explain`、移除过期对外快照导出与死表/死键）；④ **4 空间异常决策控制台**（`今日 / 沉淀 / 规则与规矩 / 设置`，统一 `PageShell` 版心与浅色 / 深色 / 跟随系统三态切换；支持首页原地 980px 分栏审批抽屉、队列聚焦待整理与 `···` 次级操作收纳、批次行去噪与可折叠技术诊断、规则上限 15 健康度与只读审计、60/40 纯 YAML 语法高亮软换行策略编辑器，以及旧路径自动重定向）；⑤ **同仓 `plugins/` 物理隔离与分层验收**（`plugins/wiki_schema/`、`plugins/feishu/`、`plugins/contracts.py` + AST 硬门禁 + `tests/plugins/` + `verify_repo.py --core-only`）。

---

## 工作原理：一条执行闭环 + 一条受控进化流水线

### 1. 执行期闭环（标准 MCP：7 Tools + 4 Resources）

AI 工具通过 `http://127.0.0.1:8765/mcp`（Streamable HTTP）或 `flywheel mcp-stdio` 接入：

- **开工前**：调用 `flywheel_preflight_activate` 获取反偷懒契约、个人协作偏好、命中先例规则及已知反例，并签发不可变预检回执；也可随时读取 `flywheel://core-card`（≤200 行跨端热态索引卡）。
- **执行中**：遇到死循环、高危动作或规则复发时，通过 `flywheel_report_signal` 记入复盘队列；`UserPromptSubmit` Hook 会向模型上下文注入规范 `session=<client>:<session_id>` 标识，确保 MCP 声明与本地归档 100% 对齐。
- **交付时**：调用 `flywheel_record_outcome` 提交结构化验收结果——声明 `status=success` 必须所有必填检查项通过，`real + pass` 必须附带真实证据，并同步回传 `used_knowledge_paths`（自动续期经验卡）与 `used_skills`（记录 Skill 真实调用）。
- **会话入队与双轨显式意图控制**：通过 `flywheel_session_intent`（`enqueue` 显式高优沉淀 / `hand_distilled` 复杂会话手工沉淀后回调登记，支持 `governance_only` 只做治理提炼不重复写 Wiki / `opt_out` 本会话永久不沉淀 / `withdraw` 撤回排队）、`flywheel_ingest_session`（支持 `structured_brief` 结构化摘要优先送审）、`flywheel_register_session`，或由 **Codex 归档目录对账 / Claude Code `SessionEnd` 退出钩子 / Antigravity 静默窗口被动扫盘**进入 `distill_queue` 库存队列。

### 2. 后台受控进化流水线（P00–P07 固定 8 节点）

每个阶段有严格的**副作用边界**（写越界即视为缺陷），状态机全链路可观测、可中断、可崩溃恢复：

| 阶段 | 名称 | 副作用边界 |
|---|---|---|
| `P00_PREPARE` | 准备与对账 | 一级规则硬筛与会话对账，不触碰知识库 |
| `P01_BEGIN` | 独占启动 | 抢占批次独占锁，按预算准入待审会话 |
| `P02_REVIEW` | 全文审查 | **严格只读**：AI 语义价值闸门过滤闲聊，产出错题与分歧*候选*（不入库） |
| `P03_ROUTE_PLAN` | 路由与写入计划 | **严格只读**：基于 `.wiki-schema.md` 候选集与证据生成写入计划 |
| `P04_WRITE_VERIFY` | 受控写入与验收 | **唯一受控写入阶段**：审批通过后执行隐私门 → Schema 门 → 原子写入 → 回读校验，并在整批写完后执行一次增量 FTS5 同步 |
| `P05_SETTLE` | 台账与队列结算 | 幂等结算会话状态与复盘队列、`weekly/both` 阶段执行每周 Dream 蒸馏、刷新派生核心索引卡 |
| `P06_REPORT` | 机器报告与摘要 | 生成批次摘要与审计报告，不触碰知识库 |
| `P07_DELIVER` | 交付与终态释锁 | 推送通知 / 审批卡片，释放独占锁 |

> **失败与拒绝契约**：任意节点失败时，下游节点显式 `SKIPPED`、已准入会话退回 `pending`、锁释放且批次终态为 `FAILED`；审批被拒终态为 `CANCELLED`，与写了一半的 `PARTIAL` 严格区分。

---

## 核心能力（v1.0.0）

### 1. 策略与知识解耦 + 纯文件 YAML 覆盖 + 执行期实证门禁
- 行为契约（`3+4` 精简基线与执行条款）、三维协作方式（`沟通表达` / `思考判断` 含第一性原理追根因 / `协作红线`）、失败开放运行护栏（重复调用提醒阈值与高危命令观察）以及证据分级（`real / test / static / unknown`）独立托管在 `profile/policies/`；采用**三层纯文件 YAML 合并**（由 `core/policies.py` + `core/policy_loader.py` 负责：内置 `profile/policies/` → 只读外部 `profile.override_dir` → 本机覆盖 `data/policies/*.yaml`），控制台提供单层 YAML 策略编辑器并统一经服务端 `POST /api/site/policies/{policy_id}/preview` 实时预览注入文本，彻底移除 SQLite 策略覆盖表与前端重复解析器。
- 知识落点完全可插拔：默认内置 `./data/knowledge`（零配置开箱即用，支持进程内增量 FTS5 同步），也可无侵入挂载任意本地 Markdown / Obsidian Wiki。

### 2. 显式沉淀队列、双轨意图与多端原生接入
- **可见的流水线库存（`distill_queue`）**：将客户端会话主档（`sessions`）与流水线沉淀任务解耦，提供 6 态库存（`queued` / `processing` / `processed` / `excluded` / `withdrawn` / `dead_letter`）、工作区来源徽标、按工具分片统计与预计清仓批次数；同一会话支持撤回后再输入增量入队（`rev + 1` 水位线）与独立失败重试/死信隔离。
- **身份归一化、可读标题与父子树形归组**：从 Codex `session_meta`、Claude Code 与 Antigravity JSONL 自动提取规范会话标识、可读标题与 `parent_session_key`；同会话多分片与派生子代理在队列看板折叠归组至主会话下，子代理默认隔离子批次自动认领（支持展开按需勾选插队）；支持配置 `sessions.triage.exclude_content_prefixes`、`controlled_write_markers` 与单轮无工具脚本拦截，并在「按最新规则重筛」中一键刷新存量标题、父子关系与去重。
- **三端精准触发 + 双轨 MCP 控制**：
  - **Codex（严格归档制）**：仅同步 `archived_sessions/` 归档目录或 MCP 显式声明，移出自动撤回、原样移回或续聊增大后重归档均可靠重新入队；同 `canonical_session_id` 存在多个分叉滚动文件时先撤回失效项再按最完整副本去重并做历史快照幂等，防止重复入队膨胀；
  - **Claude Code（exit 退出触发制）**：`SessionEnd` 过三级规则闸门入队，`SessionStart(resume)` 与续聊提示自动撤回，`Stop` 不再制造半成品噪音；
  - **Antigravity（原生解析 + 静默窗口制）**：原生解析 `transcript.jsonl`（跳过工具噪音与非对象行），默认静默 `900s` 后被动入队，续聊再次静默时自动触发增量版本（`rev + 1`）并继承原有 `opt_out`/`hand_distilled` 声明；
  - **双轨沉淀回调与结构化摘要**：`flywheel_session_intent` 支持一句话声明沉淀（`enqueue`）、手工沉淀回调（`hand_distilled` + `wiki_paths` + `governance_only` 跳过重复写 Wiki 仅提炼错题/规则/分歧/Skill）、永久不沉淀（`opt_out`）与撤回（`withdraw`）；`flywheel_ingest_session` 支持附带 `structured_brief`（统一经过 `core/privacy.py` 深度脱敏并置顶送入 P02）。
- **高保真上下文保留与保头保尾分片**：队列预算内（默认 24,000 字）原文直传不折损中段事实；超预算时 0-Token 剥离 `tool_result`/`thinking`/`reasoning` 并按轮次边界拆片（上限 4 片，强制保头保尾）；P02 审查默认提供 **16,000 字**保头保尾上下文、多事件拆分（`events`）与分阶段模型/推理强度分层（`review_model`/`plan_model`）。
- **统一字典表 + 通用状态轨迹 + 权威 DDL**：`sys_dict_items` 统一托管 9 类 57 项内置码值与扩展元数据（`GET /api/site/dicts`，前端经 `lib/DictsContext.tsx` 统一消费）；复用 `audit_events` 承接全系统状态变迁轨迹；新库 `SCHEMA_SQL` 与权威建模脚本 [`docs/schema.sql`](./docs/schema.sql)（已退役历史僵尸表 `workflow_nodes` / `planned_writes`）及 [`docs/data-model.md`](./docs/data-model.md) 受架构不变量测试强守护。

### 3. 抗熵增进化引擎与高位格规则治理（防记忆投毒、敢做减法、规则可回溯）
- **两级会话初筛与 P03 零信号短路**：一级 0-Token 规则硬筛自动过滤子代理碎片、无头批处理脚本与空会话；二级 P02 语义价值闸门直接丢弃翻译、闲聊与一次性问答；当 P02 审查结果无可写信号时，P03 直接零成本短路（`short_circuit_empty`），不发多余模型请求。
- **高位格规则治理与 `parked` 盲测淘汰**：活跃规则执行硬上限（默认 `governance.max_active_rules = 15`），新建规则要求具备跨项目通用性与 `why` / `apply_when` 证据，默认拦截单项目专属规则进入全局规则库；长期未验证或低收益规则可先转入 `parked`（停放观察期，暂停注入但不立即删除，支持 `flywheel audit-rules [--json]` 只读评估与控制台一键停放/恢复），盲测期满无复发则自动归档退役。
- **双轨错题观察池 + 实时异常线索闭环**：失误分 `red_silent`（🔴 沉默错误）/ `yellow_caught`（🟡 自查拦截）/ `green_minor`（🟢 轻微）；普通失误按 `root_cause_key` 聚类满 **3 次（事不过三）** 才晋升规则，高危沉默错误支持首次直通试运行；实时异常线索透出「随下次沉淀自动结算 / 无关联待审会话」归属，支持高价值或孤立线索一键「转入错题观察池」（`POST /api/site/retro/promote`）直接沉淀并结案。
- **分歧反例保留 + 轻量规则双时态沿革**：规则复测失败或出现例外时写入 `dissent_records` 绝不静默覆盖；规则替代与停用自动记录 `supersedes_rule_id`、`effective_from`、`effective_to`（纯 SQLite 幂等迁移，无需图库），完整保留规则演进时间线。
- **经验卡新鲜度偏自动化保鲜**：按 `volatile`（30 天）/ `evolving`（90 天）/ `evergreen`（180 天）管理有效期；超期自动降权并提示复核，在真实任务中通过 `real` 验证引用时自动续期；同步识别 Wiki 原文 `status: archived`（同步退场且不进入 FTS 召回），每周蒸馏对超期满 30 天且零助益卡片在飞轮台账自动归档，并在阅读弹窗提供纯台账兜底操作（`POST /api/site/knowledge/freshness`，绝不改写 Wiki 源文件）。
- **周五分层蒸馏 + 反 Skill 表演**：支持只读预览（`GET /api/site/dream` / 控制台一键预览）与自动/手动执行——将超期零命中试运行规则转入 `dormant` / `parked` 盲测、自动归档 14 天低危单次错题与超期零助益经验卡台账、检测触发词重合规则及 21 天零调用或连续失败 Skill。

### 4. 人机可控的资产变更、领域页增量落盘、Git 审计与多通道通知
- **合同驱动的 Schema 写入门禁、4 类项目领域页增量落盘与受控事故卡**：挂载含 `.wiki-schema.md` 的 Wiki 时，P03 由模型从现场候选集中声明路由并经证据交叉校验（归属不明或冲突绝不写入，记 `planned_doc_unrouted`）；支持数据库表结构、项目配置、架构流程、业务算法 4 类项目领域页的**按章节/按表去重无损增量合并**（含同目标串行锁与前像 SHA-256 并发重合并保护）与独立配额 `workflow.max_domain_writes_per_run`；支持受控路由 `incident` 事故卡（强制人工审批，即使 `auto` 模式亦不可绕过）；支持中性 `postflight_hook_script` 写后校验钩子（向后兼容 `wiki_d2_postflight_script`）。
- **全链路隐私与密钥门禁**：统一由 `core/privacy.py`（`SECRET_PATTERNS` 与 `is_sensitive_frontmatter` 唯一事实源）与 `core/markdown_utils.py`（frontmatter 与去模板分片原语）对 `structured_brief`、P02 回执、P03 写入计划元数据（含标题/摘要/路由/规则载荷）与文档正文脱敏 `<private>...</private>` 并硬拦截 API Key / Token / 私钥（`SecretLeakError`）；任何含密钥或 `<private>` 块的模型回包绝不落盘 `api_cache/` / `cli_cache/`。
- **Skill 追加式无损更新**：`action="update"` 只在现有 `SKILL.md` 末尾追加新节——旧文件逐字节为新文件前缀，写前备份、原子替换、SHA-256 回读校验并保留原有换行符；审批卡提供现有大纲与全文对照。
- **可选 P04 本地 Git 审计提交**：开启 `knowledge_sink.auto_git_commit: true` 后，P04 写入验收完成时仅对本批写入路径执行 `git commit --only`（带 `run_id` 与审批来源，绝不触碰无关文件、绝不 `push`）。
- **分层审批、安全阀与多通道通知**：支持 `smart` / `always` / `auto` 审批模式，安全阀 `safety_valves.auto_approve_writes = false` 拥有最终否决权；支持 Web 控制台、通用 **Webhook**（隐私脱敏 + 可选 HMAC-SHA256 `X-Flywheel-Signature` 签名 + 非致命投递）以及可选飞书交互卡片审批。

### 5. 工程级可靠性与可观测性
- **反静默回退**：`api` / `cli` 模式下模型输出不可用时节点直接失败并留下原因码与结构化诊断，绝不偷偷退回本地启发式却伪报模型来源。
- **校验后缓存与调用追踪**：仅在回复通过语义校验后写入 `api_cache/`；记录尝试次数、耗时、实际服务模型与 prompt / completion / reasoning token 用量，在控制台节点详情直接透出。
- **原子审批、崩溃恢复与漏跑自动补跑**：认领审批、状态迁移与审计事件在同一事务落盘；执行中每 15 秒续锁打心跳，`serve` 进程每 30 秒自动收割僵尸批次，并在上海时区宽限窗口（默认 4 小时，支持跨午夜）内对休眠/重启错过的每日定时批次执行单次审计与共享认领去重补跑。
- **极薄失败开放 Hook 转发器与非阻塞服务端热路径**：`flywheel hook-forward` 仅依赖标准库（不加载 Web 服务与模型栈），内置守护线程 **2.5 秒硬墙钟上限**、UTF-8 安全读取与 JSON 对象响应校验，服务离线、挂起或返回异常内容时先失败开放输出 `{"continue": true}`（对高频 `PreToolUse` 也推荐搭配原生 `curl --noproxy "*"` 薄封装以彻底跳过解释器冷启动）；服务端 `POST /api/hooks/{client}` 通过线程池调度执行，正常 `PreToolUse` 的死循环计数与策略 YAML/覆盖配置均走进程内线程安全缓存（零 SQLite 写锁竞争），并发会话入队按 `session_key` 串行隔离。

### 6. 4 空间异常决策控制台、内核/插件边界与诊断 CLI
- **控制面 Web UI（4 空间异常决策工作台，统一 `PageShell` 版心，浅色 / 深色 / 跟随系统三态切换，桌面 1440+/1920+ 与移动 390px 双端适配）**：
  - **`今日`（`/` · `HomePage`）**：单栏异常行动台——顶部「运行脉搏」条直通定时调度与随身速查卡弹窗，顶部「待我拍板」待审批事项支持**原地拉起 980px 分栏审批抽屉（`BatchApprovalDrawer`）**而无需跳页，搭配 3 项核心指标（`待整理对话` / `活跃避坑规则 X/15` / `实测交付率`）与最近一次精简整理结论（各环节流水默认折叠）；
  - **`沉淀`（`/runs` · `RunsPage`）**：默认聚焦「待整理（含死信）」队列，历史态收进下拉筛选、「手工补录对话」与「按最新规则重筛」收进页头 `···` 菜单；侧边抽屉即时预览分片正文与轨迹；批次列表直出结论摘要，将 8 阶段进度、初筛漏斗、模型 Token 遥测与审计事件折叠进「技术诊断」（失败批次自动展开）；
  - **`规则与规矩`（`/rules` · `GovernancePage`）**：4 高信噪页签懒加载（`useGovernanceData`）——① **避坑规则**（默认「活跃与观察」，含 `max_active_rules = 15` 槽位进度条、只读规则审计、`停放` / `恢复` 与侧边详情抽屉）、② **执行规矩**（提权至第 2 位，60/40 纯 YAML 语法高亮自动换行编辑器直写 `data/policies/*.yaml` 并经服务端实时预览注入文本）、③ **待拍板**（默认聚合高危错题、开放分歧与孤立人工线索，观察池与全部线索退居次级切换）、④ **资产保鲜**（默认聚焦异常 Skill 与超期笔记，一键切换全量）；
  - **`设置`（`/settings` · `SettingsPage`）**：3 页签收敛原「自动化调度」与「接入与设置」——① **调度与审批**（进程启动/宽限/漏跑补跑可观测、热重载 Cron、智能审批分层 + 四道安全阀原子保存、周五精简预览/执行与底部 2 行守护状态）、② **目录、模型与通道**（知识库/策略/Skill 目录、整理模型、飞书自检与 Webhook）、③ **客户端接入**（Claude Code / Codex / Antigravity / Claude Desktop 双栏配置指引与 MCP 能力清册）；
  - **静默兼容重定向**：侧栏底部收纳版本、实时同步状态与 `llms.txt` 入口；历史链接（`/automations`、`/scheduler`、`/about`、`/workflows`、`/policies`、`/connect`、`/adapters`、`tab=clues|outcomes|test`）均通过 `history.replaceState` 无缝跳转至新空间。
- **同仓 `plugins/` 物理隔离与机器校验架构不变量**：可选内置插件（`backend/ai_flywheel/plugins/wiki_schema/` 与 `backend/ai_flywheel/plugins/feishu/`）与内核彻底解耦，经 `plugins/contracts.py` 与 `core/approval_channel.py` 薄协议边界交互，并受 `tests/test_arch_invariants.py` 的持久门禁强守护（分层方向与 `plugins/` AST 隔离、零循环依赖、`FlywheelConfig` ↔ `flywheel.yaml.example` 叶键双向对齐、敏感度/frontmatter 解析唯一事实源、前后端枚举标签全覆盖与 `SCHEMA_SQL` ↔ `docs/schema.sql` 零迁移一致）；插件专属测试独立收敛在 `tests/plugins/`。
- **只读诊断、配置解释与规则审计 CLI**：
  - `flywheel doctor [--json]`：只读环境与配置自检（零写盘）；
  - `flywheel config explain [--json]`：逐项输出核心配置生效值与来源（`default` / `yaml` / `env`，凭据仅报 `configured` / `empty`，不加载数据库与运行时）；
  - `flywheel audit-rules [--json]`：只读评估全库规则健康度与处置建议（`keep` / `merge` / `demote_to_card` / `suggest_park` / `graduate_to_code`，零写库）；
  - `flywheel init-client <claude-code|codex|claude-desktop|antigravity> [--apply]`：多端 MCP 配置向导（默认安全 dry-run，应用时自动备份并幂等合并）。

---

## 非目标（What AI Flywheel Does NOT Do）

为了保持清晰边界，AI Flywheel **刻意不做**以下事情：

- **不做重型向量数据库或文档解析器**：内置 SQLite FTS5 只做零依赖轻量兜底，不内嵌 Embedding 运维、PDF/PPT 解析或代码 AST 索引；需要大规模语义检索时，建议将治理后的 Markdown 目录交由 OpenViking 等专业检索引擎索引。
- **不做全量聊天记录黑盒记忆库**：不追求记住随口聊天的每一句生活细节，只聚焦高信号工程经验、防复发规则与可复用 Skill。
- **不做通用 Agent Runtime 或聊天机器人框架**：保持无侵入旁路控制面定位，让你继续使用自己顺手的 AI 编码工具。

---

## 快速开始（3 分钟本地启动）

### 1. 环境要求
- Python `3.11+`
- Node.js `20+`（仅构建前端静态资源需要）

### 2. 安装与构建

```bash
git clone https://github.com/BonusWang/ai-flywheel.git
cd ai-flywheel

python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
# macOS / Linux:
# source .venv/bin/activate

pip install -e ".[dev]"

cd frontend
npm install
npm run build
cd ..
```

### 3. 一键启动与引导自检

```bash
flywheel doctor           # 只读环境与配置自检（支持 --json）
flywheel config explain   # 逐项查看核心配置生效值与来源（支持 --json）
flywheel audit-rules      # 只读规则健康审计与上限检查（支持 --json）
flywheel serve --seed     # 启动本地控制面与 MCP 服务
```

快速生成并合并客户端 MCP 配置（默认安全 dry-run，确认后加 `--apply` 自动备份并合并）：

```bash
flywheel init-client claude-code
flywheel init-client codex --apply
```

启动后访问：
- **控制面 Web UI**：`http://127.0.0.1:8765`
- **MCP Streamable HTTP 端点**：`http://127.0.0.1:8765/mcp`
- **Agent 发现文档**：`http://127.0.0.1:8765/llms.txt`

如需以 `stdio` 模式接入 Claude Desktop 等客户端：

```bash
flywheel mcp-stdio
```

---

## 配置与外部挂载

复制 [`flywheel.yaml.example`](./flywheel.yaml.example) 为 `flywheel.yaml`（已被 `.gitignore` 忽略），即可无侵入挂载私有策略覆盖包、本地 Skills 目录、Markdown / Obsidian Wiki 与 OpenAI 兼容模型端点：

```yaml
profile:
  override_dir: "/path/to/your-private-profile"   # 可选：私有偏好与规则覆盖包

capabilities:
  skills_dirs:
    - "/path/to/your-skills"                      # 可选：本地 SKILL.md 目录

sessions:
  codex_archive_sources:                          # 可选：Codex 严格归档目录（出现入队/移出撤回/增大增量）
    - client: "codex"
      path: "~/.codex/archived_sessions"
      glob: "**/*.jsonl"
  scan_quiet_window_seconds: 900                  # Antigravity 等无归档目录工具的静默窗口（秒）
  queue_max_item_chars: 24000                     # 超大上下文瘦身后单片字符上限
  queue_max_retries: 3                            # 队列项最大失败重试次数（超限转死信）

knowledge_sink:
  type: "local_markdown_wiki"                     # builtin_kb | local_markdown_wiki
  root: "/path/to/your-wiki"                      # 挂载任意本地 Markdown / Obsidian 目录
  auto_git_commit: false                          # 可选：P04 写完后仅提交本批文件到本地 Git（绝不 push）
  postflight_hook_script: ""                      # 可选：SchemaWriteGate 写后校验脚本（兼容 wiki_d2_postflight_script）

delivery:
  webhook:
    enabled: false                                # 可选：通用 Webhook 通知（隐私脱敏 + HMAC-SHA256 签名）
    url: ""
    secret: ""                                    # 也可通过 FLYWHEEL_WEBHOOK_SECRET 注入
    notify_on_fyi: false

workflow:
  approval_mode: "smart"                          # smart | always | auto（代码默认 "always"，此处示例演示 "smart"）
  max_domain_writes_per_run: 8                    # 单批项目领域页增量落盘独立配额（受 max_write_set 封顶）
  misfire_grace_seconds: 14400                    # 定时批次漏跑宽限窗口（秒，默认 4 小时，支持跨午夜）
  catchup_missed_schedule: true                   # serve 模式宽限期内自动补跑一次
  friday_weekly_enabled: true

runner:
  mode: "api"                                     # dry_run | api | cli
  api:
    base_url: "http://127.0.0.1:8000/v1"          # 任意 OpenAI 兼容端点
    model: "your-model"                           # 公共默认模型（也可仅配置 review_model + plan_model）
    review_model: ""                              # 可选：P02 审查专用模型
    review_reasoning_effort: ""                   # 可选：P02 推理强度
    plan_model: ""                                # 可选：P03 规划专用模型
    plan_reasoning_effort: ""                     # 可选：P03 推理强度
    p02_session_char_limit: 16000                 # P02 单会话送审字符预算（保头保尾）
    timeout_seconds: 240
    reasoning_effort: ""                          # 留空则不发送该参数
    transport_retries: 1                          # 超时/连接错误即时重试次数

safety_valves:
  auto_approve_writes: false                      # 拥有最终否决权：false 会将 auto 降级为 smart
  model_execution_enabled: null
```

<details>
<summary><strong>可选集成：飞书交互卡片审批（点击展开）</strong></summary>

在手机飞书卡片上直接批准 / 仅批准常规项 / 取消一次沉淀批次，执行结果回写到同一张卡；链路未通过自检或不可信时自动降级为纯文本通知：

```yaml
delivery:
  feishu_cli:
    enabled: true
    command: "lark-cli"        # 需要 lark-cli >= 1.0.64
    identity: "bot"
    user_id: "ou_xxx"          # 私聊接收人 open_id
    notify_on_fyi: false
    interactive: true
    approver_open_ids: []      # 额外审批人（默认 user_id 本人可批）
```

**首次启用三步：**
1. 在飞书开发者后台为应用订阅「卡片回传交互」（`card.action.trigger`，长连接方式）并发布版本。
2. 重启 `flywheel serve`。
3. 运行 `flywheel feishu-check`（或在控制台「设置 → 目录、模型与通道」页一键触发自检）并在测试卡上点击确认；通过前通知均为纯文本。

**关键安全边界**：仅配置的审批人在目标消息上的首次点击生效；敏感项附带内容哈希与摘录并注明「摘录不等于全文」；同一个飞书应用的卡片监听仅允许一个活跃 `serve` 实例。

</details>

详见 [CHANGELOG.md](./CHANGELOG.md) 了解各版本演进与 SQLite 自动迁移说明。

---

## 开发规范与一键验收

本仓库采用 **OpenSpec** 规格驱动开发（`openspec/specs/` 为现行基线，`openspec/changes/` 管理变更），架构地图、P00–P07 副作用矩阵与不可协商护栏见 [`AGENTS.md`](./AGENTS.md)。

提交或宣称完成前，运行一条命令完成门禁（公开仓卫生 → CHANGELOG 检查 → OpenSpec 严格校验 → pytest 含跨层与插件隔离不变量 → 可选前端构建）：

```bash
python scripts/verify_repo.py --core-only  # 快速内核门禁（跳过 tests/plugins，适合内核贡献者）
python scripts/verify_repo.py              # 全量后端门禁（含 tests/plugins 的 Wiki Schema 与飞书套件）
python scripts/verify_repo.py --frontend   # 全量门禁 + 前端构建
```

---

## License

[MIT](./LICENSE)
