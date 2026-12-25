---
name: verify-ai-flywheel
description: Scripted end-to-end verification skill for AI Flywheel (Web 4-space console, REST control plane, MCP HTTP/stdio, CLI). Use whenever proving a feature, bug fix, or refactor works against a real running isolated instance with captured evidence.
---

# Verify AI Flywheel

Drive a real, isolated AI Flywheel instance the way a user and AI client do: launch on a disposable port and data directory, check readiness with `doctor`, exercise mapped user journeys, verify stored side effects (SQLite rows, YAML files, derived core card), capture durable proof artifacts, and tear down only what this run started.

> **Isolation rule:** Never drive or mutate the user's shared `127.0.0.1:8765` instance or repo-local `./data/`. Every verification run launches its own disposable `base-dir` and ephemeral localhost port. If two runs execute side by side, give each a unique `--run-id`.

## Launch

Start a seeded, disposable instance on an automatically chosen free localhost port:

```powershell
# Windows (repo root)
.venv\Scripts\python.exe .cursor/skills/verify-ai-flywheel/scripts/verify_harness.py launch --run-id demo-01 --seed --evidence-dir .tmp-verify-proof/demo-01
```

```bash
# macOS / Linux (repo root)
.venv/bin/python .cursor/skills/verify-ai-flywheel/scripts/verify_harness.py launch --run-id demo-01 --seed --evidence-dir .tmp-verify-proof/demo-01
```

What `launch` does:
1. Creates a disposable temp workspace (`<temp>/ai-flywheel-verify-<run_id>`) and copies the repo's bundled `profile/` into it.
2. Writes a minimal `flywheel.yaml` pinning `server.host = 127.0.0.1`, a freshly bound ephemeral free port, `knowledge_sink.type = builtin_kb`, `runner.mode = dry_run`, and `workflow.schedule_enabled = false`.
3. Starts `flywheel --base-dir <temp_dir> serve --seed` (reusing the built `frontend/dist` SPA automatically via fallback).
4. Polls until **both** `GET /health` returns HTTP `200` (`status == "ok"`) **and** `<temp_dir>/data/FLYWHEEL-CORE.md` exists on disk (proving startup migrations, seed, and derived core-card build all finished).
5. Writes `<evidence_dir>/instance.json` containing `pid`, `url`, `port`, `base_dir`, `evidence_dir`, `version`, and `started_at`.

## Doctor

Before driving any feature, run the read-only health check:

```powershell
.venv\Scripts\python.exe .cursor/skills/verify-ai-flywheel/scripts/verify_harness.py doctor --state .tmp-verify-proof/demo-01/instance.json
```

`doctor` exits `0` only when:
- The recorded `pid` is alive.
- `GET <url>/health` returns HTTP `200` with `version` equal to `ai_flywheel.__version__`.
- `<base_dir>/data/FLYWHEEL-CORE.md` exists.
- Retired routes (`GET /api/v1/overview`, `GET /api/site/settings`) return HTTP `404`.
- Built SPA root (`GET <url>/`) returns HTTP `200` HTML.

If `doctor` fails, stop and fix the launch before running any feature recipe.

## Drive

Read [features/README.md](./features/README.md) first, then pick the matching feature recipe and run it with `verify_harness.py drive`:

```powershell
# Drive one mapped feature
.venv\Scripts\python.exe .cursor/skills/verify-ai-flywheel/scripts/verify_harness.py drive --state .tmp-verify-proof/demo-01/instance.json --feature policy-yaml-editor

# Or drive every mapped feature
.venv\Scripts\python.exe .cursor/skills/verify-ai-flywheel/scripts/verify_harness.py drive --state .tmp-verify-proof/demo-01/instance.json --feature all
```

For visual/DOM checks on the built 4-space console, point your browser tool at the `url` recorded in `instance.json` and use stable URL routes (`/`, `/runs`, `/rules`, `/settings`; legacy `/automations` and `/about` redirect client-side to `/settings?tab=schedule` and `/`) and visible tab/button labels documented in each feature file. Never click mutating controls on `127.0.0.1:8765`.

## Evidence

Every `drive` run writes structured proof JSON into `<evidence_dir>/<feature>/proof.json` (plus `summary.json` when running `--feature all`). Each proof captures:
- `feature_id`, `entry_point`, `url`, `version`, and `timestamp`.
- Every action step: exact HTTP method + path (or CLI argv), status / exit code, and response snapshot.
- Second read-only verification of stored side effects:
  - Policy edits: disk read-back of `<base_dir>/data/policies/<policy_id>.yaml` (UTF-8, LF-only) + `GET /api/site/policies`.
  - Outcome submissions: `GET /api/site/outcomes` confirming `used_knowledge_paths` round-trip in SQLite + `GET /api/site/rules` revalidation effect.
  - Queue & runs: `GET /api/site/queue` + `GET /api/site/runs` + `GET /api/site/runs/<run_id>/events`.
  - Rule governance: `flywheel audit-rules --json` + `GET /api/site/rules/audit` + `POST .../park` / `unpark` read-back.
  - Console & dicts: `GET /api/site/dicts` (57+ items across 9 categories), `GET /api/site/about` (7 MCP tools), SPA HTML check.

## Cleanup

Always tear down the disposable instance after verification (even on failure):

```powershell
.venv\Scripts\python.exe .cursor/skills/verify-ai-flywheel/scripts/verify_harness.py cleanup --state .tmp-verify-proof/demo-01/instance.json
```

`cleanup` rules:
- Kills **only** the recorded `pid` tree started by `launch` (never kills by process name).
- Deletes only the disposable `<base_dir>` temp directory.
- **Preserves** `<evidence_dir>` and all `proof.json` artifacts so evidence survives teardown.

## Helpers

- [scripts/verify_harness.py](./scripts/verify_harness.py) — self-contained CLI (`launch`, `doctor`, `drive`, `cleanup`) using Python stdlib + the repo's `.venv` `httpx`.
- Invoke with `.venv\Scripts\python.exe .cursor/skills/verify-ai-flywheel/scripts/verify_harness.py <subcommand> ...` (or `.venv/bin/python` on macOS/Linux).

## Feature Map

- [features/README.md](./features/README.md) — index, baseline preconditions, driving conventions, and proof contract.
- [features/policy-yaml-editor.md](./features/policy-yaml-editor.md)
- [features/outcome-evidence-gate.md](./features/outcome-evidence-gate.md)
- [features/distill-queue-and-runs.md](./features/distill-queue-and-runs.md)
- [features/rule-governance-and-audit.md](./features/rule-governance-and-audit.md)
- [features/console-navigation-and-dicts.md](./features/console-navigation-and-dicts.md)

## Maintenance

When routes, CLI flags, or UI controls change, run `/maintain-verification-skill` to keep `verify_harness.py` and `features/*.md` aligned with the live application.
