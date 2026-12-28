# Change: feat-verify-skill

## Why

仓库已有 `scripts/verify_repo.py`（阳性对照、卫生扫描、OpenSpec 校验、pytest、可选前端构建）与 `AGENTS.md` 里的验证约定，但提交与开 PR 前没有一份统一入口告诉贡献者「先跑什么、运行期烟测怎么跑、结果怎么如实写」。运行期产物（CLI `doctor`、FastAPI `serve`、MCP stdio）也没有自动化、确定性的冒烟与破坏性边界检查：知识根缺失是否失败关闭、畸形 / 超长输入是否被结构化拒绝、重复调用是否幂等、进程中断后是否释放端口且临时库完好，目前只能靠人工记忆。

本变更新增仓库级 `verify` Skill 入口与隔离的运行期烟测脚本，把「静态门禁 → 真实运行期烟测 → 如实证据报告」固定为可重复的闭环，不改变任何产品行为。

## What Changes

- 新增 `.claude/skills/verify/SKILL.md`：说明何时使用（纯文档可跳过运行期烟测但必须跑静态门禁）、三段各跑什么、预计耗时、如何阅读 `[PASS]` / `[FAIL]` 输出、失败时立即停下并原样报告、证据等级与报告模板；静态门禁引用 `scripts/verify_repo.py`，不重复实现其检查。
- 新增 `scripts/verify_smoke.py`：确定性退出码脚本，每次先运行阳性对照（不可达端口、HTTP 500、错误形状、错误版本、非 JSON 桩服务与校验器必坏 / 干净样本），再在临时 base-dir 与空闲端口上启动真实 CLI、MCP stdio 与 FastAPI serve，覆盖空 / 格式错误 / 超长输入、缺失配置、知识根缺失失败关闭、重复幂等调用、MCP 畸形输入、进程中断清理与临时 SQLite 完整性；绝不访问默认运行端口、真实数据库或本地配置。
- 新增 `tests/test_verify_smoke.py`：钉住阳性对照、载荷校验器、健康探针在坏桩上失败与在好桩上通过、子进程环境清除 `FLYWHEEL_*` 与 CLI 命令参数顺序。
- 不改产品代码、README、路由、数据库结构、配置键或前端。

## Capabilities

### Modified Capabilities

- `repository-gate`: 增补仓库级验证 Skill 与隔离运行期烟测的行为契约（临时 base-dir / 空闲端口、阳性对照、边界破坏检查、非零退出与逐项 PASS / FAIL 输出）。

## Impact

仅新增 Skill、配套验证脚本与其单测，以及本 OpenSpec 变更文档；无运行时代码、API、MCP 工具、数据库或前端影响。
