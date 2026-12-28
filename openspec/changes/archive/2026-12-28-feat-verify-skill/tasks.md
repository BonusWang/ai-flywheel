# Tasks — feat-verify-skill

每个任务行末标注证据方式：`【test】` 自动化测试 / `【real】` 真实运行 / `【static】` 代码与文档核对。

## 1. 提议

- [x] 1.1 写 `proposal.md`、`design.md`、`tasks.md` 与 `specs/repository-gate/spec.md` 增量，`openspec validate feat-verify-skill --strict` 通过 【static】

## 2. 实现

- [x] 2.1 新增 `scripts/verify_smoke.py`：阳性对照、真实 CLI / MCP stdio / serve 烟测与边界破坏检查，临时 base-dir + 空闲端口隔离与进程树清理 【test】
- [x] 2.2 新增 `.claude/skills/verify/SKILL.md`：触发范围、三段验证流程、耗时与失败处理、证据报告模板 【static】
- [x] 2.3 新增 `tests/test_verify_smoke.py`：钉住阳性对照、载荷校验器、坏桩失败 / 好桩通过、环境清除与命令参数顺序 【test】
  - `pytest tests/test_verify_smoke.py -q` → 10 passed；阳性对照 10/10 命中（不可达端口、HTTP 500、错误形状、错误版本、非 JSON 与校验器必坏 / 干净样本）。

## 3. 验证

- [x] 3.1 实跑 `python scripts/verify_smoke.py --controls-only`，阳性对照全部命中，证明不可达端口 / 500 / 错误形状 / 错误版本 / 非 JSON 均使探针失败 【real】
  - `python scripts/verify_smoke.py --controls-only` → 退出码 0，10/10 positive control(s) held（0.84s）。
- [x] 3.2 按 `.claude/skills/verify/SKILL.md` 从头到尾实跑静态门禁与运行期烟测，记录各项 PASS / FAIL 与耗时 【real】
  - `python scripts/verify_smoke.py` → 退出码 0，11/11 项 PASS（10.78s；guardrails 0.84s）；`python scripts/verify_repo.py` → 退出码 0，4/4 PASS（pytest 1907 passed）。明细见仓内忽略位置证据文件。
- [x] 3.3 最终树运行 `python scripts/verify_repo.py` 与 `openspec validate --all --strict` 全绿，记录扫描计数与 pytest 通过数 【real】
  - `scripts/verify_repo.py`：guardrails 132/132、hygiene 712 files clean（0 hits）、openspec scanned 20 / hits 0、pytest 1907 passed；`openspec validate --all --strict`：Totals 20 passed, 0 failed（0 items）。最终树复跑日志存入证据文件。
- [x] 3.4 确认烟测不触碰运行中的默认服务：实跑前后比对 `/health` 的 `started_at` 未变，无遗留子进程 【real】
  - 实跑前后 `/health` 的 `started_at` 均为 `2026-12-28T12:43:13.498958+08:00`；进程查询无 `verify_smoke` / `mcp-stdio` 残留，临时目录无 `flywheel-smoke-*` 残留。
- [x] 3.5 写仓内忽略位置的证据文件（命令与输出摘要）并开非草稿 PR，回读 PR 正文与 Verification 小节 【real】
  - 证据文件 `data/verify-skill-evidence.md`（`.gitignore` 忽略，不入库）；PR #21（base main）已创建，`gh pr view` 回读 `isDraft=false`、`state=OPEN`、正文含 `## Verification` 且 8 条证据分别以 `[real]` / `[test]` / `[static]` 开头、结尾为署名行。

## 4. 维护者收尾

- [ ] 4.1 复核后合入 main；Verify 通过且真实证据齐全后归档本变更 【static】
