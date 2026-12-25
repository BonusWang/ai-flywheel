# AI Flywheel verification map

This directory is the maintained source for verifying the user-facing behavior of AI Flywheel. Read this index before driving the app, then open the matching feature file as your recipe.

## Baseline preconditions

- Launch an isolated instance with `verify_harness.py launch --run-id <id> --seed --evidence-dir <dir>` on an ephemeral localhost port.
- Use a disposable temp `base-dir` (created automatically by `launch`) so concurrent runs never share state or touch `127.0.0.1:8765` or repo-local `./data/`.
- Run `verify_harness.py doctor --state <evidence_dir>/instance.json` and require exit code `0` (live PID, `/health` 200 with matching version, `FLYWHEEL-CORE.md` present, retired routes 404, built SPA 200).
- Never drive an instance that was not started by this verification run.

## Driving conventions

- Start every recipe from the baseline seeded state unless its preconditions say otherwise.
- Treat every command as literal; keep quoted names, route paths, and flags unchanged.
- Run automated API/CLI/side-effect checks through `.venv\Scripts\python.exe .cursor/skills/verify-ai-flywheel/scripts/verify_harness.py` (or `.venv/bin/python` on macOS/Linux).
- For browser checks, navigate to the `url` in `instance.json` and use stable URL routes (`/`, `/runs`, `/rules`, `/settings`; legacy `/automations` and `/about` redirect client-side) and visible button/tab text rather than CSS paths or coordinates.
- Restore mutated resources or run `cleanup` when finished; never delete proof artifacts during cleanup.

## Proof and skip reporting

- Capture both the user action and the resulting state, not only the final screen.
- Every `drive` run persists `<evidence_dir>/<feature>/proof.json` with HTTP status codes, exit codes, and read-only second-view confirmation of stored side effects.
- UI verification captures console error count (`0`) plus a screenshot with the app identity and target state visible.
- Report any unreachable entry point with the attempted command and the unmet precondition; never report a skipped path as verified through another path.

## Feature entry contract

Each feature file starts with an H1 title and one paragraph describing the user-visible behavior, followed by exactly four H2 sections in this order:

1. `Sub-features` lists short IDs with one line for each behavior.
2. `How to get to it (user POV)` lists every user entry point.
3. `Driving it with verify_harness.py` starts with `Preconditions:` and pairs each user action with an exact command and observable result.
4. `Gotchas` lists traps that can waste or invalidate a verification run.

## Features

- [Policy YAML editor](./policy-yaml-editor.md) covers read-only server-side preview, duplicate-key refusal, LF-only local YAML override persistence, and reset.
- [Outcome evidence gate](./outcome-evidence-gate.md) covers rejection of unbacked `real + pass` claims and SQLite round-trip of `used_knowledge_paths`.
- [Distill queue and runs](./distill-queue-and-runs.md) covers manual session admission into `distill_queue`, dry-run P00–P07 execution, events trail, and `CANCELLED` rejection semantics.
- [Rule governance and audit](./rule-governance-and-audit.md) covers read-only rule audit parity between HTTP and CLI plus `park` / `unpark` lifecycle transitions.
- [Console navigation and dicts](./console-navigation-and-dicts.md) covers the unified 9-category dictionary catalog, `/api/site/about` MCP inventory, and all 4 console SPA routes.
