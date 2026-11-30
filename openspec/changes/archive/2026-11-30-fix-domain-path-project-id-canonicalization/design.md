# Design: 领域页路径项目段规范化

## 1. 备选方案与取舍

| 方案 | 优点 | 缺点 / 风险 | 结论 |
|---|---|---|---|
| A. 只改 P03 提示词，要求 `{project}` 填目录名 | 改动最小 | LLM 仍可能将 `wiki_route.project` 中的 `project_id` 代入路径，无法保证确定性 | 不足 |
| B. 只在路由器中放宽校验并规范化路径 | 确定性兜底 | 提示词本身仍存在歧义，模型输出与规范路径持续漂移 | 次优 |
| **C. 双管齐下：提示词明确目录名 + 路由器对同一已验证项目的唯一标识做规范化** | 源头减少漂移 + 确定性消除误杀；严格复用 `declared_project` 唯一匹配逻辑，不放宽跨项目或歧义边界 | 需确保规范化路径贯穿读取既有页、写前校验与 `normalize_planned_document` 返回值 | **采用** |

## 2. 关键实现约束

1. **安全边界**：新增 `_path_matches_project(segment, project, candidates)`，仅当 `segment` 大小写无关等于 `project["dir_name"]`，或 `declared_project(segment, candidates)` 返回 `("ok", matched)` 且 `matched is project` 时才视为命中。
2. **全链路使用规范路径**：`canonical_rel` 确定后，依次用于禁写段校验、`context.read_document(canonical_rel)`、`context.validate_document(canonical_rel, ...)`，并写入 `RouteDecision.resolved_path`。
3. **不破坏序列化契约**：`RouteDecision.resolved_path` 作为内部工作字段（与 `page` / `increment` 同级），不改变 `RouteDecision.to_dict()` 的输出结构。
4. **门禁归一化透传**：`WikiGateAdapter.normalize_planned_document` 在 `route.domain` 分支返回 `route.resolved_path or rel`，确保 P03 计划项与 P04 实际落盘路径一致。

## 3. 验证方式

- **test**：单测覆盖 `project_id` / 唯一别名用于 `create` 与 `update` 的规范化落点、未知段 / 他项目 / 歧义别名的拒绝边界，以及 P03→P04 端到端落盘到规范目录；执行 `python scripts/verify_repo.py`。
- **real**：用真实运行批次中被 `domain_path_mismatch` 拦截的 8 条领域页记录，在只读模式下调用 `WikiGateAdapter.evaluate_route` 与 `normalize_planned_document` 验证规范化结果与真实磁盘既有页命中情况（不向真实知识库落盘）。
