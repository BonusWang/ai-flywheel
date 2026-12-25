# Tasks: fix-wiki-gate-missing-schema-fail-closed

- [x] 1. 在 `WikiGate` 增加 `contract_required`、`check_contract_present()`、`check_contract_ready()` 与带稳定 `reason_code` 的 `WikiGateContractError`（`WIKI_GATE_ROOT_MISSING` / `WIKI_GATE_SCHEMA_MISSING` / `WIKI_GATE_SCHEMA_UNREADABLE`），并在 P00 / P03 / P04 入口调用【test】
  - 证据：`tests/plugins/test_wiki_gate_fail_closed.py` 的缺 schema、缺 root、schema 不可读、审批后 schema 移除用例；evidence.md §2、§3
- [x] 2. `_error_payload_with_telemetry` 透出异常的 `reason_code` 到失败节点载荷与 `run_failed` 审计事件【test】
  - 证据：缺 schema / 缺 root / schema 不可读用例断言 `run_failed` 载荷 `reason_code`；evidence.md §2、§4
- [x] 3. `core/doctor.py` 的 `knowledge_sink` 检查在挂载 Wiki 启用门禁但缺 `.wiki-schema.md` 时报 FAIL，门禁关闭时保持原状【test】
  - 证据：`test_doctor_fails_a_mounted_wiki_without_schema_when_the_gate_is_enabled`；evidence.md §4
- [x] 4. 新增 `tests/plugins/test_wiki_gate_fail_closed.py`：正常 schema 阳性对照写入、缺 schema、缺 root、schema 缺失机器块 / YAML 非法、审批后 schema 移除、门禁关闭无 schema 仍可写、doctor FAIL/PASS【test】
  - 证据：`8 passed in 2.60s`；evidence.md §4
- [x] 5. 运行全量相关套件、`openspec validate --all --strict` 与 `python scripts/verify_repo.py`，并记录真实数字与证据等级【test】
  - 结果：定向套件 `603 passed, 1 failed`（插件套件清单未登记新文件）→ 登记后 `tests/test_arch_invariants.py` `52 passed`，最终复跑新文件 + 架构不变量 `60 passed in 14.56s`；`openspec validate --all --strict` `20 passed, 0 failed`；`scripts/verify_repo.py` guardrails/hygiene/openspec/pytest 全 PASS，`1782 passed in 349.95s`；evidence.md §4–§6
