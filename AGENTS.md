# AGENTS.md — AI Flywheel

> The map, the rules and the gate. Read this before you change anything.

## 1. What this repository is & the 3+1 boundaries

A **local-first, evidence-driven AI collaboration flywheel**. AI clients (Claude Code, Codex,
Claude Desktop, Antigravity, …) talk to it over **MCP**; a thin forwarding hook serves clients that
cannot. A fixed **P00–P07** pipeline turns conversations into knowledge, and a **4-space exception
decision workbench** (今日 / 沉淀 / 规则与规矩 / 设置) surfaces approvals, queue triage, rules,
pure-YAML policies, scheduling and setup. Bundled policies sit in `profile/`, local overrides live
as pure YAML in `data/policies/*.yaml`, optional Wiki-schema and Feishu integrations live isolated
under `plugins/`, and the knowledge sink is pluggable. An optional **supervisor service identity**
(Bearer token read from a file, off by default) carries the maintainer's full authority on the HTTP
surface and every planned write, with its own `orca-supervisor` approval trail and `supervisor_access`
trace for writes made through the console's routes.

| Layer | Owns | Never owns |
|---|---|---|
| **Client Gateway & Distribution** — Model Routing `/v1`, MCP Hub (`/mcp`, stdio), Static Asset Sync | transport, protocol translation, SPA / `llms.txt` distribution | any decision, evidence record or knowledge write — it is **Non-SSOT** |
| **AI Flywheel — Governance & Evolution Engine** | P00–P07 state machine, execution evidence gate, rules / observations / dissents, SQLite + FTS5, the console, approval channels, MCP tools & resources | client-side model routing; personal policy content |
| **External Profile & Equipment Repo** (optional) — `profile.override_dir`, `skills/`, `agents/` | personal overrides mounted **read-only**; target of P04 **append-only** `SKILL.md` updates | engine state or knowledge documents; nothing here is committed to this public repository |
| **Mounted Knowledge Base** — local Markdown / Obsidian wiki | human-readable, Git-tracked knowledge; the `.wiki-schema.md` write contract; the FTS5 read-back index | policies, triggers, run state or approval decisions |

**Boundary rule of thumb:** a decision belongs to the engine, a human-readable document to the
knowledge base, anything personal outside this public repository. Rendered view:
[`docs/architecture.svg`](./docs/architecture.svg).

Stack: Python 3.11+ · FastAPI · Pydantic v2 · SQLite (FTS5) · MCP SDK · httpx · APScheduler;
React 19 + TypeScript + Vite. Version: `ai_flywheel.__version__` only.

## 2. Package map & single sources of truth

**Dependency direction:** `app.py` / `cli.py` / `mcp_server.py` → `runtime.py` → `core/` →
`adapters/` → `plugins/` → `storage/` → leaf primitives (`models`, `config`, `core/time_utils`,
`core/privacy`, `core/markdown_utils`, `core/approval_channel`, `plugins/contracts`). Adapters and
plugins never import the app layer; `storage/` never imports `plugins/`; `core/` never imports
`plugins/feishu/` (decoupled via `core/approval_channel.ApprovalChannel`); concrete plugins are
imported only at explicit assembly points (`runtime.py`, `adapters/delivery.py`,
`adapters/knowledge*.py`, `adapters/runners/*`, `core/pipeline/*`).

| Path | Owns |
|---|---|
| `backend/ai_flywheel/` | Entry points & assembly: `app.py` (lifespan daemons, MCP mount, CORS, SSE, SPA hosting, outermost `supervisor_credential` middleware), `routes/` (`overview`, `governance` incl. `POST /api/site/policies/{policy_id}/preview`, `runs` thin HTTP transport, `automations`, `supervisor` — 6 routes under `/api/supervisor`; unknown-query-param guard covers `/api/site/` and `/api/supervisor/`; retired `/api/v1/overview` and `/api/site/settings`), `mcp_server.py` (7 tools, 4 resources), `cli.py` (`serve`, `mcp-stdio`, `run`, `seed`, `doctor`, `config explain`, `audit-rules`, `init-client`, `hook-forward`, `feishu-check`), `config.py`, `models.py`, `runtime.py` (dependency container) |
| `core/` | Domain engine: `pipeline/` (composed `WorkflowOrchestrator` over `context.py` + `RunRecoveryRunner` / `PreApprovalStageRunner` / `PostApprovalStageRunner`; `orchestrator.py` is its compatibility facade and monkeypatch seam), `queue_service` (composed facade over `QueueContext` in `queue_compaction` + `queue_{reconcile,hand_distilled,archive_ingress,explicit,lifecycle}`), `governance`, `automation`, `activation`, `policies` + `policy_loader` (3-tier pure-file YAML merge with local overrides in `data/policies/*.yaml` and server-side preview), `triage`, `rule_audit` (read-only rule health audit, re-exported by `dream`), `dream` (weekly consolidation, 15 active-rule cap, `parked` blind-test auto-pruning), `core_card`, `doctor`, `onboarding`, `hooks` (`_TTLCache`), `publication`, `retro_advisory`, `connect_templates`, `heartbeat`, `approval_channel`, `supervisor` (service identity, credential rules, descriptive item categories, approval request checks), `privacy` (`SECRET_PATTERNS`, `is_sensitive_frontmatter`), `markdown_utils` (`split_frontmatter`, `parse_frontmatter`, `read_frontmatter_only`, text-shingle/boilerplate helpers), `receipts`, `time_utils` |
| `adapters/` | Core adapters: `channels/webhook.py` (vendor-neutral sanitized Webhook), `runners/` (CLI & OpenAI-compatible clients with structured `StagePrompt` prefix-cache split and `json_mode`, prompts, normalizers, outcomes), `knowledge.py` (facade over `knowledge_{types,fs,index,write}` with incremental FTS5 sync), `skills.py` (append-only), `sessions.py` / `transcripts.py` (`resolve_project_from_workspace`), `delivery.py` |
| `plugins/` | Physically isolated optional plugins: `contracts.py` (leaf boundary constants & errors), `wiki_schema/` (`.wiki-schema.md` contract, `routing_models`, `router`, `gate`, `validator`, `t5_adapter`, `domain_pages`, `practice_dedup`, `practice_index`, `global_index`, `postflight`), `feishu/` (`card`, `channel`, `check`, `listen`, `lark_cli`) |
| `storage/` | `db/` (SQLite v4 final-state `SCHEMA_SQL` aligned directly with `docs/schema.sql`, zombie `workflow_nodes`/`planned_writes` retired; split per repository: `workflow`, `session`, `rule`, `knowledge`, `asset`, `audit`, `dict`, `queue`), `fs_store` (immutable receipts), `outbox`, `clock`, `seed` |
| `frontend/src/` | 4-space exception decision workbench (warm-neutral surface + teal accent, light / dark / system theme; retired standalone `AboutPage`, `AutomationsPage`, `OutcomesLedgerTab`, `ConnectSandboxTab`): `pages/` (`HomePage` — 今日, `RunsPage` — 沉淀队列 + 审批与批次结论, `GovernancePage` — 避坑规则 / 执行规矩 YAML / 待拍板 / 知识保鲜, `SettingsPage` — 调度与审批 / 目录、模型与通道 / 客户端接入), `components/` (shared `SlideOverDrawer`, `ActionMenu`, `UnderlineTabs`, `SegmentedControl`, `workflows/`, `rules/`, `connect/`), `api.ts`, `types.ts`, `lib/{DictsContext,labels,errors,cronVisual,scrollLock,overlayEscape,useListKeyboardNav}.ts` |
| `profile/` · `docs/` · `openspec/` · `tests/` · `scripts/` | Bundled default policies & branding · `architecture.svg`, authoritative `schema.sql`, `data-model.md`, `glossary.md`, `architecture-governance/ADR.md` · spec baseline & changes · pytest (`tests/conftest.py`, capability-named suites, `tests/test_arch_invariants.py` pinning cross-layer/config/enum/DDL/AST contracts, `tests/plugins/` holding Wiki-schema & Feishu suites) · `verify_repo.py` |

**Single sources of truth**

| Question | The one place to look |
|---|---|
| What version is this? | `ai_flywheel.__version__` — portal, `/health`, `/llms.txt` and MCP all read it there; parity-verified across 4 manifests (`__init__.py`, `pyproject.toml`, `profile/site.yaml`, `frontend/package.json`) |
| Which runner will a batch use? | `adapters/runners/clients.py` → `resolve_runner_mode(cfg)` (`api:<model>` / `cli` / `dry_run`) |
| Is this write sensitive? | `models.is_sensitive_write()` — approval gate, Feishu card and Webhook all call it |
| Who may approve, and how is a supervisor decision recorded? | `core/supervisor.py` → `credential_refusal`, `approval_refusal`, `SUPERVISOR_AUTHORITY_VERSION`, `SUPERVISOR_SOURCE` — full maintainer authority: any planned write, any approval mode, whole or partial; `/api/supervisor/*` needs `Authorization: Bearer` from `supervisor.token_file`; approvals record `supervisor_review` before the claim, maintainer-route writes with the token record `supervisor_access` |
| What does the mounted wiki allow? | `plugins/wiki_schema/schema.py` → `WikiSchemaLoader` (`.wiki-schema.md`, cached per file revision; filename constant in `plugins/contracts.py`) |
| Where do local policy overrides live? | `data/policies/*.yaml` (3-tier pure-file merge in `core/policies.py` + `core/policy_loader.py`: bundled `profile/policies/` → read-only `profile.override_dir` → local `data/policies/`; server-side preview via `POST /api/site/policies/{policy_id}/preview`) |
| How are high-order rules governed? | `config.py` (`governance.max_active_rules = 15`, `park_after_days`, `park_retire_days`), `models.py` (`why`, `apply_when`, `RuleStatus.PARKED`), `core/rule_audit.py` (`audit_rules_readonly`, re-exported by `core/dream.py`) |
| What date is "today"? | `core/time_utils.py` — every product-facing date is a Shanghai date, never a host date |
| What counts as a secret or sensitive page? | `core/privacy.py` → `SECRET_PATTERNS` and `is_sensitive_frontmatter()` — single SSOT shared by write gate, index/dream filters, receipt store, and card renderer |
| How are frontmatter, shingles, and workspace projects parsed? | `core/markdown_utils.py` (`split_frontmatter`, `parse_frontmatter`, `read_frontmatter_only`, `char_4grams` / `strip_markdown_boilerplate`) and `adapters/transcripts.py::resolve_project_from_workspace()` |
| What does the run look like? | `workflow_runs` (authoritative JSON snapshots; zombie `workflow_nodes` / `planned_writes` tables retired) plus `run_sessions`, `decision_cards` — portal, API and MCP read the same projection |
| Which node ids exist? | `core/pipeline/constants.py` → `NODE_TEMPLATES` (re-exported by `core/orchestrator.py`; frontend labels cover exactly these ids) |

If two layers disagree, one is wrong — `tests/test_arch_invariants.py` says which.

## 3. P00–P07 pipeline & non-negotiable guardrails

A run is one batch. The stage boundaries are a **side-effect contract**: a stage that writes
something the contract does not list is a bug, even when the batch still ends `PASS`.

| Stage | Name | May read | May write | Notes |
|---|---|---|---|---|
| `P00_PREPARE` | 准备与对账 | config, sessions, receipts | run record, audit events | Reconciles the batch, never touches the knowledge base |
| `P01_BEGIN` | 独占启动 | sessions, budget | the workflow lock | One exclusive lock per run; the admission budget is decided here |
| `P02_REVIEW` | 全文审查 | the admitted sessions | **the run record only** | **Read-only**: mistakes and dissents are *candidates* in the node payload until approval |
| `P03_ROUTE_PLAN` | 路由与写入计划 | rules, skills, the wiki contract, existing domain page outlines | **the run record only** | **Read-only** for knowledge / observations / dissents / skills: it produces a *plan*, never a write |
| `P04_WRITE_VERIFY` | 受控写入与验收 | the plan | **the one controlled write stage** | Writes knowledge documents, rules and Skills, and the first to persist mistake observations and dissent records after approval; runs incremental FTS5 sync (`sync_fts_index`) **once per batch** after knowledge writes. With `knowledge_sink.auto_git_commit` on it also commits exactly the written files locally (never a push; Git failure is audited, never fatal) |
| `P05_SETTLE` | 台账与队列结算 | the run record | session status, `retro_queue`, the core card; when `phase in {"weekly", "both"}`, weekly Dream consolidation also updates rules, observations, dissents and card metrics | Idempotent: reviewed sessions become `processed`, unreviewed ones return to `pending`; runs weekly Dream consolidation when `phase in {"weekly", "both"}` (updating rules/observations/dissents/card metrics); refreshes the core card once (incremental FTS5 sync runs in P04, not P05) |
| `P06_REPORT` | 机器报告与摘要 | everything so far | the run digest | Read-only for the knowledge base |
| `P07_DELIVER` | 交付与终态释锁 | the digest | delivery records, the ask card, the lock | Terminal state: the exclusive lock is released here, never earlier |

**Fail-run contract.** A failed stage marks downstream stages `SKIPPED`, returns admitted sessions
to `pending`, releases the lock and ends the run `FAILED`; a rejected approval ends it `CANCELLED`,
not `PARTIAL`. **Why:** "nothing was written" and "half of it was written" must never look the same.

**The eight non-negotiable guardrails**

1. **No silent fallbacks.** If the configured planner or reviewer cannot produce a usable result, the run **fails** with a reason code and diagnostics — never a swap to the zero-cost heuristic while still reporting `api:<model>`. **Why:** a silent fallback turns "the model said something" into "we made something up".
2. **Cache only after validation.** A reply enters `api_cache/` only after passing semantic validation. **Why:** one unusable output cached today poisons every run that reuses it.
3. **Windows is first-class.** Backslash workspace paths split into clean segments, written documents use **LF**, shell scripts run under **Git Bash**, not WSL. **Why:** mixed separators and CRLF create phantom diffs and broken path matching.
4. **No production sleep hooks.** No environment variable may pause, hold or park a real batch mid-pipeline. **Why:** a shipped debug switch can freeze a real batch with no visible cause.
5. **The safety valve has the last word.** `safety_valves.auto_approve_writes = False` downgrades `workflow.approval_mode = "auto"` to `smart`, never to a bypass; `safety_valves.model_execution_enabled` gates every model or local-CLI runner. **Why:** configuration precedence must never turn a deliberate veto into an approval.
6. **This repository is public.** No personal paths, nicknames, credentials, private projects or local checkouts — not in code, comments, docs or SVG. Personal configuration belongs in the git-ignored `flywheel.yaml`; `verify_repo.py` fails the build on a leak. **Why:** one leaked path or token cannot be un-published.
7. **Background daemons need the `serve` role.** The recovery loop, archive sync, outbox tick and Feishu listener run only when the process role is `serve`. **Why:** two consumers of the same card subscription corrupt each other.
8. **A write is atomic and verified.** Write a temporary file, swap it in, read it back and compare. A Skill update **appends**: every byte of the old file is the prefix of the new one. **Why:** read-back catches a truncated page; append-only keeps the Skill history lossless.

## 4. Working agreement, hot files & the cross-layer checklist

Spec-driven flow: **Explore → Propose → Apply → Verify → Archive**.

- Read `openspec/config.yaml` before writing a proposal; it is injected into every generated artifact.
- A change lives in `openspec/changes/<kebab-case-name>/` with `proposal.md`, `specs/`, `design.md`, `tasks.md`; prefix `feat-` / `fix-` / `docs-` / `chore-` by kind.
- `openspec/specs/` is the baseline: a capability without one gets its baseline (`ADDED Requirements`) in the same change.
- Every task ends with its evidence method: 【test】 / 【real】 / 【static】.
- **Archiving is a human decision**, after Verify passed *and* real-run evidence exists. **Why:** a change that lives only in a chat or a commit cannot be reviewed, replayed or audited.

**Hot-file discipline.** `core/pipeline/*`, `core/queue_*`, `adapters/knowledge_*`,
`adapters/runners/*`, `plugins/wiki_schema/*`, `plugins/feishu/*` and `storage/db/*` are hot files:
several people and agents edit them. **Serialize the edits** — land one change, archive it, then start
the next.
**Why:** concurrent edits to the same state machine or write path create conflicts no test can
resolve, and an unarchived change leaves the next author guessing which contract is live.

**Anti-entropy rules.**

- **Declare retirement with every replacement.** Introducing a replacement path (new table, storage backend, UI flow, or helper) MUST declare the retirement or removal plan of the old path in the same change — never leave silent dual-write/dual-read shells behind. **Why:** parallel paths drift apart and double the surface every future change has to audit.
- **Never copy-paste plugin logic into `core/` or `storage/` to bypass AST import guards.** If the kernel genuinely needs a contract from a plugin, lift a narrow interface or constant into `plugins/contracts.py` or `core/approval_channel.py` instead of duplicating plugin rules inside core/storage. **Why:** duplicated plugin logic silently violates isolation while fooling the AST boundary tests.

**Cross-layer checklist.** A change is done only when every layer that knows about it agrees:

- [ ] Backend model / enum changed → frontend `types.ts` and `lib/labels.ts` changed too
- [ ] New config key → `config.py` **and** `flywheel.yaml.example`
- [ ] New node / stage → `NODE_TEMPLATES`, the stage matrix above, and the frontend labels
- [ ] New write target → `is_sensitive_write`, the approval gate, the Feishu card and Webhook agree
- [ ] New secret shape → `core/privacy.py` `SECRET_PATTERNS` (one set, every surface) **and** a sample in `scripts/guardrail_registry.py`
- [ ] New approval source or supervisor route → `core/supervisor.py` constants, `routes/supervisor.py`, and `EXPECTED_ROUTES` in `tests/test_approval_channel_abstraction.py`
- [ ] New stage side effect → the matrix above and a test that pins it
- [ ] New public text artifact kind → `verify_repo.py` `SCAN_SUFFIXES` scans it (SVG included)

**Why:** every row has a second consumer that fails silently when forgotten — a missing label, an
undocumented key, an unredacted secret. The checklist turns those silent failures into review gates.

## 5. Verification & evidence grades

```bash
python scripts/verify_repo.py              # hygiene → openspec → full pytest (including tests/plugins)
python scripts/verify_repo.py --core-only  # hygiene → openspec → kernel pytest (skips tests/plugins)
python scripts/verify_repo.py --frontend   # ... and the frontend build
pytest tests -q
openspec validate --all --strict
cd frontend && npm run build
python scripts/verify_smoke.py             # isolated runtime smoke: real CLI / serve / MCP, free port + temp data dir
```

The full loop — what to run, how to read a failure, and how to report evidence grades — lives in
`.claude/skills/verify/SKILL.md`.

`verify_repo.py` is the one command a reviewer runs: it exits non-zero as soon as a check fails,
never repairs anything, and its hygiene check covers code, docs, config and SVG text. **Why:** a
gate that can repair hides the failure it was meant to report.

Evidence grades: **real** (a real run) / **test** (an automated test) / **static** (a reading of the
code) / **unknown** (not verified). Claiming "fixed" needs at least `test`; anything touching the
write path, the API or a script needs `real`. **Why:** presenting a lower grade as proof is how an
unverified fix ships.

## 6. Git rules

- **Stage explicit paths:** `git add -- <path> [<path> …]`; never `git add -A` / `git add .`; review `git diff --cached` before committing. **Why:** the index must contain exactly the reviewed change; an unrelated file is a bug, not a convenience.
- **Conventional Commits:** `feat:`, `fix:`, `refactor:`, `docs:`, `chore:`, `test:`, optional scope (`feat(automation): …`), imperative subject, OpenSpec change name in the body; one logical change per commit. **Why:** the log is the release-note and blame source; mixed commits make both wrong.
- **Never commit local configuration or secrets:** `flywheel.yaml`, credentials, tokens, generated data and caches stay untracked. **Why:** this repository is public and history is forever; the hygiene gate is the backstop, not the permission.
- **No unauthorized history rewriting:** no `--force`, `--force-with-lease`, rebase or amend on published history without maintainer approval. A commit or push is a maintainer action: agents implement and verify, the maintainer lands. **Why:** rewriting shared history breaks every clone and every open change.
