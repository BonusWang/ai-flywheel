# Tasks: 真实批次闭环吞吐、门禁与召回全链路优化

- [x] 1. Step 0：在 `flywheel.yaml.example` 补充 `plan_reasoning_effort` 建议并在本地配置启用按阶段推理强度 【static】
- [x] 2. Wave 1：支持多模板领域页 `wiki_route.knowledge_kind` 与 `template_kind_missing` 原因码，同步 P03 提示词并补单测 【test】
- [x] 3. Wave 2：实现 Preflight 会话级去重、低行动价值/高曝光零帮助卡收紧、ASCII 词边界匹配与 Hook 项目推断并补单测 【test】
- [x] 4. Wave 3：启用每连接 WAL `PRAGMA synchronous=NORMAL`、归档零写快路径、初筛记忆化及 P00 真实待审计数并补单测 【test】
- [x] 5. Wave 4：实现 P04 `batch_postflight` 合批 D2 验收与全批逆序 preimage 回滚，验证单次 pre/postflight 与共享索引逆序回滚 【test】
- [x] 6. Wave 5：将 `P02_MAX_SESSIONS` 提至 12，补 150 字符 open retro 硬底线、幽灵 observing 错题启动收敛与批次相关性召回并补单测 【test】
- [x] 7. Wave 6：实现 `max_skill_writes_per_run` / `skill_create_weekly_only`、`existing_skill_names[:120]` 与 `existing_rules.root_cause_key` 并补单测 【test】
- [x] 8. 全仓验证门禁（`python scripts/verify_repo.py --frontend`）全部通过 【test】
- [x] 9. 重启本地 `flywheel serve` 服务，验证 `/health`、WAL `synchronous=NORMAL`、幽灵错题收敛为 0、核心索引卡与 Preflight 去重实测 【real】
