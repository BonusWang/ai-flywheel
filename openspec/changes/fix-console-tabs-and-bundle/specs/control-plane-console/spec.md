## ADDED Requirements

### Requirement: 控制台按空间路由懒加载与框架运行时拆包
Web 控制台 SHALL 按路由拆分四个空间（「今日」`/`、「沉淀」`/runs`、「规则与规矩」`/rules`、「设置」`/settings`）的页面代码，使首屏只加载当前空间：
- 四个空间页面 MUST 通过路由级动态导入（`React.lazy`）加载，未访问空间的页面代码 MUST NOT 进入首屏加载的 JavaScript 包；
- 路由切换的加载回退 MUST 由位于页面框架内的单一 `Suspense` 边界承载，侧边栏、导航与主题外壳在加载期间保持挂载；
- Vite 构建 MUST 把 React 框架运行时拆分为独立 chunk；MUST NOT 通过提高 `chunkSizeWarningLimit` 掩盖体积告警，构建输出 MUST NOT 出现超过 500 kB 的 chunk 体积告警；
- 用户直接刷新 `/`、`/runs`、`/rules`、`/settings` 时，服务端 MUST 返回 SPA 文档，前端路由器 MUST 落到对应空间；
- 前端构建转换的模块数 MUST 继续满足 `verify_repo.py` 前端检查的 1500 下限。

#### Scenario: 首屏只加载当前空间代码
- **WHEN** 用户打开 `/` 并完成页面加载
- **THEN** 首屏加载的 JavaScript 只包含框架运行时与应用外壳、今日空间，不包含沉淀、规则与规矩、设置空间的页面 chunk；这些空间的 chunk 在首次导航到对应路径时才被请求

#### Scenario: 直达刷新四个空间均可打开
- **WHEN** 用户在浏览器直接刷新 `/`、`/runs`、`/rules` 或 `/settings`
- **THEN** 服务端返回同一份 SPA 入口文档，前端路由渲染对应空间，不出现 404 或白屏

#### Scenario: 构建无超大 chunk 告警且模块数达标
- **WHEN** 在 `frontend/` 执行 `npm run build`
- **THEN** Vite 构建成功且输出中不含 `Some chunks are larger than 500 kB after minification` 告警，`N modules transformed` 的 `N` 不低于 1500

## MODIFIED Requirements

### Requirement: 控制台统一工作台层级、抽屉预览与增强纯 YAML 策略工作台
Web 控制台 SHALL 遵循统一的工作台交互规范（浅/深双主题一致）：
- 四大顶级空间（「今日」「沉淀」「规则与规矩」「设置」）及其所有子页签 MUST 共用统一版心容器（`PageShell`，基于 `--page-max-wide` 与一致的纵向间距），保证跨空间切换时页头标题坐标与内容边缘零偏移；
- 各页面一级子视图统一采用下划线标签栏（`UnderlineTabs`）；在多个面板之间切换的二级控件采用轻分段控件（`SegmentedControl`）；仅做状态筛选的分段控件 MUST 采用 `SegmentedFilterGroup`（`role="group"` 容器与带 `aria-pressed` 的按钮），消除多层胶囊嵌套；
- 所有切换面板的标签栏（含 `UnderlineTabs`、切换型 `SegmentedControl` 与其承载的面板）MUST 实现 WAI-ARIA Tabs 模式：容器 `role="tablist"`、每个标签 `role="tab"` 并带 `aria-selected` 与 `aria-controls`、每个面板 `role="tabpanel"` 并以 `aria-labelledby` 指回所属标签；标签与面板的 `id` MUST 由同一处规则成对派生；选中标签 `tabindex=0`、其余 `-1`（roving tabindex）；`←`/`→` 循环移动焦点并同步选中、`Home`/`End` 跳到首尾标签，鼠标点击同样切换；同一时刻 MUST 只挂载当前选中的面板，未选中的面板 MUST NOT 留在 DOM 中；
- 因切换标签而卸载面板前，用户尚未保存的输入 MUST 提升到页面级状态（或等价的跨挂载保留机制），使离开并返回该标签后草稿仍然存在；纯视图选择（当前选中客户端、筛选条件、子视图）不需要跨挂载保留；
- 沉淀队列、避坑规则、待拍板与资产保鲜统一采用紧凑列表与右侧详情抽屉（`SlideOverDrawer`，移动端自动切为底部浮层），支持 `↑`/`↓` 或 `J`/`K` 连续切条、共享滚动锁与 LIFO `Esc` 栈（含 IME 与非文本复选框保护）；
- 「执行规矩」升级为 60/40 且右侧预览可收起的纯 YAML 工作台，提供语法着色、默认开启中文软换行、同步行号对齐及基于 `editable_fields` 的可改/只读行号边条提示。

#### Scenario: 在执行规矩工作台以软换行与语法着色编辑 YAML
- **WHEN** 用户切换到「规则与规矩」的「执行规矩」页签并切换收起/显示右侧预览
- **THEN** 左侧 YAML 编辑器具备语法着色、软换行与可改/只读行标提示，行号与文本行保持同步对齐

#### Scenario: 标签栏可用键盘切换且只挂载当前面板
- **WHEN** 用户聚焦任一标签栏（一级页签、二级切换型分段控件或运行详情技术诊断页签）并按 `←`/`→`/`Home`/`End` 或点击另一个标签
- **THEN** 焦点与选中态同步移动，选中标签 `tabindex=0` 且带 `aria-selected="true"`，其 `aria-controls` 指向的面板存在并带 `role="tabpanel"` 与回指该标签的 `aria-labelledby`，其余标签 `tabindex=-1`，之前选中的面板已从 DOM 卸载

#### Scenario: 仅筛选分段控件使用按钮组语义
- **WHEN** 用户查看规则状态筛选、错题子视图筛选或资产保鲜筛选等只改变列表过滤条件的控件
- **THEN** 控件容器为 `role="group"`，按钮以 `aria-pressed` 表达按下状态，不出现 `role="tablist"` 或 `role="tab"`

#### Scenario: 切换标签后未保存草稿保留
- **WHEN** 用户在避坑规则新建表单、执行规矩 YAML 编辑器、设置「调度与审批」阈值或设置「目录、模型与通道」覆盖目录中输入内容，切换到其他页签后再切回
- **THEN** 刚才输入但未保存的草稿内容仍在，未被重置为服务端快照
