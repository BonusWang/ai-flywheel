## 实施与验收

### 基础：前端测试基础设施（与并行分支字节一致）

- [x] 1. `frontend/package.json` 增加 `"test": "vitest run"` 并按 `npm view` 结果精确锁定五个开发依赖（vitest 5.1.2、jsdom 31.3.0、@testing-library/react 16.3.3、@testing-library/user-event 14.6.15、@testing-library/jest-dom 8.0.0），新增 `frontend/vitest.config.ts` 与 `frontend/src/test/setup.ts`，不改 `vite.config.ts`；`src/test/infrastructure.test.tsx` 冒烟测试通过【test】——2026-12-26：`npm test` 1 file / 1 test 通过，`npm run build` 通过
- [x] 2. `cd frontend && npm test && npm run build` 在首个行为改动之前通过并推送【test】——2026-12-26：提交 `cbfd13e` 推送 `task/console-today-desk`

### Ticket 1（issue #11）：首页数据三态、超时与错误页

- [x] 3. `components/home/deskTypes.ts` 定义 `HomeLoadState` 判别联合、`HomeData`、`HomeDeskStore` 与待处理项/脉搏类型；`homeLoad.ts` 实现三项读请求的 `Promise.all`、`HOME_LOAD_TIMEOUT_MS = 10_000` 超时与 `isEmptyHomeData`；`useHomeData.ts` 实现加载 store（失败清空数据、记住 `lastSuccessfulLoadAt`、重试回到加载中、刷新合并、回到首页时刷新）【test】——`HomePage.test.tsx` 数据状态 9 项（骨架→两栏、任一请求失败、失败清空旧数据并显示上次成功加载时间、错误详情默认折叠、超时→失败→重试、查看最近运行、暂无数据入口、空态启动首轮、死信与同一次加载）
- [x] 4. `HomeStateViews.tsx` 实现骨架（`role="status"`）、错误页（页面框架内「今日状态加载失败」、重试、查看最近运行、默认折叠的 `<details>` 错误详情与复制）与空态「暂无数据」；`types.ts` 扩展 `WorkflowLock` 心跳/获取字段与调度器 `last_run_id`、`cron_error`；`lib/labels.ts` 补 `RUN_STATUS_LABELS`【test】——同上测试；`npm run build`（`tsc -b`）通过
- [x] 5. `App.tsx` 只在首页数据加载与首页元素 props 内改动：以 `useHomeData(page === 'home')` 取 `overview` / `refreshOverview`，首页元素接收 `home`【test】——`HomePage.test.tsx` 以 `DeskHarness` 复现壳层接线（挂载首载 + `onGlobalRefresh` 刷新）；积分合并后 `App.tsx` 编译通过
- [x] 6. 提交、推送 Ticket 1 单元【static】——2026-12-26：提交 `967018f` 推送 `task/console-today-desk`（10 tests 通过）

### Ticket 2（issue #12）：两栏行动台（待我处理 + 运行脉搏）

- [x] 7. `pendingKinds.ts` 类型注册表（五种类型标签、默认严重程度、默认动作、状态标签；类型标签与严重程度分离；查看类/确认类动作集合）与唯一比较器 `comparePendingItems`（严重程度→最早发生→标识）【test】——`pendingKinds.test.ts` 8 项
- [x] 8. `projectPending.ts` 纯投影：待审批、失败运行、失联进行中运行（镜像后端失联判定）、死信队列项；批次标识、详情链接、阶段中文标签；基础类型映射；仅最近一次运行与死信项产生待处理项；永不产生 `awaiting-info`【test】——`projectPending.test.ts` 11 项
- [x] 9. `pulseModel.ts` 系统健康因子与运行脉搏推导、总体状态详情链接映射；`detailHref.ts` 把详情链接（`/runs?tab&status&run`、`/settings?tab`）解析为页面导航意图【test】——`pulseModel.test.ts` 12 项（含调度预览回退、失联/存活运行、死信、调度与运行环境因子、脉搏链接映射）
- [x] 10. 三个维度分离测试：数据加载状态、待处理项严重程度与系统健康等级是各自独立的值（待审批→待人工决定 + 健康正常；死信→失败工作项 + 健康仅需要关注；加载失败不携带数据）【test】——`pulseModel.test.ts` 最后一组 3 项
- [x] 11. `ActionDesk.tsx` / `PendingList.tsx` / `RunPulse.tsx` 与 `HomePage.tsx` 就绪分支：统一版心内桌面两栏、最多 5 条 + 「查看全部（N）」、无待处理项时「当前无需介入」及最近成功运行/下次计划运行/健康与调度状态/最近运行入口、脉搏四项与总体状态可点进详情、刷新按钮、数据时间与 runner/审批方式页脚【test】——`HomePage.test.tsx` 行动台 10 项（当前无需介入、待审批行、运行中只进脉搏、失败运行、卡住运行、死信排序、最多 5 条与查看全部、脉搏链接、刷新、死信限 10 条读取）
- [x] 12. 提交、推送 Ticket 2 单元；后端跨层不变量测试通过【test】——2026-12-26：提交 `d87d5e6` 推送；`pytest tests/test_arch_invariants.py tests/test_contract_ssot.py tests/test_safety_valves_and_metrics.py -q` 122 passed；`npm test` 50 passed（当时 5 files）

### Ticket 3（issue #13）：详情抽屉与动作确认

- [x] 13. `drawerModel.ts` 纯函数：时间线倒序拆分最近 3 条与更早事件、事件来源（运行/队列）、按准入会话或会话键过滤回执、重试实际动作计划（失败运行发起同阶段新一轮 / 死信重新入队）、审批序号；`deskTypes.ts` 与 `projectPending.ts` 增加 `admittedSessions` 与原始 `phase` 字段【test】——`drawerModel.test.ts` 11 项
- [x] 14. `PendingDrawer.tsx`：复用 `SlideOverDrawer`；顶部标题/类型标签/严重程度/状态/时间；正文影响范围、原因、审批摘要 + 可展开计划写入明细与风险提示、失败/阻塞/死信详情、可展开关联对象与标识（复制与打开链接）、时间线（最近 3 条 + 展开更早）、回执证据 + 单独弹窗「完整回执与日志」（完整回执、运行摘要、原始错误、产物、全部事件）【test】——`PendingDrawer.test.tsx` 查看组 5 项
- [x] 15. 动作与确认：批准展示计划写入数量与目标范围并要求确认；驳回拒绝空白原因并以去空白原因提交；重试展示目标批次/队列项并说明实际动作；查看类动作不确认；成功提示、关闭抽屉并刷新列表；失败保留抽屉并显示错误【test】——`PendingDrawer.test.tsx` 动作组 6 项；`HomePage.test.tsx` 抽屉审批后列表刷新、死信重新入队后列表刷新 2 项
- [x] 16. 提交、推送 Ticket 3 单元；后端跨层不变量测试通过【test】——2026-12-26：提交 `d9cbd8a` 推送；`pytest` 三套不变量 122 passed；`npm test` 74 passed（7 files）；`npm run build` 通过

### 文档与术语

- [x] 17. `docs/glossary.md` 末尾追加第 5 节「运行与协作领域术语（Domain Terms）」：运行 / Run、批次 / Batch、待处理项 / Pending Item、审批 / Approval、回执 / Receipt【static】——2026-12-26：`docs:` 提交，五条定义与表格风格和现有章节一致

### 集成、门禁与交付

- [x] 18. 合并并行分支 `origin/task/console-shell-quality`（路由懒加载、页签键盘与拆包）；保留双方在 `App.tsx` 的意图：懒加载 `React.Suspense` 外壳 + 首页自有加载 store（`home={home}`）【test】——2026-12-26：合并提交；冲突只在 `App.tsx` 两处导入与路由块；`npm test` 14 files / 92 tests 通过
- [x] 19. 完整门禁：`PYTHONPATH=backend;tests python scripts/verify_repo.py`（先核对 `ai_flywheel.__file__`）、`openspec validate --all --strict`、`cd frontend && npm test && npm run build`【test】——见 PR 正文的摘要行
- [x] 20. 真实浏览器核对（沙箱后端 + 工作树 `frontend/dist` + 只读库副本 + 全外发关闭 + 审计钩子）：两栏行动台、无待处理态、错误页（停 API）、重试、死信抽屉与确认重试、主题切换，记录 URL 与端口【real】——2026-12-26 于 `http://127.0.0.1:8792` 实测（`process_role="cli"`、只读库副本、沙箱专属死信行 `sandbox-dead-1`、审计钩子 0 违规）：两栏行动台、脉搏因子与链接、抽屉确认面板 → 确认重试后提示并刷新为「当前无需介入」、停服务后刷新出现「今日状态加载失败」与上次成功加载时间、重启后重试恢复、深色主题切换；批准/驳回确认、审批抽屉与完整回执弹窗未在浏览器中触发（由组件测试覆盖）；沙箱已删除，详见 `evidence.md`
- [x] 21. 推送分支、创建面向 `main` 的 ready PR，在 PR 正文记录每张票的证据等级、从首页移走/迁出的元素、引擎暂不提供的字段与未验证项【static】——2026-12-26：已推送 `task/console-today-desk` 并创建 ready PR #16（`https://github.com/BonusWang/ai-flywheel/pull/16`），正文按 Why / What changed / Scope / Tradeoffs / Blast Radius / Verification 写明每张票的 test / real 证据等级与未验证项，详细证据在 `evidence.md`
