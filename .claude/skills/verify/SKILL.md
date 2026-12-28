---
name: verify
description: Repository verification loop before committing or opening a PR — static/unit gate, real runtime smoke and edge-case breakage tests, then an honest evidence report. Use for every change in this repository; documentation-only changes may skip the runtime smoke but must still run the static gate.
---

# 仓库级验证闭环

## 何时使用

- 任何提交或开 PR 前，以及修改写入链路、API、CLI、脚本或配置之后。
- 纯文档改动：**可以跳过第 2 段运行期烟测**，但第 1 段静态门禁必须跑（公开仓卫生扫描对文档恰恰最重要），并在报告里写明跳过原因。
- 验证失败只记录与报告，不改产品代码去迁就验证；发现产品缺陷单独列出。

## 前置与隔离

- 在仓库根执行；解释器默认当前 Python，可用 `--python <path>` 或 `FLYWHEEL_PYTHON=<path>` 指定（不要在文件里写死本机路径）。
- `scripts/verify_smoke.py` 使用临时 base-dir 与空闲端口，清除子进程的 `FLYWHEEL_*` 环境变量，并跳过默认服务端口；绝不接触正在运行的服务、真实数据库或本地配置。
- 在 git worktree 中执行时，脚本会确保子进程的 `PYTHONPATH` 以当前检出的 `backend/` 开头；`scripts/verify_repo.py` 与 pytest 自带路径处理。

## 1. Static & Unit Gate

权威门禁是 `scripts/verify_repo.py`，**不要重复实现它已覆盖的检查**：

```bash
python scripts/verify_repo.py              # guardrails → hygiene → openspec validate --all --strict → pytest（含 tests/plugins）
python scripts/verify_repo.py --core-only  # 仅内核测试，跳过 tests/plugins
python scripts/verify_repo.py --frontend   # 改动涉及前端时追加前端 test 与 build（先在 frontend/ 下 npm ci）
```

它覆盖：阳性对照与目录根守卫、公开仓卫生扫描（含 `.md` / `.svg` / `.sql` 与最小扫描数下限）、OpenSpec 严格校验、pytest 通过数与最小下限、可选前端构建。底层单项命令供定位使用：`pytest tests -q`、`openspec validate --all --strict`、`cd frontend && npm run build`。

耗时：完整门禁约数分钟至十分钟（视 pytest 规模而定）；`--core-only` 更快；运行期烟测通常十几秒到半分钟。最终门禁必须在最后一份文档与 PR 正文定稿后、于最终树重跑。

## 2. Real Runtime Smoke & Edge-Case Breakage

确定性脚本，几分钟内完成（通常十几秒）：

```bash
python scripts/verify_smoke.py                   # 阳性对照 + 真实 CLI / serve / MCP 烟测
python scripts/verify_smoke.py --controls-only   # 只跑阳性对照，自检探针能否失败
python scripts/verify_smoke.py --python <path>   # 指定解释器（或设置 FLYWHEEL_PYTHON）
```

脚本每次先跑阳性对照（不可达端口、返回 HTTP 500、错误形状、错误版本、非 JSON 的桩服务都必须让健康探针失败，合法桩必须通过；doctor / MCP 校验器同样配必坏样本与干净样本）。随后启动真实产物并主动尝试弄坏：

- **CLI**：新鲜临时 base-dir（无 `flywheel.yaml`）跑 `doctor --json`，校验报告形状且只读不落文件；空配置文件按默认值接受且不落文件；格式错误 YAML 退出 1 且无 traceback；`local_markdown_wiki` 知识根缺失时 doctor 退出 1 并报 fail-closed。
- **MCP stdio**：`initialize` 握手、7 个工具与 4 个资源齐全；畸形 JSON 行不使服务退出；缺参工具调用返回结构化错误；重复 `flywheel_register_session` 幂等（数据库仅 1 行）；stdin EOF 正常退出。
- **FastAPI serve**：真实进程监听空闲端口；`GET /health` 返回正确 `status` / `version` / `started_at`；未知查询参数 422；策略预览覆盖合法、空、格式错误、缺字段、超长（超 256000 字符上限）；重复 `/api/site/seed` 幂等；20k 字符会话重复登记只加 1 行；中断后进程树退出、端口关闭、临时 SQLite `integrity_check=ok` 且 doctor 通过。

每项输出 `[PASS]` / `[FAIL]`、摘要与耗时；退出码 0 仅当全部通过。

## 3. Honest Evidence Report

把实际执行的命令与观察到的结果写进最终报告 / PR 的 `Verification` 小节，每条以证据等级开头并写明来源：

```markdown
## Verification
- [real] `python scripts/verify_repo.py` → 退出码 0，guardrails/hygiene/openspec/pytest 计数原样摘录
- [real] `python scripts/verify_smoke.py` → N/N 项 PASS，阳性对照 M/M 命中，耗时 X 秒
- [test] 相关 pytest 文件 → N passed
- Not verified: <未运行或未覆盖的范围>
```

规则：

- 证据分 `real` / `test` / `static` / `unknown`，不得把静态阅读写成实测。
- **任一步失败立即停下**，原样贴出失败项与原始错误；修到通过或如实报告。
- 未通过验证前不得宣称“已验证”，也不得开 PR。
- 纯文档改动跳过运行期烟测时，在报告中写明“第 2 段未运行（纯文档改动）”及原因。
- 阳性对照结果必须出现在证据里；脚本默认每次运行都会执行，也可用 `--controls-only` 单独实跑。
