# knowledge-write-gate Delta Specification

## ADDED Requirements

### Requirement: 多模板领域页通过 wiki_route 声明 knowledge_kind

系统 SHALL 允许 P03 在多模板项目领域页的 `wiki_route` 中显式声明 `knowledge_kind`，无需在无 frontmatter 正文中补写 YAML 头即可完成模板匹配。

- `_declared_route` MUST 解析可选 `wiki_route.knowledge_kind`；未声明时不得新增空键以保持既有声明结构。
- 多模板领域缺失 `knowledge_kind` 时，路由结果 MUST 返回原因码 `template_kind_missing` 并附带可读提示。
- 若正文 frontmatter 与 `wiki_route.knowledge_kind` 同时存在且互相冲突，路由 MUST 拒绝该写入项。

#### Scenario: 无 frontmatter 新建多模板领域页通过 wiki_route.knowledge_kind 路由成功
- **WHEN** P03 针对多模板领域提交无 frontmatter 的 `create` 草稿并在 `wiki_route` 中声明合法 `knowledge_kind`
- **THEN** 路由选中对应模板并生成合规页面，不再报缺失类型错误

#### Scenario: 多模板领域缺失 knowledge_kind 返回明确原因码
- **WHEN** P03 针对多模板领域提交既无 `wiki_route.knowledge_kind` 又无正文 frontmatter `knowledge_kind` 的草稿
- **THEN** 路由拒绝该草稿，原因码为 `template_kind_missing`

### Requirement: P04 合批 D2 Postflight 与全批逆序 Preimage 回滚

系统 SHALL 支持在 P04 多文档写入批次中以 1 次批前 preflight 与 1 次批末合批 postflight 替代逐文档 O(2N) 验收，并在任何验收失败时按逆序完整回滚本批所有文档与共享索引。

- `KnowledgeSinkConfig` MUST 提供 `batch_postflight: bool = True` 配置项并同步写入 `flywheel.yaml.example`。
- 启用 `batch_postflight` 且本批实际写入多篇 `knowledge_doc` 时，P04 MUST 仅在批前调用 1 次 `run_preflight()`、批末对合并后的 `write_set` 调用 1 次 `run_postflight()`；每篇文档写入时仍 MUST 独立执行隐私门禁、写前 schema 校验、原子写入、回读校验与 `topic_lint`。
- 当合批 `run_postflight()` 失败或批内出现未验证异常时，系统 MUST 按逆序恢复本批每篇文档及受影响索引文件的 preimage 字节，并调用 `resync_after_rollback()`。

#### Scenario: 多文档批次仅触发一次 preflight 与一次合批 postflight
- **WHEN** `batch_postflight=True` 且 P04 批准写入 3 篇知识文档（含共享笔记索引更新）
- **THEN** `run_preflight` 与 `run_postflight` 各仅调用 1 次，合批 postflight 路径集合包含全部 3 篇文档与索引文件，且落盘文件均为 LF 换行

#### Scenario: 合批 postflight 失败时逆序回滚全部文档与连续修改的共享索引
- **WHEN** 同一批更新 1 篇已有文档并新建 2 篇同项目实战笔记（连续两次追加同一 `笔记索引.md`），随后合批 postflight 返回阻断失败
- **THEN** 2 篇新建文档被删除，已有文档与共享 `笔记索引.md` 均逐字节恢复到批前 preimage，`resync_after_rollback` 被调用，批次终态为 `FAILED`
