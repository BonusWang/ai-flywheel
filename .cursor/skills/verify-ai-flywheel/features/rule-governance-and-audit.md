# Rule governance and audit

Rule governance and audit lets a user inspect active-rule cap health identically from HTTP and CLI, park a rule for blind-test observation, and restore it cleanly.

## Sub-features

- `rule-audit-http` returns active rule count, `max_active_rules` cap, and read-only audit verdicts from `GET /api/site/rules/audit`.
- `rule-audit-cli-parity` runs `flywheel audit-rules --json` against the same `base-dir` and matches the HTTP `active_rules`.
- `rule-park-unpark` parks an active rule (`status = parked`) and restores it via `POST /api/site/rules/{rule_id}/park` and `/unpark`.

## How to get to it (user POV)

- Open `/rules` in the browser (`避坑规则` tab) to view the cap health bar, read-only audit summary, and per-rule `停放` / `恢复` buttons.
- Run `flywheel --base-dir <dir> audit-rules --json` in a terminal.
- Call `GET /api/site/rules/audit`, `POST /api/site/rules/{rule_id}/park`, and `POST /api/site/rules/{rule_id}/unpark`.

## Driving it with verify_harness.py

Preconditions:

- Isolated instance was launched with `--seed` so at least one active rule exists.
- `verify_harness.py doctor --state <state>` exits `0`.

- **Run rule governance journey.** Run `.venv\Scripts\python.exe .cursor/skills/verify-ai-flywheel/scripts/verify_harness.py drive --state <state> --feature rule-governance-and-audit`. Exit code is `0` and stdout JSON reports `"ok": true`.
- **Confirm HTTP/CLI audit parity.** Inspect `<evidence_dir>/rule-governance-and-audit/proof.json`: `http_rules_audit` and `cli_audit_rules_parity` report matching `active_rules` with CLI exit code `0`.
- **Confirm park/unpark round-trip.** Inspect `park_and_unpark_roundtrip`: confirms transition to `parked` and restoration to `verified_active` / `unverified_active`.

## Gotchas

- `flywheel audit-rules` is strictly read-only; if `--base-dir` is omitted, it reads the current working directory's `./data/` instead of the isolated temp directory.
- Unparking restores the rule to active status only when the target rule is currently `parked`.
