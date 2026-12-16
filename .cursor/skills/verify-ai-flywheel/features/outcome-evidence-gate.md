# Outcome evidence gate

Outcome evidence gate blocks unbacked `real + pass` completion claims at submission time and persists verified outcomes—including `used_knowledge_paths`—into SQLite for ledger read-back.

## Sub-features

- `outcome-reject-empty-real` rejects `status="success"` when a `kind="real"` + `result="pass"` check has empty `evidence`.
- `outcome-accept-real` persists a valid verified outcome with HTTP `201` and returns an `outcome_id` and `receipt_hash`.
- `outcome-knowledge-roundtrip` persists `used_knowledge_paths` in SQLite (`outcomes.used_knowledge_paths_json`) and returns it unchanged in `GET /api/site/outcomes`.

## How to get to it (user POV)

- Call MCP tool `flywheel_record_outcome` from an AI client.
- Call `POST /api/site/outcomes` and inspect `GET /api/site/outcomes`.
- Open `/rules` in the browser and select the `完工验收` tab.

## Driving it with verify_harness.py

Preconditions:

- Isolated instance is running and `verify_harness.py doctor --state <state>` exits `0`.

- **Run outcome evidence gate journey.** Run `.venv\Scripts\python.exe .cursor/skills/verify-ai-flywheel/scripts/verify_harness.py drive --state <state> --feature outcome-evidence-gate`. Exit code is `0` and stdout JSON reports `"ok": true`.
- **Confirm empty-evidence rejection.** Inspect `<evidence_dir>/outcome-evidence-gate/proof.json`: step `reject_empty_real_evidence` records HTTP `422`.
- **Confirm SQLite round-trip.** Inspect step `accept_and_roundtrip_used_knowledge_paths`: records HTTP `201` and confirms the second read-only `GET /api/site/outcomes` returns the submitted `used_knowledge_paths` list intact.

## Gotchas

- `OutcomeCheck` uses singular `note` (not `notes`) and `CheckResult` uses `skipped` (not `skip`).
- When `applied_rule_ids` is non-empty, every listed `rule_id` must have a matching check entry with `result` in `{"pass", "fail"}` and non-empty `evidence`.
