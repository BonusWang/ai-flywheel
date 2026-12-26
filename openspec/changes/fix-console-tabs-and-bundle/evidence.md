# 验证证据：fix-console-tabs-and-bundle

日期：2026-12-26。分支：`task/console-shell-quality`（基于 `origin/main`）。环境：Windows 11、Node 24.14.0、Vite 6.4.6、Vitest 5.1.2；Python 使用仓库 `.venv`，`ai_flywheel.__file__` 已确认指向本 worktree 的 `backend/ai_flywheel/__init__.py`。

## Ticket 1（issue #9）：页签键盘与单面板挂载

### 变更的标签栏与筛选控件

| 位置 | 控件 / idBase | 变更 |
|---|---|---|
| `PageLayout.tsx` `UnderlineTabs` | 组件 | 补齐 `role=tablist/tab`、`aria-selected`、`aria-controls`、roving `tabindex`、`←`/`→`/`Home`/`End`；`tabId`/`tabPanelId` 统一派生 id；`idBase` 可选，缺省 `useId()` |
| `PageLayout.tsx` `SegmentedControl` | 组件 | 切换面板时同样实现 WAI-ARIA Tabs 与键盘移动 |
| `PageLayout.tsx` `SegmentedFilterGroup` | 新增组件 | `role="group"` + 按钮 `aria-pressed`，不冒充标签 |
| `GovernancePage.tsx` | `governance-tabs`（避坑规则 / 执行规矩 / 待拍板 / 资产保鲜） | 四个面板条件渲染；`hidden` 常驻面板移除；新建规则草稿提升到页面级 |
| `SettingsPage.tsx` | `settings-tabs`（调度与审批 / 目录、模型与通道 / 客户端接入） | 三个面板条件渲染；`hidden` 常驻面板移除；调度草稿由 `useScheduleDrafts` 提升到页面级 |
| `RunsPage.tsx` | `runs-tabs`（待整理对话 / 整理批次） | 当前内容包在按 `effectiveTab` 加 `key` 的单一 `tabpanel` 中，旧面板随切换卸载 |
| `ConnectClientsTab.tsx` | `connect-client-tabs`（客户端接入列表） | 切换型标签栏 + 当前指南面板 |
| `CluesObservationsTab.tsx` | `clues-sub-tabs`（待我处理 / 错题观察池 / 规则分歧 / 实时异常线索） | 切换型标签栏 + 单子视图面板（含动作页签） |
| `PolicyYamlTab.tsx` | `policy-yaml-tabs`（anti_laziness / other 策略） | 切换型标签栏 + 当前策略编辑区面板；草稿继续由模块级 `unsaved` 跨挂载保留 |
| `PolicyPreviewPane.tsx` | `policy-preview-mode-tabs`（执行模式 / 基线模式，仅 `anti_laziness`） | 切换型标签栏 + 正文面板；非 `anti_laziness` 不输出悬空 `aria-labelledby` |
| `RunDetailPanel.tsx` | `run-detail-diag-tabs`（阶段明细 / 审计轨迹） | 切换型标签栏 + 当前诊断面板 |
| `AssetsFreshnessTab.tsx`（2 处：Skill 状态筛选、笔记保鲜状态筛选） | `SegmentedFilterGroup` | 改为 `role="group"` + `aria-pressed` |
| `CluesDissentsSubView.tsx` / `CluesObservationsSubView.tsx` / `CluesRetrosSubView.tsx` / `RulesListTab.tsx` | `SegmentedFilterGroup` | 仅筛选控件改为按钮组语义 |

### 卸载/移除的内容与理由

- `GovernancePage`：非当前一级页签原先 `hidden` 常驻（`避坑规则` 与 `执行规矩`），现改为条件渲染，DOM 只保留当前 `tabpanel`。新建规则输入提升为 `CreateRuleDraft`，切走再切回仍在；策略 YAML 草稿沿用模块级 `unsaved`。
- `SettingsPage`：非当前一级页签原先 `hidden` 常驻（`调度与审批`、`目录、模型与通道`、`客户端接入`），现改为条件渲染。调度草稿提升到 `useScheduleDrafts`（挂载重载不再覆盖脏草稿）；目录/模型/通道草稿沿用 `useSettingsForm`；客户端接入的 `selectedClient` 是视图选择，离开后重置为默认 `codex`。
- 二级嵌套页签（错题子视图、执行规矩策略切换、预览模式、运行详情诊断、客户端接入指南）只挂载当前面板。离开后重置的内容是筛选条件、搜索词与子视图选择，不是未保存输入。
- `RunsPage` 原本已是条件渲染，本次只补统一的 `tabpanel` 与 ARIA 回指。

### 测试证据（test）

`cd frontend && npm test`：

```
Test Files  7 passed (7)
Tests       18 passed (18)
```

覆盖文件：

- `src/lib/useListKeyboardNav.test.ts`：既有 `isTextEditableTarget` 行为。
- `src/components/PageLayout.test.tsx`：`UnderlineTabs` / `SegmentedControl` 的 Tabs 契约、`←`/`→` 循环、`Home`/`End`、点击切换后旧面板从 DOM 消失；`SegmentedFilterGroup` 为 `role=group` + `aria-pressed`。
- `src/pages/GovernancePage.test.tsx`：一级页签契约/键盘、旧面板卸载、规则筛选按钮组、新建规则草稿跨切换保留、错题子页签契约/键盘、策略 YAML 草稿跨切换保留、预览模式页签与丢弃清理。
- `src/pages/SettingsPage.test.tsx`：一级页签契约/键盘、旧面板卸载、调度阈值草稿与目录覆盖草稿跨切换保留、客户端接入指南页签契约/键盘/旧面板卸载。
- `src/pages/RunsPage.test.tsx`：页签契约/键盘与点击卸载。
- `src/components/workflows/RunDetailPanel.test.tsx`：技术诊断页签契约/键盘与旧面板卸载。
- `src/components/rules/AssetsFreshnessTab.test.tsx`：两处筛选为 `role=group` + `aria-pressed`，不存在 `tablist`/`tab`。

## Ticket 2（issue #10）：路由懒加载与框架运行时拆包

### 首屏 JS（`/`）前后对比

| 状态 | 首屏 JS（未压缩） | 首屏 JS（gzip） | 构建告警 |
|---|---|---|---|
| 基线 `origin/main`（issue 报告 651,936 B / gzip 179,564 B；本地 Vite 日志四舍五入） | 651.94 kB | 180.94 kB | 有 >500 kB 告警 |
| Ticket 1 后、拆包前（本地 Vite 日志） | 657.32 kB | 182.49 kB | 有 >500 kB 告警 |
| Ticket 2 后（`/` 实际首屏闭包） | 345,533 B | 110,534 B（gzip -9；gzip -6 为 110,733 B） | 无 |

首屏闭包 = `index` 入口 + `react-vendor`（`modulepreload`）+ `HomePage` 及其静态导入的共享 chunk（`ConfirmButton`、`SlideOverDrawer`、`BatchApprovalDrawer`、`CoreCardModal`、`AnimatedNumber`、`play`）。相对基线未压缩减少约 47%，gzip 减少约 39%。

### 拆包后各 chunk 大小（`dist/assets`）

| 文件 | 原始字节（Vite kB） | gzip 字节（Vite kB） | 加载时机 |
|---|---|---|---|
| `index-*.js` | 40,396（40.40 kB） | 13,966 / 13.98 kB | 入口（首屏） |
| `react-vendor-*.js` | 223,243（223.24 kB） | 69,098 / 69.25 kB | 入口 modulepreload（首屏） |
| `HomePage-*.js` | 31,155（31.16 kB） | 9,601 / 9.62 kB | 打开 `/` 时 |
| `RunsPage-*.js` | 86,405（86.41 kB） | 24,847 / 24.92 kB | 首次进入 `/runs` |
| `GovernancePage-*.js` | 140,102（140.10 kB） | 36,213 / 36.31 kB | 首次进入 `/rules` |
| `SettingsPage-*.js` | 78,649（78.65 kB） | 20,708 / 20.78 kB | 首次进入 `/settings` |
| `index-*.css` | 78,038（78.04 kB） | 13,666 / 13.66 kB | 样式 |

另有按需加载的共享 chunk：`SlideOverDrawer` 14,135 B、`BatchApprovalDrawer` 15,361 B、`ConfirmButton` 13,697 B、`ActionMenu` 8,359 B、`CoreCardModal` 6,418 B、`sparkles` 1,596 B、`AnimatedNumber` 825 B、`clock` 352 B、`play` 303 B。`index-*.js` 的动态导入清单不包含三张非首页页面 chunk；各懒加载 chunk 按对应路由首次访问请求。

### 构建与模块数（test）

- `npm run build` 输出：`✓ 1652 modules transformed.`，所有 chunk < 500 kB，无 `Some chunks are larger than 500 kB after minification` 告警。
- `scripts/verify_repo.py --frontend` 的前端检查仍以 1500 模块为下限，本次 1652 通过。
- `vite.config.ts` 仅增加 `build.rollupOptions.output.manualChunks`，匹配 `node_modules/(react|react-dom|scheduler)/` 到 `react-vendor`；未设置 `chunkSizeWarningLimit`，未新增依赖。

### 直达刷新（static + TestClient）

- 后端 `backend/ai_flywheel/app.py` 的 `serve_spa` 对非 `api/`、`mcp` 路径在 dist 中找不到静态文件时返回 `frontend/dist/index.html`；`/`、`/runs`、`/rules`、`/settings` 都走该回退。
- 前端 `App.tsx` 的 `parseLocation` 将四个路径映射到对应 `PageKey`，本次未改该逻辑。
- 隔离临时配置启动 FastAPI 应用后用 `TestClient` 请求四个路径：`/`、`/runs`、`/rules`、`/settings` 均返回 HTTP 200、`text/html` 且正文含 `<div id="root">`。
- 未录浏览器级 real 证据：本环境 Chrome DevTools MCP 未连接（`http://127.0.0.1:9223` 无运行实例），未启动 8765 生产服务。

## 全量门禁

```
PYTHONPATH=<worktree>/backend;<worktree>/tests python scripts/verify_repo.py --frontend
[PASS] guardrails: 132 positive control(s) / root guard(s) held
[PASS] hygiene: 644 file(s) clean
[PASS] openspec: 20 scanned
[PASS] pytest: 1839 passed in 366.43s
[PASS] frontend: the frontend built (1652 modules; npm test 18 passed)
OK: 5 check(s) passed.
openspec validate --all --strict → Totals: 20 passed, 0 failed
```

## 尚未证明 / 风险

- 没有真实浏览器与读屏软件的手工操作证据；键盘交互由 Testing Library 的真实 `userEvent` 事件在 jsdom 中验证，视觉布局与焦点环未做像素级检查。
- 未在 8765 生产服务上重启并验证；按分支约定合并与部署由维护者执行。
- 未做与并行分支（今日页改造）的集成合并；合并后需重跑全量门禁。
- `npm install` 时 jsdom 31.3.0 在 Node 24.14.0 上有 EBADENGINE 提示，但安装、18 项测试与构建均通过。
