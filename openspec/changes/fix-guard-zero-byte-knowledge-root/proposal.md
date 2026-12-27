# Change: 全零字节的知识根不覆盖既有知识索引

## Why

1. **现象**：已归档的前序变更 `fix-guard-empty-knowledge-root` 给 `sync_fts_index` 的全量重建加了一条防护，按「候选文件数」触发。知识根下的候选文件都还在、只是内容全部变成 0 字节时，候选数大于 0，这条防护不介入：没有 schema 时，宽松解析把每个 0 字节文件索引成一行空正文；挂了 schema 时，这些页面全部解析失败，表被重建为 0 行。
2. **影响**：两种结果都让知识检索失效（预检召回与直调搜索都拿不到知识卡），而现有告警因为「候选数大于 0」不会出现，问题只能从检索结果里发现。
3. **根因**：防护把「空」等同于「根目录下没有候选文件」。全量重建会不会毁掉索引，取决于根目录下还有没有任何带内容的候选文件，而不是文件的个数。
4. **修复前隔离回放**：临时配置、临时库与临时根目录下先索引 5 篇文档，再把它们截断为 0 字节，按 `serve` 的启动路径（`FlywheelRuntime.create(..., process_role="serve")`）起一个新进程。无 schema 时表变成 5 行空正文、检索 0 命中；挂了 schema 时表变成 0 行、检索 0 命中；两种情形进程标准错误输出都为空。
5. **边界**：非 0 字节但没有正文的文件（只有空白、只有 BOM、只有 frontmatter、按 UTF-8 解不出文字）、候选文件里只要有一个不是 0 字节的混合形态、表本来为空（首次运行）以及进程内的增量同步，行为都不变。

## What Changes

- **空根防护扩展到 0 字节形态**（`backend/ai_flywheel/adapters/knowledge_index.py`）：`sync_fts_index` 决定全量重建后、读取任何页面之前，把「空」的判定从「候选文件数为 0」扩成「候选文件数为 0，或候选文件全部为 0 字节」。判定只看同步已经做过的 `stat`，不为判定读任何页面。命中、且 `knowledge_fts` 现有行数大于 0 时跳过本次重建，与已有形态走同一个守卫、同一条代码路径：
  - 索引表与保鲜台账逐行保留，`sync_fts_index` 返回保留的行数；
  - 记录一条 WARNING，写明知识根路径、保留的行数、候选文件数（能分清「目录里没有文件」和「文件都在但全是 0 字节」）和放行办法；
  - 不留下「已同步」的快照，下一次同步重新扫描根目录，内容恢复后照常重建。
- **复用放行开关**：`knowledge_sink.allow_empty_root_rebuild`，不新增配置键。打开后两种形态都照常重建；`config.py` 的字段注释与 `flywheel.yaml.example` 的注释同步更新，`EXPLAINED_KEYS` 不变。
- **回归测试**：`tests/test_knowledge_index_empty_root_guard.py` 里钉住旧边界的用例改写为 0 字节形态的正向用例，并补齐根目录恢复、开关打开、首次运行、混合形态与子进程标准错误输出的覆盖。
- **不改**：增量同步路径、`doctor`、写入链路与审批、HTTP 路由、MCP 工具、SQLite 结构与前端。

## Capabilities

### Modified Capabilities
- `control-plane-console`: `sync_fts_index` 全量重建的「空知识根目录不覆盖既有知识索引」约束，把「空」扩成「没有候选文件，或候选文件全部为 0 字节」。

## Impact

- 后端：`backend/ai_flywheel/adapters/knowledge_index.py`、`backend/ai_flywheel/config.py`（仅字段注释）
- 配置：`flywheel.yaml.example`（仅注释）
- 测试：`tests/test_knowledge_index_empty_root_guard.py`
- 规范：`openspec/changes/fix-guard-zero-byte-knowledge-root/specs/control-plane-console/spec.md`（`MODIFIED` 一条需求）
- 不新增配置键、HTTP 路由或 MCP 工具，不改 SQLite 结构，不改前端。
