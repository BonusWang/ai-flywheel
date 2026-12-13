# workflow-orchestration Delta Specification

## ADDED Requirements

### Requirement: Preflight 会话级卡片去重与低价值卡噪音抑制

系统 SHALL 在单次会话的多轮 `preflight_activate` 调用间排除已曝光卡片，并对低行动价值页与高曝光零帮助卡施加更严格的强特征词命中门槛，同时支持 Hook 从工作目录推断项目归属。

- `preflight_activate` MUST 查询当前 `session_key` 已曝光的知识卡路径并作为 `exclude_paths` 传入 FTS 检索，避免同一会话反复推送同一卡片。
- Preflight FTS 检索 MUST 对通用技术 ASCII 词禁止触发单字阈值减半、采用词边界匹配，并对 `source` / `session-crystallization` 等低行动价值页及高曝光零帮助卡（`surface_count >= 15` 且 `helped_count == 0`、`cited_count == 0`）要求至少 2 个非通用特征词元数据命中。
- Hook 入口在调用方未显式传项目或传 `generic` 时，MUST 从 `cwd`/`workspace` 末段目录推断项目名。

#### Scenario: 同一会话第二轮 preflight 不再重复推送已曝光卡片
- **WHEN** 同一 `session_key` 连续两轮触发相同高相关技术查询
- **THEN** 第一轮命中的知识卡在第二轮被 `exclude_paths` 过滤，不再重复刷屏

#### Scenario: 高曝光零帮助的原始素材卡不再因通用词被频繁唤醒
- **WHEN** 一张 `type: source` 且累计曝光 20 次、帮助与引用均为 0 的卡片仅在正文中包含通用技术词
- **THEN** Preflight 检索将其抑制；Hook 携带工作目录路径时自动解析目录末段为项目名
