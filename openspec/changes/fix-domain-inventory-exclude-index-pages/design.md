# Design: 领域目录盘点排除非领域索引页并补全 P03 阶段读边界

## 1. 决策与取舍

- **在盘点期过滤而非放宽路由门**：
  - 备选方案：允许 `project-config` 路由直接增量更新 `project-config-index` 页面。
  - 放弃原因：`project-config-index` 是分区导航索引页而非具体配置正文页，正文骨架与写前校验规则不同；强行放开会破坏类型契约。在 `discover_domain_pages()` 按契约允许类型过滤，同时保留路由门 `update_target_type_mismatch` 作为 fail-closed 防线，既避免模型误选又不削弱门禁。
- **兼容性**：未声明 `type` 的占位文件（例如简化单测桩文件）不触发过滤，保证调用方不传 `allowed_types` 或测试桩缺 frontmatter 时向后兼容。
- **只读性能**：复用 `core/markdown_utils.py` 的 `parse_frontmatter_file()`（仅读 frontmatter 头，不读全文），不引入额外磁盘全量读取开销。

## 2. 真实验证方式

1. 单元测试（【test】）：在 `tests/plugins/test_wiki_route_declaration.py` 新增回归用例，验证 `project-config-index` 与 `project-knowledge-index` 均被排除出 `domain_inventory`，且直接 `update` 仍触发 `update_target_type_mismatch`。
2. 真实只读探针（【real】）：在本地真实挂载的 Schema 治理 Wiki 根目录上只读调用 `WikiGate.routing_candidates()`，核实所有候选项目的 `domain_inventory` 中不再出现 `project-config-index` 索引页。
3. 全量门禁（【test】）：运行 `python scripts/verify_repo.py` 确认 `hygiene`、`openspec` 与全量 `pytest` 通过。
