# control-plane-console Delta Specification

## MODIFIED Requirements

### Requirement: 分层蒸馏只读预览与手动执行接口
系统 SHALL 提供 `GET /api/site/dream` 与 `POST /api/site/dream/run` 接口：
- `GET /api/site/dream` MUST 严格只读，返回最近一次 `dream_completed` 审计记录（如有）与当前只读预览结果（候选休眠规则、超期经验卡、规则合并候选、未决分歧数与 `proposals` 建议清单），不得修改任何规则状态、经验卡状态或写入审计/快照；
- `POST /api/site/dream/run` 接受 `{ "dry_run": boolean }`：当 `dry_run` 为 `true` 时 MUST 执行只读预览且零副作用；当 `dry_run` 为 `false` 时 SHALL 执行 `run_dream_consolidation` 并刷新派生核心索引卡，返回本次蒸馏结果与审计摘要。

#### Scenario: 只读预览蒸馏不产生数据库写入
- **WHEN** 存在满足休眠条件的零命中试运行规则时，客户端调用 `GET /api/site/dream` 或 `POST /api/site/dream/run`（`dry_run: true`）
- **THEN** 返回 HTTP 200 与 `dry_run: true` 及待休眠规则候选清单，但该规则在数据库中的状态仍保持 `unverified_active` 且不新增 `dream_completed` 审计事件

#### Scenario: 手动执行蒸馏落盘并刷新核心索引卡
- **WHEN** 客户端调用 `POST /api/site/dream/run`（`dry_run: false`）
- **THEN** 返回 HTTP 200 与 `dry_run: false`，执行 Tier 1 休眠与过期标记、保存当周指标快照、记录 `dream_completed` 审计事件并刷新核心索引卡

### Requirement: 前端控制面首页与治理资产视图
Web 控制台 SHALL 采用极简 4 空间例外决策台导航骨架，并保持后端接口与核心治理能力零破坏：
- 一级导航为「今日 (`/`) / 沉淀 (`/runs`) / 规则与规矩 (`/rules`) / 设置 (`/settings`)」，侧边栏底部展示主题切换、实时同步状态、版本号与 `/llms.txt` 链接，并对旧路径（`/automations`、`/about`、`/workflows`、`/policies`、`/connect`、`/adapters`）执行无损自动重定向；
- 首页「今日」MUST 是两栏「今日行动台」：左栏「待我处理」只收纳等待人工介入的工作项（待审批、运行失败、阻塞/等待人工确认、可重试、等待补充信息），右栏「运行脉搏」回答系统是否健康；首页 MUST NOT 再以单栏卡片堆叠治理线索、核心健康指标条或大图表；
- 「规则与规矩」页面 SHALL 提供 `避坑规则`、`执行规矩`、`待拍板`、`知识保鲜` 四个高信号视图及共享核心索引卡（`FLYWHEEL-CORE.md`）预览重建入口，默认聚焦活跃规则与异常/待拍板项，并支持切换到历史或全量台账；
- 「沉淀」页面队列默认聚焦排队中与异常死信项（已结算/已排除/已撤回收进次级筛选，手工补录与按最新规则重筛收进页头更多菜单），批次展开默认展示结论日报与涉及对话，并将 P00–P07 八节点明细、噪音过滤漏斗、P02/P03 模型调用遥测及审计事件收入可折叠「技术诊断」区；
- 「设置」页面 SHALL 合并定时调度、审批分层、安全护栏、周五分层蒸馏、后台守护状态、目录/模型/通道配置与客户端接入指引为三个清晰视图。

#### Scenario: 四空间控制台与旧路径重定向可用
- **WHEN** 用户访问 `/`、`/runs`、`/rules`、`/settings` 以及历史路径 `/automations`、`/about`、`/policies`
- **THEN** 主导航呈现「今日 / 沉淀 / 规则与规矩 / 设置」四空间，历史路径自动跳转至对应新视图且无 404，核心索引卡与原地审批抽屉正常工作

#### Scenario: 今日页是两栏行动台
- **WHEN** 用户打开 `/` 且首页数据加载成功
- **THEN** 页面在共享页面框架内呈现左「待我处理」、右「运行脉搏」两栏；左栏列出待处理项或「当前无需介入」，右栏展示总体状态、定时调度、当前运行、队列水位与最近一次运行；首页不出现核心健康指标条、治理线索列表或完整日志

### Requirement: 前端页面模块化拆分与行为保持
Web 控制台 SHALL 将核心页面拆分为职责单一的展示组件，页面容器只承担数据加载、状态编排与事件处理：
- 「沉淀」页面的审批抽屉、队列详情抽屉、节点诊断详情、手工补录表单、批次状态徽标、噪音过滤漏斗与批次流水线行 MUST 各自成独立组件；
- 「规则与规矩」页面的避坑规则、执行规矩 YAML 工作台、待拍板与知识保鲜以及核心索引卡弹窗 MUST 各自成独立组件；
- 核心索引卡弹窗 MUST 由「规则与规矩」页面承载；「今日」页面 MUST NOT 再渲染核心索引卡入口；
- 「今日」页面的加载与数据状态（`homeLoad.ts` / `useHomeData.ts` / `HomeStateViews.tsx`）、待处理项投影与类型注册表（`projectPending.ts` / `pendingKinds.ts`）、运行脉搏（`pulseModel.ts`）、两栏布局（`ActionDesk.tsx` / `PendingList.tsx` / `RunPulse.tsx`）与详情抽屉（`PendingDrawer.tsx` / `drawerModel.ts`）MUST 各自成独立模块，投影与健康推导 MUST 是可在浏览器外单测的纯函数；
- 拆分后页面容器 MUST 保持在可读规模内（「沉淀」`RunsPage.tsx` < 400 行、「规则与规矩」`GovernancePage.tsx` < 300 行、「今日」`HomePage.tsx` < 300 行），且不改变任何后端接口、请求参数或数据契约。

#### Scenario: 精简重构后核心决策链路与容器规模保持
- **WHEN** 用户在「今日」打开待处理项详情抽屉并批准、驳回或重试，或在「沉淀」拉起专注分栏审批抽屉并勾选计划写入，或在「规则与规矩」切换四个页签执行规则状态迁移、待拍板处置、保鲜台账更新与策略 YAML 保存
- **THEN** 所有写入与状态迁移照常调用既有后端接口、保持 `data-testid="feishu-link-status"` 唯一性与 `initCount` 重建语义，且 `RunsPage.tsx` < 400 行、`GovernancePage.tsx` < 300 行、`HomePage.tsx` < 300 行

### Requirement: 全站轨迹与治理列表统一支持创建时间倒序、检索筛选与分页
控制面所有轨迹与治理列表（`/workflows` 批次、`/automations` 执行历史、`/rules` 避坑规则/错题与分歧/知识保鲜/证据台账）SHALL 默认按创建时间倒序排列，提供关键词检索与状态筛选，并默认按每页 10 条分页（支持 10/20/50 切换）。

#### Scenario: 批次轨迹超过 10 条时按每页 10 条分页并支持筛选
- **WHEN** `/workflows` 加载超过 10 个批次记录
- **THEN** 列表默认按创建时间倒序仅展示第 1 页的 10 条记录，并提供翻页控件、状态/触发方式筛选与关键词查询；后端 `GET /api/site/runs` MUST 返回足额历史与 `total` 总数。

### Requirement: 控制台统一工作台层级、抽屉预览与增强纯 YAML 策略工作台
Web 控制台 SHALL 遵循统一的工作台交互规范（浅/深双主题一致）：
- 四大顶级空间（「今日」「沉淀」「规则与规矩」「设置」）及其所有子页签 MUST 共用统一版心容器（`PageShell`，基于 `--page-max-wide` 与一致的纵向间距），保证跨空间切换时页头标题坐标与内容边缘零偏移；
- 各页面一级子视图统一采用下划线标签栏（`UnderlineTabs`）；在多个面板之间切换的二级控件采用轻分段控件（`SegmentedControl`）；仅做状态筛选的分段控件 MUST 采用 `SegmentedFilterGroup`（`role="group"` 容器与带 `aria-pressed` 的按钮），消除多层胶囊嵌套；
- 所有切换面板的标签栏（含 `UnderlineTabs`、切换型 `SegmentedControl` 与其承载的面板）MUST 实现 WAI-ARIA Tabs 模式：容器 `role="tablist"`、每个标签 `role="tab"` 并带 `aria-selected` 与 `aria-controls`、每个面板 `role="tabpanel"` 并以 `aria-labelledby` 指回所属标签；标签与面板的 `id` MUST 由同一处规则成对派生；选中标签 `tabindex=0`、其余 `-1`（roving tabindex）；`←`/`→` 循环移动焦点并同步选中、`Home`/`End` 跳到首尾标签，鼠标点击同样切换；同一时刻 MUST 只挂载当前选中的面板，未选中的面板 MUST NOT 留在 DOM 中；
- 因切换标签而卸载面板前，用户尚未保存的输入 MUST 提升到页面级状态（或等价的跨挂载保留机制），使离开并返回该标签后草稿仍然存在；纯视图选择（当前选中客户端、筛选条件、子视图）不需要跨挂载保留；
- 沉淀队列、避坑规则与待拍板统一采用紧凑列表与右侧详情抽屉（`SlideOverDrawer`，移动端自动切为底部浮层），支持 `↑`/`↓` 或 `J`/`K` 连续切条、共享滚动锁与 LIFO `Esc` 栈（含 IME 与非文本复选框保护）；知识保鲜的知识笔记列表 MUST 采用紧凑列表，点击笔记 MUST 以阅读弹窗（`role="dialog"`）打开全文并沿用共享滚动锁与 LIFO `Esc` 栈，MUST NOT 渲染 Skill 详情抽屉；
- 「执行规矩」升级为 60/40 且右侧预览可收起的纯 YAML 工作台，提供语法着色、默认开启中文软换行、同步行号对齐及基于 `editable_fields` 的可改/只读行号边条提示；
- 「今日」页 MUST 在 `PageShell` 的统一版心内以桌面宽屏两栏布局呈现（只做桌面宽屏，不做窄屏适配），继续使用现有主题令牌并保持浅色、深色与跟随系统主题切换可用；状态色语义固定为绿色表示正常、琥珀色表示需要关注、红色表示失败或阻塞、蓝色表示可操作；首页 MUST 去掉装饰性渐变、无意义徽标与大图表，以列表而非时间线呈现待处理项。

#### Scenario: 在执行规矩工作台以软换行与语法着色编辑 YAML
- **WHEN** 用户切换到「规则与规矩」的「执行规矩」页签并切换收起/显示右侧预览
- **THEN** 左侧 YAML 编辑器具备语法着色、软换行与可改/只读行标提示，行号与文本行保持同步对齐

#### Scenario: 标签栏可用键盘切换且只挂载当前面板
- **WHEN** 用户聚焦任一标签栏（一级页签、二级切换型分段控件或运行详情技术诊断页签）并按 `←`/`→`/`Home`/`End` 或点击另一个标签
- **THEN** 焦点与选中态同步移动，选中标签 `tabindex=0` 且带 `aria-selected="true"`，其 `aria-controls` 指向的面板存在并带 `role="tabpanel"` 与回指该标签的 `aria-labelledby`，其余标签 `tabindex=-1`，之前选中的面板已从 DOM 卸载

#### Scenario: 仅筛选分段控件使用按钮组语义
- **WHEN** 用户查看规则状态筛选、错题子视图筛选或知识保鲜筛选等只改变列表过滤条件的控件
- **THEN** 控件容器为 `role="group"`，按钮以 `aria-pressed` 表达按下状态，不出现 `role="tablist"` 或 `role="tab"`

#### Scenario: 切换标签后未保存草稿保留
- **WHEN** 用户在避坑规则新建表单、执行规矩 YAML 编辑器、设置「调度与审批」阈值或设置「目录、模型与通道」覆盖目录中输入内容，切换到其他页签后再切回
- **THEN** 刚才输入但未保存的草稿内容仍在，未被重置为服务端快照

#### Scenario: 今日页在统一版心内两栏呈现且跟随主题
- **WHEN** 用户在桌面宽屏打开 `/` 并在浅色、深色、跟随系统之间切换主题
- **THEN** 今日页内容位于与其他三个空间相同的版心内，两栏横向排列，浅色与深色配色随主题切换，状态色继续保持绿/琥珀/红/蓝四类语义

## REMOVED Requirements

### Requirement: Skill 实效账本只读查询接口
**Reason**: Skill 使用情况监控整体退役，「资产保鲜」更名「知识保鲜」不再展示 Skill 使用效果，`GET /api/site/skills` 没有其他消费者。
**Migration**: 删除列表接口；Skill 正文预览保留在 `GET /api/site/skills/{skill_name}/preview`，Skill 登记与本地探测由设置页使用的 `GET /api/site/connect`（`probed_skills`）提供。

### Requirement: Skill 实效账本与经验卡保鲜口径与探测/健康卡一致
**Reason**: 该要求的前半（`GET /api/site/skills` 合并实效账本与本地探测）随 Skill 使用监控一并退役；经验卡保鲜一致性保留并改由「经验卡保鲜口径与探测/健康卡一致」承载。
**Migration**: 无 Skill 账本合并接口；知识部分见新增的「经验卡保鲜口径与探测/健康卡一致」。

### Requirement: Skill 使用实效仅将显式失败计入失败次数
**Reason**: `record_outcome` 不再向 `skill_assets` 归因 `used_skills`，计数与健康态冻结，该口径不再成立；仅保留 v5 一次性启动修复。
**Migration**: 由「回执 Skill 归因停记与存量计数冻结」取代：`used_skills` 继续随 outcome 保存但不驱动台账，启动修复保持不变。

## ADDED Requirements

### Requirement: 控制台知识保鲜视图与 Skill 使用监控退役
`/rules` 的第四个页签 SHALL 更名为「知识保鲜」，页签键与深链 `?tab=assets` 保留：
- 面板 MUST 只包含「知识笔记保鲜期」单栏并占满整行，MUST NOT 渲染「Skill 使用效果」栏、Skill 计数、Skill 状态筛选、Skill 详情抽屉或顶部 Skill 摘要；
- 页签数字 MUST 等于待复核（`is_expired` 且未归档）知识笔记数；页签未加载时的提示点 MUST 只在 `growth-metrics.live.expired_card_count > 0` 时出现，其说明 MUST 只提及待复核笔记；
- `/rules` 深链 MUST 支持 `tab` 与 `doc` 查询参数；前端 MUST NOT 生成或消费 `skill` 查询参数，旧链接中的 `skill=` 被忽略；
- 周五蒸馏卡片 MUST NOT 显示「Skill 提醒」计数，说明文案 MUST NOT 提及 Skill 使用监控。

#### Scenario: 知识保鲜页签只有知识笔记一栏且计数只算待复核笔记
- **WHEN** 维护者打开 `/rules` 并切换到「知识保鲜」页签，待复核知识笔记为 2 篇
- **THEN** 页签名为「知识保鲜」且数字为 2，面板只有「知识笔记保鲜期」一栏，不出现「Skill 使用效果」栏、Skill 状态筛选或 Skill 的「调用 / 成功回执 / 失败」计数，标题右侧的「待复核 2 / N」与页签数字一致

#### Scenario: 旧 Skill 台账行不再影响页签计数与提示点
- **WHEN** 知识库没有待复核笔记，而 `skill_assets` 仍有 `failing` 或 `stale` 行
- **THEN** 页签数字为 0，未加载时的提示点不出现，面板显示没有待复核项

#### Scenario: skill 查询参数退役而 doc 参数继续生效
- **WHEN** 用户访问 `/rules?tab=assets&doc=expired&skill=stale`
- **THEN** 页面打开「知识保鲜」并应用 `doc=expired` 筛选，`skill` 参数被忽略；导航后生成的 URL 不再包含 `skill=`，仍可包含 `tab` 与 `doc`

### Requirement: 控制面 Skill 使用监控接口与周五蒸馏输出退役
控制面 SHALL 退役 Skill 使用监控的读取与输出路径，同时保留 Skill 的登记与生命周期：
- `GET /api/site/skills` MUST 退役并不再注册；`GET /api/site/skills/{skill_name}/preview` 保留；
- `GET /api/site/growth-metrics` 的 `live` MUST NOT 包含 `stale_skill_count`；同一响应的快照行（`latest_snapshot` 与 `history` 各项）以及 `POST /api/site/dream/run`（`dry_run: false`）结果中的 `snapshot` MUST NOT 包含该键。`flywheel_metrics_snapshots` 表的该列保留：新写入的快照 MUST 存 0，存量行的值 MUST NOT 被修复；
- `GET /api/site/dream` 的只读预览与 `POST /api/site/dream/run` 的结果 MUST NOT 包含 `skill_alerts`、`skill_health_sync`，`proposals` MUST NOT 含以「Skill 清理/检修建议」开头的条目；`dream_completed` 审计事件摘要与 payload MUST NOT 含 Skill 健康态统计；
- 周五蒸馏（预览与执行）MUST NOT 改写 `skill_assets` 的 `health_state` 或计数；`capabilities.skills_dirs` 的本地探测、登记与 `retired` / 恢复生命周期保持。

#### Scenario: Skill 列表接口退役而预览接口保留
- **WHEN** 客户端请求 `GET /api/site/skills`
- **THEN** 返回 404；请求 `GET /api/site/skills/{skill_name}/preview` 仍按既有契约返回 Skill 正文预览（不存在时为 404）

#### Scenario: 增长指标不再输出 Skill 闲置数
- **WHEN** 客户端请求 `GET /api/site/growth-metrics`
- **THEN** `live` 含 `expired_card_count` 等既有字段，MUST NOT 含 `stale_skill_count`

#### Scenario: 存量快照行不再输出 Skill 闲置数且不被修复
- **WHEN** 数据库中某条 `flywheel_metrics_snapshots` 行的 `stale_skill_count` 仍留有退役前的非零值，客户端请求 `GET /api/site/growth-metrics`
- **THEN** `latest_snapshot` 与 `history` 中该行的其余字段照常返回，但 MUST NOT 含 `stale_skill_count` 键；数据库中该行的值保持不变，此后新写入的快照在该列存 0

#### Scenario: 周五蒸馏不输出也不改写 Skill 监控字段
- **WHEN** 存在 `health_state = 'failing'` 或长期零调用的 `skill_assets` 行，客户端调用 `GET /api/site/dream` 或 `POST /api/site/dream/run`
- **THEN** 返回体不含 `skill_alerts` 与 `skill_health_sync`，`proposals` 无 Skill 清理/检修建议，执行后这些 `skill_assets` 行的计数与 `health_state` 保持原样

#### Scenario: 本地 Skill 探测与退役生命周期不受影响
- **WHEN** `capabilities.skills_dirs` 中的某个本地 Skill 目录被移除后再恢复，并重新初始化运行时
- **THEN** 该 Skill 的 `skill_assets` 行先变为 `retired`，目录恢复后回到 `active`；探测到的 Skill 仍可由预览接口读取

### Requirement: 回执 Skill 归因停记与存量计数冻结
系统 SHALL 在 `record_outcome` 中继续接受并在 outcome 记录与回执载荷中保存 `used_skills`，但 MUST NOT 据此写入 `skill_assets`：
- `record_outcome` MUST NOT 增减任何 `skill_assets` 行的 `invoke_count`、`verified_pass_count`、`fail_count`、`last_used_at` 或 `health_state`，也 MUST NOT 为 `used_skills` 中未登记的 Skill 新建行；
- 既有 `skill_assets` 行的计数与 `health_state` MUST 原样冻结（不做数据修复）；`upsert_skill_asset` 只同步登记元数据并处理「本地目录回来且 `source_dir` 非空 → `active`」的生命周期回退，不再以 `fail_count` 为条件；
- 既有 v5 一次性启动修复 MUST 保持：对与不可变 `outcomes` 台账相比完全符合旧口径（`partial` / `unverified` 被计入 `fail_count`）的 `skill_assets` 行幂等回正 `fail_count` 与 `health_state`，MUST NOT 篡改无 `outcomes` 支撑的手工记录。

#### Scenario: 带 used_skills 的回执不再改写 Skill 台账
- **WHEN** 客户端以 `used_skills = ["demo-skill"]` 提交 `status` 为 `success`、`failed`、`partial` 或 `unverified` 的验收结果，且 `demo-skill` 已登记
- **THEN** outcome 记录与回执载荷保留 `used_skills`，而 `demo-skill` 的 `invoke_count`、`verified_pass_count`、`fail_count`、`last_used_at` 与 `health_state` 全部保持不变

#### Scenario: 未知 Skill 不再因回执自动建档
- **WHEN** 客户端用从未登记、也没有本地 `source_dir` 的 Skill 名提交 `record_outcome`
- **THEN** `skill_assets` 不新增该 Skill 的行

#### Scenario: 存量旧口径计数在启动时仍幂等回正
- **WHEN** 存量数据库中某 Skill 对应 1 条 `success` 与 3 条 `partial` 验收记录，且其 `skill_assets` 仍保留旧口径写出的 `invoke_count = 4`、`verified_pass_count = 1`、`fail_count = 3`、`health_state = "failing"`，随后重新初始化 `FlywheelDB`
- **THEN** 该 Skill 自动回正为 `invoke_count = 4`、`verified_pass_count = 1`、`fail_count = 0`、`health_state = "active"`，再次初始化时不产生额外变更；同期未关联 `outcomes` 的手工记录保持原状

### Requirement: 经验卡保鲜口径与探测/健康卡一致
`GET /api/site/knowledge` SHALL 合并 `freshness_map` 中的全部过期/受管卡片，使其待复核数与 `growth-metrics.live.expired_card_count` 一致。

#### Scenario: 过期经验卡不在最新 100 篇文档内时仍完整计入并展示
- **WHEN** 挂载知识库超过 100 篇文档且存在位于 100 篇之后的过期经验卡
- **THEN** `GET /api/site/knowledge` MUST 包含所有 `is_expired=True` 的卡片，控制台「知识保鲜」页签的待复核计数与 `growth-metrics.live.expired_card_count` 一致
