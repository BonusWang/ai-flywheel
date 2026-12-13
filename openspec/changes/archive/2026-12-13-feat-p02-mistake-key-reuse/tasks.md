# Tasks: P02 错题复用时复用既有 root_cause_key

- [x] 1. `adapters/runners/contracts.py`：`BaseWorkflowRunner.review_sessions` 增加可选关键字参数 `existing_observations`（默认 `None`），并写明语义 【test】
- [x] 2. `adapters/runners/prompts.py`：新增清单渲染（上限 30 条、四字段、title 脱敏并截断 60 字），`_build_p02_prompt` 仅在非空时追加复用指令与 `existing_observations` 输入键；空输入逐字节不变 【test】
- [x] 3. `adapters/runners/clients.py` / `adapters/runners/heuristic.py`：执行器接受并透传（启发式不使用）新参数 【test】
- [x] 4. `core/pipeline/stage_pre_approval.py`：`_run_p02_review` 以 `status="observing"`、`limit=30` 读取观察池，按 runner 签名兼容传入，P02 保持只读 【test】
- [x] 5. `tests/test_p02_review_contract.py`：新增 4 个回归测试——无既有错题提示词不变、清单上限 / 字段白名单 / 脱敏 / 复用指令、端到端复用后 P04 累加 1→2、旧版 runner stub 兼容 【test】
- [x] 6. `python -m pytest tests/test_p02_review_contract.py tests/test_arch_invariants.py -q` 与 `openspec validate --all --strict` 通过 【test】
- [ ] 7. 真实批次观察：重启 `flywheel serve` 后跑一次真实沉淀批，确认 P02 输入携带观察池清单，且同根因错题在 P04 后 `occurrence_count` 累加 【real】
