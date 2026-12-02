# Tasks: Fix Hook Forward Latency

- [x] 1. `backend/ai_flywheel/cli.py` 顶层仅保留标准库，重依赖下沉到各子命令分支 【test】
- [x] 2. `main()` 增加 `hook-forward` 快速通道（识别前置全局参数），并抽出独立的小型转发实现 【test】
- [x] 3. 转发截止线收紧为 `HOOK_FORWARD_TIMEOUT_SECONDS = 2.5`，并由 daemon worker 强制执行硬墙钟上限 【test】
- [x] 4. `routes/overview.py` 改为 `run_in_threadpool` 调度 `rt.hooks.handle()`，`core/hooks.py` 重试计数改为内存 TTL 缓存，`core/policies.py` 增加 YAML mtime 缓存 【test】
- [x] 5. `core/queue_reconcile.py` 与 `core/queue_service.py` 消除同 `canonical_id` 多归档文件 ping-pong 膨胀并补回归测试 【test】
- [x] 6. 补充单元测试覆盖硬墙钟超时、非阻塞热路径、策略缓存与归档去重防膨胀 【test】
- [x] 7. 运行 `python scripts/verify_repo.py --frontend` 确认卫生、`openspec validate --all --strict`、全量 pytest 与前端构建全绿 【test】
- [x] 8. 本机部署原生 `curl.exe` 薄转发 Hook、压缩膨胀的本地 SQLite 数据库、重启 `flywheel serve` 并完成在线/离线/并发/队列延迟真实验收 【real】
