# Proposal: Fix Hook Forward Latency

## Why

`flywheel hook-forward` 是 Codex / Claude Code 极薄转发 Hook 的入口，PreToolUse 在每次工具调用时都会触发。客户端给它的超时预算是硬红线（Codex：PreToolUse 4s、SessionEnd 3s），而当前实现有两处超预算风险：

1. **转发器本身过重**：`backend/ai_flywheel/cli.py` 在模块顶层无条件导入 `uvicorn`、`ai_flywheel.app`、`ai_flywheel.mcp_server`、`ai_flywheel.runtime` 与 `ai_flywheel.core.onboarding`。`hook-forward` 实际只需要标准库与 `urllib.request`，但每次调用都要付出整条服务栈的冷启动代价。本机实测：`import ai_flywheel.cli` 约 1.4s，而 `import urllib.request` 约 0.17s。
2. **超时倒挂**：转发器内部 `urlopen(timeout=5)` 大于客户端 4s 的 hook 预算。服务挂起时，客户端必然先于转发器失败开放而杀掉进程，日志表现为 `hook timed out after 4s`。

真实运行证据：本地服务离线时，单次 `hook-forward` 实测稳定在 3.4s（Python 冷启动约 1.4s + Windows loopback 拒绝连接约 2.0s），已贴着 4s 红线；工具调用一多，Codex 界面就会出现成排的 `PreToolUse hook failed: hook timed out after 4s` 警告卡。

## What Changes

1. `backend/ai_flywheel/cli.py` 顶层只保留标准库；`uvicorn` / `create_app` / `FlywheelRuntime` / `build_mcp_server` / `seed_demo_data` / `load_config` / `run_doctor` / 客户端初始化全部下沉到对应子命令分支。
2. `main()` 增加 `hook-forward` 快速通道：在构建完整 argparse 之前直接分派，从而跳过 `ai_flywheel.core.onboarding` 导入；前置的 `--config` / `--base-dir` 全局参数仍能命中。
3. 转发超时从 5s 收紧为 `HOOK_FORWARD_TIMEOUT_SECONDS = 2.5`，由 daemon worker 线程强制执行硬墙钟上限，并校验响应为合法 JSON 对象（stdin 异常、空响应、非 JSON 对象均失败开放输出 `{"continue": true}`）。
4. 服务端热路径非阻塞化：
   - `backend/ai_flywheel/routes/overview.py` 的 `POST /api/hooks/{client}` 通过线程池调度同步 `rt.hooks.handle()`，不再阻塞 uvicorn 唯一 asyncio 事件循环；
   - `backend/ai_flywheel/core/hooks.py` 的 `PreToolUse` 死循环计数迁移到进程内带 TTL 与容量上限的线程安全缓存，普通工具调用不再抢占 SQLite `BEGIN IMMEDIATE` 写锁；
   - `backend/ai_flywheel/core/policies.py` 对策略 YAML 增加基于 `(path, mtime_ns, size)` 的读缓存，并对 SQLite `policy_overrides` 增加 5s TTL + 代际号校验缓存（`update_policy`/`reset_policy` 立即失效），避免每次 `PreToolUse` 重复解析 YAML 或打开 SQLite 连接。
5. 消除后台 `archive-sync` 导致的队列与 SQLite 写锁膨胀及线程池并发竞态：`backend/ai_flywheel/core/queue_reconcile.py` 先执行缺失归档撤回再按 `(client, canonical_id)` 去重（最多覆盖 500 个唯一会话，保留最完整文件）；`backend/ai_flywheel/core/queue_service.py` 增加按 `session_key` 粒度的可重入锁与 revision 过滤，`_is_unchanged()` 补齐历史非撤回快照幂等的同时不阻断撤回后原样重入队及活跃文件消失后的幸存副本接替。
6. 新增自动化测试：模块导入薄度、快速通道、硬墙钟超时截止、服务端非阻塞与零 SQLite 写热路径、策略 YAML 缓存与归档去重防 ping-pong。

## Capabilities

### Added Capabilities
- `hook-ingress`: 固化极薄失败开放转发器的导入边界、硬墙钟超时契约与服务端非阻塞热路径。

## Impact

- 后端：`backend/ai_flywheel/cli.py`、`backend/ai_flywheel/routes/overview.py`、`backend/ai_flywheel/core/hooks.py`、`backend/ai_flywheel/core/policies.py`、`backend/ai_flywheel/core/queue_reconcile.py`、`backend/ai_flywheel/core/queue_service.py`
- 测试：`tests/test_cli_hook_forward.py`、`tests/test_wave0_stabilization.py`、`tests/test_distill_queue.py`
- 数据库表结构 / HTTP 路由数 / MCP 工具数 / 前端：无变更
