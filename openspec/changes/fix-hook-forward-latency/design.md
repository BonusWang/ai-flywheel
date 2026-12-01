# Design: Fix Hook Forward Latency

## Context

`hook-forward` 是客户端 hook 的同步前置进程：每个工具调用都启动一次 Python 进程、读 stdin、POST 到 `/api/hooks/<client>`、把响应体直接写回 stdout。它必须满足两个硬约束：

- 客户端在固定预算内拿不到响应就会杀掉进程并显示 warning（Codex PreToolUse 4s、SessionEnd 3s）；
- 一切失败必须失败开放（输出 `{"continue": true}`、退出码 0），不得阻断用户的工具调用。

## Decisions

### 1. 单入口 + 懒加载，而不是新增第二个 console script
- **方案**：保留 `flywheel hook-forward` 入口，把重依赖下沉到子命令分支，并在 `main()` 最前面为 `hook-forward` 开快速通道。
- **备选 A**：新增 `flywheel-hook` 独立 console script，只依赖标准库。取舍：需要同步修改所有客户端的 hooks 配置与文档，收益与懒加载相同；入口分裂后更容易出现两个实现漂移。
- **备选 B**：仅给 `main()` 加快速通道、保留顶层导入。取舍：快速通道仍然要先加载整个模块，1.4s 的导入成本一分不少，等于没修。

### 2. 快速通道自己识别全局参数
- **方案**：`_hook_forward_index()` 跳过前置的 `--config` / `--base-dir`（含 `--opt=value` 形式）后定位 `hook-forward`，命中即走独立的小型解析器。
- **备选 A**：先构建完整 argparse 再分派。取舍：subparsers 需要 `SUPPORTED_CLIENTS`，会触发 `ai_flywheel.core.onboarding` 与配置栈导入（本机约 0.36s），快速通道失去意义。
- **备选 B**：只识别 `argv[0] == "hook-forward"`。取舍：无法覆盖全局参数前置的合法调用形式，容易在配置演进后悄悄退回慢路径。

### 3. 2.5s 是硬墙钟截止线
- **方案**：`HOOK_FORWARD_TIMEOUT_SECONDS = 2.5`；转发请求放进 daemon worker，主线程只等待这个总预算。到点未完成即输出 `{"continue": true}` 并退出，不再依赖 `urlopen(timeout=...)` 这种只约束单次 socket 操作的软超时。
- **备选**：保持 5s 或与客户端预算相等。取舍：服务挂起时客户端必然先杀进程，转发器永远没有机会输出失败开放响应。

### 4. Windows Hook 不经过同名 console-script 外壳
- **现象**：同一虚拟环境的 `python.exe` 执行导入与转发约 0.31s，而 `.venv/Scripts/flywheel.exe` 连续实测为 3.4–6.7s，单这一层就耗尽 Codex 4s 预算。
- **方案**：本机 Codex Hook 使用 `python.exe` 调用 `.codex/hooks/flywheel-hook-forward.py` 这个极薄入口。公开入口继续保留 `flywheel hook-forward`，两条入口最终调用同一个 CLI 实现。
- **取舍**：本机 Hook 配置绑定虚拟环境路径；当前配置本来已绑定 `flywheel.exe` 绝对路径，因此不增加新的可移植性约束。

## Verification Plan
- **自动化测试（`test`）**：新增测试固化导入薄度（子进程断言未加载 `uvicorn`/`fastapi`/app/runtime/mcp/config）、快速通道不导入 `ai_flywheel.core.onboarding`、失败开放输出与退出码、超时常量低于 4s。
- **仓库门禁（`test` + `static`）**：`python scripts/verify_repo.py`（卫生 + `openspec validate --all --strict` + 全量 pytest）。
- **真实运行验证（`real`）**：分别测量在线、离线与响应挂起状态下的端到端耗时（在线目标 < 1s；离线硬截止 < 3s），确认 Codex 不再出现 `hook timed out after 4s`。
