# Tasks: fix-domain-inventory-exclude-index-pages

- [x] 1. 在 `plugins/wiki_schema/router.py` 的 `discover_domain_pages` 与 `discover_practice_projects` 中增加 `allowed_types` 过滤，并在 `plugins/wiki_schema/gate.py` 传入各领域允许的 `page_types`【test】
- [x] 2. 更新 `AGENTS.md` §3 阶段矩阵中 `P03_ROUTE_PLAN` 的「May read」补全 `existing domain page outlines`【static】
- [x] 3. 在 `tests/plugins/test_wiki_route_declaration.py` 补充非领域索引页过滤与 `update_target_type_mismatch` fail-closed 回归测试【test】
- [x] 4. 运行 `openspec validate --all --strict`、`python scripts/verify_repo.py` 与本地挂载 Wiki 只读 `routing_candidates()` 探针验证【real】
