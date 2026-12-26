## 实施与验收

### Ticket 1（issue #9）：控制台页签键盘可访问与单面板挂载

- [x] 1. 在 `frontend/src/lib/useListKeyboardNav.ts` 新增 `handleTabListKeyDown`：`ArrowRight`/`ArrowLeft` 循环、`Home`/`End` 首尾，忽略修饰键与文本可编辑目标，不改变既有 `useListKeyboardNav` 行为【test】
- [x] 2. `PageLayout.tsx` 导出 `tabId`/`tabPanelId`；`UnderlineTabs` 与 `SegmentedControl` 实现 WAI-ARIA Tabs 语义（`role=tablist/tab`、`aria-selected`、`aria-controls`、roving `tabindex`、键盘与点击同步焦点和选中）【test】
- [x] 3. 新增 `SegmentedFilterGroup`（`role="group"` + `aria-pressed`），把 `AssetsFreshnessTab`（2 处）、`CluesDissentsSubView`、`CluesObservationsSubView`、`CluesRetrosSubView`、`RulesListTab` 的筛选控件从 `SegmentedControl` 切到按钮组【test】
- [x] 4. `GovernancePage`、`SettingsPage`、`RunsPage` 及二级页签（`ConnectClientsTab`、`CluesObservationsTab`、`PolicyYamlTab`、`PolicyPreviewPane`、`RunDetailPanel`）改为只渲染当前 `role="tabpanel"`，补齐 `aria-labelledby` 与统一 `idBase`，隐藏面板从 DOM 卸载【test】
- [x] 5. 切换卸载前保留未保存草稿：避坑规则新建表单提升为 `GovernancePage` 的 `CreateRuleDraft`；设置调度草稿提升为 `useScheduleDrafts` 并防止挂载加载覆盖脏草稿；策略 YAML 模块级 `unsaved` 与 `useSettingsForm` 保持有效【test】
- [x] 6. 新增 Vitest 测试：`PageLayout.test.tsx`、`GovernancePage.test.tsx`、`RunsPage.test.tsx`、`SettingsPage.test.tsx`、`RunDetailPanel.test.tsx`、`AssetsFreshnessTab.test.tsx`、`tabAssertions.ts`，覆盖契约、键盘、旧面板卸载与草稿保留【test】
- [x] 7. `cd frontend && npm test` 与 `npm run build` 通过（18 tests / 7 files）【test】

### Ticket 2（issue #10）：路由级懒加载与框架运行时拆包

- [x] 8. `App.tsx` 以 `React.lazy` 动态导入四个空间页面，并用位于页面框架内的单一 `Suspense` 边界包裹路由元素；只改 import、路由元素包裹与 fallback【test】
- [x] 9. `vite.config.ts` 配置 `manualChunks` 将 React 框架运行时拆为独立 chunk；不提高 `chunkSizeWarningLimit`、不新增依赖【test】
- [x] 10. 验证构建输出无 `Some chunks are larger than 500 kB after minification` 告警且模块数 ≥ 1500；记录 `/` 首屏 JS（未压缩与 gzip）与各懒加载 chunk 大小【test】——2026-12-26 实测构建 1652 modules、无告警；`/` 首屏（entry + react-vendor + HomePage 及其静态依赖）345,533 B / gzip 110,534 B（gzip -9），懒加载 chunk：HomePage 31.16 kB (gzip 9.62)、RunsPage 86.41 kB (gzip 24.92)、GovernancePage 140.10 kB (gzip 36.31)、SettingsPage 78.65 kB (gzip 20.78)、react-vendor 223.24 kB (gzip 69.25)
- [x] 11. 验证直达刷新 `/`、`/runs`、`/rules`、`/settings` 返回 SPA 文档并落到对应空间（后端 SPA 回退静态核对；有浏览器工具时补 real）【static】——2026-12-26 用隔离临时配置的 FastAPI `TestClient` 实测四个路径均返回 200 + SPA `index.html`（`<div id="root">`）；无已连接的浏览器会话，未录浏览器级 real 证据
- [x] 12. `cd frontend && npm test && npm run build`、`openspec validate --all --strict`、`verify_repo.py --frontend` 全量门禁通过【static】——2026-12-26 实测：`npm test` 7 files / 18 tests 通过；`verify_repo.py --frontend` 全 5 项 PASS（hygiene 644、openspec 20、pytest 1839、frontend 1652 modules 构建无告警，含 `npm test` 步骤）

### 收尾

- [x] 13. 推送分支、创建面向 `main` 的 ready PR，并在 PR 正文记录改动页签清单、卸载项与验证证据【static】——2026-12-26 已推送 `task/console-shell-quality` 并创建 PR #15（ready，非 draft），正文链接 `evidence.md`；与并行 `task/console-today-desk` 分支的集成合并待其 PR 就绪后执行
