# repository-gate Specification

## Purpose
TBD - created by archiving change feat-deterministic-guardrails-rule-graduation. Update Purpose after archive.
## Requirements
### Requirement: 仓库门禁扫描根校验、扫描计数与最小扫描数下限

`scripts/verify_repo.py` 的每项检查 SHALL 校验其目标存在：仓库根必须具备仓库标记文件，任一目标缺失或扫描数量低于有依据的下限时 MUST 判定失败并说明原因，MUST NOT 输出「0 违规」或通过。凭据形态清单不可用时 MUST 失败关闭，MUST NOT 回退为空清单。每项检查结果 MUST 报告实际扫描根路径、扫描数量与命中数。

- 仓库根标记为 `pyproject.toml`、`backend/ai_flywheel/__init__.py`、`scripts/verify_repo.py`；缺失或不满足时扫描入口抛出 `ScanRootError`；
- 卫生扫描的最小文件数下限、pytest 最小通过数下限（全量与 `--core-only` 各一）、OpenSpec 最小校验条目数下限与前端构建最小转换模块数下限 MUST 以常量声明，并在注释中注明当前仓库规模的实测依据；
- pytest / OpenSpec / 前端构建 MUST 从输出解析实际计数，输出缺少计数行时判为失败；pytest 通过数低于下限或 OpenSpec 条目数低于下限时判为失败并写明下限。

#### Scenario: 扫描根缺失或不是仓库根时显式失败

- **WHEN** 卫生扫描入口收到不存在的目录，或一个缺少仓库标记文件的目录
- **THEN** 扫描入口抛出 `ScanRootError`，卫生检查判为失败并报告 `scanned: 0`，不报告干净

#### Scenario: 扫描数量低于下限时门禁失败

- **WHEN** 卫生扫描在某个具备仓库标记的根目录上只扫到低于最小文件数下限的文件，或 pytest / OpenSpec / 前端构建的实际计数低于各自下限
- **THEN** 对应检查判为失败，摘要写明实际计数与下限

#### Scenario: 凭据形态清单不可用时失败关闭

- **WHEN** 凭据形态来源无法导入，或导入后不提供任何凭据形态
- **THEN** 卫生检查以 `GateError` 判为失败，不回退为空模式清单

#### Scenario: 门禁结果输出实际扫描根与计数

- **WHEN** 任一项检查产生结果
- **THEN** 渲染输出包含实际扫描根路径、扫描数量与命中数（或对应通过 / 失败计数）

### Requirement: 仓库门禁的集中阳性对照注册表与目录缺失根守卫

仓库 SHALL 在单一位置登记「会给出干净 / 通过结论的检查器 → 已知必坏样本」，由 `scripts/verify_repo.py` 每次运行（含 `--core-only`）先执行这段自检；任一检查器对必坏样本返回 0 条 MUST 使门禁失败并在输出中指出是哪个检查器。注册表 MUST 同时登记目录缺失根守卫：目录缺失时扫描入口必须抛错而不是返回 0 条。

- 注册表 MUST 覆盖卫生检查家族（全部个人路径与身份模式、全部凭据标签、UTF-8 BOM、死代码标记、生产 sleep hook token、CHANGELOG 标题规则）、结构不变量家族（循环依赖、层级方向、插件隔离、共享叶子向上依赖、重复方法、mixin 冲突、遗留 shim、ad-hoc frontmatter、敏感度解析重复、前端直接 `fetch` / `EventSource` / `catch (any)` / `as any`）、Wiki 校验家族（validator 与领域页校验的每个 issue code）、Wiki 写后后检家族（脚本缺失、lint 失败、D2 失败、D2 阻断）与 Wiki 检查器家族（实践卡去重、领域页合并、领域页与事故卡构建、凭据形态、单表名校验）；
- 每个检查器家族 MUST 登记至少一个会输出干净 / 通过结论的样本（防止检查器恒报错），每个检查器 / 问题码 MUST 登记至少一个已知必坏样本；
- pytest MUST 断言注册表对活清单的覆盖完备：新增卫生模式、凭据标签、validator / postflight issue code 或检查器家族而未登记必坏样本时测试失败；
- 自检探针只使用内存样本或临时目录，MUST NOT 读取或写入真实知识库、数据库或个人配置。

#### Scenario: 每个登记检查器都能拦截其必坏样本

- **WHEN** 门禁运行阳性对照自检
- **THEN** 注册表中的每个必坏样本都至少得到 1 条发现；任一检查器得到 0 条时门禁判为失败，并在明细中列出该检查器 id 与原因

#### Scenario: 目录缺失根守卫成立

- **WHEN** 门禁运行根守卫检查
- **THEN** 每个登记的扫描入口在目标缺失、不是仓库根、凭据形态不可用、项目目录缺失、Schema 缺失、索引缺失或合同版本不支持时抛出预期错误，任一未抛出即门禁失败

#### Scenario: 活清单新增检查项未登记必坏样本时测试失败

- **WHEN** 仓库新增一个卫生模式、凭据标签、validator / postflight issue code 或检查器家族，而注册表没有对应的必坏样本
- **THEN** pytest 的注册表完整性测试失败并指出缺失项

