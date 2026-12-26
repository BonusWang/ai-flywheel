# Evidence — feat-console-today-action-desk

Dates are 2026-12-26. Branch `task/console-today-desk` (origin `https://github.com/BonusWang/ai-flywheel.git`), based on `main` at `ffb080d`, merged with `origin/task/console-shell-quality` at `167a45a`.

## Pinned test infrastructure versions

| Package | Version |
|---|---|
| vitest | 5.1.2 |
| jsdom | 31.3.0 |
| @testing-library/react | 16.3.3 |
| @testing-library/user-event | 14.6.15 |
| @testing-library/jest-dom | 8.0.0 |

Byte-identical `vitest.config.ts`, `src/test/setup.ts` and the five exact devDependencies with `task/console-shell-quality`; `package.json` adds only the `test` script beyond them. jsdom prints an `EBADENGINE` warning on Node 24.14.0 (it asks for ^24.15.0); tests run fine.

## Ticket 1 — issue #11 data states, timeout, error page, empty state (grade: test)

- `npm test` (at commit `967018f`): 5 files / 10 tests passed — `src/components/home/HomePage.test.tsx` data-state suite: skeleton → two columns; any of the three requests failing fails the whole load; failed reload clears old data, shows the error page and the last successful load time, details collapsed; details expand; timeout past `HOME_LOAD_TIMEOUT_MS` → `请求超时` → retry goes back to loading → ready; `查看最近运行` navigates to runs; `暂无数据` with queue entry; starting the first run from the empty state calls `api.startRun({phase:'auto', auto_approve:null},{background:true})` and follows the run; dead letters are read in the same load (`listQueue({status:'dead_letter', limit:10})`).
- `npm run build` (`tsc -b && vite build`) passed.
- Commit `967018f` pushed.

## Ticket 2 — issue #12 two-column action desk (grade: test)

- `npm test` (at commit `d87d5e6`): 5 files / 50 tests passed. New suites:
  - `pendingKinds.test.ts` (8): one entry per kind, five type tags, severity/labels/actions per kind, tag ≠ severity vocabulary, comparator (severity rank → oldest → id).
  - `projectPending.test.ts` (11): passing day → empty; awaiting run projection (title, scope, writes, sensitive flags, risk hints, summary); failed run projection; live running run stays out of the list; stuck run variants (no lock, other lock, null heartbeat, stale heartbeat); dead-letter projection; ordering mixes; never `awaiting-info`; helpers.
  - `pulseModel.test.ts` (12): healthy day pulse, cron preview fallback, failed vs awaiting health, live vs stuck running, dead letters, schedule factors, runtime-environment factors, queue counts, overall-status detail links; three final tests pin the three separate dimensions (ready + needs-decision + ok; failed item + attention health; failed load carries no data).
  - `HomePage.test.tsx` action-desk suite (10): `当前无需介入`, awaiting row, running only in pulse, failed run row + pulse, stuck run, dead-letter ordering, max 5 + `查看全部（9）`, pulse cell links, refresh button.
- `pytest tests/test_arch_invariants.py tests/test_contract_ssot.py tests/test_safety_valves_and_metrics.py -q` → 122 passed (frontend source scans included).
- Commit `d87d5e6` pushed.

## Ticket 3 — issue #13 detail drawer and actions (grade: test)

- `npm test` (at commit `d9cbd8a`): 7 files / 74 tests passed. New suites:
  - `drawerModel.test.ts` (11): latest-three timeline split and ordering; event source per kind; receipt filtering by admitted sessions / session key; retry plan (same phase new round, unknown phase → auto; requeue); approval indices.
  - `PendingDrawer.test.tsx` (11): header/summary first with no state-changing request; expandable planned-write details; related ids with navigation; failed cause/time/scope + timeline latest 3 + expand older; receipts filtered to admitted sessions and raw error only in the separate modal; blocked run has no retry and opens the full run; approve confirmation shows count and target scope, cancel sends nothing, confirm calls `approveRun('run-awaiting-1', [0,1,2], {background:true})`; reject refuses empty/whitespace reason and sends the trimmed reason; run retry confirmation shows batch and "不会重放", confirm calls `startRun({phase:'daily', auto_approve:null},{background:true})`; dead-letter retry confirmation shows target, confirm calls `queueItemAction('q-dead-9','requeue')`; failed action keeps the drawer open and does not report completion.
  - `HomePage.test.tsx` (+2): approving in the drawer stays on the page, refreshes the list and the handled item leaves it (row → `当前无需介入`); requeuing a dead letter from the drawer refreshes the list.
- `pytest` three invariant suites → 122 passed. `npm run build` passed.
- Commit `d9cbd8a` pushed.

## Integration merge (grade: test)

- `git fetch origin` + `git merge origin/task/console-shell-quality` (commit `4ddd447`). Conflict only in `frontend/src/App.tsx`: kept the lazy-loaded routes inside `React.Suspense` and the home desk store (`<HomePage home={home} … />`); removed the static page imports.
- After merge: `npm test` 14 files / 92 tests passed (7 home-related files: 73 tests); `npm run build` passed with split chunks and no chunk-size warning (largest `react-vendor` 223.24 kB; `HomePage` 59.93 kB).

## Gate (grade: test / static)

- `ai_flywheel.__file__` = `<worktree>/backend/ai_flywheel/__init__.py`.
- `PYTHONPATH=backend;tests python scripts/verify_repo.py`: guardrails 132 positive controls / hits 0; hygiene 667 clean; openspec 21 scanned; pytest 1839 passed in 337.04s; 4 checks passed. (The frontend check was run separately: other branch's `check_frontend` runs `npm test` when the script exists; the full `--frontend` pass ran on `task/console-shell-quality`.)
- `openspec validate --all --strict`: 21 passed, 0 failed (includes `change/feat-console-today-action-desk`).
- `docs/glossary.md` section 5 added in its own `docs:` commit (`d983a19`); OpenSpec change added in `docs(openspec)` commit.

## Real-browser sandbox check (grade: real, partial)

- Worktree `frontend/dist` built from the merged tree and served by the worktree backend started through `create_app(config_path=<sandbox>/flywheel.yaml, base_dir=<sandbox>, process_role="cli")` on `http://127.0.0.1:8792` (loopback only); `ai_flywheel.__file__` pointed at the worktree backend.
- Sandbox: temp copy of the local config with host 127.0.0.1, port 8792, `data_dir` in the sandbox, empty `knowledge_root` in the sandbox, schedule and catch-up off, all safety valves off except `workflow_enabled` (kept on to avoid an artificial "自动整理已关闭" factor), runner `dry_run` with API base URL/key and CLI command emptied, webhook and Feishu CLI disabled. State DB was a sqlite backup from a read-only immutable open (`integrity_check ok`). One **sandbox-only** row (`sandbox-dead-1`, status `dead_letter`) was cloned from a queued row in the copy so the pending drawer could be exercised; the production data directory was never written.
- Audit hook in the launcher blocked file writes/mkdir/rename/chmod outside the sandbox, subprocesses, non-loopback sockets and sqlite connections outside the sandbox; 0 violations.
- Observed in the browser (1440×900):
  - Two-column desk: left 「待我处理」 with 1 item (可重试 · 失败 · 失败, title, failure reason, 影响范围：ai-flywheel · Claude Code, 查看失败原因, 打开完整队列详情); right 「运行脉搏」总体状态 需要关注 (1 段对话进入死信; secondary factors 定时调度已暂停, 运行环境为演练模式), 定时调度已暂停, 当前运行 空闲, 队列水位 排队 153 段 · 死信 1, 最近一次运行 通过 2026-12-26 #01 20:04:36, 查看死信队列, footer 数据更新于 … · 本地快速演练 · 智能审批.
  - Drawer: header badges/title/time, 影响范围, 原因, 失败详情, collapsible 关联对象与标识, 时间线 (0 条), 回执证据, footer 重试 / 打开完整队列详情; clicking 重试 replaced the footer with the confirmation group (重试对象, 实际动作：重新加入待整理队列); 确认重试 showed the toast 「已重新加入待整理队列，下一轮整理时会再处理」, closed the drawer and refreshed the list to 「当前无需介入」 (最近成功运行, 下次计划运行 定时调度已暂停, 健康与调度 系统健康：需要关注 · 调度：已暂停) with 队列水位 154 段 and no dead letter.
  - Error page: sandbox server stopped, 「刷新今日状态」 → old data cleared, sidebar badges cleared, in-frame alert 「今日状态加载失败」, 失败时间 + 请求出错, 上次成功加载 21:56:04, buttons 重试 / 查看最近运行, collapsed 错误详情.
  - Retry: server restarted, 「重试」 → back to the two-column desk.
  - Theme: switching to 深色 checked the radio and changed the theme (follow-system/light/dark switch still works).
- Not exercised in the browser: approve and reject confirmations (the DB copy has no awaiting-approval run and no such row was injected; covered by tests), an awaiting-approval drawer, a failed-run drawer, and the full-receipt modal.
- Sandbox, launcher scripts and server process were removed afterwards; port 8792 has no listener. Playwright MCP wrote its snapshot files under the user home (`~/.playwright-mcp`), not inside the repository.

## Removed or moved from the old home page

- KPI strip (待整理对话 / 活跃避坑规则 / 交付首次通过率): removed from home; queue depth is in the pulse, the other two stay in 规则与规矩 and 沉淀.
- `ExperienceSummary` collapsed block: removed from home.
- 「待我拍板」 governance list (high-priority mistakes, open dissents, manual retro groups): removed from home; lives in 规则与规矩 → 待拍板 (with its badge).
- Attention skills and expired cards: removed from home; lives in 规则与规矩 → 资产保鲜.
- Core index card button/modal: removed from home; 规则与规矩 owns the core card.
- Old pulse strip and latest-run summary card: replaced by the right-column RunPulse and the latest-run pulse cell; full conclusions remain on 沉淀 run detail.
- Old action queue card: split into the pending list (approvals, failed runs, blocked runs, dead letters) and the 沉淀 space for the full queue.

## Not available from the engine

- Semantic-duplicate hint for planned writes: not in the payload; not rendered.
- Next scheduled run: `next_run_at` is null when the scheduler is not armed in the current process; the UI falls back to `preview_next_run_at` and marks the process factor as attention.
- `awaiting-info` pending kind: decision cards (`ask` / `fcheck`) have no read route; the kind exists in the union and registry but is never produced.
- Approval id: an approval is a run in `AWAITING_APPROVAL`; `approvalId` is always null and not rendered.
- Receipts per run: `/api/site/outcomes?limit=200` is filtered client-side to the run's admitted sessions, so receipts older than the latest 200 outcomes are not listed.
- Next scheduled run / semantic duplicate / per-write diffs beyond `content_preview`: absent.

## Choices to revisit

- Governance hygiene items are not on the home pending list (Option: engine work items only); a maintainer who wants rule/dissent hygiene sees it only through the 规则与规矩 badge.
- The `attention` severity rank exists in the comparator and registry but no current production projection emits it.
- 「查看全部」 of dead letters leads to the dead-letter filter of the queue in 沉淀; when the pending mix also contains run items it leads to the pipeline tab.
- Stuck-run detection uses the browser clock against `stale_after_seconds` (default 300 s); a client clock skew above ~4 minutes can misfire.
- Retrying a failed run starts a new round with the same phase instead of replaying the failed plan (no retry-run endpoint exists).
- The home page no longer shares the core index card modal with 规则与规矩; the baseline requirement was modified accordingly.
- Home tests are 73 of the 92 frontend tests; the other 19 belong to the merged shell-quality branch.
