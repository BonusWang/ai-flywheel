# Design: feat-console-workbench-redesign

## Architecture Decisions

### 1. 4 空间例外决策台骨架与历史路由重定向
- **决定**：将左侧主导航收缩为 4 个正交空间——`今日 (/)`、`沉淀 (/runs)`、`规则与规矩 (/rules)`、`设置 (/settings)`；退役独立 `AboutPage`、`AutomationsPage`、`AutomationsHistorySection`、`ConnectSandboxTab`、`OutcomesLedgerTab`、`RecentNotesCard`。
- **兼容策略**：`App.tsx` 的 `parseLocation` 将全部旧路径（`/automations`、`/scheduler`、`/about`、`/workflows`、`/policies`、`/connect`、`/adapters`、`tab=clues`、`tab=outcomes`、`tab=test`）通过 `history.replaceState` 无损重定向到新位置，且不删除后端 `/api/site/about`、`/api/site/outcomes` 路由。

### 2. 「今日」单栏行动台与原地审批
- **决定**：取消首页双栏右侧卡与 8 篇最近笔记列表，改为单栏高信噪比结构（运行脉搏 + 快捷动作 → 待我拍板例外清单 → 3 项核心数字 + 最近 1 批精简结论）；首页点击待审批项直接原地打开共享 `BatchApprovalDrawer`，审批通过/放弃后原地刷新全局态势。
- **取舍**：避免用户在首页和沉淀页之间来回跳转，同时消除「错题观察池 61 条」与「最近笔记」制造的非行动噪音。

### 3. 「沉淀」默认聚焦待处理 + 工程细节折叠诊断
- **决定**：队列默认以 `queued`（加上存在时的 `dead_letter`）为主视角，把 `processed`/`excluded`/`withdrawn` 移入次级筛选下拉，把 `手工补录` 与 `按最新规则重筛` 收进页头 `···` 菜单；批次行不再平铺 8 节点圆点，改直出状态、日期、审查数与产出/失败一句话，展开后默认看本批日报与涉及对话，将 8 节点进度、`NoiseFunnelStrip`、`call_telemetry` 与原始操作记录统一收入折叠「技术诊断」面板。

### 4. 「规则与规矩」4 个高信号 Tab + 提权执行规矩
- **决定**：删除纯机器只读流水 `OutcomesLedgerTab`（将 `CHECK_KIND_LABELS` / `CHECK_RESULT_LABELS` 迁至 `lib/labels.ts`），将「执行规矩」提权为第 2 个 Tab；`避坑规则` 默认筛选活跃/试运行/停放，`待拍板` 合并高危错题 + 未决分歧 + 需人工处置的孤儿线索（观察池全量与自动结算线索放次级切换），`资产保鲜` 默认筛选异常 Skill（`failing || stale`）+ 过期笔记（可一键切全量）。

### 5. 「设置」统一 3 Tab 消除调度与安全护栏割裂
- **决定**：将定时总开关、可视化 Cron、漏跑可观测、智能审批分层、4 项安全护栏开关、周五蒸馏预览/执行与底部 2 行后台守护状态统一收进 `设置 -> 调度与审批`（Tab 1），`目录、模型与通道`（Tab 2）专注一次性基础路径/模型/飞书配置，`客户端接入`（Tab 3）专注各 AI 工具接入指引。

### 6. 共享交互原语与无障碍守卫
- 共享引用计数滚动锁（`lib/scrollLock.ts`）、单栈 LIFO `Escape` 处理与 IME 守卫（`lib/overlayEscape.ts`）、排除非文本 `<input>`（如 checkbox）的 `isTextEditableTarget`（`lib/useListKeyboardNav.ts`），保证抽屉/弹窗/二次确认按钮/键盘流零冲突。

## Verification Strategy
- 【test】运行 `python scripts/verify_repo.py --frontend`（卫生 + `openspec validate --all --strict` + 全量 `pytest` + `npm run build`）全绿。
- 【real】在隔离端口 `127.0.0.1:18765` 启动 `flywheel serve`，执行桌面 `1440×900`（浅色 + 深色）与移动端 `390×844` 真机浏览验收（含旧路径重定向与原地审批验证），随后派独立只读 Agent 完成反例终审。
