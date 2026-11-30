# Change: 非项目正式页与挂载 Wiki 根索引原子登记

## Why

真实运行批次在 P04 写入协作事故卡（`type: incident`，位于非项目正式分区）时，被挂载 Wiki 的 D2 后检以 `INDEX_BODY_ENTRY_MISSING`（exit 3）连续阻断并触发回滚，导致整批失败、已重试 3 次的队列项被隔离进入 `dead_letter`。

根因如下：

1. 挂载 Wiki 的 D2 校验器要求所有进入 `formal_active` 且不属于 `families.project` 的可索引正式页（如 `synthesis` 分区下的事故卡）在根分类索引（`core_files` 中声明 `type: index` 的文件）正文中具备路径限定 WikiLink，且根索引同步脚本只更新统计计数而不补正文条目；
2. 飞轮目前仅对项目实战卡（`project-practice-note` / `project-practice-lite`）实现了项目笔记索引原子登记（`practice_index.py`），对非项目正式页缺少对应的根索引原子登记与补偿回滚机制。

## What Changes

- 新增 `backend/ai_flywheel/adapters/wiki/global_index.py`：完全依据 `.wiki-schema.md` 合同动态发现根 `type: index` 文件、识别非项目 `formal_active` 可索引分区、生成路径限定 WikiLink 条目并插入对应分区小节（优先归组在同子目录条目之后，保持 LF 行尾，幂等跳过已登记条目）；
- 在 `WikiGate` 暴露 `plan_wiki_index_registration`，在 P03（`stage_pre_approval.py`）将 `wiki_index_entry` 副作用纳入计划项 `side_effects` 与物理写入路径上限计算；
- 在 P04（`stage_post_approval.py` 与 `adapters/knowledge.py`）增加审批范围校验、跨进程文件锁、根索引原子写入与回读校验、将根索引纳入 D2 后检 `--write-set`，以及任一步骤失败时对主文档与根索引双路径回滚至精确 preimage；
- 保持核心文件直接写入防护不变：用户/模型规划的 `knowledge_doc` 仍严禁直接指向根索引文件（`allowed_write_prefixes` 与 `CORE_FILE_BLOCKED` 双重阻断）。

## Capabilities

### Modified Capabilities
- `knowledge-write-gate`: 新增非项目正式页与挂载 Wiki 根索引的原子登记、副作用审批校验与失败双路径回滚契约。

## Impact

- 影响文件：`backend/ai_flywheel/adapters/wiki/global_index.py`、`backend/ai_flywheel/adapters/wiki/__init__.py`、`backend/ai_flywheel/adapters/wiki/gate.py`、`backend/ai_flywheel/adapters/knowledge.py`、`backend/ai_flywheel/core/pipeline/stage_pre_approval.py`、`backend/ai_flywheel/core/pipeline/stage_post_approval.py`、`tests/test_wiki_route_declaration.py`。
- 挂载 Wiki 不存在根 `type: index` 文件时自动跳过，完全向后兼容。
