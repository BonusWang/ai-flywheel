# knowledge-write-gate Specification

## ADDED Requirements

### Requirement: Wiki 写门禁校验与扫描的扫描计数及目录缺失报错

Wiki 写门禁中会给出「通过 / 无问题」结论的校验、合并、构建与去重检查 SHALL 按 `repository-gate` 的集中阳性对照注册表登记必坏样本；会扫描目录或索引的检查在目标目录缺失时 MUST 显式报错，MUST NOT 返回干净或空结果。

- 项目实战卡扫描（`scan_project_practice_cards`）在目标项目目录不存在时 MUST 抛出 `WikiGateError`，不得返回空列表被读作「无重复实战卡」；
- 该扫描 MUST 支持回填扫描统计（实际项目目录、已扫描 Markdown 文件数、返回的卡片数），路由去重结论的 `evidence` MUST 记录 `practice_scan`（`project_dir`、`root`、`scanned_files`、`scanned_cards`）；
- validator、领域页校验、T5 适配、写后后检与去重 / 合并 / 构建检查器的每个问题码 MUST 在集中注册表中有对应的必坏样本，有干净样本的检查器同时登记干净样本；
- 门禁的 `normalize_planned_document` MUST 在返回规范化结果前再次校验：规范化后仍不合规的页面 MUST 返回 `None`（不交给审批），并在集中注册表中有必坏样本（映射器持续产出不合规页面 → 返回 `None`）与干净样本（真实映射器产出的落点通过校验）。

#### Scenario: 项目目录缺失时实践卡扫描报错

- **WHEN** 对不存在的项目目录调用 `scan_project_practice_cards`
- **THEN** 抛出 `WikiGateError`，不返回空列表

#### Scenario: 实践卡扫描回填并记录实际扫描数

- **WHEN** 路由去重对某项目执行实战卡扫描，目录内存在 2 篇笔记 Markdown 文件且其中 1 篇为有效实践卡
- **THEN** 扫描统计为 `scanned_files: 2`、`scanned_cards: 1` 并记录实际项目目录路径，路由证据 `practice_scan` 含项目目录名、扫描根路径与两个计数

#### Scenario: 每个 Wiki 校验问题码都有必坏样本

- **WHEN** 阳性对照自检运行
- **THEN** validator 与领域页校验源码中的每个 issue code、postflight 的每个问题码以及去重 / 合并 / 构建检查器都至少被其必坏样本命中 1 次

#### Scenario: 规范化后仍不合规的页面不返回落点

- **WHEN** 文档映射器产出的页面在规范化后仍不满足契约校验
- **THEN** `WikiGate.normalize_planned_document` 返回 `None`，注册表的必坏样本被拦截、干净样本返回通过校验的落点
