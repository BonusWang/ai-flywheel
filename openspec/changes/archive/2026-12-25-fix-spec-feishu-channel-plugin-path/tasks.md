# Tasks: fix-spec-feishu-channel-plugin-path

- [x] 1. 核对现行代码与架构不变量测试中的飞书通道唯一位置（`plugins.feishu.*`）及旧路径退役断言【static】
  - 证据：`backend/ai_flywheel/plugins/feishu/` 六个模块；`adapters/channels/` 仅 `webhook.py`；`tests/test_arch_invariants.py` 的旧壳清理与插件隔离测试
- [x] 2. 编写 `approval-card-channels` delta `MODIFIED`，更正「通道实现的唯一权威位置」并完整保留原场景【static】
  - 证据：`specs/approval-card-channels/spec.md`
- [x] 3. 全仓核对 `adapters.channels.feishu` / `adapters/channels/feishu` / `core.feishu_` 引用并分类（现行规范、历史 ADR/CHANGELOG、测试夹具、禁止回流不变量）【static】
  - 证据：本变更 `evidence.md` §1
- [x] 4. 核对「3+1」「4 空间」「5+1」等架构表述与现状，列出不符项【static】
  - 证据：`evidence.md` §2（`.cursor/skills/verify-ai-flywheel` 的 5+1 旧表述只列出未改）
- [x] 5. 运行 `openspec validate --all --strict`、通道/架构不变量测试与全量门禁并记录结果【test】
  - 证据：`openspec validate --all --strict` 19 passed；定向套件 `250 passed in 83.08s`；全量门禁 `scripts/verify_repo.py --frontend`：hygiene 574 files clean、openspec PASS、pytest `1563 passed in 380.46s`、frontend PASS（evidence.md §3–§4）
