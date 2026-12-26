# Change: 空知识根目录不覆盖既有知识索引

## Why

1. **现象**：2026-12-26 14:34 重启 `serve` 时，知识根工作树刚被删、目录为空。进程的首次同步走全量重建，把既有 1002 行 `knowledge_fts` 整表覆盖（事故记录为 894 条空内容记录），知识检索失效约 7 分钟。现象与数字来自现网事故记录；本轮不触碰现役环境，未在现役复现。
2. **影响**：检索失效期间，预检召回与直调搜索都拿不到知识卡。重建不留下任何日志，问题只能从检索结果里发现。
3. **根因**：`sync_fts_index` 的全量重建只由「进程首次同步 / Wiki schema 变化 / 表行数与快照不符」触发，触发后无条件清空整表、写入本次扫描结果。它不区分「知识库真的是空的」和「知识库此刻不在这里」：根目录一个候选文档都没有时，非空的索引同样被覆盖。
4. **修复前隔离回放**：临时配置、临时库与临时根目录下先索引 5 篇文档，再删掉根目录，按 `serve` 的启动路径（`FlywheelRuntime.create(..., process_role="serve")`）起一个新进程。根目录被整个删除、被清空两种情形下，表都变成 0 行，检索 0 命中，进程标准错误输出为空。
5. **边界**：表本来为空（首次运行）、根目录仍有候选文件、以及进程内的增量同步，行为都不变。

## What Changes

- **全量重建前的空根防护**（`backend/ai_flywheel/adapters/knowledge_index.py`）：`sync_fts_index` 决定全量重建后、读取任何页面之前，先看根目录下的候选文件数。候选为 0 且 `knowledge_fts` 现有行数大于 0 时跳过本次重建：
  - 索引表与保鲜台账逐行保留，`sync_fts_index` 返回保留的行数；
  - 记录一条 WARNING，同时写明知识根路径、保留的行数和放行办法；
  - 不留下「已同步」的快照，下一次同步重新扫描根目录，根目录恢复后照常重建。
- **显式放行开关**：`knowledge_sink.allow_empty_root_rebuild`，默认 `false`。打开后即使候选为 0 也照常重建为空。
- **配置登记**：`config.py` 的 `EXPLAINED_KEYS`（`flywheel config explain` 报告的键）与 `flywheel.yaml.example`。
- **回归测试**：新增 `tests/test_knowledge_index_empty_root_guard.py`。
- **不改**：`doctor`（它的契约是不打开数据库、固定七组检查）、增量同步、HTTP 路由、MCP 工具、SQLite 结构与前端。

## Capabilities

### Modified Capabilities
- `control-plane-console`: `sync_fts_index` 的全量重建新增「空根目录不覆盖非空索引」约束，并登记放行开关 `knowledge_sink.allow_empty_root_rebuild`。

## Impact

- 后端：`backend/ai_flywheel/adapters/knowledge_index.py`、`backend/ai_flywheel/config.py`
- 配置：`flywheel.yaml.example`
- 测试：新增 `tests/test_knowledge_index_empty_root_guard.py`
- 规范：`openspec/changes/fix-guard-empty-knowledge-root/specs/control-plane-console/spec.md`（`ADDED` 两条需求）
- 不新增 HTTP 路由或 MCP 工具，不改 SQLite 结构，不改前端。
