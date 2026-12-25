## Why

两条被审计标为 `graduate_to_code` 的规则目前只以文本存在，尚未成为确定性护栏：

- `rule-01b6f21d`「门禁/校验零结果须有阳性对照与扫描计数」：仓库门禁 `scripts/verify_repo.py` 的卫生扫描不校验扫描根是否存在且为仓库根、不报告实际扫描文件数、没有最小扫描数下限；凭据形态来源导入失败时回退为空清单；任一检查器都没有必坏样本自检，空路径或失效检查器都会得到「干净」的绿灯。补阳性对照时还暴露出一条仓内既有正则长期失效——`PERSONAL_PATH_PATTERNS` 的私有知识库仓路径形态因 f-string 把 `{1}` 吞成字面量 `1`，从未命中过任何文件，正是「无阳性对照的零结果」的典型。Wiki 写门禁的校验与 lint 也缺少成体系的必坏样本与扫描计数；`scan_project_practice_cards` 在项目目录缺失时返回空列表，会被读作「无重复实战卡」，路由证据也不带扫描统计。
- `rule-c782a860`「跨仓契约常量与字段映射禁止硬编码或静默丢弃」：后端 Pydantic / OpenAPI 是契约唯一事实来源，但 `frontend/src/types.ts` 手抄多个后端枚举联合，漂移只能靠人眼；`/api/site/*` 请求体模型默认 `extra="ignore"`、未知查询参数被静默忽略，拼错的筛选键返回 200 却按「无筛选」处理；`PUT /api/site/config` 对未知顶层配置段静默忽略。

影响：门禁或写门禁的绿灯可能来自空扫描或失效检查器；跨侧枚举漂移与未知筛选键静默丢弃会在不报错的情况下给出错误结果。两类问题都不会触发任何失败信号。

## What Changes

- **仓库门禁**：每个检查校验目标存在并输出实际扫描根、扫描数量与命中数；卫生扫描校验仓库根标记、新增最小扫描数下限（文件数、pytest 通过数、OpenSpec 条目数、前端转换模块数，常量附实测依据）；凭据形态清单不可用时失败关闭。
- **集中阳性对照注册表**：`scripts/guardrail_registry.py` 在一处登记「检查器 → 必坏/干净样本」与目录缺失根守卫；`verify_repo.py` 每次调用都先跑这段自检（任一检查器对必坏样本返回 0 条即门禁失败并指明是哪个），pytest 另对活清单强制覆盖（模式、凭据标签、validator issue code、postflight code、检查器家族）。纯结构谓词抽取到 `scripts/arch_guards.py`，供注册表与 `tests/test_arch_invariants.py` 共用。
- **Wiki 写门禁**：注册表覆盖校验/门禁/lint/postflight 每个 problem code；`scan_project_practice_cards` 在项目目录缺失时抛 `WikiGateError` 并可选回填扫描统计，路由证据记录 `practice_scan`（`project_dir` / `root` / `scanned_files` / `scanned_cards`）。
- **契约枚举单一事实来源**：`scripts/export_frontend_enums.py` 从 `ai_flywheel.models` 导出全部字符串枚举到 `frontend/src/generated/contract-enums.ts`；pytest 重导出比对、核对 OpenAPI 枚举与生成物一致、并断言 `types.ts` 只引用生成物。
- **未知字段不静默丢弃**：门户 `/api/site/*` 的请求体模型设 `extra="forbid"`（OpenAPI `additionalProperties: false`，未知键 422）；未知查询参数返回 422 并列出 `unknown` / `allowed`；`update_runtime_config` 拒绝未知顶层配置段与非映射段（HTTP 400）。MCP 工具与门户共用的请求模型保持 `extra="ignore"`。

不触碰数据库、规则状态与 `flywheel.yaml`，不重启服务、不触发批次；两条文本规则是否退役由维护者另行决定。

## Capabilities

- repository-gate（新增）
- knowledge-write-gate
- control-plane-console
- data-modeling-foundation

## Impact

影响 `scripts/verify_repo.py`（新增首项检查与扫描计数/下限）、`scripts/arch_guards.py` 与 `scripts/guardrail_registry.py`（新增）、`backend/ai_flywheel/plugins/wiki_schema/{practice_dedup,gate,router,routing_models}.py`（practice 扫描缺目录报错与 `practice_scan` 证据）、`backend/ai_flywheel/routes/{query_guard,governance,runs,automations,overview}.py` 与 `runtime.py`（未知键 422/400）、`frontend/src/generated/contract-enums.ts`（生成物）与 `frontend/src/types.ts`（引用生成枚举）、`tests/test_arch_invariants.py` 及三个新增测试文件。现有调用方均通过既有测试与前端构建核验；写路径的真实 Wiki 回归不在本变更内执行，证据等级为 `test`。
