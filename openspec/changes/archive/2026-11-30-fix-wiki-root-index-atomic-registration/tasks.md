# Tasks: fix-wiki-root-index-atomic-registration

- [x] 1. 新增 `adapters/wiki/global_index.py` 实现合同驱动的根索引发现、条目归组插入、幂等判定与审批匹配 【static】
- [x] 2. 在 `WikiGate`、`KnowledgeSinkAdapter` 及 P03/P04 编排阶段接入 `wiki_index_entry` 副作用预览、跨进程锁写入、D2 `--write-set` 透传与失败双路径回滚 【static】
- [x] 3. 在 `tests/test_wiki_route_declaration.py` 补齐双事故卡串行登记、幂等与 D2 阻断双路径回滚回归单测 【test】
- [x] 4. 运行 `python scripts/verify_repo.py` 全绿（卫生 + `openspec validate --all --strict` + 全量 `pytest`） 【test】
- [x] 5. 使用挂载 Wiki 索引结构与真实 D2 postflight 脚本做隔离沙箱端到端实测，确认事故卡落盘与根索引同步通过 D2（rc=0） 【real】
