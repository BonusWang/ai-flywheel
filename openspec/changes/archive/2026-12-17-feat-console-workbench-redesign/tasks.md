# Tasks: feat-console-workbench-redesign

- [x] 1.1 切换至 4 空间主导航骨架（`今日 / 沉淀 / 规则与规矩 / 设置`）与旧路径自动重定向，退役 `AboutPage.tsx`，迁移枚举标签至 `lib/labels.ts`，同步更新 2 处历史单测、`AGENTS.md`、`openspec/config.yaml` 与 OpenSpec 变更契约 【test】
- [x] 2.1 重塑空间 ①「今日」（`HomePage.tsx` + `components/home/*`）：单栏行动台、移除右侧栏与全量笔记列表（删除 `RecentNotesCard.tsx`）、移除错题观察池主指标、顶栏运行脉搏 + 快捷动作、待审批原地拉起 `BatchApprovalDrawer`、3 项核心数字 + 最近 1 批精简结论 【test】
- [x] 2.2 重塑空间 ②「沉淀」（`RunsPage.tsx` + `components/workflows/*`）：队列默认聚焦「排队中 + 死信」（历史态收进下拉、补录与重筛收进页头 `···`）、批次行去 8 节点圆点直出结论摘要、8 节点/漏斗/Token 遥测/审计事件折叠进「技术诊断」、保持 `RunsPage.tsx` < 400 行与专注分栏审批抽屉 【test】
- [x] 2.3 重塑空间 ③「规则与规矩」（`GovernancePage.tsx` + `components/rules/*`）：精简为 4 Tab（`避坑规则` 默认活跃/停放、`执行规矩` 提权第 2 位、`待拍板` 合并高危错题/分歧/孤儿线索、`资产保鲜` 默认异常 Skill + 过期笔记），删除 `OutcomesLedgerTab.tsx`，保持 `GovernancePage.tsx` < 300 行 【test】
- [x] 2.4 重塑空间 ④「设置」（`SettingsPage.tsx` + `components/connect/*` + `components/automations/*`）：合并原「自动化调度」与「接入与设置」为 3 Tab（`调度与审批` 含护栏/周五精简/底部 2 行守护状态、`目录、模型与通道`、`客户端接入`），删除 `AutomationsPage.tsx`、`AutomationsHistorySection.tsx`、`ConnectSandboxTab.tsx` 【test】
- [x] 3.1 运行 `python scripts/verify_repo.py --frontend`（卫生 + `openspec validate --all --strict` + 全量 `pytest` + `npm run build`）确认 4 项全绿且零残留死文件 【test】
- [x] 4.1 启动隔离端口 `127.0.0.1:18765` 守护服务，执行真实浏览器桌面（1440×900 浅/深双主题）与移动端（390×844）全空间验收（含旧路径重定向与首页原地审批） 【real】
- [x] 5.1 派独立只读 Agent 完成端到端反例终审并清零 Blocker / Major 问题 【real】
