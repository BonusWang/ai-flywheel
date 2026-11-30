# Design: 领域页增量预检与写阶段同模板

## 1. 备选方案与取舍

| 方案 | 优点 | 缺点 / 风险 | 结论 |
|---|---|---|---|
| A. 写阶段也改用领域模板小节并集 | 一处改动即对齐 | 把不属于该页模板的小节写进页面，破坏页面契约（算法页混入口径小节），且与 `create` 按单一模板建页矛盾 | 否决 |
| B. P03 只校验、不合并，把拒绝权留给 P04 | 改动为零 | 这正是现状：计划已通过的项到写阶段才失败，整批失败、回滚、会话退回；违反"可预见的不合规不得留到写入阶段" | 否决 |
| **C. P03 复用写阶段的模板选择（`_domain_template(domain, existing)`）做同一合并预检** | 单一事实源：两处同函数、同输入（目标页既有正文）；多模板领域缺 `knowledge_kind` 时与写阶段同样拒绝 | 多模板领域的算法页若误补口径小节，现在会在 P03 被拒（`increment_invalid`）而非 P04 整批失败——这是预期的更早暴露 | **采用** |

## 2. 关键实现约束

1. **同源取模板**：路由器与 `WikiGateAdapter.domain_page_template` 都调用 `router._domain_template(domain, content)`，输入都是目标页既有正文；写阶段的 `domain` 由目标页自身 `type` 与路径子目录解析，路由器在此之前已校验 `existing_type == page_type`，二者等价。
2. **拒绝优先于猜测**：`_domain_template` 返回 `None` 时路由判 `increment_invalid` 并带出 `template_problem`，不回退并集、不取第一个模板。
3. **create 不受影响**：`create` 分支无既有页，仍按草稿自身 `knowledge_kind` 选模板建页（既有行为）。
4. **回归钉住**：单测覆盖「兄弟模板小节在 P03 被拒且 P04 同样拒绝」「自身模板小节仍通过且不落盘」。

## 3. 验证方式

- **test**：`tests/test_wiki_route_declaration.py` 新增 `test_an_update_is_judged_against_the_target_pages_own_template_not_its_siblings`；运行该文件全量与 `python scripts/verify_repo.py`。
- **real**：重跑 2026-11-30 的沉淀批次：原 P04 合并失败应消失（该增量要么按算法页模板合并通过，要么在 P03 判 `increment_invalid` 跳过），P04 `PASS` 或不再因合并失败而 `FAILED`。
