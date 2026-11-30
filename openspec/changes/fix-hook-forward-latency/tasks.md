# Tasks: Fix Hook Forward Latency

- [x] 1. `backend/ai_flywheel/cli.py` 顶层仅保留标准库，重依赖下沉到各子命令分支 【test】
- [x] 2. `main()` 增加 `hook-forward` 快速通道（识别前置全局参数），并抽出独立的小型转发实现 【test】
- [x] 3. 转发超时收紧为 `HOOK_FORWARD_TIMEOUT_SECONDS = 2.5`（低于客户端 4s 预算） 【test】
- [x] 4. 新增 `tests/test_cli_hook_forward.py` 固化导入薄度、快速通道、失败开放与超时预算 【test】
- [x] 5. 运行 `python scripts/verify_repo.py` 确认卫生、`openspec validate --all --strict` 与全量 pytest 通过 【test】
- [x] 6. 重启本地 `flywheel serve`，实测在线/离线两种状态下 `hook-forward` 端到端耗时并确认不再超时 【real】
