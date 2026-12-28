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

本条关于「单一位置登记」与「每个检查器登记必坏样本」的要求，仅适用于 `scripts/verify_repo.py` 的静态门禁检查器及其 `scripts/guardrail_registry.py` 注册表；运行期烟测 `scripts/verify_smoke.py` 是独立的第二道运行期门禁，其对照（必坏样本与干净样本）随每次运行先执行并写在脚本内，不登记进该注册表，其检查器不在本条的登记范围内。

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

### Requirement: 仓库级验证 Skill 与隔离的运行期烟测

仓库 SHALL 提供 `.claude/skills/verify/SKILL.md` 作为提交与开 PR 前的验证入口，并配套 `scripts/verify_smoke.py` 在临时 base-dir 与空闲端口上启动真实 CLI、FastAPI `serve` 与 MCP stdio 产物，覆盖空、格式错误、超长、缺失配置、知识根缺失失败关闭、重复幂等调用、畸形 MCP 输入与进程中断清理等边界；任一检查失败时脚本 MUST 以非零退出码结束并逐项输出 PASS / FAIL。烟测 MUST NOT 访问或写入正在运行服务的端口、真实数据库或本地配置。脚本 MUST 在每次运行真实检查前执行阳性对照，证明检查器在服务不可达、返回 5xx、返回错误形状或错误版本时判定失败；Skill MUST 规定任一步失败立即停下并报告原始错误，不得宣称已验证或开 PR。

- 静态门禁 MUST 引用 `scripts/verify_repo.py`（含卫生、OpenSpec、pytest 与可选前端构建），不重复实现其检查；
- 纯文档改动 MAY 跳过运行期烟测，但 MUST 仍运行静态门禁并在证据中标明跳过原因；
- 子进程 MUST 使用临时 base-dir 与跳过默认服务端口的空闲端口，并清除 `FLYWHEEL_*` 环境变量；
- 阳性对照 MUST 同时包含必坏样本与干净样本，防止检查器恒绿或恒红。

#### Scenario: 全部检查通过

- **WHEN** 在隔离的临时环境运行 `python scripts/verify_smoke.py`
- **THEN** 阳性对照全部命中，每项真实检查输出 PASS，脚本退出码为 0，且结束后无遗留子进程、端口已释放、临时数据库 `integrity_check=ok`

#### Scenario: 检查器失去失败检测能力时门禁失败

- **WHEN** 健康探针面对不可达端口、HTTP 500、错误形状、错误版本或非 JSON 响应
- **THEN** 阳性对照判定探针失败；控制项不成立时脚本 MUST NOT 运行真实检查并以非零退出码结束

#### Scenario: 边界输入或失败关闭被破坏时门禁失败

- **WHEN** 畸形 YAML 配置、超长策略 YAML、缺失知识根或重复调用不再按契约表现为干净拒绝 / 失败关闭 / 幂等，或返回 5xx
- **THEN** 对应检查输出 FAIL 并附原始摘要，脚本以非零退出码结束

#### Scenario: 验证入口如实报告证据

- **WHEN** 按 `.claude/skills/verify/SKILL.md` 执行静态门禁与运行期烟测
- **THEN** 报告逐条以 [real] / [test] / [static] / [unknown] 标注证据等级与来源，写明未验证范围；任一步失败即停止并原样给出错误

