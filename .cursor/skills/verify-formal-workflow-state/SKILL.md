---
name: verify-formal-workflow-state
description: Bounded exhaustive state-space formal verifier for AI Flywheel's P00–P07 exclusive lock, atomic approval/rejection claims, terminal immutability, and DistillQueueService intent interleavings. Use whenever editing workflow_repo.py, core/pipeline/{coordinator,recovery}.py, or core/queue_*.py.
---

# Formal Verification: Workflow Lock, Approval Claims & Queue Interleavings

Exhaustively explores every reachable interleaving (up to bounded depth) **directly against the real SQLite `FlywheelDB` and `DistillQueueService` code**—not a disconnected toy model—checking 11 safety invariants across competing runs, lock expirations, concurrent portal/Feishu approvals & rejections, zombie executors, and queue intent races.

## Tool Choice & Rationale

- **Tool:** Pure Python bounded BFS state-space model checker ([scripts/check_workflow_invariants.py](./scripts/check_workflow_invariants.py)) executing directly against `ai_flywheel.storage.db.FlywheelDB` and `ai_flywheel.core.queue_service.DistillQueueService` via shared in-memory SQLite backups (`sqlite3.Connection.backup`).
- **Why this tool:** Neither TLC (TLA+), Spin, Z3, nor Lean 4 is installed in the repository toolchain, whereas every developer already runs `.venv\Scripts\python.exe` (Python 3.11+ with SQLite). Running bounded exhaustive BFS directly over real SQLite transactions (`BEGIN IMMEDIATE`, `COMMIT`, `ROLLBACK`, `ON CONFLICT DO UPDATE`, `PRAGMA foreign_keys=ON`) avoids model-to-code drift, completes both models in ~3.5 seconds, and systematically explores every reachable event order that hand-written unit tests miss.

## Coverage Record

- **Last confirmed in sync at commit:** `cac7339`
- **Covered files and functions:**
  - `backend/ai_flywheel/storage/db/workflow_repo.py`: `acquire_workflow_lock`, `renew_workflow_lock`, `release_workflow_lock`, `claim_approval`, `claim_rejection`, `finish_run_terminal`, `save_workflow_run`
  - `backend/ai_flywheel/core/queue_service.py`: `DistillQueueService`
  - `backend/ai_flywheel/core/queue_archive_ingress.py`: `ArchiveIngressHandler.on_archive`
  - `backend/ai_flywheel/core/queue_explicit.py`: `ExplicitIngressHandler.on_explicit_enqueue`
  - `backend/ai_flywheel/core/queue_lifecycle.py`: `QueueLifecycleHandler.on_withdraw`, `on_opt_out`
  - `backend/ai_flywheel/core/queue_hand_distilled.py`: `HandDistilledPolicy.on_hand_distilled_skip`

> When any file above changes after the sync commit, re-run the check below and move the sync commit forward **only after** confirming every branch and precondition in the code is still faithfully represented. Use `/maintain-formal-verification-skill` if a check fails and you need to distinguish real code bugs from model drift or update the model after an intentional contract change.

## Properties Verified

### Model 1: Workflow Lock & Atomic Claims (2 competing runs `run-A` / `run-B`, depth <= 6)

Verified at commit `cac7339`: **96 unique states, 742 transitions checked, 0 violations**.

| Property | Promise in plain words | Harm if broken |
|---|---|---|
| `I1_SingleLockOwner` | While a run holds an unexpired `workflow_lock`, no other run can acquire it or claim approval. | Two pipelines write the same Wiki/SQLite store simultaneously. |
| `I2_FirstDecisionWins` | Each run can be claimed (approved or rejected) at most once across portal and Feishu races. | Double P04 execution or approval after user cancellation. |
| `I3_TerminalImmutability` | Once a run reaches `PASS`, `PARTIAL`, `CANCELLED`, or `FAILED`, no late approval, rejection, or zombie `finish_run_terminal` can alter its status. | A reaped failed batch gets resurrected as `PASS`, corrupting audit truth. |
| `I4_NoOrphanLockOnTerminal` | A run in any terminal state never remains the owner of `workflow_lock`. | All future scheduled batches deadlock until TTL expiry. |
| `I5_RejectionNeverStealsOtherLock` | Rejecting `run-A` never deletes a `workflow_lock` currently held by `run-B`. | Cancelling an expired run silently unlocks a live concurrent batch. |
| `I6_CancelRestoresSessions` | When `claim_rejection` succeeds, all admitted sessions in `run_sessions` return to `pending` and `lock_released` is `True`. | Cancelled sessions vanish from future distillation batches. |

### Model 2: Distill Queue Intent Interleavings (1 session, depth <= 5)

Verified at commit `cac7339`: **35 unique states, 154 transitions checked, 0 violations** (`Q1`–`Q5` all PASS).

| Property | Promise in plain words | Harm if broken |
|---|---|---|
| `Q1_OptOutDominance` | After `on_opt_out` (until an explicit `on_explicit_enqueue(..., force=True)`), passive `on_archive`, `on_hand_distilled_skip`, or soft `on_explicit_enqueue(..., force=False)` never clears `opt_out` or leaves a `QUEUED` item. | Opted-out private sessions leak back into distillation. |
| `Q2_SingleActiveRevision` | At most one `revision` has `QUEUED` items for a session at any instant. | Duplicate stale revisions get reviewed twice in parallel batches. |
| `Q3_RevisionMonotonicity` | `get_latest_queue_revision(session_key)` never decreases. | Revision numbering collides or overwrites history. |
| `Q4_AuditTrailSync` | Every queue status transition records at least one new `audit_events` row (`entity_type="queue_item"`). | Silent state transitions disappear from queue history UI. |
| `Q5_HandDistilledSkipDominance` | After `on_hand_distilled_skip` (until `on_explicit_enqueue(..., force=True)`), passive `on_archive` or soft `on_explicit_enqueue(..., force=False)` never re-opens a `QUEUED` item. | Hand-distilled sessions get distilled a second time automatically. |

## Bounds & What Is Not Covered

- **Bounds:** Model 1 explores 2 runs (`run-A`, `run-B`) with 1 planned write and 1 admitted session each, discrete clock steps (`t0`, `t0 + ttl + 10s`), up to BFS depth `6`. Model 2 explores 1 session across 2 transcript revisions and all 7 intent actions (`archive_v1`, `archive_v2`, `explicit_enqueue_force`, `explicit_enqueue_soft`, `withdraw`, `opt_out`, `hand_distilled_skip`) up to BFS depth `5`.
- **Not covered:** Multi-process OS filesystem locks (`O_EXCL` on `practice_index.py`), external network retries in `plugins/feishu/`, multi-chunk splitting (`chunk_index > 1`), multi-session queue interactions, and OS-level multi-threaded `SQLITE_BUSY` contention beyond transactional atomicity.

## How to Run

```powershell
# Windows (repo root) — full check (~3.5s)
.venv\Scripts\python.exe .cursor/skills/verify-formal-workflow-state/scripts/check_workflow_invariants.py

# Single model only
.venv\Scripts\python.exe .cursor/skills/verify-formal-workflow-state/scripts/check_workflow_invariants.py --only workflow
.venv\Scripts\python.exe .cursor/skills/verify-formal-workflow-state/scripts/check_workflow_invariants.py --only queue
```

```bash
# macOS / Linux (repo root)
.venv/bin/python .cursor/skills/verify-formal-workflow-state/scripts/check_workflow_invariants.py
```

- Exit code `0`: all reachable states within bounds satisfied every invariant.
- Exit code `1`: prints each violated invariant, its shortest counterexample trace in code terms, and the violating DB snapshot.
- **Triage rule:** Never weaken an invariant to force a pass. First replay the reported trace against the covered code lines above: if the code violates its own documented contract, fix the code (or report the finding); only update the checker when an intentional contract change altered the state machine, then update the Coverage Record and sync commit.
