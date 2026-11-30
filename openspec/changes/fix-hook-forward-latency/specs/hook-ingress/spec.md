# hook-ingress Delta Specification

## ADDED Requirements

### Requirement: 极薄且失败开放的转发器
`flywheel hook-forward <client> [--url <base>]` 是客户端 Hook 的同步转发入口，系统 SHALL 从 stdin 读取原始 JSON 并 POST 到 `<base>/api/hooks/<client>`，把响应体原样写入 stdout。转发器模块的导入 MUST NOT 加载 `uvicorn`、`fastapi`、`ai_flywheel.app`、`ai_flywheel.runtime`、`ai_flywheel.mcp_server`、`ai_flywheel.config` 或 `ai_flywheel.core.onboarding`；`hook-forward` 分派 MUST 在构建完整 CLI 解析器之前完成。任何转发失败（连接拒绝、超时、非 2xx、响应不可读）MUST 输出 `{"continue": true}` 并以退出码 0 结束，MUST NOT 阻断用户的工具调用。

#### Scenario: 导入转发器不加载服务栈
- **WHEN** 在全新解释器中执行 `import ai_flywheel.cli`
- **THEN** `sys.modules` 中不出现 `uvicorn`、`fastapi`、`ai_flywheel.app`、`ai_flywheel.runtime`、`ai_flywheel.mcp_server` 与 `ai_flywheel.config`

#### Scenario: 服务不可达时失败开放
- **WHEN** 转发目标无监听进程或返回错误
- **THEN** 命令输出 `{"continue": true}` 且退出码为 0

#### Scenario: 前置全局参数仍走快速通道
- **WHEN** 以 `flywheel --base-dir <dir> hook-forward codex` 调用
- **THEN** 不构建完整 CLI 解析器，也不导入 `ai_flywheel.core.onboarding`

### Requirement: 转发超时低于客户端 Hook 预算
转发器对 `/api/hooks/<client>` 的请求超时 MUST 小于最紧的客户端 Hook 预算（Codex PreToolUse 4s），当前固定为 `HOOK_FORWARD_TIMEOUT_SECONDS = 2.5` 秒。服务挂起时，转发器 MUST 在客户端杀进程之前失败开放。

#### Scenario: 超时常量低于客户端预算
- **WHEN** 读取 `HOOK_FORWARD_TIMEOUT_SECONDS`
- **THEN** 其值大于 0 且小于 4.0

#### Scenario: 服务挂起不触发客户端超时
- **WHEN** 目标端口接受连接但迟迟不返回响应
- **THEN** 转发器在 2.5 秒后输出 `{"continue": true}`，客户端拿到响应而不是 `hook timed out`
