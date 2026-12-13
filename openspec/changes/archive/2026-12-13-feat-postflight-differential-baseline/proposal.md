# Proposal: Differential Postflight With a Pre-Write Baseline

## Why

写后钩子（D2 postflight）背后的合同校验器判断的是**整个挂载知识库**。只要库里存在一条与本次写入无关的存量 error，每一次写入都会被阻断——一条过期合同行的爆炸半径是此后所有写入。

真实事故（2026-11-30，D2 gate 证据 `20261130T121051Z`）：挂载 Wiki 的仓库目录经批准从 117 个身份扩到 120 个，但另一仓库的校验器仍写死 117。两小时后日常沉淀批写入一篇与目录毫无关系的实战笔记，D2 以 `GITHUB_JSON_IDENTITY_COUNT_DRIFT` 阻断，新文件被回滚删除、批次 `FAILED`、会话退回 pending。此后每一次写入都会同样失败，直到有人手工把常量改成 120。

现有逃生口都不覆盖这一类：

- index 漂移自动重试只认 `INDEX_*` 八个码；
- 已登记治理债指纹要求 registry 存在且 `code|file` 集合完全相等——事发机器上 registry 文件不存在，该通道恒返回「未命中」；
- 11-28 为「索引正文条目缺失」引入的 write-set 分级（write-set 内 error、存量 warning）只作用于那一条规则，没有成为写后钩子的通用判定。

根因不在某一条校验规则，而在**判定语义**：写后门禁应当回答「这次写入有没有把库变差」，而不是「全库现在是否完美」。后者是夜间审计的职责。

## What Changes

1. `KnowledgeSinkConfig` 新增 `postflight_baseline`（默认 `false`，环境变量 `FLYWHEEL_POSTFLIGHT_BASELINE`）。关闭时契约与今天逐字节一致。
2. 开启后，sink 在**写第一个字节之前**以 `--phase pre` 调用同一个写后钩子（只读：钩子不得 lint 改写、不得 sync），把钩子输出的 issue 清单 JSON 作为写前基线保存到门禁证据目录（`d2-pre-<ts>.json`）。
3. 写后调用追加 `--baseline <path>`。钩子据此做差分：只对「相对基线新增的 error」与「落在 write-set 文件上的 error」阻断；其余为存量债 → 钩子以 rc 0 放行并在诊断里标 `status: WARN`、`fail_reason: validator_failed_standing_debt_only`。
4. 引擎把该 WARN 如实上浮为门禁 warning（含存量条数与问题码），证据里的 `postflight.baseline` 记录基线路径；写前基线取不到时记 warning 并回退到严格全库判定，绝不猜一个基线。
5. 引擎保持通用：只转发 `--phase` 与 `--baseline`，不理解任何具体校验规则。

## Capabilities

### Modified Capabilities
- `knowledge-write-gate`: 写后钩子的中性配置名与遗留别名（新增写前阶段）；新增「差分后检的写前基线」需求。

## Impact

- 后端：`config.py`（新键 + env 映射）、`adapters/wiki/postflight.py`（`run_preflight`、`run_postflight(baseline=)`、WARN 上浮）、`adapters/wiki/gate.py`（薄封装）、`adapters/knowledge.py`（写前取基线、写后传入）
- 配置模板：`flywheel.yaml.example`
- 测试：`tests/test_wiki_gate_and_metrics.py` 新增 4 例（默认关闭单次调用、开启后 pre→post 基线传递与 WARN、写前失败回退、env 开关）
- API / 数据库 / 前端：无变更
- 配套（仓库外）：写后钩子脚本需实现 `--phase pre` 与 `--baseline`；本次随个人装备仓库同步交付
