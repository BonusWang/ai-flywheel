"""Shared typed pipeline runtime context and node/queue/tracing plumbing.

``PipelineContext`` holds the typed collaborators and mutable coordinator state
(such as ``feishu_channel``, ``broker``, ``on_node_begin``) shared across
:class:`RunRecoveryRunner`, :class:`PreApprovalStageRunner`, and
:class:`PostApprovalStageRunner`, replacing untyped multiple-inheritance mixins
with explicit composition.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any, Callable

from ai_flywheel.adapters.delivery import DeliveryAdapter
from ai_flywheel.adapters.knowledge import KnowledgeSinkAdapter
from ai_flywheel.adapters.runners import (
    PlanDiagnostics,
    PlanUnavailableError,
    ReviewUnavailableError,
)
from ai_flywheel.adapters.sessions import SessionAdapter
from ai_flywheel.adapters.skills import SkillWriterAdapter
from ai_flywheel.config import FlywheelConfig
from ai_flywheel.core.activation import ActivationEngine
from ai_flywheel.core.approval_channel import ApprovalChannel
from ai_flywheel.core.heartbeat import HeartbeatManager
from ai_flywheel.core.pipeline.constants import (
    NODE_TEMPLATES,
    REVIEW_SOURCE_LABELS,
    LockLostError,
)
from ai_flywheel.core.pipeline.events import EventBroker
from ai_flywheel.core.pipeline.helpers import (
    HandDistilledPlan,
    filter_hand_distilled_plan,
    partial_write_payload,
)
from ai_flywheel.core.policies import PolicyEngine
from ai_flywheel.core.queue_service import (
    DISTILL_MODE_GOVERNANCE_ONLY,
    DISTILL_MODE_SKIPPED,
    DistillQueueService,
)
from ai_flywheel.models import (
    INCIDENT_APPROVAL_REASON,
    DistillQueueItem,
    NodeExecution,
    NodeStatus,
    PlannedWrite,
    QueueStatus,
    SessionRecord,
    WorkflowRunRecord,
    declares_private_page,
    is_incident_write,
    is_sensitive_write,
    utc_now_iso,
)
from ai_flywheel.storage.db import FlywheelDB
from ai_flywheel.storage.fs_store import ImmutableFileStore

logger = logging.getLogger(__name__)


@dataclass
class StageTracker:
    """Tracks the currently executing node and its start timestamp for fail-run reporting."""

    active_node: str
    t0: float


@dataclass
class PipelineContext:
    """Typed container of pipeline collaborators and shared stage plumbing."""

    cfg: FlywheelConfig
    db: FlywheelDB
    fs_store: ImmutableFileStore
    policies: PolicyEngine
    activation: ActivationEngine
    sessions: SessionAdapter
    knowledge: KnowledgeSinkAdapter
    delivery: DeliveryAdapter
    broker: EventBroker
    skill_writer: SkillWriterAdapter
    queue: DistillQueueService
    heartbeat: HeartbeatManager
    feishu_channel: ApprovalChannel | None = None
    on_node_begin: Callable[[str, str], None] | None = None

    # ---------------- node plumbing & approval policy ----------------

    @staticmethod
    def needs_manual_approval(
        planned_writes: list[PlannedWrite],
        approval_mode: str,
        high_write_threshold: int = 6,
        *,
        allow_auto_incidents: bool = False,
        allow_auto_project_config: bool = False,
    ) -> tuple[bool, list[str]]:
        """Whether a batch stops for a human before anything is written, and the reasons it shows.

        ``always`` stops for every batch and ``smart`` for the sensitive ones. ``auto``
        releases routine writes without asking — and holds private/credential pages as well
        as incident cards unless ``allow_auto_incidents`` is explicitly enabled.
        """
        if not planned_writes:
            return False, []
        if approval_mode == "always":
            return True, [f"当前为每次人工审批模式（共 {len(planned_writes)} 项）"]
        if approval_mode == "auto":
            forced: list[str] = []
            for write in planned_writes:
                if is_incident_write(write) and not allow_auto_incidents:
                    forced.append(write.approval_reason or INCIDENT_APPROVAL_REASON)
                elif declares_private_page(write.content_preview):
                    forced.append(write.approval_reason or f"涉及含凭据或私密页面：{write.title}")
            return bool(forced), forced
        # Smart mode: routine notes & trial rules auto-pass; only Skill creation/updates, high-risk, or large batches pause
        reasons: list[str] = []
        for w in planned_writes:
            # The same predicate the Feishu card and the portal use: a write the
            # card calls sensitive is sensitive for the gate, too.
            if not is_sensitive_write(
                w,
                allow_auto_incidents=allow_auto_incidents,
                allow_auto_project_config=allow_auto_project_config,
            ):
                continue
            if w.target_kind == "skill_improvement":
                reasons.append(w.approval_reason or f"涉及 Skill 变更：{w.title}")
            else:
                reasons.append(w.approval_reason or f"重要变更：{w.title}")
        if len(planned_writes) > high_write_threshold:
            reasons.append(f"本批建议写入共 {len(planned_writes)} 项（超过自动放行阈值 {high_write_threshold}）")
        return bool(reasons), reasons

    @staticmethod
    def new_nodes() -> list[NodeExecution]:
        return [
            NodeExecution(node_id=nid, name=name, actor=actor, status=NodeStatus.PENDING)
            for nid, name, actor in NODE_TEMPLATES
        ]

    @staticmethod
    def get_node(run: WorkflowRunRecord, node_id: str) -> NodeExecution:
        for n in run.nodes:
            if n.node_id == node_id:
                return n
        raise KeyError(node_id)

    # ---------------- heartbeat & lock checkpoint ----------------

    def start_heartbeat(self, run_id: str) -> None:
        self.heartbeat.start(run_id)

    def stop_heartbeat(self) -> None:
        self.heartbeat.stop()

    def ensure_lock(self, run: WorkflowRunRecord) -> None:
        """Synchronous lock checkpoint before a side effect: renew or fail the run."""
        if not self.db.renew_workflow_lock(run.run_id):
            raise LockLostError(f"执行期间失去独占锁：{run.run_id}（锁缺失或已易主）")

    # ---------------- queue plumbing ----------------

    def claim_queue_item(self, item: DistillQueueItem, run: WorkflowRunRecord) -> DistillQueueItem | None:
        """Bind one queued item to this run as PROCESSING (the P01 claim)."""
        return self.db.update_queue_item_status(
            item.queue_id,
            QueueStatus.PROCESSING,
            run_id=run.run_id,
            actor="p01_begin",
            reason_code="RUN_CLAIMED",
            summary=f"claimed by {run.run_id}",
        )

    def publish_queue_update(self, source: str, run_id: str, queue_ids: list[str]) -> None:
        """Tell the portal the inventory of this run changed (one SSE event per stage)."""
        if not queue_ids:
            return
        self.broker.publish(
            "queue_updated",
            {"source": source, "run_id": run_id, "queue_ids": list(queue_ids)},
        )

    def claimed_queue_ids(self, run: WorkflowRunRecord) -> list[str]:
        """The ids P01 claimed for this run, read from the node payload."""
        try:
            payload = self.get_node(run, "P01_BEGIN").payload
        except KeyError:
            return []
        if not isinstance(payload, dict):
            return []
        return [str(qid) for qid in (payload.get("claimed_queue_ids") or [])]

    def emit_run(self, event_type: str, run: WorkflowRunRecord, extra: dict[str, Any] | None = None) -> None:
        data = {
            "run_id": run.run_id,
            "status": run.status.value,
            "lock_released": run.lock_released,
            "nodes": [n.model_dump(mode="json") for n in run.nodes],
            "planned_writes": [w.model_dump(mode="json") for w in run.planned_writes],
        }
        if extra:
            data.update(extra)
        self.broker.publish(event_type, data)

    def begin_node(self, run: WorkflowRunRecord, node_id: str) -> float:
        node = self.get_node(run, node_id)
        node.status = NodeStatus.RUNNING
        node.started_at = utc_now_iso()
        self.db.save_workflow_run(run)
        if self.on_node_begin is not None:
            self.on_node_begin(run.run_id, node_id)
        self.emit_run("node_update", run, {"active_node": node_id})
        return time.perf_counter()

    def enter_stage(
        self,
        run: WorkflowRunRecord,
        tracker: StageTracker,
        node_id: str,
        simulate_fail_node: str | None,
        fail_message: str,
    ) -> float:
        tracker.active_node = node_id
        t0 = self.begin_node(run, node_id)
        tracker.t0 = t0
        if simulate_fail_node == node_id:
            raise RuntimeError(fail_message)
        return t0

    def finish_node(
        self,
        run: WorkflowRunRecord,
        node_id: str,
        t0: float,
        *,
        status: NodeStatus = NodeStatus.PASS,
        summary: str = "",
        internal_checks: list[dict[str, Any]] | None = None,
        artifacts: list[str] | None = None,
        payload: dict[str, Any] | None = None,
    ) -> None:
        node = self.get_node(run, node_id)
        node.status = status
        node.finished_at = utc_now_iso()
        node.duration_ms = max(1, int((time.perf_counter() - t0) * 1000))
        node.summary = summary
        if internal_checks is not None:
            node.internal_checks = internal_checks
        if artifacts is not None:
            node.artifacts = artifacts
        if payload is not None:
            node.payload = payload
        _, rhash = self.fs_store.write_receipt(
            f"runs/{run.run_id}",
            node_id,
            node.model_dump(mode="json"),
        )
        node.receipt_hash = rhash[:16]
        self.db.save_workflow_run(run)
        # Node-end lock renewal: non-fatal here; the next synchronous checkpoint
        # (or the heartbeat watchdog semantics) treats actual loss as a fail-run.
        try:
            self.db.renew_workflow_lock(run.run_id)
        except Exception:
            logger.warning("lock renewal at node end failed for %s", run.run_id, exc_info=True)
        self.emit_run("node_update", run, {"active_node": node_id})

    # ---------------- tracing & hand-distilled session helpers ----------------

    def trace_dropped_plan_items(self, run: WorkflowRunRecord, plan_info: PlanDiagnostics) -> None:
        """Put every planned-write item that did not make it into the plan into the audit trail and the log."""
        invalid = len(plan_info.dropped_items) - plan_info.over_limit_count
        self.db.append_audit_event(
            entity_type="workflow_run",
            entity_id=run.run_id,
            event_type="plan_items_dropped",
            actor="p03_plan",
            summary=(
                f"{len(plan_info.dropped_items)} 个计划项未列入写入计划"
                f"（{invalid} 项未通过校验，{plan_info.over_limit_count} 项超出单批上限）"
            ),
            payload=plan_info.to_dict(),
        )
        logger.warning(
            "Run %s: %s planned-write item(s) not planned (%s invalid, %s over limit): %s",
            run.run_id,
            len(plan_info.dropped_items),
            invalid,
            plan_info.over_limit_count,
            [(item["index"], item["reasons"]) for item in plan_info.dropped_items],
        )

    def trace_unavailable_plan(self, run: WorkflowRunRecord, exc: PlanUnavailableError) -> None:
        """Leave the per-item evidence on the P03 node and in the audit trail before the run fails."""
        self.get_node(run, "P03_ROUTE_PLAN").payload = {
            "plan_source": exc.diagnostics.source,
            "plan_diagnostics": exc.diagnostics.to_dict(),
            "plan_error": str(exc),
        }
        if exc.diagnostics.dropped_items:
            self.trace_dropped_plan_items(run, exc.diagnostics)
        logger.warning("Run %s: P03 write plan unavailable: %s", run.run_id, exc)

    def trace_unavailable_review(self, run: WorkflowRunRecord, exc: ReviewUnavailableError) -> None:
        """Leave the reason on the P02 node and in the audit trail before the run fails."""
        diagnostics = exc.diagnostics
        self.get_node(run, "P02_REVIEW").payload = {
            "review_source": diagnostics.source,
            "review_diagnostics": diagnostics.to_dict(),
            "review_error": str(exc),
        }
        self.db.append_audit_event(
            entity_type="workflow_run",
            entity_id=run.run_id,
            event_type="review_unavailable",
            actor="p02_review",
            summary=(
                f"{REVIEW_SOURCE_LABELS.get(diagnostics.source, diagnostics.source)}的审查结果不可用，本批不审查、不写入"
            ),
            payload={**diagnostics.to_dict(), "message": str(exc)},
        )
        logger.warning("Run %s: P02 review unavailable: %s", run.run_id, exc)

    def stored_sessions(self, session_keys: list[str]) -> dict[str, SessionRecord]:
        """Source session records of a planned write, looked up where runs persist them."""
        return {record.session_key: record for key in session_keys if (record := self.db.get_session(key))}

    def distill_modes(self, session_keys: list[str]) -> dict[str, str]:
        """How each of these sessions is distilled right now (``full`` unless declared otherwise)."""
        modes: dict[str, str] = {}
        for key in dict.fromkeys(session_keys):
            record = self.db.get_session(key)
            if record is not None:
                modes[key] = self.queue.distill_mode_of(record)
        return modes

    def declared_keys(self, session_keys: list[str], modes: frozenset[str]) -> list[str]:
        """The sessions currently distilled in one of ``modes``.

        Always read from the database, never carried over from an earlier node: a
        client may declare a session hand-distilled while a batch that admitted it
        is still between P01 and P04.
        """
        current = self.distill_modes(session_keys)
        return [key for key, mode in current.items() if mode in modes]

    def taken_out_of_distillation(self, session_key: str) -> bool:
        """Whether the session is declared ``hand_distilled`` with ``governance_only=false`` right now.

        Read from the database on every call: the declaration can be made at any moment,
        including while a batch that named this session is already between P00 and P01.
        Such a session produces nothing — no document, no rule, no Skill, no mistake or
        dissent — so it is not admitted in the first place. Only an explicit enqueue,
        which makes a new declaration, takes it back.
        """
        return self.distill_modes([session_key]).get(session_key) == DISTILL_MODE_SKIPPED

    def _split_parent_admitted_sessions(self, run: WorkflowRunRecord) -> list[str]:
        """Resolve the parent run's admitted sessions for an ``approval_split`` follow-up run.

        Follow-up runs keep ``admitted_sessions=[]`` so rejection or failure never reverts
        sessions already settled by the parent run, while P04 still checks hand-distilled
        declarations against the parent's admitted sessions.
        """
        parent_run_id = ""
        for node_id in ("P03_ROUTE_PLAN", "P01_BEGIN"):
            try:
                payload = self.get_node(run, node_id).payload
            except KeyError:
                continue
            if not isinstance(payload, dict):
                continue
            raw_sessions = payload.get("parent_admitted_sessions")
            if isinstance(raw_sessions, list) and raw_sessions:
                return [str(sk) for sk in raw_sessions if str(sk)]
            if not parent_run_id and payload.get("parent_run_id"):
                parent_run_id = str(payload["parent_run_id"])
        if parent_run_id:
            parent = self.db.get_workflow_run(parent_run_id)
            if parent is not None and parent.admitted_sessions:
                return list(parent.admitted_sessions)
        return []

    def leave_out_hand_distilled(
        self,
        run: WorkflowRunRecord,
        items: list[PlannedWrite],
        *,
        actor: str,
        documents_summary: str,
        items_summary: str,
        report_unknown_keys: bool = True,
    ) -> tuple[HandDistilledPlan, set[str]]:
        """Take what may not be written out of ``items``, by the declarations in the database."""
        admitted_keys = list(run.admitted_sessions)
        if not admitted_keys and run.trigger == "approval_split":
            admitted_keys = self._split_parent_admitted_sessions(run)
        cited = [str(key) for item in items for key in item.source_session_keys]
        modes = self.distill_modes([*admitted_keys, *cited])
        governance = {key for key, mode in modes.items() if mode == DISTILL_MODE_GOVERNANCE_ONLY}
        taken_out = {key for key, mode in modes.items() if mode == DISTILL_MODE_SKIPPED}
        plan = filter_hand_distilled_plan(
            items,
            governance_only_keys=governance,
            taken_out_keys=taken_out,
            admitted_keys=admitted_keys,
        )
        if plan.documents_left_out:
            self.db.append_audit_event(
                entity_type="workflow_run",
                entity_id=run.run_id,
                event_type="governance_only_wiki_skipped",
                actor=actor,
                summary=f"{len(plan.documents_left_out)} {documents_summary}",
                payload={
                    "skipped_docs": plan.documents_left_out,
                    "governance_only_session_keys": sorted(governance | taken_out),
                },
            )
        if plan.items_left_out:
            self.db.append_audit_event(
                entity_type="workflow_run",
                entity_id=run.run_id,
                event_type="plan_items_left_out",
                actor=actor,
                summary=f"{len(plan.items_left_out)} {items_summary}",
                payload={
                    "items": plan.items_left_out,
                    "taken_out_session_keys": sorted(taken_out),
                    "admitted_session_keys": list(admitted_keys),
                },
            )
        if report_unknown_keys and plan.unknown_source_keys:
            self.db.append_audit_event(
                entity_type="workflow_run",
                entity_id=run.run_id,
                event_type="plan_item_unknown_source_keys",
                actor=actor,
                summary=(
                    f"{len(plan.unknown_source_keys)} 项计划引用了不在本批送审会话中的来源键，"
                    "已剥离，不作为来源采信"
                ),
                payload={"items": plan.unknown_source_keys, "admitted_session_keys": list(admitted_keys)},
            )
        return plan, taken_out

    @staticmethod
    def reviewed_session(sess: SessionRecord, item: DistillQueueItem) -> SessionRecord:
        """The session as P02 reviews it: carrying the structured brief its queue item holds."""
        payload = item.payload if isinstance(item.payload, dict) else {}
        brief = payload.get("structured_brief") if item.chunk_index <= 1 else None
        if not brief or not isinstance(sess.metadata, dict) or sess.metadata.get("structured_brief"):
            return sess
        return sess.model_copy(update={"metadata": {**sess.metadata, "structured_brief": brief}})

    def record_partial_writes(
        self,
        run: WorkflowRunRecord,
        write_receipts: list[dict[str, Any]],
        written_paths: list[str],
        error: BaseException,
    ) -> None:
        """Leave the receipts of a half-done batch on the P04 node before the run fails."""
        node = self.get_node(run, "P04_WRITE_VERIFY")
        node.payload = partial_write_payload(node.payload, write_receipts, written_paths, error)

    def approval_source_for(self, run: WorkflowRunRecord) -> str:
        """Who approved this run, taken from the claim transaction's audit event."""
        for row in self.db.list_audit_events(
            entity_type="workflow_run", entity_id=run.run_id, limit=50
        ):
            if row.get("event_type") != "approved":
                continue
            payload = row.get("payload")
            if not isinstance(payload, dict):
                payload = {}
            return str(payload.get("source") or row.get("actor") or "portal")
        return "auto"
