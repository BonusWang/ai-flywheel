# Tasks: fix-domain-path-project-id-canonicalization

- [x] 1. 在 `RouteDecision` 增加 `resolved_path` 工作字段，并在 `adapters/wiki/router.py` 实现 `_path_matches_project` 与 `canonical_rel` 规范化链路 【static】
- [x] 2. 在 `adapters/wiki/gate.py` 的 `normalize_planned_document` 返回领域页规范路径，并在 `adapters/runners/prompts.py` 明确 `{project}` 填目录名而非 `project_id` 【static】
- [x] 3. 在 `tests/test_wiki_route_declaration.py` 补齐 `project_id`/唯一别名规范化（create/update）、未知/他项目/歧义别名拒绝边界及 P03→P04 端到端落盘回归测试 【test】
- [x] 4. 运行 `python scripts/verify_repo.py`（卫生扫描 + `openspec validate --all --strict` + 全量 `pytest`）全部通过 【test】
- [x] 5. 使用真实失败批次的 8 条 `domain_path_mismatch` 领域页样本做只读路由与归一化回放，确认全部命中真实目录与既有页 【real】
