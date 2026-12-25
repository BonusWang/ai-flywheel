# data-modeling-foundation Specification

## ADDED Requirements

### Requirement: 共享契约枚举的单一事实来源与生成物漂移门禁

前后端共享的枚举 SHALL 以后端 `ai_flywheel.models` 的枚举类为唯一事实来源，由标准库脚本导出为前端生成物；漂移 MUST 使测试失败，前端 `types.ts` MUST 引用生成物而非手抄联合字面量。

- `scripts/export_frontend_enums.py` MUST 从 `ai_flywheel.models` 导出全部字符串枚举到 `frontend/src/generated/contract-enums.ts`（每个枚举输出 `as const` 值数组与派生联合类型，LF 行尾），并支持 `--check` 比对已提交文件与新鲜导出；
- pytest MUST 重导出并与已提交生成物逐字节比对、核对 OpenAPI 组件中的每个枚举与生成物一致，并断言 `types.ts` 中的 `RunStatus` / `RuleStatus` 等共享类型引用生成枚举且不再手抄这些枚举的成员字面量；
- 本护栏 MUST NOT 引入新的运行时或开发依赖。

#### Scenario: 生成物与新鲜导出一致

- **WHEN** 测试运行 `scripts/export_frontend_enums.py --check`
- **THEN** 已提交的 `contract-enums.ts` 与新鲜导出逐字节一致；任一后端枚举增删值而未重新导出时测试失败

#### Scenario: OpenAPI 枚举全部来自后端模型导出

- **WHEN** 测试读取应用 OpenAPI 组件 schema 中的枚举
- **THEN** 每个组件枚举都出现在导出结果中且取值完全相等，前端 `types.ts` 只引用生成物而不含手抄成员字面量
