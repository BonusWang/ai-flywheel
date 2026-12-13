# 被动知识卡片归因与收尾提醒增量规格

## ADDED Requirements

### Requirement: P05 已结算会话的被动知识卡片归因

P05 SHALL 在本批会话结算完成后，对结算为 `processed` 的会话做一次被动知识卡片归因，用于补齐只有显式 `flywheel_record_outcome` 才能写入的卡片引用台账：

- 归因证据 MUST 来自两处只读数据：该会话在 `preflight_receipts` 中被推送过的知识指针，以及该会话的正文/transcript 文本与本轮认领的队列文本（安全截断）；
- 命中判定 MUST 由纯函数完成：完整相对路径出现即命中，`/` 与 `\` 视为同一分隔符；仅当文件名 stem 长度不少于 6、不是 `README` / `index` / `CHANGELOG` / `SKILL` / `AGENTS` 等泛化名、且该文件名在本次推送集合中唯一时，才允许按完整文件名（含 `.md`）精确边界命中；短词、泛化名、更长文件名的一部分 MUST NOT 命中；
- 该会话已在显式 `outcomes` 中上报过的路径 MUST NOT 重复计数；
- 命中卡片 MUST 通过一次 `record_knowledge_usage(..., cited_paths=matched)` 补记，并追加 `entity_type=session`、`event_type=passive_knowledge_attributed` 审计事件作为幂等标记；同一 `session_key` 的二次结算 MUST NOT 再次累加；
- P05 节点载荷 MUST 记录 `passive_cited_cards` 数量（无命中时为 0），节点摘要 MUST 仅在数量大于 0 时简要注明；
- 归因 MUST NOT 触碰知识文档、规则、Skill、错题观察池或分歧记录；任何单条会话的读取或写入失败 MUST NOT 阻塞 P05 正常结算；
- 被 P02 判定为不值得沉淀并结算为 `archived` 的会话 MUST NOT 参与被动归因。

#### Scenario: 会话真实引用了被推送的卡片时补记一次引用
- **WHEN** 一个会话由 preflight 推送过知识卡片 `A`，其正文以完整路径或唯一文件名引用了 `A`，且该会话结算为 `processed`
- **THEN** P05 对 `A` 执行一次 `record_knowledge_usage(..., cited_paths=[A])`，`knowledge_card_metrics` 的 `helped_count` 与 `cited_count` 各加 1
- **AND** P05 节点载荷的 `passive_cited_cards` 为 1，节点摘要包含“被动归因补记 1 张知识卡片引用”，并留下 `passive_knowledge_attributed` 审计事件

#### Scenario: 显式回执已上报的路径不重复计数
- **WHEN** 同一会话已通过 `flywheel_record_outcome` 的 `used_knowledge_paths` 上报过卡片 `A`，P05 又在正文中匹配到 `A`
- **THEN** P05 MUST NOT 再次为 `A` 调用 `record_knowledge_usage`，`helped_count` 与 `cited_count` 保持显式回执后的值
- **AND** P05 载荷的 `passive_cited_cards` 为 0，`passive_explicit_paths_skipped` 至少为 1

#### Scenario: 同一会话二次结算保持幂等
- **WHEN** 已被动归因过的会话在后续批次中再次结算为 `processed`
- **THEN** 既有 `passive_knowledge_attributed` 审计事件使 P05 跳过该会话，卡片计数不再增加

#### Scenario: 单条会话读取失败不阻塞结算
- **WHEN** 某个已结算会话的 transcript 或队列文本读取失败
- **THEN** P05 仍按原契约完成会话、队列与待复盘项结算，仅记录告警并跳过该会话的归因

#### Scenario: 泛化名与短词不被当成引用
- **WHEN** 会话正文只出现 `README.md`、`index.md`、`AGENTS.md` 等泛化名，或只出现短词
- **THEN** 即使这些文件名对应的卡片曾被推送，P05 MUST NOT 补记任何引用

### Requirement: execution 模式命中先例规则的收尾轻提醒

`ActivationEngine.preflight_activate` SHALL 在生效的反偷懒模式为 `execution` 且本轮存在未在同会话前序轮次展示过的新注入先例规则（`new_rules` 非空）时，在 `compact_context` 末尾追加且仅追加一行收尾提醒，提示执行者在完成真实验证后调用 `flywheel_record_outcome` 提交结构化回执以更新规则验证状态。

当同一 `session_id` 续轮命中的先例规则均已去重（`new_rules` 为空）时，`compact_context` MUST NOT 重复追加收尾提醒，以遵守会话级增量注入契约；若同一会话后续在 `execution` 模式下命中此前未展示过的新规则（`new_rules` 非空），SHALL 在该轮末尾重新追加且仅追加一行收尾提醒。

该提醒 MUST NOT 改变 `ReceiptService` 的显式证据门槛、规则转正条件或任何写入/审批行为；`mode` 不是 `execution` 或本轮无新注入先例规则时 MUST NOT 追加。

#### Scenario: execution 模式新注入先例规则时追加一行提醒
- **WHEN** preflight 的生效模式为 `execution`，且任务命中至少一条在同会话前序轮次未展示过的先例规则（`new_rules` 非空）
- **THEN** `compact_context` 的最后一行是收尾提醒，且完整上下文中该提醒只出现一次

#### Scenario: baseline 模式或未命中规则时不追加
- **WHEN** preflight 的生效模式为 `baseline`，或任务没有命中任何规则
- **THEN** `compact_context` 中不出现收尾提醒

#### Scenario: 同会话续聊命中规则全部去重时不重复追加
- **WHEN** 同一 `session_id` 在 `execution` 模式下续轮，且本轮命中的规则均已在同会话前序轮次展示过（`new_rules` 为空）
- **THEN** `compact_context` 中不出现收尾提醒

#### Scenario: 显式证据门槛保持不变
- **WHEN** 执行者只收到收尾提醒而没有提交 `flywheel_record_outcome`
- **THEN** 规则状态不因该提醒发生任何变化，仍停留在原状态
