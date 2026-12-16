# Tasks: Antigravity Hook 接入与嵌套工作区扫盘闭环

- [x] 1. 在 `core/hooks.py` 实现 Antigravity camelCase 解析、`PreInvocation` 按轮去重注入、`PreToolUse` 延迟告警注入与生命周期 metadata 合并 【test】
- [x] 2. 在 `adapters/sessions.py` 补齐 Hook 先登记 Antigravity 会话的扫盘回填与续聊增长检测 【test】
- [x] 3. 在 `cli.py` 与 `core/connect_templates.py` 补齐 `antigravity` fail-open 契约与接入模板 【test】
- [x] 4. 编写 `tests/test_antigravity_hooks.py` 并运行 pytest 与 `openspec validate --all --strict` 门禁 【test】
- [x] 5. 补齐非主会话分级分流（后台工作区旁路 + 子代理降级）与 `PreToolUse` 0 字节透传契约回归测试 【test】
- [x] 6. 升级三端零碰撞转发器（AGY 仅 3 事件无 `PreToolUse`、Codex/Claude 统一切零碰撞转发），重启 `flywheel serve` 完成三端真实端到端验收 【real】
