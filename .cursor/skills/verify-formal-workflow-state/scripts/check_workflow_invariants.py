#!/usr/bin/env python
"""Bounded exhaustive state-space verifier for AI Flywheel workflow & queue invariants.

Executes every reachable action interleaving (up to bounded BFS depth) directly against
real SQLite `FlywheelDB` and `DistillQueueService` code (using in-memory SQLite backups
cloned from a single real-schema template for fast, zero-drift execution), reporting the
shortest counterexample trace in code terms for each violated safety invariant.
"""
from __future__ import annotations

import argparse
import collections
import json
import shutil
import sqlite3
import sys
import tempfile
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[4]
if str(REPO_ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "backend"))

from ai_flywheel.adapters.sessions import SessionAdapter
from ai_flywheel.config import FlywheelConfig
from ai_flywheel.core.queue_service import DistillQueueService
from ai_flywheel.core.triage import triage_session
from ai_flywheel.models import (
    IngressChannel,
    NodeExecution,
    NodeStatus,
    PlannedWrite,
    QueueStatus,
    RunStatus,
    SessionRecord,
    SessionStatus,
    WorkflowRunRecord,
)
from ai_flywheel.storage.db import FlywheelDB
from ai_flywheel.storage.db.schema import TERMINAL_RUN_STATUSES

T0 = datetime(2026, 12, 16, 1, 0, 0, tzinfo=timezone.utc)
LOCK_TTL_SECONDS = 60


@dataclass(frozen=True)
class Violation:
    model: str
    invariant: str
    detail: str
    trace: tuple[str, ...]
    state: dict[str, Any]


class _InMemoryFormalDB(FlywheelDB):
    """Real `FlywheelDB` backed by a shared in-memory SQLite URI for fast BFS replay.

    Preserves 100% of `FlywheelDB` SQL statements, `BEGIN IMMEDIATE`, `COMMIT`,
    `ROLLBACK`, `ON CONFLICT DO UPDATE`, and `PRAGMA foreign_keys=ON`.
    """

    def __init__(self, uri: str, *, init_schema: bool = True) -> None:
        self.db_path = Path(uri)
        self._uri = uri
        self._clock = None
        self.rules_generation = 0
        if init_schema:
            self._init_schema()

    def _open_connection(self, *, isolation_level: str | None = "") -> sqlite3.Connection:
        conn = sqlite3.connect(
            self._uri,
            uri=True,
            timeout=30.0,
            isolation_level=isolation_level,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn


# ================================================================ Model 1: Workflow Lock & Claims


def _seed_workflow_sessions(db: FlywheelDB) -> None:
    db._lock_ttl_seconds = LOCK_TTL_SECONDS
    for sk, sid in (("codex:s-a", "s-a"), ("codex:s-b", "s-b")):
        db.upsert_session(
            SessionRecord(
                session_key=sk,
                client="codex",
                session_id=sid,
                title=f"Session {sid}",
                project="formal",
                status=SessionStatus.PENDING,
            )
        )


def _make_run(run_id: str, session_key: str, status: RunStatus, now_iso: str) -> WorkflowRunRecord:
    return WorkflowRunRecord(
        run_id=run_id,
        trigger="test",
        phase="daily",
        runner_mode="dry_run",
        approval_mode="always",
        status=status,
        admitted_sessions=[session_key],
        nodes=[NodeExecution(node_id="P00_PREPARE", name="准备", actor="system", status=NodeStatus.PASS)],
        planned_writes=[
            PlannedWrite(
                target_kind="knowledge_doc",
                action="create",
                title="Note",
                relative_path=f"lessons/{run_id}.md",
                summary="s",
                requires_approval=True,
                approved=False,
            )
        ],
        started_at=now_iso,
    )


def _replay_workflow_trace(
    tmpl_conn: sqlite3.Connection,
    work_conn: sqlite3.Connection,
    db: _InMemoryFormalDB,
    trace: tuple[str, ...],
) -> tuple[dict[str, Any], list[Violation]]:
    tmpl_conn.backup(work_conn)
    db._lock_ttl_seconds = LOCK_TTL_SECONDS

    clock_sec = 0
    claims: dict[str, int] = {"run-A": 0, "run-B": 0}
    terminal_seen: dict[str, str] = {}
    violations: list[Violation] = []

    def now_iso() -> str:
        return (T0 + timedelta(seconds=clock_sec)).isoformat()

    def snapshot() -> dict[str, Any]:
        lock = db.get_workflow_lock()
        runs: dict[str, Any] = {}
        for rid in ("run-A", "run-B"):
            rec = db.get_workflow_run(rid)
            runs[rid] = None if rec is None else {"status": rec.status.value, "lock_released": rec.lock_released}
        sessions = {
            sk: (db.get_session(sk).status.value if db.get_session(sk) else None)
            for sk in ("codex:s-a", "codex:s-b")
        }
        return {
            "clock_sec": clock_sec,
            "lock": None if lock is None else {
                "run_id": lock["run_id"],
                "expired": bool(lock["expires_at"] and lock["expires_at"] <= now_iso()),
            },
            "runs": runs,
            "sessions": sessions,
            "claims": dict(claims),
        }

    for step_idx, action in enumerate(trace):
        prefix = trace[: step_idx + 1]
        ts = now_iso()

        if action == "advance_ttl":
            clock_sec += LOCK_TTL_SECONDS + 10
        elif action in ("start_A", "start_B"):
            rid = "run-A" if action == "start_A" else "run-B"
            sk = "codex:s-a" if rid == "run-A" else "codex:s-b"
            if db.get_workflow_run(rid) is None:
                prior_lock = db.get_workflow_lock()
                prior_unexpired_other = (
                    prior_lock is not None
                    and prior_lock["run_id"] != rid
                    and prior_lock["expires_at"] is not None
                    and prior_lock["expires_at"] > ts
                )
                ok = db.acquire_workflow_lock(rid, ttl_seconds=LOCK_TTL_SECONDS, now=ts)
                if prior_unexpired_other and ok:
                    violations.append(
                        Violation(
                            "workflow_lock_and_claims",
                            "I1_SingleLockOwner",
                            f"{rid} acquired workflow_lock while {prior_lock['run_id']} held an unexpired lock",
                            prefix,
                            snapshot(),
                        )
                    )
                if ok:
                    db.update_session_status(sk, SessionStatus.IN_PROGRESS)
                    db.save_workflow_run(_make_run(rid, sk, RunStatus.AWAITING_APPROVAL, ts))
        elif action in ("approve_A_portal", "approve_A_feishu", "approve_B_portal"):
            rid = "run-A" if action.startswith("approve_A") else "run-B"
            src = "feishu" if action.endswith("feishu") else "portal"
            if db.get_workflow_run(rid) is not None:
                prior_lock = db.get_workflow_lock()
                prior_unexpired_other = (
                    prior_lock is not None
                    and prior_lock["run_id"] != rid
                    and prior_lock["expires_at"] is not None
                    and prior_lock["expires_at"] > ts
                )
                res = db.claim_approval(
                    rid,
                    approved_mask=[True],
                    selected_option="批准全部",
                    source=src,
                    now=ts,
                )
                if res["claimed"]:
                    claims[rid] += 1
                    if prior_unexpired_other:
                        violations.append(
                            Violation(
                                "workflow_lock_and_claims",
                                "I1_SingleLockOwner",
                                f"claim_approval({rid}) stole unexpired lock from {prior_lock['run_id']}",
                                prefix,
                                snapshot(),
                            )
                        )
                    if claims[rid] > 1:
                        violations.append(
                            Violation(
                                "workflow_lock_and_claims",
                                "I2_FirstDecisionWins",
                                f"{rid} was claimed {claims[rid]} times across competing decisions",
                                prefix,
                                snapshot(),
                            )
                        )
                    if rid in terminal_seen:
                        violations.append(
                            Violation(
                                "workflow_lock_and_claims",
                                "I3_TerminalImmutability",
                                f"{rid} was already terminal ({terminal_seen[rid]}) yet claim_approval succeeded",
                                prefix,
                                snapshot(),
                            )
                        )
        elif action in ("reject_A_portal", "reject_A_feishu", "reject_B_portal"):
            rid = "run-A" if action.startswith("reject_A") else "run-B"
            sk = "codex:s-a" if rid == "run-A" else "codex:s-b"
            src = "feishu" if action.endswith("feishu") else "portal"
            if db.get_workflow_run(rid) is not None:
                prior_lock = db.get_workflow_lock()
                other_held = prior_lock["run_id"] if (prior_lock and prior_lock["run_id"] != rid) else None
                ok = db.claim_rejection(
                    rid,
                    reason="cancelled",
                    source=src,
                    nodes_json="[]",
                    digest_markdown="# cancelled",
                    now=ts,
                )
                if ok:
                    claims[rid] += 1
                    if claims[rid] > 1:
                        violations.append(
                            Violation(
                                "workflow_lock_and_claims",
                                "I2_FirstDecisionWins",
                                f"{rid} succeeded in claim_rejection after an earlier claim ({claims[rid]} total)",
                                prefix,
                                snapshot(),
                            )
                        )
                    if rid in terminal_seen:
                        violations.append(
                            Violation(
                                "workflow_lock_and_claims",
                                "I3_TerminalImmutability",
                                f"{rid} was already terminal ({terminal_seen[rid]}) yet claim_rejection succeeded",
                                prefix,
                                snapshot(),
                            )
                        )
                    after_lock = db.get_workflow_lock()
                    if other_held and (after_lock is None or after_lock["run_id"] != other_held):
                        violations.append(
                            Violation(
                                "workflow_lock_and_claims",
                                "I5_RejectionNeverStealsOtherLock",
                                f"claim_rejection({rid}) disturbed lock held by {other_held}",
                                prefix,
                                snapshot(),
                            )
                        )
                    sess = db.get_session(sk)
                    run_after = db.get_workflow_run(rid)
                    if sess is None or sess.status != SessionStatus.PENDING or run_after is None or not run_after.lock_released:
                        violations.append(
                            Violation(
                                "workflow_lock_and_claims",
                                "I6_CancelRestoresSessions",
                                f"claim_rejection({rid}) failed to restore {sk} to pending or set lock_released=True",
                                prefix,
                                snapshot(),
                            )
                        )
        elif action in ("finish_A_pass", "reap_A_failed", "finish_B_pass"):
            rid = "run-A" if action != "finish_B_pass" else "run-B"
            target_status = RunStatus.FAILED.value if action == "reap_A_failed" else RunStatus.PASS.value
            card_state = "failed" if target_status == RunStatus.FAILED.value else "executed"
            if db.get_workflow_run(rid) is not None:
                ok = db.finish_run_terminal(
                    rid,
                    status=target_status,
                    card_state=card_state,
                    error="stale reaped" if target_status == RunStatus.FAILED.value else None,
                    source="reaper" if action == "reap_A_failed" else "executor",
                    now=ts,
                )
                if ok and rid in terminal_seen:
                    violations.append(
                        Violation(
                            "workflow_lock_and_claims",
                            "I3_TerminalImmutability",
                            f"finish_run_terminal({rid}, {target_status}) overwrote terminal state {terminal_seen[rid]}",
                            prefix,
                            snapshot(),
                        )
                    )

        # Global post-step invariants
        lock_now = db.get_workflow_lock()
        for rid in ("run-A", "run-B"):
            rec = db.get_workflow_run(rid)
            if rec is None:
                continue
            st = rec.status.value
            if rid in terminal_seen and st != terminal_seen[rid]:
                violations.append(
                    Violation(
                        "workflow_lock_and_claims",
                        "I3_TerminalImmutability",
                        f"{rid} changed terminal status from {terminal_seen[rid]} to {st}",
                        prefix,
                        snapshot(),
                    )
                )
            if st in TERMINAL_RUN_STATUSES:
                terminal_seen[rid] = st
                if lock_now is not None and lock_now["run_id"] == rid:
                    violations.append(
                        Violation(
                            "workflow_lock_and_claims",
                            "I4_NoOrphanLockOnTerminal",
                            f"terminal run {rid} ({st}) still owns workflow_lock",
                            prefix,
                            snapshot(),
                        )
                    )
        if violations:
            return snapshot(), violations

    return snapshot(), violations


def check_workflow_model(max_depth: int) -> tuple[int, int, dict[str, Violation]]:
    actions = (
        "start_A",
        "start_B",
        "approve_A_portal",
        "approve_A_feishu",
        "reject_A_portal",
        "reject_A_feishu",
        "finish_A_pass",
        "reap_A_failed",
        "approve_B_portal",
        "reject_B_portal",
        "finish_B_pass",
        "advance_ttl",
    )
    tag = uuid.uuid4().hex[:8]
    tmpl_uri = f"file:formal_wf_tmpl_{tag}?mode=memory&cache=shared"
    work_uri = f"file:formal_wf_work_{tag}?mode=memory&cache=shared"
    tmpl_conn = sqlite3.connect(tmpl_uri, uri=True, isolation_level=None)
    work_conn = sqlite3.connect(work_uri, uri=True, isolation_level=None)
    try:
        tmpl_db = _InMemoryFormalDB(tmpl_uri, init_schema=True)
        _seed_workflow_sessions(tmpl_db)
        work_db = _InMemoryFormalDB(work_uri, init_schema=False)

        visited: set[str] = set()
        queue: collections.deque[tuple[str, ...]] = collections.deque([()])
        transitions = 0
        violations: dict[str, Violation] = {}

        while queue:
            trace = queue.popleft()
            snap, step_viols = _replay_workflow_trace(tmpl_conn, work_conn, work_db, trace)
            for v in step_viols:
                violations.setdefault(v.invariant, v)
            if step_viols:
                continue
            canon = {
                "lock": snap["lock"],
                "runs": snap["runs"],
                "sessions": snap["sessions"],
                "claims": snap["claims"],
            }
            key = json.dumps(canon, sort_keys=True)
            if key in visited:
                continue
            visited.add(key)
            if len(trace) >= max_depth:
                continue
            for act in actions:
                if act == "start_A" and snap["runs"]["run-A"] is not None:
                    continue
                if act == "start_B" and snap["runs"]["run-B"] is not None:
                    continue
                if act.startswith(("approve_A", "reject_A", "finish_A", "reap_A")) and snap["runs"]["run-A"] is None:
                    continue
                if act.startswith(("approve_B", "reject_B", "finish_B")) and snap["runs"]["run-B"] is None:
                    continue
                if act == "advance_ttl" and (snap["lock"] is None or snap["lock"]["expired"]):
                    continue
                transitions += 1
                queue.append((*trace, act))
        return len(visited), transitions, violations
    finally:
        work_conn.close()
        tmpl_conn.close()


# ================================================================ Model 2: Distill Queue Intents


TRANSCRIPT_V1 = (
    "User: investigate timeout bug in connection pool and trace root cause across services.\n"
    "Assistant: Checked metrics and connection pool config; pool max_size=5 caused queueing spikes. "
    "Increased pool max_size to 32, added timeout guard, and verified p99 latency dropped from 4.2s to 95ms.\n"
    "User: add regression test for pool exhaustion.\n"
    "Assistant: Added concurrency stress test covering 50 simultaneous requests; pytest passed 100%.\n"
)
TRANSCRIPT_V2 = (
    TRANSCRIPT_V1
    + "User: also verify graceful shutdown drains inflight requests.\n"
    + "Assistant: Added drain timeout check on shutdown and verified zero dropped requests in staging.\n"
)


def _replay_queue_trace(
    cfg: FlywheelConfig,
    tmpl_conn: sqlite3.Connection,
    work_conn: sqlite3.Connection,
    db: _InMemoryFormalDB,
    trace: tuple[str, ...],
) -> tuple[dict[str, Any], list[Violation]]:
    tmpl_conn.backup(work_conn)
    sessions = SessionAdapter(cfg, db, triage_fn=triage_session)
    svc = DistillQueueService(cfg, db, sessions)

    skey = "codex:formal-q1"

    def make_rec(content: str) -> SessionRecord:
        return SessionRecord(
            session_key=skey,
            client="codex",
            session_id="formal-q1",
            title="Pool timeout root-cause investigation",
            project="formal-app",
            workspace="/work/formal-app",
            summary="Investigated pool exhaustion and verified fix.",
            content=content,
            status=SessionStatus.PENDING,
        )

    def snap() -> dict[str, Any]:
        sess = db.get_session(skey)
        items = db.list_session_queue_items(skey)
        queued_revs = sorted({it.revision for it in items if it.status == QueueStatus.QUEUED})
        return {
            "opt_out": bool(sess.opt_out) if sess else False,
            "latest_rev": db.get_latest_queue_revision(skey),
            "queued_revs": queued_revs,
            "statuses": sorted((it.revision, it.status.value) for it in items),
        }

    opted_out_active = False
    hand_skip_active = False
    prev_rev = 0
    prev_audit_count = 0
    prev_statuses: list[tuple[int, str]] = []
    violations: list[Violation] = []

    for idx, act in enumerate(trace):
        prefix = trace[: idx + 1]
        if act == "archive_v1":
            svc.on_archive(
                "codex",
                "formal-q1",
                title="Pool timeout root-cause investigation",
                project="formal-app",
                workspace="/work/formal-app",
                summary="Investigated pool exhaustion and verified fix.",
                content=TRANSCRIPT_V1,
                channel=IngressChannel.CODEX_ARCHIVE,
            )
        elif act == "archive_v2":
            svc.on_archive(
                "codex",
                "formal-q1",
                title="Pool timeout root-cause investigation",
                project="formal-app",
                workspace="/work/formal-app",
                summary="Investigated pool exhaustion and verified fix.",
                content=TRANSCRIPT_V2,
                channel=IngressChannel.CODEX_ARCHIVE,
            )
        elif act == "explicit_enqueue_force":
            svc.on_explicit_enqueue(
                make_rec(TRANSCRIPT_V2),
                channel=IngressChannel.MCP_EXPLICIT,
                actor="mcp",
                force=True,
            )
            opted_out_active = False
            hand_skip_active = False
        elif act == "explicit_enqueue_soft":
            svc.on_explicit_enqueue(
                client="codex",
                session_id="formal-q1",
                title="Pool timeout root-cause investigation",
                project="formal-app",
                workspace="/work/formal-app",
                summary="Investigated pool exhaustion and verified fix.",
                content=TRANSCRIPT_V2,
                channel=IngressChannel.MCP_EXPLICIT,
                actor="mcp",
                force=False,
            )
        elif act == "withdraw":
            svc.on_withdraw(skey, reason_code="USER_WITHDRAW", detail="user_resumed", actor="hook")
        elif act == "opt_out":
            svc.on_opt_out(skey, reason="private", actor="mcp")
            opted_out_active = True
        elif act == "hand_distilled_skip":
            svc.on_hand_distilled_skip(skey, wiki_paths=["projects/formal/note.md"], actor="mcp")
            hand_skip_active = True

        st = snap()
        # Q1: opt_out dominance against passive archive, hand_distilled_skip, and force=False enqueue
        if opted_out_active and (not st["opt_out"] or len(st["queued_revs"]) > 0):
            violations.append(
                Violation(
                    "distill_queue_intent_interleavings",
                    "Q1_OptOutDominance",
                    f"opt_out veto broken after {act}: opt_out={st['opt_out']}, queued_revs={st['queued_revs']}",
                    prefix,
                    st,
                )
            )
        # Q5: hand_distilled_skip dominance against passive archive and force=False enqueue
        if hand_skip_active and len(st["queued_revs"]) > 0:
            violations.append(
                Violation(
                    "distill_queue_intent_interleavings",
                    "Q5_HandDistilledSkipDominance",
                    f"hand_distilled_skip veto broken after {act}: queued_revs={st['queued_revs']}",
                    prefix,
                    st,
                )
            )
        # Q2: single active queued revision
        if len(st["queued_revs"]) > 1:
            violations.append(
                Violation(
                    "distill_queue_intent_interleavings",
                    "Q2_SingleActiveRevision",
                    f"multiple concurrent QUEUED revisions coexist: {st['queued_revs']}",
                    prefix,
                    st,
                )
            )
        # Q3: revision monotonicity
        if st["latest_rev"] < prev_rev:
            violations.append(
                Violation(
                    "distill_queue_intent_interleavings",
                    "Q3_RevisionMonotonicity",
                    f"latest revision regressed from {prev_rev} to {st['latest_rev']}",
                    prefix,
                    st,
                )
            )
        prev_rev = st["latest_rev"]
        # Q4: every queue status change records a queue_item audit event
        with db.connect() as conn:
            audit_cnt = int(
                conn.execute("SELECT COUNT(1) FROM audit_events WHERE entity_type = 'queue_item'").fetchone()[0]
            )
        if st["statuses"] != prev_statuses and audit_cnt <= prev_audit_count:
            violations.append(
                Violation(
                    "distill_queue_intent_interleavings",
                    "Q4_AuditTrailSync",
                    f"queue statuses changed {prev_statuses} -> {st['statuses']} without new queue_item audit event (count={audit_cnt})",
                    prefix,
                    st,
                )
            )
        prev_statuses = list(st["statuses"])
        prev_audit_count = audit_cnt
        if violations:
            return st, violations

    return snap(), violations


def check_queue_model(max_depth: int) -> tuple[int, int, dict[str, Violation]]:
    actions = (
        "archive_v1",
        "archive_v2",
        "explicit_enqueue_force",
        "explicit_enqueue_soft",
        "withdraw",
        "opt_out",
        "hand_distilled_skip",
    )
    tmp = Path(tempfile.mkdtemp(prefix="flywheel-formal-q-"))
    work_dir = tmp / "run"
    work_dir.mkdir(parents=True, exist_ok=True)
    shutil.copytree(REPO_ROOT / "profile", work_dir / "profile")
    cfg = FlywheelConfig(base_dir=work_dir)
    cfg.knowledge_sink.wiki_gate_enabled = False

    tag = uuid.uuid4().hex[:8]
    tmpl_uri = f"file:formal_q_tmpl_{tag}?mode=memory&cache=shared"
    work_uri = f"file:formal_q_work_{tag}?mode=memory&cache=shared"
    tmpl_conn = sqlite3.connect(tmpl_uri, uri=True, isolation_level=None)
    work_conn = sqlite3.connect(work_uri, uri=True, isolation_level=None)
    try:
        _InMemoryFormalDB(tmpl_uri, init_schema=True)
        work_db = _InMemoryFormalDB(work_uri, init_schema=False)

        visited: set[str] = set()
        queue: collections.deque[tuple[str, ...]] = collections.deque([()])
        transitions = 0
        violations: dict[str, Violation] = {}

        while queue:
            trace = queue.popleft()
            snap, step_viols = _replay_queue_trace(cfg, tmpl_conn, work_conn, work_db, trace)
            for v in step_viols:
                violations.setdefault(v.invariant, v)
            if step_viols:
                continue
            key = json.dumps(snap, sort_keys=True)
            if key in visited:
                continue
            visited.add(key)
            if len(trace) >= max_depth:
                continue
            for act in actions:
                transitions += 1
                queue.append((*trace, act))
        return len(visited), transitions, violations
    finally:
        work_conn.close()
        tmpl_conn.close()
        shutil.rmtree(tmp, ignore_errors=True)


def _format_violations(viols: dict[str, Violation]) -> list[dict[str, Any]]:
    return [
        {
            "invariant": v.invariant,
            "detail": v.detail,
            "trace": list(v.trace),
            "state": v.state,
        }
        for v in viols.values()
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Bounded exhaustive invariant verifier for AI Flywheel.")
    parser.add_argument("--wf-depth", type=int, default=6, help="Max BFS depth for workflow lock/claims model (default: 6)")
    parser.add_argument("--queue-depth", type=int, default=5, help="Max BFS depth for distill queue intent model (default: 5)")
    parser.add_argument("--only", choices=("workflow", "queue", "all"), default="all")
    args = parser.parse_args(argv)

    report: dict[str, Any] = {"ok": True, "models": {}}

    if args.only in ("workflow", "all"):
        states, trans, viols = check_workflow_model(args.wf_depth)
        report["models"]["workflow_lock_and_claims"] = {
            "depth": args.wf_depth,
            "unique_states": states,
            "transitions_checked": trans,
            "ok": len(viols) == 0,
            "violations": _format_violations(viols),
        }
        if viols:
            report["ok"] = False

    if args.only in ("queue", "all"):
        states, trans, viols = check_queue_model(args.queue_depth)
        report["models"]["distill_queue_intent_interleavings"] = {
            "depth": args.queue_depth,
            "unique_states": states,
            "transitions_checked": trans,
            "ok": len(viols) == 0,
            "violations": _format_violations(viols),
        }
        if viols:
            report["ok"] = False

    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
