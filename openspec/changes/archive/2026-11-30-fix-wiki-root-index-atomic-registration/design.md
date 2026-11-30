# Design: 非项目正式页与根索引原子登记

## 1. 备选方案与取舍

| 方案 | 优点 | 缺点 / 风险 | 结论 |
|---|---|---|---|
| A. 改外部脚本 `wiki_index_sync.py` 自动补写根索引正文 | 飞轮代码零改动 | 违背外部 Wiki 治理契约（`wiki_index_sync.py` 明确只刷新计数，不替写入方补正文导航），且不具备跨 Wiki 通用性 | 拒绝 |
| B. 仅在 D2 报错时把事故卡降级跳过 | 批次不报错 | 事故卡永远无法落盘，违背受控事故台账能力目标 | 拒绝 |
| **C. 在飞轮内实现合同驱动的根索引补偿事务（与 `practice_index.py` 对称）** | 零硬编码（根索引文件名、分区根与小节名全从 `.wiki-schema.md` 读取）；P03 预览副作用、P04 持锁写入并随 `--write-set` 送 D2 后检、失败双路径精确回滚 | 需注意根索引位于 Wiki 根目录，不能走 `allowed_write_prefixes`，须以专用根目录越界校验与核心文件直接写入拦截隔离 | **采用** |

## 2. 关键实现细节

1. **动态发现**：遍历 `core_contract.core_files`，读取根目录内存在的 Markdown frontmatter，定位 `type == "index"` 的文件；不存在时直接返回 `None`（兼容无根索引的轻量 Wiki 与既有单测）。
2. **分区判定**：严格对齐合同的 `formal_active` 减 `families.project`（缺失时按 `required_fields` 含 `project_id` 回退）以及页面类型的 `indexable_status`。
3. **条目归组**：优先插入在同子目录既有链接之后（如事故台账目录），其次插入在 `## <partition.label>` 分区末条之后，保持路径限定格式 `- [[<rel_without_md>|<stem>]]` 与 LF 行尾。
4. **双路径回滚与并发安全**：复用 `practice_index_write_lock` 串行化同批多张事故卡的读改写；写前留存 `wiki_index_preimage`，任一步失败即与主文档一同恢复 preimage。

## 3. 验证方式

- **test**：单测覆盖单批两张事故卡串行登记、归组位置、幂等 `already_present`、`--write-set` 双路径透传及 D2 阻断双路径回滚；运行 `python scripts/verify_repo.py`。
- **real**：在隔离拷贝或真实挂载 Wiki 契约下调用 `WikiGate.plan_wiki_index_registration` 验证条目预览与插入位置，并在临时拷贝的完整 Wiki + 真实 `wiki_d2_postflight.sh` 下验证事故卡写入通过 D2 后检（rc=0，零 `INDEX_BODY_ENTRY_MISSING`）。
