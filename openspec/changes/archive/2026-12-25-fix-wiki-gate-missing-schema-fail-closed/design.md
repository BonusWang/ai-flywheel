# Design: Wiki 门禁在 root 或 schema 契约缺失 / 不可读时失败关闭

## 架构决策与取舍

### 1. 保留 `applicable`，另设显式前置条件检查，而不是让 `applicable` 抛异常

- **现状**：`WikiGate.applicable` 被十余处调用点当作「门禁是否参与」的只读布尔：写前校验、索引规划、路由、P04 范围复核、P04 批后检开关、敏感页判定等。它返回 `bool(wiki_gate_enabled) and schema_path.is_file()`，在 schema 缺失时必然为假。
- **采用**：新增 `contract_required`、`check_contract_present()`、`check_contract_ready()` 三个显式入口，在流水线 P00 / P03 / P04 入口调用；`applicable` 语义保持不变，供正常路径与既有单元测试继续使用。错误用 `WikiGateContractError(WikiGateError)` 携带稳定 `reason_code`。
- **备选**：让 `applicable` 在必需但缺失时抛异常。拒绝：属性在大量布尔表达式里被读取，异常会在意料之外的位置（例如 `is_sensitive_page`）抛出，且难以区分「门禁不适用」与「门禁必需但损坏」两种状态；显式检查点更容易审计与测试。

### 2. 检查点放在 P00 / P03 / P04 三个位置

- **P00 `check_contract_present()`**：只检查 root 目录与 `.wiki-schema.md` 文件存在。目的：缺目录 / 缺文件时在扫盘、准入与任何模型调用之前失败，真实批次不必先浪费 P02 模型调用。公开面文件存在但内容损坏时留到 P03，保持既有 `test_run_fails_at_p03_when_the_deposit_routing_cannot_be_read` 的契约（损坏契约在 P03 报错）。
- **P03 `check_contract_ready()`**：在 `_prepare_p03_routing_context` 之前完整加载契约（含机器块、版本与 deposit routing 校验）。契约在 P00 后被删除或损坏，或内容不可读时，在规划任何路由之前失败关闭，且错误信息保留底层原因（如 `deposit_routing`）。
- **P04 `check_contract_ready()`**：在 `run_p04_write_verify` 进入后、`_filter_p04_approved_and_candidates` 与任何知识文档写入之前再检查一次。覆盖「P03 通过、审批挂起期间 root 或 schema 被外部移除，再批准恢复」的场景。失败发生在持久化审查候选之前，不产生任何写入副作用。
- **备选**：只检查一处（P03 或 P04）。拒绝：只查 P03 会在审批挂起期间失效时漏过；只查 P04 会先浪费 P02/P03 的模型调用，且与既有 P03 失败契约测试冲突。

### 3. 损坏契约的错误路径

- `validate_document` 已把 `schema_loader()` 的 `OSError` / `WikiGateError` / `YAMLError` 报为 `SCHEMA_UNREADABLE` 错误（写盘前拒绝写入）。
- `evaluate_route` / `normalize_planned_document` 在契约读取失败时按既有测试约定「原样透传，让写前校验报告损坏契约」。本轮不改变这两处低层行为：流水线入口的 `check_contract_ready()` 会在它们之前失败关闭，写时 `validate_document` 仍作为最后一道拦截；既有 `test_unreadable_contract_is_reported_not_treated_as_nothing_routable` 与 `test_a_deposit_routing_that_cannot_be_honoured_is_a_broken_contract` 的断言因此保持不变。
- `check_contract_ready()` 捕获 `(OSError, WikiGateError, yaml.YAMLError)` 并统一包装为 `WIKI_GATE_SCHEMA_UNREADABLE`，消息包含底层异常文本，不吞掉原因。

### 4. 错误码随失败载荷透出

- `_error_payload_with_telemetry` 原本只读取异常的 `summary` / `telemetry`。扩展为：异常若带非空字符串 `reason_code`，写入载荷 `reason_code`；再附加既有模型调用诊断。
- 该载荷经 `fail_run(..., extra_payload=...)` 同时进入失败节点 `payload` 与 `run_failed` 审计事件；`node.error` / `run.error` 也因 `WikiGateContractError` 的消息前缀带有原因码，便于门户与日志定位。fail-run 契约（下游 SKIPPED、会话回到 pending、锁释放）沿用现有路径，未改动。

### 5. 范围只限必需门禁的配置

- `contract_required` 严格限定 `wiki_gate_enabled=True and type == "local_markdown_wiki"`。默认配置是 `builtin_kb`（`wiki_gate_enabled` 默认真），其 root 没有 `.wiki-schema.md` 依然不适用，既有测试与生产用法不变。
- `wiki_gate_enabled=False` 时所有检查均为空操作，缺 schema 仍按原有行为写入。

### 6. doctor 检查

- `_check_knowledge_sink` 在 root 存在但无 `.wiki-schema.md` 时，若 `type == local_markdown_wiki` 且 `wiki_gate_enabled` 为真则追加 FAIL 项并说明批次会失败关闭；否则保留原有「not applicable」文案。doctor 不导入 `plugins.wiki_schema`（保持 `test_arch_invariants` 的 doctor 导入白名单），只做文件存在性判断。

### 7. 验证方式与证据等级

- 自动化回归：新增 `tests/plugins/test_wiki_gate_fail_closed.py` 覆盖 8 个用例（含正常 schema 阳性对照、缺 schema、缺 root、缺失机器块与 YAML 非法、审批后 schema 移除、门禁关闭、doctor FAIL/PASS）。阳性对照证明同一份测试夹具在 schema 正常时会真实写入文档，门禁拦截不是空跑。
- 回归范围：`tests/plugins`、`tests/test_p03_plan_contract.py`、`tests/test_onboarding_cli.py`、`tests/test_arch_invariants.py`、`tests/test_pipeline_git_commit.py`、`tests/test_smart_approval_split.py`、`tests/test_runtime_config_and_time.py`、`tests/test_wiki_controlplane_fixes.py`、`tests/test_bootstrap_and_windows_contracts.py`、`tests/test_flywheel_evolution_and_dream.py`、`tests/test_governance_hygiene_and_core_card.py`，以及全量 `scripts/verify_repo.py` 与 `openspec validate --all --strict`。
- **real 级证据说明**：本轮约束不触碰现役 `flywheel.yaml`、`data/`、挂载 Wiki 与数据库，不重启服务、不触发真实批次、不调用审批接口，因此没有新增 real 级批次回放。真实事故（2026-12-25 日批）作为问题背景引用；本轮验收证据为 `test`（pytest / openspec / repo gate）与 `static`（代码与规范核对）。
