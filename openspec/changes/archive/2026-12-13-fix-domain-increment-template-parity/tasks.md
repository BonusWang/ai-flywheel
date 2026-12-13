# Tasks: fix-domain-increment-template-parity

- [x] 1. `adapters/wiki/router.py` 的 `update` 分支改用 `_domain_template(domain, existing)` 取目标页模板小节做增量预检，模板不可确定时拒绝 `increment_invalid` 【static】
- [x] 2. `tests/test_wiki_route_declaration.py` 补「兄弟模板小节在 P03 被拒且 P04 同样拒绝；自身模板小节通过且不落盘」回归用例 【test】
- [x] 3. 运行 `tests/test_wiki_route_declaration.py` 全量与 `python scripts/verify_repo.py`（卫生扫描 + `openspec validate --all --strict` + 全量 `pytest`）通过 【test】
- [x] 4. 重跑 2026-11-30 真实沉淀批次，确认不再出现 P04 `Domain increment cannot be merged without loss`，P04 `PASS` 或该增量在 P03 判 `increment_invalid` 【real】
   - 证据：`run-3e4e94956f`（2026-11-30 21:23 启动，serve 已加载本修复）P03 `planned_doc_unrouted` 记录「领域页合并口径与命名实况」→ `increment_invalid`，目标页即上次 P04 失败的 `业务算法/ai-flywheel核心机制与算法口径.md`；P03 摘要「增量格式不符 1」。飞书审批后 P04 `PASS`：2 篇领域页按增量无损合并，批次 P00–P07 全绿。
