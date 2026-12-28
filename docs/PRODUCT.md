# AI Flywheel 产品原则（PRODUCT）

> 本文是人读的产品判断基准，不是运行时策略：没有任何代码读取它。机器可判定的契约以 [`AGENTS.md`](../AGENTS.md) 与 `openspec/specs/` 为准，术语见 [`glossary.md`](./glossary.md)。

## 1. 核心定位与目标用户

AI Flywheel 是一个运行在本机的 **AI 协作治理与进化控制面**：通过标准 MCP 与可选的轻量转发 Hook 旁路接入 Claude Code、Codex、Antigravity、Claude Desktop 等编码工具，把日常协作沉淀为人类可读、可进 Git 的本地 Markdown 知识笔记、避坑规则与 `SKILL.md`（`README.md`）。它同时把关三件事：**执行前的规则提醒与交付证据校验、后台分阶段的受控审批写入、面向长期使用的规则上限与定期蒸馏**（`README.md`「为什么做 AI Flywheel」）。目标用户是在本机长期高频使用多个 AI 编码工具的工程师或维护者：实例默认按单维护者本机部署设计，只监听本机回环（`backend/ai_flywheel/config.py` 默认 `server.host=127.0.0.1`；`AGENTS.md` §1）。它与上下文数据库 / 记忆引擎是互补关系：位于其上游做治理，知识资产始终以可读、可进 Git 的文件形态落盘（`README.md`「与 AI Memory / 向量检索引擎的关系」）。

## 2. 明确要做的（In Scope）

公开产品仓只负责通用能力与抽象层，保持零私有配置即可运行：

| 范围 | 负责内容 | 依据 |
|---|---|---|
| 治理引擎 | P00–P07 状态机、执行证据门禁、规则 / 错题 / 分歧台账、SQLite + FTS5、控制台、审批通道、MCP 工具与资源 | `AGENTS.md` §1–§2 |
| 通用抽象 | 隐私与密钥门禁唯一事实源 `core/privacy.py`、审批通道契约 `core/approval_channel.py`、可插拔知识落点 `adapters/knowledge*.py` 与 `plugins/wiki_schema/`、runner 抽象 `adapters/runners/`、写入敏感度唯一事实源 `models.is_sensitive_write()` | `AGENTS.md` §2「唯一事实源」 |
| 可选内置能力 | 飞书交互卡片、通用脱敏 Webhook、外部主管服务身份（默认关闭，凭据来自文件） | `openspec/specs/approval-card-channels/`、`openspec/specs/supervisor-integration/` |
| 通用默认与文档 | 可复现的内置默认策略 `profile/`、配置模板 `flywheel.yaml.example`、规格基线 `openspec/specs/`、测试与门禁 `scripts/verify_repo.py` | `AGENTS.md` §4–§5 |
| 个人化接入点 | 用配置或只读挂载接入私有内容，而不是把内容放进仓库：`profile.override_dir`、`data/policies/*.yaml`、`capabilities.skills_dirs`、`knowledge_sink.root` | `AGENTS.md` §1；`flywheel.yaml.example` |

此外，公开仓也负责所有使用者共用的产品体验与自检：4 空间例外决策台（今日 / 沉淀 / 规则与规矩 / 设置，`README.md`「控制台预览」）、审计与回执、以及只读的 `flywheel doctor` / `config explain` / `audit-rules`（`README.md`「CLI 与配置参考」）。runner 支持 `dry_run` / 兼容 OpenAI 的 API / 本地 CLI 三种模式，不绑定单一模型供应商（`config.py` `RunnerConfig`；`README.md`）。

## 3. 明确不做的（Non-Goals / Out of Scope）

- **不做重型检索基础设施或黑盒记忆库**：不内嵌向量数据库、PDF/PPT 解析或代码 AST 索引，不做全量聊天记录记忆库，也不做通用 Agent Runtime 或聊天客户端（`README.md`「非目标（刻意不做什么）」）。
- **不在公开仓承载私有偏好与业务信息**：个人称呼与协作偏好、公司 / 业务项目名、私有仓库与私有路径、私有策略包内容、真实凭据一律留在仓外（gitignored 的 `flywheel.yaml`、`data/`、私有策略覆盖包、本地挂载的知识库）；公开仓只使用泛称，不新引入私有侧名称（`.gitignore`；`openspec/config.yaml` 项目上下文；`scripts/verify_repo.py` 卫生扫描）。
- **不内置个人绝对路径或一次性业务规则**：随包发布的默认策略、配置默认值与测试夹具必须通用、可复现；`sessions.triage.workspace_project_rules` 默认为空，业务项目映射放 `<profile.override_dir>/project_mappings.yaml`（`config.py`；`flywheel.yaml.example`）。
- **不保留静默双轨**：引入替代路径（新表、新存储、新流程或新助手）时必须在同一变更中声明旧路径的退役计划，不留下长期并行的读写路径（`AGENTS.md` §4「Anti-entropy rules」）。
- **不自动推送远端**：可选的本地 Git 提交只覆盖本批写出的文件且从不执行 `git push`（`openspec/specs/workflow-orchestration/`）。

## 4. 演进取舍原则

出现冲突时按以下优先级从高到低取舍：

1. **正确性与安全红线优先**：宁可失败并留下原因码与诊断，也不静默回退；写入必须原子并回读校验；审批门与安全阀的最后否决权不得被配置绕过（`AGENTS.md` §3 八条护栏；`openspec/specs/workflow-orchestration/`）。省成本、省步骤都不得以牺牲这些护栏为代价。
2. **兼容性与可回滚次之**：配置只增不破，旧键保留为兼容别名，新能力尽量带主开关可一行回滚，新开关默认保持旧行为（`config.py` 中中性名与旧别名、`model_execution_enabled` 与旧阀门的兼容注释；`LeanContextConfig.enabled` 注释）。
3. **可维护性优于局部聪明**：单一事实源优先于处处复制；已有判定函数（`is_sensitive_write`、`SECRET_PATTERNS`、`resolve_runner_mode`）必须复用而不是另写第二套；复杂度用于护栏与明确契约，不用于锦上添花（`AGENTS.md` §2、§4「跨层核对清单」）。
4. **Token 与性能成本最后优化**：优先在热路径与无信号场景省成本——初筛 0-Token 硬筛、P03 零信号短路、分层上下文预算、结构化提示词前缀缓存分段、仅在语义校验通过后写缓存；但不得为了省 Token 降低校验强度或跳过审批（`README.md`「工作原理」；`core/pipeline/stage_pre_approval.py:762`；`openspec/specs/session-review-contract/`、`openspec/specs/write-plan-contract/`；`config.py` `ContextBudgetConfig` / `LeanContextConfig`）。

## 5. 需求判断清单（给 AI 与新贡献者）

- **是否对所有使用者成立、不依赖某个人或某家公司？** 否 → 放私有配置或私有策略包，不进公开仓（`openspec/config.yaml`；`flywheel.yaml.example`）。
- **是否属于「防复发、控写入、验证据、抗腐烂」？** 否 → 先按第 3 节非目标评估，不扩权（`README.md`）。
- **是否改动行为契约或跨层接口？** 是 → 走 OpenSpec，补齐规格、测试与跨层核对清单（`AGENTS.md` §4）。
- **是否触及测试、门禁或写入链路？** 是 → 按证据分级提供 `test` / `real` 证据，不拿静态阅读冒充验证（`AGENTS.md` §5）。

## 依据

- 定位与边界：`README.md`、`AGENTS.md`、`openspec/config.yaml`
- 默认值与配置来源：`backend/ai_flywheel/config.py`、`flywheel.yaml.example`、`.gitignore`
- 行为契约与实现：`openspec/specs/*/spec.md`、`backend/ai_flywheel/models.py`、`backend/ai_flywheel/core/privacy.py`、`scripts/verify_repo.py`
