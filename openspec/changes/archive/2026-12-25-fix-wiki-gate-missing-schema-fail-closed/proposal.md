# Change: Wiki 门禁在 root 或 schema 契约缺失 / 不可读时失败关闭

## Why

1. **现象**：2026-12-25 的真实日批运行时，配置为 `knowledge_sink.type: local_markdown_wiki` 且 `wiki_gate_enabled: true` 的知识库根目录下，挂载 Wiki 工作树已被外部移除（目录为空、`.wiki-schema.md` 不存在）。`WikiGate.applicable` 返回 `False`，P03 的 `_route_and_plan_wiki_writes` 直接原样放回计划项，P04 的 `validate_p04_knowledge_scope` 与 `_execute_p04_knowledge_write` 同样跳过复核；批次最终落盘了 7 篇未经任何 Wiki 门禁 / 写后校验的草稿，节点却显示 PASS。
2. **影响**：配置者明确要求门禁，却在契约缺失时得到「门禁不适用」的静默降级——批次报告写入成功、全部校验通过，实际绕过了路由、写前校验与写后 D2 后检，违反仓库既有的「门禁不得输出虚假绿灯」先例。
3. **根因**：`wiki_gate_enabled` 与 `type == local_markdown_wiki` 是配置层的强约束，但 `WikiGate.applicable` 把它和「磁盘上此刻有没有 `.wiki-schema.md`」混成一个布尔值；流水线只根据 `applicable` 决定是否过门禁，没有在任何写入前检查门禁前置条件，也没有把缺失 / 不可读的契约作为失败原因。
4. **边界**：`wiki_gate_enabled: false` 或非 `local_markdown_wiki` 的既有行为（无 schema 时不适用）不受影响；root 与 schema 正常时行为不变。

## What Changes

- **门禁契约前置条件显式失败**（`backend/ai_flywheel/plugins/wiki_schema/gate.py`）：
  - 新增 `WikiGate.contract_required`（`wiki_gate_enabled` 为真且 `knowledge_sink.type == local_markdown_wiki`）；
  - 新增 `check_contract_present()`：必需时校验 root 目录存在、root 下 `.wiki-schema.md` 存在，否则抛出带稳定 `reason_code` 的 `WikiGateContractError`（`WIKI_GATE_ROOT_MISSING` / `WIKI_GATE_SCHEMA_MISSING`）；
  - 新增 `check_contract_ready()`：在存在性之上加载并校验契约，`WikiGateError` / `YAMLError` / `OSError` 包装为 `WIKI_GATE_SCHEMA_UNREADABLE`，不得当作「无门禁」放过。
- **流水线在写入前失败**：
  - P00 开始处调用 `check_contract_present()`，缺 root / schema 时不扫盘、不调模型、不准入会话，批次直接 FAILED；
  - P03 开始处调用 `check_contract_ready()`，契约在 P00 后被移除或加载失败时在规划前失败关闭；
  - P04 进入后、持久化候选与任何写入前调用 `check_contract_ready()`，覆盖「审批期间 schema 消失」的路径，且不产生任何知识文档写入。
- **错误码透出**：`_error_payload_with_telemetry` 在异常携带 `reason_code` 时把它写入节点载荷与 `run_failed` 审计事件；错误文案包含稳定原因码、缺失项（root 或 `.wiki-schema.md`）与根目录路径。失败走既有 fail-run 契约：下游节点 SKIPPED、准入会话回到 pending、独占锁释放。
- **doctor 巡检**（`backend/ai_flywheel/core/doctor.py`）：`knowledge_sink` 检查在 `type == local_markdown_wiki` 且 `wiki_gate_enabled` 为真、root 下无 `.wiki-schema.md` 时报 FAIL，便于提前发现；门禁关闭时保持原有「not applicable」表述。
- **回归测试**（`tests/plugins/test_wiki_gate_fail_closed.py`）：正常 schema 阳性对照写入、缺 schema、缺 root、schema 缺失机器块 / YAML 非法、审批后 schema 被移除、门禁关闭无 schema 仍可写，以及 doctor 检查。

## Capabilities

### Modified Capabilities
- `knowledge-write-gate`: 配置要求 Wiki 门禁时，root / `.wiki-schema.md` 缺失或契约不可读 MUST 在写入前显式失败；仅在门禁关闭或非挂载 Wiki 时保持「不适用」。

## Impact

- 后端：`backend/ai_flywheel/plugins/wiki_schema/gate.py`、`backend/ai_flywheel/plugins/wiki_schema/__init__.py`、`backend/ai_flywheel/core/pipeline/{constants,stage_pre_approval,stage_post_approval}.py`、`backend/ai_flywheel/core/doctor.py`。
- 测试：新增 `tests/plugins/test_wiki_gate_fail_closed.py`。
- 规范：`openspec/changes/fix-wiki-gate-missing-schema-fail-closed/specs/knowledge-write-gate/spec.md`（`MODIFIED` Schema 感知的写前门禁）。
- 不新增 HTTP 路由或 MCP 工具，不改 SQLite schema，不改配置键，不改前端与 `flywheel.yaml.example`。
