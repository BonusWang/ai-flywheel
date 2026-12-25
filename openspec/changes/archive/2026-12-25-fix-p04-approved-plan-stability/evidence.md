# 验证证据：fix-p04-approved-plan-stability

> 本轮证据分级：**test**（自动测试）/ **static**（代码与规范阅读）；**real** 仅引用负责人提供的本地快照在更早代码上的历史测量（见 §1），本轮未重跑真实批次或沙箱回放。
> 本轮约束：不触碰 `data/`、本地数据库、挂载 Wiki、`flywheel.yaml`，不重启 `serve`、不触发批次，因此没有新增真实运行证据。

## 1. 历史真实证据（仅作背景，非本轮代码上的重测）

负责人提供的本地快照（2026-12-15）记录过一次隔离沙箱整批回放（real）：以 #01 录下的 P02/P03 模型回复回放 P00–P07，批准日比计划日晚一天；基线代码在同一份回复上 `FAILED`（`not in the approved write scope`），该快照的修复后代码 `PASS` 并按批准快照写入、索引与回滚均符合预期。

这些数据产生于更早的快照分支；当前 `main` 已另行合入 T5b 自动升格（`6980109`）与 P03 静态预检（`3e94fbf`），代码路径已变化。本轮未重复执行该回放，**不得**把上述 real 结果当作本轮代码的验收依据。当前结论只依据 §2–§7 的测试与静态证据，残余风险见 §8。

## 2. 基线调查：移植 5 条回归到当前 `main`（修复前）

将快照中 P04 稳定性相关的 5 条回归移植到 `tests/plugins/test_wiki_route_declaration.py`（不含主管服务身份特性），在未改业务代码的当前 `main` 上运行：

| 测试 | 修复前结果 | 真实场景与原因 |
|---|---|---|
| `test_t5b_normalization_of_a_draft_with_subheadings_is_valid_and_idempotent` | FAIL | #01 原稿（11 行、带两个 H3 小标题）被 `6980109` 的自动升格路径渲染成 30 行 `project-practice-note`，而非 ≤20 行的 T5b；期望 `<=20` 行断言失败 |
| `test_t5b_normalization_does_not_duplicate_a_source_the_draft_already_states` | FAIL | 草稿 `来源` 段已写的会话行被再次追加，`body.count(...) == 2`（期望 1）；T5 与 T5b 来源段均有此问题 |
| `test_normalize_planned_document_returns_none_when_the_normalized_page_is_still_invalid` | FAIL | 被注入的坏正文经 T5b 自动升格为合规 T5 v5，入口返回非 `None`；`WikiGate.normalize_planned_document` 本身不校验规范化结果 |
| `test_p03_reports_an_unlandable_document_as_unrouted_instead_of_approving_it` | FAIL | 同上，坏正文被自动升格为合规 T5，P03 的 `unrouted_docs` 为空（期望 1 条 `landing_failed`） |
| `test_p04_writes_the_approved_t5b_snapshot_after_the_date_rolls_over` | PASS | 仅因升格后的 T5 合规，P04 再次调用 `normalize_planned_document` 时命中 `validate_document(rel, content).ok` 短路原样返回，未暴露跨日路径漂移；P04 仍在审批后调用归一化入口 |

结果：`4 failed, 1 passed, 168 deselected`。

**覆盖判定（部分覆盖）**：`6980109` 覆盖了「T5b 超 20 行导致 `BODY_TOO_LONG`」的抛错路径，`3e94fbf` 的 P03 只读预检覆盖了「坏正文进入审批」的非增量分支；但两者都没有消除 P04 审批后再次归一化，也没有解决 T5b 渲染把原稿 H3 提升为标题行、来源重复追加、归一化入口返回前不校验这三处缺陷。#01 原稿在当前代码上原本会稳定升格为 T5（不再失败于 `BODY_TOO_LONG`），属于行为已变但契约仍漂移。

## 3. 修复后行为与代码位置（static）

| 文件 | 位置 | 变更 |
|---|---|---|
| `backend/ai_flywheel/core/pipeline/stage_post_approval.py` | `PostApprovalStageRunner._execute_p04_knowledge_write`（约 L720–751） | 删除 P04 对 `wiki_gate.normalize_planned_document` 的调用；保留 `route_knowledge_doc(..., allow_renumber=False)` 复核、`not decision.routed` 跳过记录、`merge_increment` 增量标记与既有索引副作用范围比对。写入固定为批准快照的 `item.relative_path` / `item.content_preview` |
| `backend/ai_flywheel/plugins/wiki_schema/gate.py` | `WikiGate.normalize_planned_document`（L432–452） | 捕获 `normalize_planned_document` 返回值；返回 `None` 当结果为 `None` 或 `validate_document(new_rel, new_content)` 不通过，避免把不合规正文交给 P03 批准快照 |
| `backend/ai_flywheel/plugins/wiki_schema/t5_adapter.py` | `_render_lite_blocks`（L233–247）、`_practice_card_body` 证据段（L294–298）、`_practice_lite_body`（L308–324） | T5b 渲染不再把原稿 H3 小标题提升为标题行（要点按原顺序、块间一个空行）；T5 与 T5b 来源段不重复追加草稿已写出的来源；保留 `6980109` 的「紧凑渲染后仍超 `T5B_MAX_BODY_LINES` 则自动升格为 T5」行为 |
| `tests/plugins/test_wiki_route_declaration.py` | L4393–4605 | 6 条回归：T5b 小标题规范化合规且幂等、来源不重复、入口拒绝仍不合规结果、P03 记 `unrouted`、跨日批准按快照写入、P04 不调用归一化（在审批前 monkeypatch 入口为抛 `AssertionError`） |
| `tests/plugins/test_t5b_auto_promote.py` | L1–7、L268 | 紧凑化后 26 行样例渲染为 24 行（仍 >20，自动升格 T5 行为保留）；同步边界断言 26→24 |

说明：#01 原稿在当前修复后渲染为 ≤20 行的合规 T5b（只去掉两行 H3 小标题，结论句与 5 个要点按原顺序保留，二次规范化逐字节相同）；超过 20 行的 T5b 仍按现行规则自动升格为 T5 v5，而不是回退到失败。

## 4. 自动测试（test）

| 范围 | 结果 |
|---|---|
| 针对性运行 5 条移植回归（修复前，基线调查） | `4 failed, 1 passed, 168 deselected` |
| 针对性运行 6 条回归（修复后） | `6 passed, 168 deselected` |
| 定向套件：`tests/plugins/test_t5b_auto_promote.py`、`tests/plugins/test_wiki_route_declaration.py`、`tests/test_smart_approval_split.py`、`tests/test_approval_channel_abstraction.py`、`tests/test_arch_invariants.py` | `250 passed in 83.08s` |
| 全量 pytest（门禁内） | `1563 passed in 380.46s`（最终门禁结果） |

## 5. OpenSpec 校验与归档演练（test / real-on-temp）

- `openspec validate --all --strict`：19 个条目全部通过（最终结果见 §6）。
- 仓库外临时目录执行 `openspec archive fix-p04-approved-plan-stability --yes` 演练（**仓库内未归档**）：
  - `knowledge-write-gate`：`~ 2 modified`，场景计数 75 → 79；
  - `workflow-orchestration`：`+ 1 added`，场景计数 92 → 94；
  - 两个 `MODIFIED` 需求的 4 个原场景（`T5 实战卡完整保留代码块与表格且不合成占位废话`、`单点事实与命令可路由为 T5b 轻记卡`、`四反引号代码块内嵌三反引号与标题不被错误切段`、`无避坑红线草稿省略该节并通过写前校验`）在归档后的基线中仍存在（grep 计数 4），无重复场景；
  - 新场景：`规范化结果仍不合规时拒绝返回`、`超过 20 行的 T5b 草稿在归一化阶段自动升格为 T5 重卡`、`带 H3 小标题的 T5b 原稿规范化后合规且幂等`、`T5b 来源只保留一次`，以及 `workflow-orchestration` 新增需求下的 2 个场景（`跨日审批后写入仍使用批准日期`、`已批准的常规 T5b 卡片不被重写`）。
- 同步修正活动变更 `feat-smart-approval-split-and-t5b-precheck/specs/knowledge-write-gate/spec.md` 第 14 行的过期表述（「并在 P04 写入前再次调用」→ P04 只复核、MUST NOT 再次调用）。该文件属于另一在途变更，属本轮越界但必要的对账编辑，已在交付报告说明。

## 6. 仓库门禁（test）

从 worktree 根运行 `PYTHONPATH=<worktree>/backend python scripts/verify_repo.py --frontend`：

| 检查 | 结果 |
|---|---|
| hygiene | PASS，574 个文件干净 |
| openspec（`validate --all --strict`） | PASS（19 passed, 0 failed） |
| pytest 全量 | `1563 passed in 380.46s (0:06:20)` |
| frontend（`npm run build`） | PASS（the frontend built） |

门禁退出码 0，`OK: 4 check(s) passed.`

前端依赖：worktree 初始无 `frontend/node_modules`，执行 `npm ci --no-audit --no-fund` 后构建通过；`node_modules/` 与 `dist/` 为忽略产物。

## 7. 规范对齐（static）

- `openspec/changes/fix-p04-approved-plan-stability/specs/knowledge-write-gate/spec.md`：`MODIFIED`「通用计划文档归一化为 T5 经验卡」与「经验卡正文保真映射」；明确 P04 仅复核路由与索引范围、MUST NOT 再次调用入口改写批准路径/日期/正文；新增 T5b 超 20 行自动升格与入口返回前校验要求。
- `openspec/changes/fix-p04-approved-plan-stability/specs/workflow-orchestration/spec.md`：`ADDED`「P04 使用已批准快照，不重新生成日期路径」。
- 基线 `openspec/specs/knowledge-write-gate/spec.md` 第 98 行仍写 P04 写入前再次调用，待本变更归档时由上述 `MODIFIED` 块替换。

## 8. 残余风险与未验证项

1. **无本轮真实运行**：受任务约束未跑真实批次或沙箱回放；本轮的 `real` 缺失只能由发版前/合并后的受控真实批次补足（跨日批准场景）。
2. **历史回放代码漂移**：2026-12-15 的沙箱回放基于更早快照；当前代码的 T5b 自动升格保留，因此 #01 原稿在当前代码上可能仍升格为 T5 v5（测试中紧凑渲染为 ≤20 行则保持 T5b；具体行数取决于原稿），需要真实或隔离回放复核实际落盘类型。
3. **自动升格与入口校验的交互**：两条坏正文回归通过 monkeypatch 渲染器同时覆盖升格前/升格后路径；真实缺陷若只发生在其他 mapper 分支，依赖 `validate_document` 兜底。
4. **`feat-smart-approval-split-and-t5b-precheck` 仍在途**：若该变更后续被大幅改写或归档顺序变化，需保持第 14 行与 `fix-p04-approved-plan-stability` 一致；两者同时归档时以 `fix-p04-approved-plan-stability` 的 `MODIFIED` 块为准并人工核对合并结果。
5. **门禁后续补充**：最终全量门禁数字、耗时与 openspec validate 最终输出记录在交付报告与 PR 描述中。
