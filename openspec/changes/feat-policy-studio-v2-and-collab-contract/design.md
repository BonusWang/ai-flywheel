# Design: Policy Studio v2 与协作契约

## 1. 公开快照：完整白名单而不是黑名单

- **备选方案 A**：继续排除 `user_preferences`，再补一个排除列表（`project_mappings`、自定义策略…）。
  缺点：黑名单永远滞后于外部覆盖目录里新增的文件，一次遗漏就是一次不可撤回的公开泄露。
- **备选方案 B（采用）**：`list_public_default_policies()` 与 `load_public_site_profile()` 只读随包发布的内置默认目录、只返回白名单策略（`anti_laziness`、`hard_gates`）的元数据与公有 `site.yaml` 白名单字段；公开快照与公开概览（HTTP `/api/v1/*`、`/llms.txt` 与 CLI）全部经过严格白名单投影，公开端点 URL 使用固定相对路径（`/`、`/mcp`、`/llms.txt`、`/api/v1/overview`，绝不暴露实例主机名或监听端口），并剥离本地规则自由文本、来源文件名、运行摘要、会话键与锁持有者。公开出口因此在结构上不可能包含外部覆盖、网页覆盖、主机端口或私有自由文本。
- **取舍**：公开快照不再携带策略正文与本地自由文本，只带脱敏元数据、状态、计数与封闭枚举（未知枚举归为 `other`）。
- **加载边界**：所有策略目录（内置 `profile/policies/`、外部覆盖 `policies/` 与外部覆盖根目录）执行统一规则——只有声明非空 `policy_id` 的 YAML 映射才纳入策略集合；`project_mappings.yaml` / `site.yaml` / `taxonomy.yaml` / 无 `policy_id` 的杂项 YAML 均被排除。
- **私有视图不变**：`GET /api/site/policies` 与 `flywheel://policies/active` 仍返回合并后的完整策略。

## 2. 网页覆盖：白名单校验 + 单事务原子写入 + 旧覆盖迁移

- **备选方案 A**：继续保存合并后的完整策略。缺点：最高优先级的 SQLite 层会遮住后续 YAML 更新，只改称呼也会固化旧红线。
- **备选方案 B（采用）**：`update_policy` 保存"已有稀疏覆盖 + 新 patch"；patch 严格按 `EDITABLE_FIELDS` 权威可编辑白名单校验策略 ID、字段路径、类型与取值范围（如 `address_as` 去空白非空且 ≤64 字、`alert_at_attempt` ∈ `[2, 10]` 且非布尔、拒绝所有只读字段与未知字段），违规抛 `ValueError`（路由转 422）且不写库。类型校验永远以规范合同为准，绝不从历史畸形覆盖值推导。
- **单事务原子性与跨连接并发**：覆盖读取、合并、写/删与 `audit_events` 插入统一纳入同一 SQLite `BEGIN IMMEDIATE` 写事务，提交成功后才失效读缓存；审计写失败整笔回滚，跨连接并发写入由 SQLite 写锁串行保护。
- **旧数据迁移**：策略引擎打开存储时在单一写事务内执行幂等迁移 `migrate_legacy_overrides()`：
  - 无下层策略文件的孤立/已退役覆盖（如旧 `ai_soul`）被删除并记 `policy_override_retired` 审计；
  - 带 `policy_id` 键的跨版本整份快照与残留 `_legacy_snapshot: true` 标记的旧行，将未经后续 `policy_override_updated` 审计确认的差异字段从活跃覆盖中隔离移除，原快照及 `quarantined_fields` 记入 `policy_override_migrated` 审计待确认（绝不静默覆盖新版 YAML）；同版本整份快照与含只读/未知/畸形值的旧覆盖剥离违规与重复下层字段，保留合法差异字段并记审计。
- **文档上的可见性**：`list_policies()` 除 `_override_fields`、`_override_legacy` 外，同时暴露 `_has_ui_override`（反映持久层是否存在网页覆盖行，即使值暂时与 YAML 相同）与 `_ui_override_fields`（均按点分叶子字段路径返回，如 `execution.rules`），前端工作台据此精准展示字段级来源并决定重置按钮状态。

## 3. 偏好三维与续轮重注入

- `thinking_framework` 的条目既接受字符串（公仓默认）也接受 `{id, when, action, done_when}`（结构化），渲染时后者变成"触发时机：动作（收口：标准）"的可读句。这样公私两套配置共用一个渲染路径。
- 续轮去重在数据库按倒序专门读取该会话**真正最新的一条**偏好回执（不受前 200 条历史上限限制），仅将当前偏好卡 `canonical_hash` 与该最新回执对比：不同即重新注入（支持 `A → B → A` 恢复旧值与超过 200 轮的长会话）。
- **备选方案**：把哈希加成一列。缺点：需要迁移脚本，且旧回执没有值；载荷字段配合倒序最新查询已足够。

## 4. 硬门禁：把"可配"与"不变量"分开

- 顶层 `hard_gates.enabled` 现在是 Hook 观察与回执可配开关的总开关。
- `alert_at_attempt` 是唯一权威阈值；`max_same_cause_retries` 只为兼容旧读者保留，仅在缺少 `alert_at_attempt` 时推导为 `max + 1`。读不出来的阈值回落到默认值 3，不会让提醒失效。Hook 看到的只是"同一工具、相同输入又来了一次"，提示词只陈述这一点。
- `mode` 不是开关：无论取什么值，Hook 只追加提示、永不拦截（固定 fail-open），由测试钉住。
- `reject_static_as_real`、`allow_empty_applied_rules`、`require_readback_verify` 没有消费者，移除。空证据 real pass 与必填项未过标 success 改为固定不变量（任何配置下都拒绝）；写盘回读是 `adapters/knowledge_write.py` 的既有实现，不受策略开关影响。

## 5. 复盘建议：信号类型 + 证据字段

- 判定链：工具噪音 → 忽略；非执行工具的高危命中 → 忽略；执行工具的高危命中 / 重试循环 / 阻塞 → 核对；`missing_evidence`，以及带 `rule_id` 或 `detail` 证据字段的 `rule_recurrence` → 留存；没有规则也没有证据字段的 `rule_recurrence` → 先核对证据；其余信号摘要含实证类关键词 → 只提示人工核对。
- 不再按字面词关联个人红线，`advise_retro_item` 干脆不接收偏好参数：`matched_preference` 恒为空字符串，前端不再展示该分支。

## 6. 审查与晋升的证据纪律

- 激活回执记录每条注入规则的内容版本指纹与展示检查项；P02 透传该版本并在证据不足时弃权；P04 核对规则版本一致才结算（旧回执缺版本或规则已修订时保持规则状态并记审计），空证据 `violated` 单独记账但不阻断同批其他会话的有效 `passed` 结算。
- 晋升门禁：根因待查、字段为空或整句仅为通用口号的观察禁止晋升为活跃规则（抛出 `ObservationPromotionError` 返回缺失字段，HTTP 422），观察保持 `observing` 候选池状态，绝不向会话注入空壳规则；口号用语之外含具体对象或判据的条目照常保留。
- 核心卡：缺检查项显示"缺检查项，查看规则详情"；Skill 计数改称"成功回执"。

## 7. 口径校准与前端工作台（Phase 3）

- `processed` → "已回顾结算"：后端字典与前端 `labels.ts` 统一对齐。
- 演示种子：`origin = synthetic`、检查项 `kind = static`，不污染自然验收统计。
- `loop_contract.yaml` 退出策略目录并迁至 `docs/methodology.md`。
- 前端 `PolicyStudioTab` 按 A+C 架构拆为「执行纪律」（行为契约 + 底部可折叠运行护栏与只读工具名单）与「协作方式」（沟通表达 / 思考判断 / 协作红线三维分区），提供字段级网页覆盖微标、未改结构化思考条目保留、实时注入预览、按 `_has_ui_override` 判定重置及父页/重置竞态保护，并同步完成 5+1 控制台轻量体验修正。

## 8. 真实验证方式

- 公开快照与真实服务：在隔离 `flywheel serve`（挂载私有覆盖包）经真实 HTTP 与 CLI 验证公开出口零私有标记。
- 网页覆盖与前端 E2E：经无头 Chrome CDP 验证三维偏好编辑、稀疏落库、跨重载回显、三端缩放零截断、暗色模式对比度与基线恢复。
- 全量自动化门禁：`verify_repo.py --frontend` 覆盖公开仓卫生、OpenSpec 严格校验、全量 pytest 与前端构建。
