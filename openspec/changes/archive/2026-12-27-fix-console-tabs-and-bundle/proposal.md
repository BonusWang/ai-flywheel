## Why

控制台在桌面端已承载四个空间与多级页签，但现有交互与加载质量有两处缺口：

1. 页签只有鼠标点击与视觉高亮，没有 WAI-ARIA Tabs 语义（无 `role="tablist"` / `role="tab"` / `role="tabpanel"`、无 `aria-selected` / `aria-controls` / `aria-labelledby`、无 roving `tabindex`、无方向键与 `Home`/`End`），键盘与读屏用户无法可靠地在页签间移动；仅做状态筛选的分段控件也混用了标签语义。更糟的是「规则与规矩」「设置」的一级页签把非当前页签继续挂载在 DOM 中（`hidden`），既让隐藏面板继续运行副作用与占用内存，也让辅助技术看到已隐藏的多个面板。
2. 前端产物是单个脚本：issue 报告 651.94 kB（gzip 约 180 kB），Vite 构建每次输出 `Some chunks are larger than 500 kB after minification` 告警；用户打开「今日」也会下载并解析四个空间与全部表单/工作台的代码。

这是 issue #9（页签可访问性与单面板挂载）与 issue #10（路由级拆包）合并的一次控制台外壳质量修复；不改动任何后端接口、数据契约或个人配置。

## What Changes

- **统一页签键盘交互**：在 `useListKeyboardNav.ts` 新增可复用的 `handleTabListKeyDown`，支持 `←`/`→` 循环移动焦点并同步选中、`Home`/`End` 跳首尾，忽略修饰键与文本输入框；`UnderlineTabs` 与切换面板用的 `SegmentedControl` 补齐 WAI-ARIA Tabs 语义（`role="tablist"` / `role="tab"` / `role="tabpanel"`、`aria-selected`、`aria-controls` 指向自有面板 id、`aria-labelledby` 回指、选中项 `tabindex=0` 其余 `-1`）；ID 由 `tabId` / `tabPanelId` 一处派生。
- **筛选分段控件不冒充页签**：新增 `SegmentedFilterGroup`（`role="group"` + 带 `aria-pressed` 的按钮），把只做状态筛选的控件（规则状态、错题与分歧子视图筛选、资产保鲜 Skill/笔记筛选）从 `SegmentedControl` 切走。
- **只挂载当前面板并保留草稿**：「规则与规矩」「设置」一级页签由 `hidden` 常驻改为条件渲染，非当前面板从 DOM 卸载；切换前把未保存输入提升到页面级状态（避坑规则新建表单提升到 `GovernancePage`、设置调度草稿提升到新的 `useScheduleDrafts`），既有的策略 YAML 模块级草稿与 `useSettingsForm` 存储草稿保持有效。
- **路由级懒加载与运行时拆包**：`App.tsx` 用 `React.lazy` 动态加载四个空间页面，单一 `Suspense` 回退位于页面框架内；Vite 配置把 React 框架运行时拆为独立 chunk；不提高 `chunkSizeWarningLimit`，不新增依赖。
- **前端测试基础设施**：加入 Vitest + Testing Library（精确锁定版本），`verify_repo.py` 的 `check_frontend` 在 `package.json` 存在 `test` 脚本时先跑 `npm test`。

## Capabilities

- `control-plane-console`：修改「控制台统一工作台层级、抽屉预览与增强纯 YAML 策略工作台」中二级控件与页签交互的契约，明确 WAI-ARIA Tabs、单面板挂载与筛选控件语义；新增「控制台按空间路由懒加载与框架运行时拆包」要求，固化首屏只加载当前空间、直达刷新与构建无超大 chunk 告警的行为。

## Impact

- 前端：`frontend/src/lib/useListKeyboardNav.ts`、`components/PageLayout.tsx`、`pages/{Governance,Runs,Settings}Page.tsx`、`App.tsx`、`vite.config.ts` 及相关规则/连接/工作流子组件、`frontend/package.json` 与 Vitest 配置；无后端、数据库、HTTP 路由、MCP 工具或配置模板变更。
- 门禁：`scripts/verify_repo.py` 的 `check_frontend` 增加 `npm test` 步骤；`verify_repo.py` 的前端模块数下限 1500 继续生效。
- 已知不保持的视图状态：客户端接入页当前选中的客户端、错题子视图与资产保鲜的筛选条件、运行详情技术诊断的子视图在离开页签后重置为默认值（非未保存输入，见 design.md）。
