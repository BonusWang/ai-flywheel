# Tasks: 空知识根目录防护（fix-guard-empty-knowledge-root）

## 阶段 0：提案与规范

- [x] 1. 创建 OpenSpec 变更 `fix-guard-empty-knowledge-root`（proposal / specs / design / tasks），`openspec validate fix-guard-empty-knowledge-root --strict` 通过 【static】
  - 证据：`openspec validate fix-guard-empty-knowledge-root --strict` → `Change 'fix-guard-empty-knowledge-root' is valid`；`openspec status` 4/4 artifacts；evidence.md §1
- [x] 2. 修复前隔离回放：临时配置、临时库与临时根目录，先索引文档再删/清空根目录，按 `serve` 启动路径起新进程，记录修复前的表行数、检索命中与 stderr（根目录被删、被清空、文件在但为空三种形态）【real】
  - 证据：evidence.md §2（`rmtree` / `clear` → 0 行、0 命中、stderr 空；`zero` → 5 行全空正文、0 命中）

## 阶段 1：实现

- [ ] 3. `backend/ai_flywheel/config.py`：`KnowledgeSinkConfig` 新增 `allow_empty_root_rebuild: bool = False`，`EXPLAINED_KEYS` 登记 `knowledge_sink.allow_empty_root_rebuild` 【test】
- [ ] 4. `flywheel.yaml.example`：`knowledge_sink` 下补 `allow_empty_root_rebuild: false` 与注释 【test】
- [ ] 5. `backend/ai_flywheel/adapters/knowledge_index.py`：`_sync_fts_index` 全量重建分支加空根守卫——候选文件数为 0、开关未打开且表行数大于 0 时跳过重建、保留表与台账、返回保留行数，记录包含根路径 / 保留行数 / 放行办法的 WARNING；增量分支与候选数大于 0 的路径不变 【test】

## 阶段 2：测试

- [ ] 6. 新增 `tests/test_knowledge_index_empty_root_guard.py`：根目录被删 / 被清空后重启保留表与台账（逐行不变）、WARNING 内容、无日志配置的新进程 stderr 可见、根目录恢复后重建、放行开关打开后重建为空、首次运行空表空目录、候选数大于 0 的边界（含全为空正文的已知边界）、进程内增量同步不受影响 【test】
- [ ] 7. 配置测试：默认值为假、示例配置有该键、`flywheel config explain --json` 报告值与来源（默认 / yaml）【test】
- [ ] 8. 既有 knowledge index 相关套件与配置双向对齐不变量全绿，记录修复前后的用例数 【test】

## 阶段 3：验证

- [ ] 9. 修复后重跑同一隔离回放：根目录被删 / 被清空时表保留、stderr 出现 WARNING；放行开关打开时重建为空；隔离的 `flywheel serve` 进程（临时配置、独立端口）启动输出里可见该 WARNING 【real】
- [ ] 10. 运行 `python scripts/verify_repo.py` 四项全绿并记录 pytest 数量；`openspec validate --all --strict` 通过 【test】
- [ ] 11. 独立 Verify：逐条需求对到代码与测试（去掉实现即失败的测试）、检查证据等级不虚标、公开仓卫生（无个人路径、昵称、凭据）【static】

## 阶段 4：落地（维护者）

- [ ] 12. 合入 `main`，重启现役 `serve` 后核验启动日志与索引状态 【real】
- [ ] 13. 归档变更并更新基线 specs 【static】
