# Proposal: 真实批次闭环吞吐、门禁与召回全链路优化

## Why

基于真实沉淀批次的端到端运行遥测与台账核查，当前系统在六个关键环节存在可量化的工程瓶颈：

1. **多模板领域页声明死锁**：P03 提示词要求新建领域页正文不带 frontmatter，而路由层只从正文 frontmatter 读取 `knowledge_kind`，导致多模板领域页 100% 落入 `template_missing` 被丢弃。
2. **Preflight 检索重复刷屏与低价值卡噪音**：同一会话多轮唤醒反复注入同一批经验卡（无会话级去重）；原始素材页与高曝光零帮助卡仅凭通用技术词命中即被推入上下文；Hook 入口未从 `cwd` 推断项目归属。
3. **P00 准备与归档对账 IO 放大**：WAL 模式下每条 SQLite 连接未显式设置 `PRAGMA synchronous=NORMAL`；归档对账每次重复解析 JSONL、在未变化文件上仍执行 `upsert_session` 与 500KB 全文读取；P00 摘要待审查数被 `limit=50` 截断。
4. **P04 多文档 D2 验收呈 O(2N) 串行放大**：每写一篇文档都单独跑一次 preflight + postflight 子进程，5 篇文档耗时近 250 秒。
5. **P01/P02 吞吐与错题复用召回受限**：`P02_MAX_SESSIONS=6` 人为压低批次吞吐；不足 150 字符的极短碎片可凭借 open retro 绕过初筛挤占准入名额；已有活跃规则覆盖的历史 `observing` 错题长期滞留；P02 仅按数据库默认顺序截取前 30 条观察项，未按当前批次相关性排序。
6. **P03 Skill 提议泛滥与已有清单截断**：`existing_skill_names` 截断在 60 个；`existing_rules` 缺少 `root_cause_key`；缺少可配置的日常新建 Skill 节流与单批上限控制。

## What Changes

1. **多模板领域页路由声明（Wave 1）**：`wiki_route` 支持可选 `knowledge_kind` 字段；多模板领域缺失类型时返回显式原因码 `template_kind_missing`，声明与正文 frontmatter 冲突时拒绝写入；同步更新 P03 提示词。
2. **Preflight 会话级去重与噪音收敛（Wave 2）**：`preflight_activate` 排除当前会话已曝光文档路径；FTS 检索对通用技术 ASCII 词取消单字阈值减半、启用词边界匹配，对低行动价值页与高曝光零帮助卡提高 distinctive 元数据重合门槛，并支持 Hook 从 `cwd`/`workspace` 推断项目名。
3. **P00 WAL 调优与归档/初筛快路径（Wave 3）**：每条 SQLite 连接设置 `PRAGMA synchronous=NORMAL`；归档对账透传预解析元数据并增加 `(path, mtime_ns, size)` 零写库零全文读取快路径；已准入待审会话按文件戳与配置签名跳过重复初筛；P00 显式目标已就位时跳过全盘扫盘，并报告真实 `queued` 总数。
4. **P04 合批 D2 Postflight 与全批逆序回滚（Wave 4）**：新增 `knowledge_sink.batch_postflight`（默认开启）；P04 多文档写入改为批前 1 次 preflight + 批末 1 次合批 postflight；任何合批验收失败或中途异常均按逆序用 preimage 字节回滚全批文档及共享索引并触发 `resync_after_rollback`。
5. **P01/P02 容量、极短碎片底线与错题召回治理（Wave 5）**：`P02_MAX_SESSIONS` 提升至 12；带 open retro 的会话增加 150 字符硬底线；启动迁移幂等清理已被活跃规则覆盖的幽灵 `observing` 错题，`eligible_promotions` 同步过滤；P02 从全量 observing 池按当前批次相关性排序选取前 30 条。
6. **P03 Skill 节流与提示词补齐（Wave 6）**：新增 `workflow.max_skill_writes_per_run`（默认 0 不限制）与 `workflow.skill_create_weekly_only`（默认 false），超限或日常新建项记入 `PlanDiagnostics.deferred_skill_candidates`；`existing_skill_names` 上限提至 120；`existing_rules` 透出 `root_cause_key`。

## Capabilities

### Modified Capabilities
- `knowledge-write-gate`: 多模板 `wiki_route.knowledge_kind` 与 `template_kind_missing`；P04 合批 D2 postflight 与全批逆序 preimage 回滚。
- `distill-queue-pipeline`: WAL `synchronous=NORMAL`、归档零写快路径、初筛记忆化、真实待审计数与 150 字符 open retro 硬底线。
- `session-review-contract`: `P02_MAX_SESSIONS=12`、按批次相关性排序的观察池召回与幽灵错题启动收敛。
- `write-plan-contract`: Skill 节流配置、120 Skill 名额上限与已有规则 `root_cause_key` 透出。
- `workflow-orchestration`: Preflight 会话级去重、低价值/疲劳卡片收紧与 Hook 项目推断。

## Impact

- 后端：`config.py`、`storage/db/__init__.py`、`storage/db/migrations.py`、`storage/db/schema.py`、`storage/db/knowledge_repo.py`、`core/activation.py`、`core/hooks.py`、`core/triage.py`、`core/queue_reconcile.py`、`core/queue_service.py`、`core/pipeline/helpers.py`、`core/pipeline/stage_pre_approval.py`、`core/pipeline/stage_post_approval.py`、`adapters/sessions.py`、`adapters/knowledge.py`、`adapters/wiki/router.py`、`adapters/wiki/routing_models.py`、`adapters/runners/contracts.py`、`adapters/runners/prompts.py`、`adapters/runners/outcomes.py`、`adapters/runners/clients.py`
- 配置示例：`flywheel.yaml.example`
- 数据库 DDL / HTTP 路由 / MCP 工具数 / 前端：无表结构或接口数量变更
