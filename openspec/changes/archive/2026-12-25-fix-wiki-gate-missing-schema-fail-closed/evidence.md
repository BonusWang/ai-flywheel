# 验证证据：fix-wiki-gate-missing-schema-fail-closed

> 本轮证据分级：**test**（自动测试 / openspec / 仓库门禁）与 **static**（代码与规范核对）。
> 本轮约束：不触碰现役配置、`data/`、本地数据库与挂载 Wiki，不重启服务、不触发真实批次、不调用审批接口，因此没有新增 real 级批次证据。2026-12-25 的真实日批事故仅作为问题背景引用。

## 1. 修复前问题路径（static）

| 文件 | 位置 | 问题 |
|---|---|---|
| `backend/ai_flywheel/plugins/wiki_schema/gate.py` | `WikiGate.applicable`（L102–103） | `wiki_gate_enabled` 为真但 `.wiki-schema.md` 不存在时返回 `False`，门禁被当作「不适用」 |
| `backend/ai_flywheel/core/pipeline/stage_pre_approval.py` | `_route_and_plan_wiki_writes`（原 L909） | `applicable` 为假时原样放回 planned writes：无路由、无写前校验、无 `planned_doc_routed` |
| `backend/ai_flywheel/core/pipeline/stage_post_approval.py` | `validate_p04_knowledge_scope`（原 L170）、`_execute_p04_knowledge_write`（原 L722） | 同样跳过范围复核与 `sync_practice_index`；`write_document_verified` 因门禁不适用直接落盘 |

## 2. 修复后行为与代码位置（static）

| 文件 | 位置 | 变更 |
|---|---|---|
| `backend/ai_flywheel/plugins/wiki_schema/gate.py` | L58–73、L106–141 | 新增稳定原因码 `WIKI_GATE_ROOT_MISSING` / `WIKI_GATE_SCHEMA_MISSING` / `WIKI_GATE_SCHEMA_UNREADABLE`、`WikiGateContractError(WikiGateError)`；新增 `contract_required`（`wiki_gate_enabled` 且 `type == local_markdown_wiki`）、`check_contract_present()`、`check_contract_ready()`（加载失败捕获 `OSError` / `WikiGateError` / `YAMLError` 并包装原因码，不吞底层原因） |
| `backend/ai_flywheel/plugins/wiki_schema/__init__.py` | L35–41、L164–180 | 导出新异常与原因码 |
| `backend/ai_flywheel/core/pipeline/stage_pre_approval.py` | P00 L190、P03 L1423 | P00 入口检查 root 与 schema 存在性（失败于扫盘 / 模型调用前）；P03 入口完整加载契约（覆盖 P00 后契约被移除或损坏） |
| `backend/ai_flywheel/core/pipeline/stage_post_approval.py` | P04 L1226 | P04 进入后、持久化候选与任何写入前再次完整检查（覆盖审批挂起期间 schema 消失） |
| `backend/ai_flywheel/core/pipeline/constants.py` | L82–101 | `_error_payload_with_telemetry` 透出异常 `reason_code` 到失败节点载荷与 `run_failed` 审计事件 |
| `backend/ai_flywheel/core/doctor.py` | L153–162 | `knowledge_sink` 检查在 `local_markdown_wiki` + `wiki_gate_enabled` 且 root 缺 `.wiki-schema.md` 时报 FAIL；门禁关闭时保持「not applicable」 |
| `tests/plugins/test_wiki_gate_fail_closed.py` | 新文件 | 8 条用例：正常 schema 阳性对照写入、缺 schema、缺 root、缺机器块、YAML 非法、审批后 schema 移除、门禁关闭无 schema 仍可写、doctor FAIL/PASS |
| `tests/test_arch_invariants.py` | L1245–1252 | 插件套件清单加入 `test_wiki_gate_fail_closed.py`（新插件测试文件的登记断言，非行为断言） |

错误文案示例（节选）：

- `WIKI_GATE_ROOT_MISSING: wiki gate is enabled but the Wiki root directory does not exist: <root>`
- `WIKI_GATE_SCHEMA_MISSING: wiki gate is enabled but the Wiki schema .wiki-schema.md is missing under <root>`
- `WIKI_GATE_SCHEMA_UNREADABLE: wiki gate is enabled but the Wiki schema under <root> cannot be loaded: <底层原因>`

失败走既有 fail-run 契约：失败节点 `FAILED`，其余下游节点 `SKIPPED`，准入会话回到 `pending`，独占锁释放；`run_failed` 审计载荷包含 `reason_code`。

## 3. 既有测试依赖「缺 schema 静默跳过」的处理

- 未发现任何现有测试依赖「`local_markdown_wiki` + `wiki_gate_enabled=true` 且缺 schema 时批次静默通过」。
- 低层 API 测试 `test_unreadable_contract_is_reported_not_treated_as_nothing_routable` 与 `test_a_deposit_routing_that_cannot_be_honoured_is_a_broken_contract` 依赖 `evaluate_route` / `normalize_planned_document` 在契约损坏时原样透传、由写前校验报告 `SCHEMA_UNREADABLE`；本轮保留该低层行为（流水线入口检查会在其之前失败关闭，写时 `validate_document` 仍是最后防线），未修改这些断言。
- 唯一修改的既有测试断言是 `tests/test_arch_invariants.py` 中插件套件文件名清单：新增了插件测试文件，清单登记必须同步；与门禁行为无关。

## 4. 自动测试（test）

| 范围 | 结果 |
|---|---|
| 新增 `tests/plugins/test_wiki_gate_fail_closed.py` | `8 passed in 2.60s`（含 1 条正常 schema 阳性对照写入、1 条门禁关闭仍可写） |
| 定向既有套件（plugins、P03 契约、onboarding/doctor、arch、pipeline git commit、smart approval split、runtime config、controlplane、windows 契约、dream、governance）：修复前 | `603 passed, 1 failed in 173.24s`；唯一失败为 `test_arch_invariants.py::test_the_gate_runs_the_plugin_suites_unless_core_only_is_asked_for`（插件套件文件名清单未登记新文件） |
| 登记新插件套件后复跑 `tests/test_arch_invariants.py` | `52 passed in 13.98s` |
| 最终代码复跑 `tests/plugins/test_wiki_gate_fail_closed.py` + `tests/test_arch_invariants.py` | `60 passed in 14.56s` |
| 全量 pytest（门禁内） | `1782 passed in 349.95s (0:05:49)` |

## 5. OpenSpec 校验与归档演练（test / temp copy）

- `openspec validate --all --strict`：`20 passed, 0 failed (20 items)`（含 `change/fix-wiki-gate-missing-schema-fail-closed`）。
- 在仓库外临时副本执行 `openspec archive fix-wiki-gate-missing-schema-fail-closed --yes` 演练（**仓库内未归档**）：
  - `knowledge-write-gate`：`~ 1 modified`，场景计数 85 → 90；
  - MODIFIED 保留原「Schema 感知的写前门禁」全部 6 个场景（核心文件拒写 / 缺少页面类型 / 经验卡放置不合规 / 无 Schema 的知识库 / T5 新版 v5 与存量 v4 均通过校验而混用被拒 / T5b 轻记卡校验通过），新增 5 个场景（缺 schema、缺 root、schema 不可读、审批期间 schema 消失、doctor 巡检），无重复场景；
  - 临时副本已清理。

## 6. 仓库门禁（test）

`python scripts/verify_repo.py`（未加 `--frontend`，未改前端）：

```
[PASS] guardrails: 132 positive control(s) / root guard(s) held
       repo-hygiene: 24/24 ok
       arch-structure: 25/25 ok
       wiki-validator: 52/52 ok
       wiki-postflight: 6/6 ok
       wiki-checker: 16/16 ok
       root-guard: 9/9 ok
[PASS] hygiene: 615 file(s) clean (scanned: 615 | hits: 0)
[PASS] openspec: scanned: 20 | hits: 0
[PASS] pytest: 1782 passed in 349.95s (0:05:49)
OK: 4 check(s) passed.
```

## 7. 残余风险与未验证项

- **real 级证据**：未在真实 `serve` 与现役配置上复现「挂载 Wiki 被外部移除」的批次；当前结论为 test + static 级。
- `evaluate_route` / `normalize_planned_document` 在契约损坏时的低层透传行为保持不变；若契约在 P03 入口检查完成后、同一阶段内瞬时损坏，P03 可能产出透传计划，但 P04 入口检查与写前 `validate_document` 仍会失败关闭，不会落盘。
- `type` 值大小写或未知类型由配置层既有校验约束；`contract_required` 按配置原值精确比较 `local_markdown_wiki`。

## 8. 负责人复核与归档（2026-12-25）

- 复核：PR #7 代码 diff（gate.py 新增 contract_required / check_contract_present / check_contract_ready 与三个稳定原因码；P00 存在性检查、P03/P04 完整加载检查；`_error_payload_with_telemetry` 透出 reason_code；doctor FAIL；8 条测试含正常 schema 阳性对照与门禁关闭对照；既有断言仅 `tests/test_arch_invariants.py` 插件套件清单登记新文件）。负责人本地复跑 `tests/plugins/test_wiki_gate_fail_closed.py`：8 passed。
- 合入：PR #7 squash 合入 main（f687bf8，父 fc92331）。
- 归档：`openspec archive fix-wiki-gate-missing-schema-fail-closed --yes` → `openspec/changes/archive/2026-12-25-fix-wiki-gate-missing-schema-fail-closed/`；主规格 `knowledge-write-gate` 更新 1 条 requirement（原 6 场景保留 + 新增 5 场景：缺 schema / 缺 root / schema 不可读 / 审批期间 schema 消失 / doctor 巡检），`openspec validate --all --strict` 19 passed, 0 failed。
- 合并后全量门禁（main 84a1062，负责人复跑）：guardrails PASS（132 positive controls）、hygiene PASS（616 files clean）、openspec PASS（19）、pytest `1782 passed in 341.16s`，`OK: 4 check(s) passed.`【test】
- 运行期生效【real，只读核验】：`.venv/Scripts/flywheel.exe` 为 editable 安装，20:37:08 重启本机 serve 载入 main 代码；重启后 `/health`：`status=ok, version=1.1.0, lock=null, started_at=2026-12-25T20:37:08.212260+08:00`；`flywheel.exe --base-dir E:\github\ai-flywheel doctor --json`：`ok=true`，7 PASS / 0 WARN / 0 FAIL，`knowledge_sink PASS | type=local_markdown_wiki root=<wiki 工作树> | root exists | .wiki-schema.md found; the schema write gate applies`；`/api/site/knowledge` root 仍指向 wiki 工作树、total=944。未在现役配置上触发「root/schema 缺失」的真实批次（避免影响在跑的日批链路）；失败关闭路径的 real 级证据仍待在隔离沙箱补做（属后续项）。
