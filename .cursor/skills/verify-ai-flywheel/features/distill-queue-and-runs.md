# Distill queue and runs

Distill queue and runs lets a user submit a session into `distill_queue`, execute a controlled P00–P07 batch, inspect its stage events, and cleanly reject an awaiting batch into `CANCELLED`.

## Sub-features

- `queue-manual-admit` registers a manual session and lands an item in `distill_queue`.
- `queue-inventory-read` exposes the queued item through `GET /api/site/queue`.
- `run-dry-batch` executes a synchronous `dry_run` P00–P07 batch and records stage audit events.
- `run-reject-cancel` transitions an `AWAITING_APPROVAL` batch cleanly to `CANCELLED` (never `PARTIAL`).

## How to get to it (user POV)

- Open `/runs` in the browser to inspect the 6-state queue inventory (`待整理对话`) and pipeline batches (`整理批次`).
- Submit a session via the inline `ManualSessionForm` on `/runs`, MCP `flywheel_ingest_session` / `flywheel_session_intent`, or `POST /api/site/sessions` with `tags: ["manual"]`.
- Trigger or reject runs via `/runs` controls or `POST /api/site/runs` and `POST /api/site/runs/{run_id}/reject`.

## Driving it with verify_harness.py

Preconditions:

- Isolated instance is running with `runner.mode = dry_run`, `workflow.approval_mode = always`, and `verify_harness.py doctor --state <state>` exits `0`.

- **Run queue and batch journey.** Run `.venv\Scripts\python.exe .cursor/skills/verify-ai-flywheel/scripts/verify_harness.py drive --state <state> --feature distill-queue-and-runs`. Exit code is `0` and stdout JSON reports `"ok": true`.
- **Confirm queue ingress.** Inspect `<evidence_dir>/distill-queue-and-runs/proof.json`: `register_manual_session` records HTTP `200` and `verify_queue_inventory` confirms `antigravity:verify-q-001` is queued.
- **Confirm batch execution and rejection contract.** Inspect `run_dry_batch_and_read_events` (non-empty `run_id` and events trail) and `reject_awaiting_run_cancelled` (if paused, transitions to `CANCELLED`).

## Gotchas

- Calling `POST /api/site/sessions` without `"manual"` in `tags` (or `metadata.explicit_ingest: true`) writes only to `sessions` and does not enqueue into `distill_queue` immediately.
- `verify_harness.py` uses `runner.mode = dry_run` so zero external LLM calls occur; real model execution (`api`/`cli`) is verified separately against a configured endpoint.
