# repository-gate Delta Specification

## ADDED Requirements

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
