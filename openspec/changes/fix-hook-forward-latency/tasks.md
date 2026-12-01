# Tasks: Fix Hook Forward Latency

- [x] 1. `backend/ai_flywheel/cli.py` 顶层仅保留标准库，重依赖下沉到各子命令分支 【test】
- [x] 2. `main()` 增加 `hook-forward` 快速通道（识别前置全局参数），并抽出独立的小型转发实现 【test】
- [x] 3. 转发截止线收紧为 `HOOK_FORWARD_TIMEOUT_SECONDS = 2.5`，并由 daemon worker 强制执行硬墙钟上限 【test】
- [x] 4. 新增 `tests/test_cli_hook_forward.py` 固化导入薄度、快速通道、失败开放与超时预算 【test】
- [x] 5. 运行 `python scripts/verify_repo.py` 确认卫生、`openspec validate --all --strict` 与全量 pytest 通过 【test】
- [x] 6. 重启本地 `flywheel serve`，实测在线/离线两种状态下 `hook-forward` 端到端耗时并确认不再超时 【real】
- [x] 7. 定位并绕过 Windows console-script 外壳的 3.4–6.7s 启动开销，Hook 改用 `python.exe` 调用极薄入口 【real】
- [x] 8. 复现回归后补充硬截止单元测试，实测在线 0.28–0.48s、离线约 2.3s 失败开放 【test】【real】
