## MODIFIED Requirements

### Requirement: 通道实现的唯一权威位置
具体飞书通道实现（卡片渲染、通道协调、点击监听、链路自检、lark-cli 封装）MUST 唯一位于物理隔离的插件层 `backend/ai_flywheel/plugins/feishu/`（模块路径 `ai_flywheel.plugins.feishu.*`：`card` / `channel` / `check` / `listen` / `lark_cli`），MUST NOT 位于领域引擎层（`core/`）或适配器层（`adapters/`）。`adapters/channels/` 仅保留厂商中立的 Webhook 通道（`webhook.py`）；审批通道契约仍位于 `core/approval_channel.py`，编排器与运行时 MUST 只依赖该契约。历史 `core.feishu_card`、`core.feishu_channel`、`core.feishu_check`、`core.feishu_listen` 兼容壳（按 PD-001 / ADR-009 删除）以及已迁入插件的旧路径 `adapters.channels.feishu.*`、`adapters/lark_cli.py` 均已删除，任何代码与测试 MUST NOT 再引用这些旧路径。

#### Scenario: 实现只在插件层且旧路径已清理
- **WHEN** 维护者或测试按规范查找或导入飞书通道实现
- **THEN** 卡片、通道、监听、自检与 lark-cli 封装仅存在于 `ai_flywheel.plugins.feishu.*`，`core/feishu_*.py`、`adapters/channels/feishu/` 与 `adapters/lark_cli.py` 旧路径均不存在且架构不变量测试阻止其回流
