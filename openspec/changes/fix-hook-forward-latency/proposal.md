# Proposal: Fix Hook Forward Latency

## Why

`flywheel hook-forward` 是 Codex / Claude Code 极薄转发 Hook 的入口，PreToolUse 在每次工具调用时都会触发。客户端给它的超时预算是硬红线（Codex：PreToolUse 4s、SessionEnd 3s），而当前实现有两处超预算风险：

1. **转发器本身过重**：`backend/ai_flywheel/cli.py` 在模块顶层无条件导入 `uvicorn`、`ai_flywheel.app`、`ai_flywheel.mcp_server`、`ai_flywheel.runtime` 与 `ai_flywheel.core.onboarding`。`hook-forward` 实际只需要标准库与 `urllib.request`，但每次调用都要付出整条服务栈的冷启动代价。本机实测：`import ai_flywheel.cli` 约 1.4s，而 `import urllib.request` 约 0.17s。
2. **超时倒挂**：转发器内部 `urlopen(timeout=5)` 大于客户端 4s 的 hook 预算。服务挂起时，客户端必然先于转发器失败开放而杀掉进程，日志表现为 `hook timed out after 4s`。

真实运行证据：本地服务离线时，单次 `hook-forward` 实测稳定在 3.4s（Python 冷启动约 1.4s + Windows loopback 拒绝连接约 2.0s），已贴着 4s 红线；工具调用一多，Codex 界面就会出现成排的 `PreToolUse hook failed: hook timed out after 4s` 警告卡。

## What Changes

1. `backend/ai_flywheel/cli.py` 顶层只保留标准库；`uvicorn` / `create_app` / `FlywheelRuntime` / `build_mcp_server` / `seed_demo_data` / `load_config` / `run_doctor` / 客户端初始化全部下沉到对应子命令分支。
2. `main()` 增加 `hook-forward` 快速通道：在构建完整 argparse 之前直接分派，从而跳过 `ai_flywheel.core.onboarding` 导入；前置的 `--config` / `--base-dir` 全局参数仍能命中。
3. 转发超时从 5s 收紧为 `HOOK_FORWARD_TIMEOUT_SECONDS = 2.5`，低于最紧的客户端 hook 预算 4s；服务挂起时转发器先失败开放。
4. 新增自动化测试：模块导入薄度、快速通道不构建完整解析器、失败开放、超时常量预算。

## Capabilities

### Added Capabilities
- `hook-ingress`: 固化极薄失败开放转发器的导入边界、转发契约与超时预算。

## Impact

- 后端：`backend/ai_flywheel/cli.py`（仅导入位置与 `hook-forward` 分派；子命令行为不变）
- 测试：新增 `tests/test_cli_hook_forward.py`
- API / 数据库 / 前端：无变更
- 真实收益：`hook-forward` 冷启动从约 1.4s 降到约 0.2s 量级；服务离线时单次调用从约 3.4s 降到约 2.3s（Windows loopback 拒绝连接仍是主要等待）
