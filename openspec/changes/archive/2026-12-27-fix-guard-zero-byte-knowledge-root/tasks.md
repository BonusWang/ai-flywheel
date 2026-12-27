# Tasks: 全零字节知识根防护（fix-guard-zero-byte-knowledge-root）

## 阶段 0：提案与规范

- [x] 1. 创建 OpenSpec 变更 `fix-guard-zero-byte-knowledge-root`（proposal / specs / design / tasks），`openspec validate fix-guard-zero-byte-knowledge-root --strict` 通过 【static】
  - 证据：`openspec validate fix-guard-zero-byte-knowledge-root --strict` → `Change 'fix-guard-zero-byte-knowledge-root' is valid`；`openspec validate --all --strict` → `Totals: 22 passed, 0 failed (22 items)`；`openspec status` 4/4 artifacts
- [x] 2. 修复前隔离回放：临时配置、临时库与临时根目录，先索引文档再截断为 0 字节，按 `serve` 启动路径起新进程，记录修复前的表行数、空正文行数、检索命中与 stderr（无 schema / 挂了 schema 两种情形）【real】
  - 证据：evidence.md §2（无 schema → 5 行全空正文、0 命中、stderr 空；挂了 schema → 0 行、0 命中、stderr 空）
- [x] 3. 记录改动前基线门禁的四项结果与 pytest 数量 【test】
  - 证据：evidence.md §1（guardrails 132 / hygiene 675 files / openspec 21 items / pytest 1851 passed，`OK: 4 check(s) passed.`）

## 阶段 1：实现

- [x] 4. `backend/ai_flywheel/adapters/knowledge_index.py`：`_kept_rows_for_an_empty_root` 改为接收同步已 stat 的 `current_files`，候选文件数为 0 或候选文件全部为 0 字节时判定为「空」；命中、开关关闭且表行数大于 0 时跳过重建、保留表与台账、返回保留行数；WARNING 增加候选文件数并区分两种形态；判定只看 `stat` 【test】
  - 证据：evidence.md §3.1；`_kept_rows_for_an_empty_root(current_files)` 用 `st_size` 数带内容的候选文件；`tests/test_knowledge_index_empty_root_guard.py` 24 passed；反证见 evidence.md §3.3
- [x] 5. `backend/ai_flywheel/config.py` 与 `flywheel.yaml.example`：更新 `knowledge_sink.allow_empty_root_rebuild` 的注释（复用开关，不新增配置键，`EXPLAINED_KEYS` 不变）【test】
  - 证据：两个文件仅注释改动（`git diff` 核对）；`test_the_switch_defaults_to_off_and_is_documented`、`test_config_explain_reports_the_switch` 通过；evidence.md §3.1

## 阶段 2：测试

- [x] 6. `tests/test_knowledge_index_empty_root_guard.py`：把钉住旧边界的用例改写为 0 字节形态的正向用例（新运行时启动同步保留表与台账且逐行不变、检索仍命中、恰好一条 WARNING 且含根路径 / `N row(s)` / 候选文件数 / 开关名；同进程再同步仍保留并再告警）；更新模块 docstring 【test】
  - 证据：`test_a_restart_with_zero_byte_files_keeps_the_index_and_warns`；子进程用例 `[zero-byte]`；两项在反证里都失败（evidence.md §3.3）
- [x] 7. 同一文件补齐：内容写回后重建、开关打开后照常重建、首次运行空表不拦、混合形态不受影响、合法归档仍清空为 0、增量路径不受影响、判定不读页面、挂了 schema 的根目录同样保留、非 0 字节但没有正文的文件不触发；子进程用例参数化覆盖「目录被删」与「文件全为 0 字节」【test】
  - 证据：evidence.md §3.2 用例表（24 项）；`pytest tests/test_knowledge_index_empty_root_guard.py -q` → `24 passed`
- [x] 8. 反证：临时去掉 0 字节判定，记下失败的用例；恢复后全部通过 【test】
  - 证据：evidence.md §3.3（临时改回「候选数大于 0 即不拦」→ `5 failed, 19 passed`，失败项列出；恢复后 `24 passed`）
- [x] 9. 既有 knowledge index 与配置相关套件、全量门禁全绿，记录修复前后的用例数 【test】
  - 证据：evidence.md §3.4（相关内核套件 173 passed；`python scripts/verify_repo.py` 四项全绿，pytest 1851 → 1863 passed）

## 阶段 3：验证

- [x] 10. 修复后重跑隔离回放：0 字节形态下新进程启动后表保留、stderr 出现 WARNING；开关打开后重建；内容写回后重建；隔离的 `flywheel serve` 进程（临时配置、独立端口）启动输出里可见该 WARNING 【real】
  - 证据：evidence.md §4.1（7 个场景 `failed_steps=0`：`zero` / `zero-schema` 保留 5 行且 stderr 一条 WARNING；`zero-then-restore` 恢复后重建且无告警；`zero-switch-on` 照常重建；`rmtree` / `clear` 保留并告警；`zero-serve` 真实 serve 进程 `/health` 200 且启动 stderr 有 1 条 WARNING；沙箱已删）
- [x] 11. 运行 `python scripts/verify_repo.py` 四项全绿并记录 pytest 数量；`openspec validate --all --strict` 通过 【test】
  - 证据：evidence.md §4.5（guardrails 132 / hygiene 681 files clean / openspec 22 scanned, 0 hits / pytest 1863 passed；`openspec validate --all --strict` 22 passed）
- [x] 12. Verify：逐条需求对到代码与测试（去掉实现即失败的测试）、检查证据等级不虚标、公开仓卫生 【static】
  - 证据：evidence.md §4.2（需求与 10 个场景逐条对照到代码行与用例）、§4.3（三维度：无 CRITICAL / WARNING）；§3.3 反证；改动文件 `--identity` 自检 0 命中
- [x] 13. 归档演练：在仓库外的临时副本里归档，确认基线只替换这一条 Requirement、原有场景全部保留 【static】
  - 证据：evidence.md §4.4（`~ 1 modified`、`+ 0, ~ 1, - 0`；只有该 Requirement 变化，场景 7 → 10，原 6 个逐字保留；开关 Requirement 与其他 4 个活跃变更目录未变；副本 `openspec validate --all --strict` 21 passed）

## 阶段 4：落地（维护者）

- [x] 14. 合入 `main`，重启现役 `serve` 后核验启动日志与索引状态 【real】
  - 证据：合并提交 `2a67ebb`（`--no-ff`，父提交 `65c7345` + `6b300fd`），合并后 `python scripts/verify_repo.py` 四项通过（guardrails 132 / hygiene 681 files clean / openspec 20 scanned, 0 hits / pytest 1863 passed）；Codex `gpt-6.3-astra` high 独立审核第 1 轮 PASS；现役 `serve` 重启后 `/health` ok，`knowledge_fts` 行数与各项目分布同重启前、空正文 0 行，启动日志无 `rebuild skipped`；用 `main` 代码在临时库与临时根上跑 9 个场景（带 schema 与不带 schema 的零字节重启保留并告警、同进程再同步、恢复后重建、开关放行、首次运行、合法归档、混合形态）全部通过
- [x] 15. 归档变更并更新基线 specs 【static】
  - 证据：变更目录移至 `openspec/changes/archive/2026-12-27-fix-guard-zero-byte-knowledge-root/`；基线 `control-plane-console` 只替换「空知识根目录不覆盖既有知识索引」一条 Requirement（场景 7 → 10：原 7 个场景中 6 个逐字保留、1 个旧边界场景被替换、新增 4 个），其余 Requirement 未变；`openspec validate --all --strict` 通过
