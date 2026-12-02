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
- **方案**：`HOOK_FORWARD_TIMEOUT_SECONDS = 2.5`；转发请求放进 daemon worker 线程，主线程仅等待该总预算。到点未完成即输出 `{"continue": true}` 并退出，不再仅依赖 `urlopen(timeout=...)` 的单次 socket 软超时。
- **备选**：仅依赖 `urlopen(timeout=2.5)` 或保持 5s。取舍：connect/send/read 分段超时叠加可能超过客户端预算，且服务挂起时客户端先杀进程。

### 4. 服务端 Hook 入口移出 asyncio 事件循环 + 热路径零 SQLite 写锁
- **问题**：`POST /api/hooks/{client}` 原本声明为 `async def` 却直接同步调用 `rt.hooks.handle()`；每次非只读 `PreToolUse` 还要做全量 YAML 扫描解析、读 `policy_overrides` 与 `BEGIN IMMEDIATE` 写 `retry_counters`（`busy_timeout=30000`），与后台线程和门户轮询竞争锁时会冻结整个 uvicorn 事件循环。
- **方案**：
  - `receive_thin_hook` 使用 `run_in_threadpool` 调度 `rt.hooks.handle()`；
  - `ThinHookProcessor` 使用进程内线程安全 TTL 计数器记录单轮重试次数（保留 `retry_counters` 表与 `db.bump_retry_counter()` 兼容接口，不改 DDL）；
  - `PolicyEngine._load_yaml_if_exists` 按 `(path, mtime_ns, size)` 缓存已解析 YAML；`ui_overrides` 使用 5s TTL + 代际号校验缓存（`update_policy`/`reset_policy` 立即递增代际号并清空缓存，防止并发旧读回写），全程返回深拷贝，不改变覆盖优先级；
  - `DistillQueueService` 增加按 `session_key` 粒度的 `RLock` 与 `before_revision` 过滤，避免线程池与后台对账并发写入同一会话时出现 `IntegrityError` 或误 supersede。

### 5. 归档对账先撤回再去重并补齐历史快照幂等
- **问题**：当归档目录下同一 `canonical_session_id` 对应多个分支/分叉滚动文件（内容哈希不同）时，`reconcile_codex_archives()` 会在每次轮询中交替写入新 revision，且 `_is_unchanged()` 仅比对最新 revision，导致 `distill_queue` 与 `audit_events` 无限膨胀并拖慢门户查询和 SQLite 写锁。
- **方案**：
  - `reconcile_codex_archives()` 先撤回 `source_path` 已消失的 `QUEUED` 归档项，再对目录内文件按 `(src_client, canonical_id)` 去重（最多覆盖 `MAX_ARCHIVE_FILES_PER_SOURCE` 个唯一会话，保留体积最大/最新 mtime 的副本）；
  - `_is_unchanged()` 在活跃归档文件已不存在时直接返回 `False`，`newest` 判定排除 `WITHDRAWN`（允许撤回后原样重归档再次入队），历史快照判定在无活跃项时跳过 `SUPERSEDED`（防止删除覆盖文件后幸存副本永久漏蒸馏）。

## Verification Plan
- **自动化测试（`test`）**：固化导入薄度、快速通道、硬墙钟超时截止、服务端非阻塞与 `PreToolUse` 零 SQLite 写热路径、策略 YAML 缓存命中与失效、同 `canonical_id` 多归档文件零 ping-pong 回归。
- **仓库门禁（`test` + `static`）**：`python scripts/verify_repo.py --frontend`（卫生 + `openspec validate --all --strict` + 全量 pytest + 前端构建）。
- **真实运行验证（`real`）**：压缩本地库并重启 `flywheel serve`，部署原生 `curl.exe` 薄转发 Hook，实测串行与并发耗时、服务离线/挂起失败开放、`/api/site/queue` 延迟与归档同步零增长。
