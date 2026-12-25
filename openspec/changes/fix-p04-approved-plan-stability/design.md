# Design: P04 批准快照稳定、T5b 规范化收敛与坏正文拦截

## 架构决策与取舍

### 1. P04 不得对已批准正文重新归一化
- **现状**：`stage_post_approval.py::_execute_p04_knowledge_write` 在审批后仍调用 `wiki_gate.normalize_planned_document`，并以其返回的路径与正文落盘。当前 `main` 上 #01 原稿因 `6980109` 被 P03 自动升格为合法 T5，P04 的再次调用恰好命中 `validate_document.ok` 短路，因此 5 条快照回归里有 1 条（跨日批准）在未修复时已通过；但一旦批准内容在 P04 时未通过短路（例如校验受日期或 Wiki 合同变化影响），再次归一化会按当天日期重写路径、`record_id`、`event_date` 与正文，违反批准快照稳定性。
- **采用**：P04 只做路由复核与索引范围比对：
  - 仍调用 `route_knowledge_doc(..., allow_renumber=False)`，路由已失效时按既有契约记 `SKIPPED_UNROUTED_PROJECT` / `UPDATE_NO_NEW_CONTENT` 并跳过；
  - 路由成立时直接写 `item.relative_path` 与 `item.content_preview`（批准快照），`decision.incremental` 时仍带 `merge_increment`；
  - 不再 import/调用归一化入口改写路径或正文。
- **备选**：保留 P04 再次调用，仅依赖 `validate_document` 短路保证不变。拒绝：短路只在当前校验通过时成立，且代码本身仍会改写在边界下不可控；规范无法据此写出「P04 不得改写批准快照」的强约束。

### 2. T5b 先做 20 行预算内收敛，仍超限才自动升格
- **现状**：#01 原稿正文 11 行，含 `## 已核实的旧内容`、`## 边界` 两个 H3 小标题。旧 T5b 渲染把它们提升为 `###` 标题行并加空行，扩成 22 行，触发 `BODY_TOO_LONG`；`6980109` 的自动升格把这类草稿整体变成 T5 重卡，虽能落盘，却把本可容纳的短轻记卡错误升格并丢掉轻记卡定位。
- **采用**：新增 `_render_lite_blocks`，T5b 各段只保留块内容、去掉原稿 H3 标题行并压缩空行；对 #01 原稿实测渲染为 18 行，保持 `project-practice-lite`。`normalize_planned_document` 仍按 `validator._body_lines` 统计渲染结果，超过 20 行才走 `6980109` 的自动升格为 T5 v5。这样 #01 保持轻记卡，26 行类型草稿仍自动升格，两条既有边界语义同时成立。
- **备选**：照搬快照中的「永不升格、只收敛」或保留「一律超行就升格」。前者会回退 `6980109` 已合入的 `feat-smart-approval-split-and-t5b-precheck` 能力与测试；后者让 #01 这类 11 行原稿以 T5 落盘并带两个 H3 小标题。均不采用。
- **测试同步**：`test_t5b_auto_promote.py` 中「26 行」示例草稿含 `## 避坑红线`，旧 T5b 渲染会把它提升为 `### 避坑红线`（2 行）；紧凑渲染后为 24 行，仍超过 20 行并自动升格，边界断言由 26 改为 24，测试意图（超 20 行升格）不变。

### 3. 来源不重复追加
- 原稿 `## 来源` 已写出会话来源时，T5b 与 T5 的渲染都会再追加一次 `- \`ai-flywheel session: ...\``，导致来源重复、且重复来源会改变卡片字节与行数。采用按渲染文本判断 `missing_sources`，只追加草稿未写出的来源；同一逻辑用于 `_practice_lite_body` 与 `_practice_card_body`。

### 4. 归一化入口自身校验返回结果
- **采用**：`WikiGate.normalize_planned_document` 在 `t5_adapter.normalize_planned_document` 返回后调用 `self.validate_document(new_rel, new_content)`；不通过则返回 `None`。P03 在 `adapted is None` 分支把该项记入 `unrouted_docs`（`reason_code = decision.reason_code or "landing_failed"`），不再交给审批。
- **与 P03 预检的关系**：`feat-smart-approval-split-and-t5b-precheck` 在 P03 归一化后已有的静态 `validate_document` 预检保留，用于兜住非归一化路径产物（如领域页/事故卡创建、或自定义门禁返回的无效内容），仍记 `pre_write_validation_failed`。入口校验负责「归一化结果本身无效」，P03 预检负责第二道拦截；两者都失败关闭。
- **测试注入点适配**：快照里两条坏正文测试把 `_CARD_BODY_MAPPERS["project-practice-lite"]` 换成超长输出；在当前 `main` 上超长输出会先被自动升格替换成合法 T5，测试不再命中「归一化结果仍不合规」。回归改为同时替换升格后的 T5 渲染器，使其真正产出无效正文，从而验证入口校验与 P03 `unrouted_docs`。

### 5. 验证方式与证据等级
- 自动化回归：原样移植 5 条快照回归到 `tests/plugins/test_wiki_route_declaration.py`，先在当前 `main` 上跑出基线（4 failed / 1 passed），再在修复后跑绿；另加 1 条「P04 不调用归一化」回归。
- 回归范围：`tests/plugins/test_t5b_auto_promote.py`、`tests/plugins/test_wiki_route_declaration.py`、`tests/test_smart_approval_split.py`、`tests/test_approval_channel_abstraction.py`、`tests/test_arch_invariants.py`，以及全量 `verify_repo.py --frontend`。
- **real 级证据说明**：本任务约束不触碰现役 `flywheel.yaml`、`data/`、Wiki 与数据库，也未重启服务或触发真实批次，因此本次没有新的 real 级批次回放；快照中的 2026-12-15 沙箱整批回放作为历史参考保留，不计入当前代码的验收证据。当前证据为 `test`（pytest）与 `static`（代码/规范核对）。