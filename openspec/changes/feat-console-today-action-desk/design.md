## Context

- 首页旧实现由 `pages/HomePage.tsx` 单文件承担：`overview` 只在 `App.tsx` 里发出一次请求且没有错误分支、没有超时；页面按后端模块堆叠卡片（KPI 条、经验反馈折叠区、待拍板列表、运行脉搏条、最近运行摘要）。
- 现有接口：`/api/site/overview` 返回 `latest_run`、`workflow_lock`、`queue_summary`、`metrics` 等；`/api/site/automations` 返回调度器（`next_run_at`、`preview_next_run_at`、`cron_error`、`missed_today`、`human_schedule`）、策略（`runner_mode`、`effective_approval_mode`、`workflow_enabled`）、恢复线程（`stale_after_seconds`、`last_error`）与最近运行摘要；`/api/site/queue?status=dead_letter` 返回死信项。抽屉可复用既有 `/api/site/runs/{id}/events`、`/api/site/queue/{id}/events`、`/api/site/outcomes`、`/api/site/runs/{id}/approve|reject`、`/api/site/queue/{id}/action`。
- `App.tsx` 需要 `overview` 给品牌名、版本、待审批/排队/待拍板角标；另一并行分支把四个页面改成路由级 `React.lazy`，两边都在 `App.tsx` 有改动，集成合并时保留双方意图（懒加载外壳 + 首页自有加载 store）。
- 运行中的批次没有独立「进行中」页签：后端恢复线程把「RUNNING 但无锁记录 / 无心跳 / 心跳超过 `stale_after_seconds`」视为失联运行（默认 300 秒，心跳每 15 秒续写）。

## Goals / Non-Goals

**Goals**
- 今日页只回答两个问题：系统是否健康，有没有需要我介入的事。
- 数据状态（加载中、就绪、暂无数据、加载失败）是一个判别联合值，任何失败都有可见后果，不展示陈旧数据。
- 待处理项由一个纯函数从现有载荷投影，类型/严重程度/默认动作集中在一张表里，排序只有一个比较器。
- 简单事项在抽屉里完成且状态改变前必须确认；复杂事项保留完整详情页入口。
- 三个维度（系统健康、工作项状态、数据加载状态）是独立值。

**Non-Goals**
- 不改后端写入路径、审批口径、调度作业、飞书卡片、Webhook 与 MCP。
- 不做移动端/窄屏布局；首页只面向桌面宽屏。
- 不在首页展示完整日志、完整回执列表或大图表。
- 不新增前端依赖（除任务指定的测试基础设施）；不修改 `vite.config.ts` 的测试配置。
- 不调整其他三个空间的内容与路由；治理线索、资产保鲜与核心索引卡仍在「规则与规矩」。

## Decisions

### D1：数据加载是单一判别联合 + 壳层持有 store

- **选择**：`deskTypes.ts` 定义 `HomeLoadState = loading | ready{data, loadedAt} | empty | failed{reason: 'error'|'timeout', message, failedAt}`；`homeLoad.ts` 提供 `fetchHomeData()`（`overview`、`automations`、死信队列三项 `Promise.all`）与 `loadHomeDataWithTimeout()`（`HOME_LOAD_TIMEOUT_MS = 10_000` 的 `Promise.race`）；`useHomeData(active)` 是壳层持有的 hook，返回 `{loadState, data, lastSuccessfulLoadAt, reload}`。`App.tsx` 用它替换旧的静默请求，`overview = home.data?.overview ?? null`；首页元素只接收 `home`、`onNavigate`、`onGlobalRefresh`。
- **取舍**：任一子请求失败都让整次加载失败（不展示半份数据）；就绪状态下再次刷新时保留当前数据直到新结果落定，失败时清空数据并保留 `lastSuccessfulLoadAt`；从失败/首次状态重试回到 `loading`。并发刷新合并为「一个在途 + 最多一个尾随」。导航离开再回到首页（激活边沿）触发一次刷新，首次挂载由壳层既有 `refreshAll` 发起，不重复请求。
- **备选**：多个布尔值（`loading`/`error`/`empty`）组合——可出现「加载中且失败」等非法状态，放弃；在 `App.tsx` 直接 `useEffect` + `try/catch`——超时与重试合并逻辑散落在壳层，放弃。

### D2：待处理项是纯投影（Option G1：只收引擎工作项）

- **选择**：`projectPendingItems(data, now)` 输出 `PendingItem[]`：待审批运行（`AWAITING_APPROVAL`）、失败运行（`FAILED`）、失联的进行中运行（`RUNNING` 且心跳失联，映射为 `blocked`）、死信队列项（`retryable`）。旧首页的治理维护项（高优错题、开放分歧、手工复盘组、过期卡）**不进入**待处理列表，它们已在「规则与规矩」的「待拍板」「资产保鲜」页签带角标呈现。
- **理由**：待处理列表回答「有什么在等我让引擎继续或修好」；治理项是另一类节奏（审阅规则与知识），混入后列表长度与排序语义都失真。运行中且存活的批次只进运行脉搏，不进列表（待审批优先于运行中）。
- **`blocked` 的诚实来源**：投影镜像后端 `list_stale_running_runs` 的判定（无锁记录、锁属于其他运行、心跳为空或心跳早于 `now - stale_after_seconds`）。判定使用浏览器当前时间，与服务器时钟偏差超过约 4 分钟（默认阈值 300 秒减心跳 15 秒）可能误判；无法解析的心跳按「未失联」保守处理。
- **`awaiting-info`**：声明在类型联合与注册表里（标签「等待补充信息」、严重程度「待人工决定」），但决策卡（ask/fcheck）目前没有读路由，投影永远不产生该类；不伪造。
- **`approvalId`** 恒为 `null`（引擎的审批就是处于 `AWAITING_APPROVAL` 的运行，没有独立编号）；`batchId` 由 `batch_date` 与两位补零的 `batch_seq` 组合（如 `2026-12-26 #02`）。
- **备选**：把治理项也投影进列表——需要新增跨接口聚合与新的排序语义，且与规则空间重复，放弃。

### D3：类型注册表与唯一比较器

- **选择**：`pendingKinds.ts` 的 `PENDING_KINDS` 为每种 `PendingKind` 固定 `tag`、`severity`、`defaultActions`、`statusLabels`；`SEVERITY_ORDER` 固定 阻塞(0) > 失败(1) > 待人工决定(2) > 普通关注(3)；`comparePendingItems` 先比严重程度再比 `occurredAt` 早者优先，最后以 `id` 稳定兜底。`SEVERITY_TONE` 映射到红色（失败/阻塞）、蓝色（待人工决定）、琥珀色（普通关注），绿色只留给健康状态。
- **理由**：类型标签（如「可重试」）与严重程度（如「失败」）是两个字段、两套词汇，避免「可重试」被读成低优先级通知；默认动作第一项永远是查看类动作，行上的主动作按钮打开抽屉而不是直接改状态。
- **现状**：当前没有生产投影发出 `attention` 严重程度的待处理项；该等级保留在比较器与注册表中，供后续治理类来源使用。

### D4：系统健康与运行脉搏是另一条纯推导

- **选择**：`pulseModel.ts` 的 `deriveSystemHealth(data, now)` 列出因子再由最差等级归并（`ok` 运行正常 / `attention` 需要关注 / `failed` 存在异常）：
  - 最近一轮：`FAILED` 为 `failed`；`RUNNING` 失联为 `failed`（`stuck-run`），存活为 `ok`；`PARTIAL` 为 `attention`；`PASS`、`AWAITING_APPROVAL`（正常暂停）与 `CANCELLED`（驳回无写入）为 `ok`；
  - 死信项数量 > 0 为 `attention`；
  - 调度器：`cron_error` 为 `failed`；未启用、今日待补跑、进程非 `serve` 角色（`enabled && !running`）为 `attention`；否则 `ok`；
  - 运行环境：`workflow_enabled === false`（安全阀关闭）、恢复线程 `last_error` 非空、`runner_mode` 为 `dry_run` 各为 `attention`。
  `deriveDeskPulse(data, now)` 汇总健康、调度（`next_run_at` 实时值在未运行时可能为空，退回 `preview_next_run_at`）、当前运行（存活/卡住）、队列水位（排队/处理中/死信取 `by_status` 与死信总数的较大者，预计批次数）与最近一次运行结果、最近成功运行（窗口内第一个 `PASS`）。
- **理由**：系统健康是系统维度，不从数据加载状态推导（加载失败根本到不了这里），也不从单个待处理项的严重程度推导（待审批项是「待人工决定」，系统健康仍是正常；死信是「失败」工作项，系统只到「需要关注」）。
- **已知偏差**：当调度器不在当前进程运行（如 `cli` 角色）时 `next_run_at` 为空，界面显示 cron 预览时间并标「定时调度未在当前进程启用」为需要关注。

### D5：抽屉的动作与确认

- **选择**：`PendingDrawer` 基于 `SlideOverDrawer`，底部固定动作区在确认前只显示按钮；确认面板替换动作区内容。
  - 批准：确认面板显示计划写入数量、目标范围与敏感写入数量；确认后调用 `api.approveRun(runId, 全部序号, { background: true })`。
  - 驳回：确认面板带必填原因文本框，空白原因在前端拒绝并提示「请填写驳回原因」；确认后调用 `api.rejectRun(runId, reason.trim())`。
  - 重试：失败运行的确认面板显示目标批次、失败环节与「实际动作：发起新一轮整理，本批失败的计划写入不会重放」，确认后调用 `api.startRun({ phase: 原 phase（daily/weekly/both，否则 auto）, auto_approve: null }, { background: true })`；死信队列项的确认面板显示目标标题（与分片），确认后调用 `api.queueItemAction(queueId, 'requeue')`。
  - 查看类动作（打开抽屉、展开明细、打开完整详情页）不确认；阻塞运行只提供完整运行详情入口，不提供重试。
  - 成功后推送提示、关闭抽屉并触发首页刷新（壳层 `refreshAll` 或 `home.reload`）；失败时在确认面板显示错误并保留抽屉与原事项。
- **理由**：引擎没有「重试失败运行」接口，文案必须如实说明重试发起的是新一轮整理；重新入队只是回到队列，下一轮才会处理。
- **备选**：在前端重放原 run 的 `queue_ids`/`session_keys`——需要推断原批次会话且可能重复处理已结算会话，放弃。

### D6：抽屉的时间线与回执证据

- **选择**：`drawerModel.ts` 纯函数：
  - `timelineOf(events)` 按时间倒序、同一时刻按 `seq` 倒序；默认显示最近 3 条，其余经「展开更早的 N 条」展开（`TIMELINE_VISIBLE = 3`）。运行类事项读 `/api/site/runs/{id}/events`，死信项读 `/api/site/queue/{id}/events`。
  - `receiptsOf(item, outcomes)` 从 `/api/site/outcomes?limit=200` 中按运行 `admitted_sessions`（会话键）或死信项的 `session_key` 过滤，倒序，抽屉内最多列 3 条（`RECEIPTS_VISIBLE = 3`）。
  - 完整回执（逐项核验结果、产物、应用规则、使用 Skill、引用知识）、`digest_markdown`、原始错误 `rawError`、产物路径与全部事件在单独的 `Modal`「完整回执与日志」中查看。
- **理由**：抽屉保持轻量，长日志与完整回执不撑开首屏高度；事件与回执读取失败只在对应区块内提示，不影响抽屉其余内容。
- **局限**：`listOutcomes(200)` 只覆盖最近 200 条回执，更早的回执不会出现（页面另有完整回执入口的提示）。

## Risks / Trade-offs

- **客户端的失联判定依赖本机时钟**：时钟偏移大时会误报或漏报「阻塞」；后端恢复线程仍会在下一轮回收该运行，界面刷新后自然消失。
- **首页待处理项只来自最近一次运行与死信列表**：更早的失败运行不会出现在首页（可在「沉淀」空间查看历史）；这是「今日」的定位取舍。
- **死信项只取前 10 条**：`listQueue({ status: 'dead_letter', limit: 10 })` 用于展示，总数取服务端 `total`，「查看全部」进入死信筛选视图。
- **每开一次抽屉读一次回执列表**：`listOutcomes(200)` 无按运行过滤的参数；当前数据量下可接受，后续后端若提供按会话查询可替换。
- **重试失败运行是发起新一轮**：若失败批次的对话已被其他方式处理，新一轮会按队列现状整理；确认文案已写明不会重放失败计划。
- **首屏 chunk 体积**：本分支单独构建时首页代码仍在主入口；与路由懒加载分支集成后首页拆为独立懒加载 chunk，构建无超过 500 kB 的告警。

## Verification

- **test**：`cd frontend && npm test`（Vitest + jsdom + Testing Library，`api` 模块边界 mock）：`HomePage.test.tsx`（三态、超时、失败清空、重试、空态、两栏、排序、最多 5 条、查看全部、脉搏链接、抽屉批准/重新入队后列表刷新）、`pendingKinds.test.ts`、`projectPending.test.ts`、`pulseModel.test.ts`（含三个维度分离）、`drawerModel.test.ts`、`PendingDrawer.test.tsx`（摘要先行、时间线 3 条折叠、回执过滤、完整回执弹窗、批准确认、驳回空原因拒绝、重试确认与目标、失败保留抽屉）。`npm run build`（`tsc -b` + Vite）通过。
- **static**：`openspec validate --all --strict`、`verify_repo.py`（卫生、openspec、pytest 与前端构建/测试）。
- **real**：按 issue 说明的真实浏览器核对（沙箱方式启动工作树后端、只读数据库副本、`process_role="cli"`、全部外发与调度关闭、审计钩子阻止沙箱外写入）在有浏览器工具时执行并在 tasks.md 记录 URL 与端口；未执行时如实标为 unverified。禁止对生产服务调用批准/驳回，禁止写生产数据目录。
