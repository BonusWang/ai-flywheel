## Context

- 控制台一级页签由 `UnderlineTabs` 渲染，「执行规矩」策略/预览模式、运行详情技术诊断、客户端接入以及错题与分歧子视图使用 `SegmentedControl`；规则状态、资产保鲜和错题子视图列表筛选也复用了 `SegmentedControl`，但它们只过滤列表，不切换面板。
- `GovernancePage` 曾把 `避坑规则` 与 `执行规矩` 两个面板都挂载在 DOM 中并用 `hidden` 隐藏非当前项；`SettingsPage` 同样 `hidden` 保留 `调度与审批`、`目录、模型与通道`、`客户端接入` 三个面板。`RunsPage` 已是条件渲染。
- 页面里已有两类草稿保留机制：`PolicyYamlTab` 的模块级 `unsaved` 记录跨挂载保留策略草稿；`SettingsPage` 通过 `useSettingsForm` 把目录/模型/通道草稿提升到页面级。`RulesListTab` 新建规则表单与 `SettingsScheduleTab` 调度草稿原先只在组件局部 `useState`，卸载即丢。
- 现有键盘导航 helper `useListKeyboardNav` 服务列表项上下移动与 `J`/`K`，`isTextEditableTarget` 已能识别输入控件。
- `App.tsx` 直接静态导入四个页面；Vite 默认把全部代码打进一个入口 chunk（改前 651.94 kB，gzip 180.94 kB，构建输出超过 500 kB 告警）。后端 `app.py` 对未知非 API 路径回退到 SPA `index.html`，四个空间的路由由前端 `PAGE_PATHS` 解析。

## Goals / Non-Goals

**Goals**
- 所有切换面板的标签栏符合 WAI-ARIA Tabs，键盘可完成焦点与选中移动，DOM 中只保留当前面板。
- 仅筛选的分段控件改为按钮组语义。
- 离开页签再回来时未保存草稿不丢。
- 首屏只加载当前空间与框架外壳；构建无超大 chunk 告警；直达刷新四个路径可用。
- 本机无 8765 生产服务参与验证；前端测试与构建可在 worktree 内独立运行。

**Non-Goals**
- 不改后端 API、数据模型、MCP 工具、`docs/glossary.md`、首页及其组件、`api.ts` / `types.ts`。
- 不引入任何新依赖（除任务指定的测试基础设施）。
- 不做跨空间全局状态持久化、URL 查询参数同步页签或浏览器历史集成。
- 不改变抽屉交互、列表 `↑`/`↓`/`J`/`K` 与 `Esc` 栈行为。

## Decisions

### D1：键盘逻辑复用 `useListKeyboardNav.ts`，新增独立的 `handleTabListKeyDown`
- **选择**：在现有 `frontend/src/lib/useListKeyboardNav.ts` 新增纯函数 `handleTabListKeyDown(event, { count, activeIndex, onSelectIndex })`，只处理 `ArrowRight` / `ArrowLeft`（循环）/ `Home` / `End`；遇到修饰键或焦点位于文本可编辑控件时直接返回；处理时 `preventDefault()` 并调用 `onSelectIndex(next)`，由组件在同一次事件中移动 DOM 焦点。
- **理由**：任务要求复用/扩展现有文件且不破坏调用方。把按键映射抽成枚举无关的纯函数便于在组件和测试中共享；既有 `useListKeyboardNav` 与 `isTextEditableTarget` 不改签名与行为。
- **备选**：直接改 `useListKeyboardNav` 让它支持水平方向——会改动所有列表调用方的契约，风险高于收益，放弃。

### D2：`UnderlineTabs` / `SegmentedControl` 统一 Tabs 语义，id 成对派生
- **选择**：在 `PageLayout.tsx` 导出 `tabId(baseId, key)` 与 `tabPanelId(baseId, key)`（`${baseId}-tab-${key}` / `${baseId}-panel-${key}`）；两个组件新增可选 `idBase`，缺省用 React `useId()`，页面显式传入稳定 base（如 `governance-tabs`、`settings-tabs`、`runs-tabs`、`policy-yaml-tabs` 等）。标签渲染 `id`、`aria-controls`、`aria-selected`、`tabIndex`；`role="tablist"` 绑定 `onKeyDown`。面板由调用方使用同组 helper 渲染。
- **理由**：id 只在一处派生，面板与标签不会漂移；`useId()` 兜底让未传 `idBase` 的调用仍合法。稳定 `idBase` 让测试可精确断言且不依赖 React 内部 id 格式。
- **备选**：为每个标签手写 id——重复且易错；使用外部 tabs 库——任务禁止新增依赖。

### D3：`SegmentedFilterGroup` 用于只筛选的控件
- **选择**：在 `PageLayout.tsx` 导出 `SegmentedFilterGroup`，视觉样式与 `SegmentedControl` 相同（胶囊按钮），但容器 `role="group"` + `aria-label`，按钮 `aria-pressed`，不输出 `role="tab"`/`aria-controls`。把 `AssetsFreshnessTab`（2 处）、`CluesDissentsSubView`、`CluesObservationsSubView`、`CluesRetrosSubView`、`RulesListTab` 的状态筛选改用该组件；保留 `SegmentedControl` 给 `ConnectClientsTab`、`CluesObservationsTab`、`PolicyPreviewPane`、`PolicyYamlTab`、`RunDetailPanel` 这些真正切换面板的调用。
- **理由**：WAI-ARIA Tabs 要求每个标签对应一个面板；筛选按钮没有面板，若继续用 `role="tab"` 会导致读屏读出「第 N 个标签，共 M 个」却无对应 panel。按钮组 + `aria-pressed` 与 `QueueInventoryPanel` 状态筛选一致。

### D4：非当前面板条件渲染，草稿提升到页面级
- **选择**：
  - `GovernancePage`：四个一级页签都只渲染选中项，每个面板带 `role="tabpanel"`、`id`、`aria-labelledby` 与 `animate-tab-enter`；新建规则表单字段提升为页面级 `CreateRuleDraft` 与 `EMPTY_CREATE_RULE_DRAFT` 常量并下传 `RulesListTab`。
  - `PolicyYamlTab` 的草稿沿用模块级 `unsaved`（离开 `执行规矩` 再回来仍在）；策略内预览模式切换时 `texts` 提升保留。
  - `SettingsPage`：三个一级页签条件渲染；调度草稿由新 hook `useScheduleDrafts` 提升到页面级，`SettingsScheduleTab` 挂载时用非强制加载（不覆盖已提升的脏草稿）并在 `data` 存在时才更新 dirty 标记；存储/目录草稿沿用 `useSettingsForm`。
  - `RunsPage`：单一 `role="tabpanel"` 包裹当前内容并按 `effectiveTab` 加 `key`。
  - 二级嵌套页签（错题子视图、执行规矩策略切换、预览模式、客户端接入、运行详情诊断）同样只渲染当前面板；其中仅客户端接入页 `selectedClient` 是视图选择，离开一级页签后重置为默认客户端，不作为未保存输入保留。
- **理由**：只挂载当前面板直接满足「隐藏页签不再留在 DOM」；把表单字段提升到页面级是保留草稿的最小侵入方式，且不引入全局 store。
- **备选**：整页级 `keepMounted` 白名单——仍违反单面板挂载要求；只用 CSS 隐藏并加 `inert`——DOM 体积与副作用仍在。

### D5：路由级 `React.lazy` + 单一 `Suspense` + `manualChunks`
- **选择**：
  - `App.tsx` 仅调整 import：四个页面改为 `lazy(() => import('./pages/...').then((m) => ({ default: m.XxxPage })))`；路由元素外包一层 `<Suspense fallback={...}>`，fallback 是页面框架内的轻量占位（不渲染新依赖）；不改首页数据加载与 props。
  - `vite.config.ts` 增加 `build.rollupOptions.output.manualChunks`，把 `react` / `react-dom` / `scheduler`（及 `react/jsx-runtime`）拆到 `react-vendor` chunk；不设置 `chunkSizeWarningLimit`。
  - `verify_repo.py` 的 `check_frontend` 保留模块数下限 1500，并在 `package.json` 含 `test` 脚本时先执行 `npm test`。
- **理由**：路由级动态导入让首屏只包含外壳与当前空间；框架运行时独立 chunk 既缩小业务入口又利用长缓存；`manualChunks` 是 Vite/Rollup 原生能力，无需依赖。
- **备选**：只靠 `manualChunks` 拆页面——页面仍静态导入，首屏仍下载全部；提高 `chunkSizeWarningLimit`——任务禁止且掩盖问题；改用 React Router——引入依赖且改动路由架构超出范围。

## Risks / Trade-offs

- **首次切到其他空间出现短暂加载回退**：动态 chunk 需网络请求；本地静态托管下很小，且 fallback 在页面框架内避免外壳闪烁。可通过预取缓解，但会重新增加首屏无关流量，暂不做。
- **某个二级页签状态重置**：客户端接入选中项、错题与资产筛选在离开一级页签后重置为默认；这些是视图选择而非未保存输入，已在规格与 PR 说明。
- **测试环境差异**：Vitest + jsdom 中的 `offsetWidth` 为 0，且未开启 globals，`@testing-library/react` 不会自动 cleanup，测试文件必须显式 `afterEach(cleanup)`；测试断言的是 DOM 契约与真实键盘事件，不是像素布局。
- **真实浏览器未验证**：本次无浏览器自动化证据时，直达刷新与首屏网络瀑布只能用静态代码与构建产物证明，并在报告中标注证据等级；若环境提供浏览器工具再补 real 证据。

## Verification

- 【test】`cd frontend && npm test`：标签栏契约（`role=tablist/tab/tabpanel`、`aria-selected`、`aria-controls`、`aria-labelledby`、roving `tabindex`）、`←`/`→`/`Home`/`End` 焦点与选中同步、点击切换后旧面板从 DOM 消失、筛选控件为 `role=group` + `aria-pressed`、页面级草稿在离开并返回页签后保留。
- 【test】`cd frontend && npm run build`：构建成功、无 500 kB chunk 告警、模块数 ≥ 1500；记录 `/` 首屏 JS 与各懒加载 chunk 的未压缩/gzip 大小。
- 【static】检查后端 SPA 回退逻辑与 `PAGE_PATHS` 映射，证明 `/`、`/runs`、`/rules`、`/settings` 直达刷新落回 SPA 文档；若浏览器工具可用则升级为 real。
- 【static】`openspec validate --all --strict` 与 `verify_repo.py --frontend` 全量门禁通过；工作树导入路径确认为本 worktree。
