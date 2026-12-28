# Design — feat-verify-skill

## Context

`scripts/verify_repo.py` 已经负责静态门禁与阳性对照注册表，`AGENTS.md` 也列出了验证命令与证据分级。缺口在于：没有一份面向贡献者 / 代理的单一入口说明「提交前怎么完整验证」，运行期产物（CLI、serve、MCP stdio）也缺少确定性、隔离的烟测与边界破坏检查。本变更只新增验证资产，不改产品行为。

## Goals / Non-Goals

**Goals:**

- 提供简短的 Skill 入口（60–120 行），覆盖静态门禁、运行期烟测、如实证据报告三段。
- 运行期烟测落成确定性脚本：退出码、逐项 `[PASS]` / `[FAIL]`、每项耗时，通常十几秒完成。
- 脚本自身带阳性对照，证明检查器在服务没起来、返回 5xx、返回错误形状 / 版本时确实会失败。
- 严格隔离：临时 base-dir、空闲端口、跳过默认服务端口、清除子进程的 `FLYWHEEL_*` 环境变量。

**Non-Goals:**

- 不把烟测并入 `scripts/verify_repo.py` 的默认门禁（保持现有门禁速度与权威性，Skill 依次运行两者）。
- 不修改产品代码来让检查通过；不覆盖真实运行中的服务、真实数据库或本地配置。
- 不重复实现卫生扫描、OpenSpec 校验、pytest 或前端构建。

## Decisions

1. **拆出确定性脚本 `scripts/verify_smoke.py`，而不是把步骤写成 Skill 里的手工命令。** 边界破坏检查需要清理、超时、端口回收与退出码聚合，写成文字步骤既难复现也难判定成败；脚本可被 Skill 与人工直接调用，也便于单测钉住校验器与阳性对照。代价：新增一个需要维护的脚本；通过保持只依赖标准库与仓内 CLI 入口、不引入新依赖来控制成本。

2. **静态门禁只引用 `scripts/verify_repo.py`。** 该脚本已覆盖守护守卫、公开仓卫生（扫描根、文件数下限、命中数）、`openspec validate --all --strict`、pytest 计数下限与可选前端构建；Skill 说明各开关与耗时，不重复实现。失败时引用其 `[FAIL]` 原始输出。

3. **阳性对照随每次运行先执行，并提供 `--controls-only`。** 进程内起一个本地桩服务返回合法、500、错误形状、错误版本、非 JSON 五种响应，再加一个刚关闭的空闲端口；健康探针必须按预期通过 / 失败。doctor 与 MCP initialize 的校验器也各有干净样本与必坏样本。控制项任一不成立即停止，不运行真实检查；单测直接驱动这些控制与退出码，避免「脚本恒绿」。

4. **真实产物用子进程与真实 HTTP / stdio 驱动。** CLI 用 `python -m ai_flywheel.cli --base-dir <temp>` 调 `doctor`、空 / 错误配置，并检查 doctor 只读不落文件；MCP 用换行分隔 JSON-RPC 驱动 `mcp-stdio`，验证 7 工具 / 4 资源、畸形 JSON 行后仍可用、缺参结构化错误、重复登记幂等（数据库 1 行）与 EOF 退出；serve 用真实 `uvicorn` 进程监听空闲端口，验证 `/health`、未知查询参数 422、策略预览五类输入、重复 `/api/site/seed` 幂等、20k 字符会话重复登记只加 1 行，最后中断进程并验证端口关闭、临时 SQLite `integrity_check=ok` 与 doctor 正常。

5. **子进程环境与工作树隔离。** 子进程副本删除所有 `FLYWHEEL_*` 变量，把当前检出仓的 `backend/` 放到 `PYTHONPATH` 首位并强制 UTF-8；base-dir 一律临时目录且显式传入 `--base-dir`。默认服务端口被 `_free_port()` 跳过，确保不触碰正在运行的服务。

6. **Windows 进程树清理。** 虚拟环境的 `python.exe` 启动器会再派生真实解释器子进程，仅对父进程 `terminate()` 会留下监听中的子进程；脚本在 Windows 上用 `taskkill /PID <pid> /T /F` 终止进程树，其他平台用 SIGTERM，并在中断检查中轮询端口关闭后再校验临时数据库。

7. **解释器位置不写死。** 默认使用运行脚本的解释器，可用 `--python` 或 `FLYWHEEL_PYTHON` 覆盖；公开仓文件不出现本机绝对路径。
