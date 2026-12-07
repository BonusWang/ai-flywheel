# 方法论参考：协作闭环概念边界与验证分级

> 本文是人读的方法论参考，**不是运行时策略**：它不在 `profile/policies/` 的策略发现目录里，
> 没有任何代码读取它。需要机器可判定的行为时，请看下面的"机器合同在哪里"。

## 1. 五个概念的边界

| 概念 | 是什么 | 不是什么 |
|---|---|---|
| 回顾（review） | 盘点事实：做了什么、交付了什么、漏了什么 | 不是原因分析 |
| 复盘（retrospective） | 分析原因：为什么错、为什么返工、机制缺口在哪里 | 不是知识入库 |
| 沉淀（sedimentation） | 知识入库：权威落点、查重、写集、回读验证 | 不是改机制 |
| 优化（optimization） | 改机制或产物：改规则、Skill、流程、代码或配置 | 不是再验证 |
| 迭代（iteration） | 用真实任务再验证：确认旧知识仍有效，复发即降级修订 | 不是一次性的验收 |

一条经验从"看见"到"改掉机制"要依次经过这五步；跳步时最常见的问题是
把"流程走完"当成"产物完成"，或把"止血"当成"根因修复"。

## 2. 验证分级

| 级别 | 含义 | 能用来声明什么 |
|---|---|---|
| `real` | 真实运行观测：真实命令、真实接口 / MCP 调用、真实浏览器验证 | 可以声明"已生效" |
| `test` | 自动化单元测试或回放用例通过 | 可以声明"有回归保护" |
| `static` | 仅静态代码阅读、类型检查或逻辑推演 | 只能声明"读下来是这样" |
| `unknown` | 未观测或缺少证据 | 必须如实暴露 |

声明"已修复"至少需要 `test` 级证据；涉及写入链路、接口或脚本的改动需要 `real` 级证据。
下结论前，先核对手里证据的级别是否达到该结论要求的级别；达不到就写明缺口与未知。

## 3. 机器合同在哪里

| 想判定的行为 | 权威来源 |
|---|---|
| 证据级别与回执校验 | `backend/ai_flywheel/models.py` 的 `VerificationKind` / `CheckResult` / `OutcomeStatus`，`core/receipts.py` 的提交期门禁 |
| 证据是否充分 | `core/receipts.py::validate_outcome_request`（空证据 real pass、必填项未过标 success 为固定不变量） |
| 规则如何被再验证 | `core/activation.py::revalidate_from_outcome` 与 `core/pipeline/stage_post_approval.py` 的规则结算 |
| 批次阶段与副作用边界 | `AGENTS.md` 第 3 节的 P00–P07 矩阵、`core/pipeline/constants.py` 的 `NODE_TEMPLATES` |
| 复盘建议如何分级 | `core/retro_advisory.py::advise_retro_item`（按信号类型与证据字段，不按字面词） |
| 反偷懒纪律与阈值 | `profile/policies/anti_laziness.yaml`、`profile/policies/hard_gates.yaml` |

## 4. 演进说明

本文件由原先的 `profile/policies/loop_contract.yaml` 迁出。原文件在策略发现目录里声明了
`enabled: true`，但其中的 `concept_boundaries` 与 `verification_kinds` 没有任何运行时消费者，
"已加载"看起来像"已执行"。迁出后，策略目录里的每一份策略都有真实消费者
（可通过 MCP 资源 `flywheel://policies/active` 的 `_runtime_consumers` 核对）。
