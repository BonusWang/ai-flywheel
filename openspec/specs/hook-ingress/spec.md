# hook-ingress Specification

## Purpose
AI 客户端 Hook 的接入契约：`flywheel hook-forward` 是只依赖标准库的极薄转发器，先于完整 CLI 解析器分派，任何转发失败（连接拒绝、超时、非 2xx、响应不可读）一律输出 `{"continue": true}` 失败开放；转发超时低于客户端 Hook 预算并由守护线程执行硬墙钟上限；服务端 Hook 入口经线程池执行，普通 `PreToolUse` 不抢 SQLite 写锁，策略 YAML 按文件元信息缓存，归档对账不因同 `canonical_id` 多文件而膨胀。

## Requirements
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
转发器对 `/api/hooks/<client>` 的请求超时 MUST 小于最紧的客户端 Hook 预算（Codex PreToolUse 4s），当前固定为 `HOOK_FORWARD_TIMEOUT_SECONDS = 2.5` 秒，并由守护线程执行硬墙钟上限。服务挂起时，转发器 MUST 在客户端杀进程之前失败开放。

#### Scenario: 超时常量低于客户端预算
- **WHEN** 读取 `HOOK_FORWARD_TIMEOUT_SECONDS`
- **THEN** 其值大于 0 且小于 4.0

#### Scenario: 服务挂起不触发客户端超时
- **WHEN** 目标端口接受连接但迟迟不返回响应，或分阶段耗时超过硬墙钟上限
- **THEN** 转发器在 `HOOK_FORWARD_TIMEOUT_SECONDS` 到期后立即输出 `{"continue": true}` 并以退出码 0 结束

### Requirement: 服务端 Hook 热路径非阻塞且零写锁竞争
服务端 `POST /api/hooks/<client>` MUST 通过线程池执行同步 Hook 逻辑，不得阻塞 ASGI 事件循环。`PreToolUse` 的普通工具调用重试计数 MUST 在进程内线程安全缓存中完成，不得在每次正常工具调用时抢占 SQLite 写锁；仅在命中高危或死循环告警时持久化信号。策略 YAML 读取 MUST 按文件元信息缓存，避免热路径重复全量解析。

#### Scenario: 正常 PreToolUse 不写 SQLite retry_counters
- **WHEN** 客户端提交未触发告警的 `PreToolUse` 工具调用（如 `apply_patch` 或非只读命令）
- **THEN** 死循环计数在内存递增并在达到阈值时发出警告，且 SQLite `retry_counters` 表不产生热路径写入

#### Scenario: 归档对账遇到同 canonical_id 多文件不产生 ping-pong 膨胀
- **WHEN** 同一归档源下存在多个指向同一 `canonical_session_id` 的不同快照文件并连续执行多轮 `reconcile_codex_archives()`
- **THEN** 每轮仅以最完整文件对账一次，后续轮次全部判定 `unchanged`，不再新增重复 `distill_queue` 记录

#### Scenario: 覆盖文件消失或原样重归档不漏蒸馏
- **WHEN** 活跃归档文件被删除而同 `canonical_session_id` 的幸存副本仍在，或文件被移出撤回后原样移回归档目录
- **THEN** 对账撤回失效活跃项并重新入队幸存或移回的文件，不得被历史快照误判为 `unchanged`

