"""The P00–P07 state machine, composed from typed pipeline collaborators.

This module owns the coordinator shell, approval lifecycle (claim, resume,
reject), background worker thread orchestration, and fail-run boundary. The
stage and recovery implementations are composed via explicit collaborators over
a shared :class:`PipelineContext`:

- :mod:`ai_flywheel.core.pipeline.context` (:class:`PipelineContext`, :class:`StageTracker`)
- :mod:`ai_flywheel.core.pipeline.stage_pre_approval` (:class:`PreApprovalStageRunner`: P00–P03 + approval gate)
- :mod:`ai_flywheel.core.pipeline.stage_post_approval` (:class:`PostApprovalStageRunner`: P04–P07)
- :mod:`ai_flywheel.core.pipeline.recovery` (:class:`RunRecoveryRunner`: heartbeat, lock checkpoints, terminal paths)
- :mod:`ai_flywheel.core.pipeline.helpers` (pure deterministic normalization & routing helpers)

Collaborators that tests and deployments replace on the public facade
(``ai_flywheel.core.orchestrator.build_runner`` and friends) are resolved through
that facade at call time, so an existing monkeypatch keeps taking effect.
"""
from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterable

from ai_flywheel.adapters.delivery import DeliveryAdapter
from ai_flywheel.adapters.knowledge import KnowledgeSinkAdapter
from ai_flywheel.adapters.runners import (
    PlanDiagnostics,
    PlanUnavailableError,
    ReviewUnavailableError,
    resolve_runner_mode,
)
from ai_flywheel.adapters.sessions import SessionAdapter
from ai_flywheel.adapters.skills import SkillWriterAdapter
from ai_flywheel.config import FlywheelConfig
from ai_flywheel.core.activation import ActivationEngine
from ai_flywheel.core.approval_channel import ApprovalChannel
from ai_flywheel.core.heartbeat import HeartbeatManager
from ai_flywheel.core.pipeline.constants import (
    ApprovalLockBusy,
    BackgroundRunStartError,
    WorkflowLockError,
    _error_payload_with_telemetry,
)
from ai_flywheel.core.pipeline.context import PipelineContext, StageTracker
from ai_flywheel.core.pipeline.events import EventBroker
from ai_flywheel.core.pipeline.helpers import HandDistilledPlan
from ai_flywheel.core.pipeline.recovery import RunRecoveryRunner
from ai_flywheel.core.pipeline.stage_post_approval import (
    P04Outcome,
    P05Outcome,
    PostApprovalStageRunner,
)
from ai_flywheel.core.pipeline.stage_pre_approval import PreApprovalStageRunner
from ai_flywheel.core.policies import PolicyEngine
from ai_flywheel.core.queue_service import DistillQueueService
from ai_flywheel.models import (
    DistillQueueItem,
    NodeExecution,
    NodeStatus,
    PlannedWrite,
    RunStatus,
    SessionRecord,
    WorkflowRunRecord,
    is_sensitive_write,
)
from ai_flywheel.storage.db import FlywheelDB
from ai_flywheel.storage.fs_store import ImmutableFileStore

logger = logging.getLogger(__name__)
background_logger = logging.getLogger("ai_flywheel.background")


def resolve_approval_mode(cfg: FlywheelConfig, auto_approve_override: bool | None = None) -> str:
    """The approval mode a batch really runs with: ``smart``, ``always`` or ``auto``.

    The one answer every entry shares — the configured mode, the CLI flag, the portal's
    request and the background trigger all come through here, so none of them can run a
    batch under a mode another would have refused.

    ``None`` leaves the configured mode in force, read as ``effective_approval_mode``
    reads it. ``False`` asks for a human every time. ``True`` asks for ``auto``, and the
    safety valve has the last word on that: with ``safety_valves.auto_approve_writes``
    off the batch runs ``smart`` — it is held for a human where a human is needed, never
    waved through. Which is exactly what the configured ``auto`` comes to under the same
    valve.
    """
    if auto_approve_override is False:
        return "always"
    if auto_approve_override is True:
        return "auto" if cfg.safety_valves.auto_approve_writes else "smart"
    return cfg.effective_approval_mode


class WorkflowOrchestrator:
    """Autonomous P00-P07 state machine with approval gate, fail-run safety, and SSE visibility."""

    def __init__(
        self,
        cfg: FlywheelConfig,
        db: FlywheelDB,
        fs_store: ImmutableFileStore,
        policies: PolicyEngine,
        activation: ActivationEngine,
        sessions: SessionAdapter,
        knowledge: KnowledgeSinkAdapter,
        delivery: DeliveryAdapter,
        broker: EventBroker,
        skill_writer: SkillWriterAdapter | None = None,
        heartbeat_interval_seconds: float = 15.0,
        feishu_channel: ApprovalChannel | None = None,
        on_node_begin: Callable[[str, str], None] | None = None,
        queue: DistillQueueService | None = None,
    ) -> None:
        # The queue state machine the pipeline claims from and settles into. The
        # runtime passes its own instance; a directly constructed orchestrator (a
        # test, a script) gets an equivalent one so nothing has to be wired twice.
        resolved_queue = queue or DistillQueueService(cfg, db, sessions, broker=broker)
        resolved_skill_writer = skill_writer or SkillWriterAdapter(cfg)
        heartbeat = HeartbeatManager(
            db.renew_workflow_lock,
            interval_seconds=heartbeat_interval_seconds,
        )
        self._ctx = PipelineContext(
            cfg=cfg,
            db=db,
            fs_store=fs_store,
            policies=policies,
            activation=activation,
            sessions=sessions,
            knowledge=knowledge,
            delivery=delivery,
            broker=broker,
            skill_writer=resolved_skill_writer,
            queue=resolved_queue,
            heartbeat=heartbeat,
            feishu_channel=feishu_channel,
            on_node_begin=on_node_begin,
        )
        self._recovery = RunRecoveryRunner(self._ctx)
        self._pre_approval = PreApprovalStageRunner(self._ctx)
        self._post_approval = PostApprovalStageRunner(self._ctx)

    # ---------------- typed collaborator & mutable state accessors ----------------

    @property
    def cfg(self) -> FlywheelConfig:
        return self._ctx.cfg

    @cfg.setter
    def cfg(self, value: FlywheelConfig) -> None:
        self._ctx.cfg = value

    @property
    def db(self) -> FlywheelDB:
        return self._ctx.db

    @db.setter
    def db(self, value: FlywheelDB) -> None:
        self._ctx.db = value

    @property
    def fs_store(self) -> ImmutableFileStore:
        return self._ctx.fs_store

    @fs_store.setter
    def fs_store(self, value: ImmutableFileStore) -> None:
        self._ctx.fs_store = value

    @property
    def policies(self) -> PolicyEngine:
        return self._ctx.policies

    @policies.setter
    def policies(self, value: PolicyEngine) -> None:
        self._ctx.policies = value

    @property
    def activation(self) -> ActivationEngine:
        return self._ctx.activation

    @activation.setter
    def activation(self, value: ActivationEngine) -> None:
        self._ctx.activation = value

    @property
    def sessions(self) -> SessionAdapter:
        return self._ctx.sessions

    @sessions.setter
    def sessions(self, value: SessionAdapter) -> None:
        self._ctx.sessions = value

    @property
    def knowledge(self) -> KnowledgeSinkAdapter:
        return self._ctx.knowledge

    @knowledge.setter
    def knowledge(self, value: KnowledgeSinkAdapter) -> None:
        self._ctx.knowledge = value

    @property
    def delivery(self) -> DeliveryAdapter:
        return self._ctx.delivery

    @delivery.setter
    def delivery(self, value: DeliveryAdapter) -> None:
        self._ctx.delivery = value

    @property
    def broker(self) -> EventBroker:
        return self._ctx.broker

    @broker.setter
    def broker(self, value: EventBroker) -> None:
        self._ctx.broker = value

    @property
    def skill_writer(self) -> SkillWriterAdapter:
        return self._ctx.skill_writer

    @skill_writer.setter
    def skill_writer(self, value: SkillWriterAdapter) -> None:
        self._ctx.skill_writer = value

    @property
    def queue(self) -> DistillQueueService:
        return self._ctx.queue

    @queue.setter
    def queue(self, value: DistillQueueService) -> None:
        self._ctx.queue = value

    @property
    def heartbeat(self) -> HeartbeatManager:
        return self._ctx.heartbeat

    @heartbeat.setter
    def heartbeat(self, value: HeartbeatManager) -> None:
        self._ctx.heartbeat = value

    @property
    def feishu_channel(self) -> ApprovalChannel | None:
        return self._ctx.feishu_channel

    @feishu_channel.setter
    def feishu_channel(self, value: ApprovalChannel | None) -> None:
        self._ctx.feishu_channel = value

    @property
    def on_node_begin(self) -> Callable[[str, str], None] | None:
        return self._ctx.on_node_begin

    @on_node_begin.setter
    def on_node_begin(self, value: Callable[[str, str], None] | None) -> None:
        self._ctx.on_node_begin = value

    # ---------------- static policies & run id helpers ----------------

    @staticmethod
    def resolve_phase(phase: str, now_utc: datetime | None = None) -> str:
        """Resolve 'auto' using Asia/Shanghai (UTC+8): Friday -> 'both' (daily + weekly review), else 'daily'."""
        if phase != "auto":
            return phase
        dt = now_utc or datetime.now(timezone.utc)
        shanghai = dt.astimezone(timezone(timedelta(hours=8)))
        return "both" if shanghai.weekday() == 4 else "daily"

    @staticmethod
    def _needs_manual_approval(
        planned_writes: list[PlannedWrite],
        approval_mode: str,
        high_write_threshold: int = 6,
        *,
        allow_auto_incidents: bool = False,
        allow_auto_project_config: bool = False,
    ) -> tuple[bool, list[str]]:
        return PipelineContext.needs_manual_approval(
            planned_writes,
            approval_mode,
            high_write_threshold=high_write_threshold,
            allow_auto_incidents=allow_auto_incidents,
            allow_auto_project_config=allow_auto_project_config,
        )

    @staticmethod
    def _reviewed_session(sess: SessionRecord, item: DistillQueueItem) -> SessionRecord:
        return PipelineContext.reviewed_session(sess, item)

    @staticmethod
    def new_run_id() -> str:
        """The id of a run that has not been created yet."""
        return f"run-{uuid.uuid4().hex[:10]}"

    # ---------------- thin delegations to PipelineContext & collaborators ----------------

    def _new_nodes(self) -> list[NodeExecution]:
        return self._ctx.new_nodes()

    def _get_node(self, run: WorkflowRunRecord, node_id: str) -> NodeExecution:
        return self._ctx.get_node(run, node_id)

    def _claim_queue_item(self, item: DistillQueueItem, run: WorkflowRunRecord) -> DistillQueueItem | None:
        return self._ctx.claim_queue_item(item, run)

    def _publish_queue_update(self, source: str, run_id: str, queue_ids: list[str]) -> None:
        self._ctx.publish_queue_update(source, run_id, queue_ids)

    def _claimed_queue_ids(self, run: WorkflowRunRecord) -> list[str]:
        return self._ctx.claimed_queue_ids(run)

    def _emit_run(self, event_type: str, run: WorkflowRunRecord, extra: dict[str, Any] | None = None) -> None:
        self._ctx.emit_run(event_type, run, extra)

    def _begin_node(self, run: WorkflowRunRecord, node_id: str) -> float:
        return self._ctx.begin_node(run, node_id)

    def _finish_node(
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
        self._ctx.finish_node(
            run,
            node_id,
            t0,
            status=status,
            summary=summary,
            internal_checks=internal_checks,
            artifacts=artifacts,
            payload=payload,
        )

    def _enter_stage(
        self,
        run: WorkflowRunRecord,
        tracker: StageTracker,
        node_id: str,
        simulate_fail_node: str | None,
        fail_message: str,
    ) -> float:
        return self._ctx.enter_stage(run, tracker, node_id, simulate_fail_node, fail_message)

    def _trace_dropped_plan_items(self, run: WorkflowRunRecord, plan_info: PlanDiagnostics) -> None:
        self._ctx.trace_dropped_plan_items(run, plan_info)

    def _trace_unavailable_plan(self, run: WorkflowRunRecord, exc: PlanUnavailableError) -> None:
        self._ctx.trace_unavailable_plan(run, exc)

    def _trace_unavailable_review(self, run: WorkflowRunRecord, exc: ReviewUnavailableError) -> None:
        self._ctx.trace_unavailable_review(run, exc)

    def _stored_sessions(self, session_keys: list[str]) -> dict[str, SessionRecord]:
        return self._ctx.stored_sessions(session_keys)

    def _distill_modes(self, session_keys: list[str]) -> dict[str, str]:
        return self._ctx.distill_modes(session_keys)

    def _declared_keys(self, session_keys: list[str], modes: frozenset[str]) -> list[str]:
        return self._ctx.declared_keys(session_keys, modes)

    def _taken_out_of_distillation(self, session_key: str) -> bool:
        return self._ctx.taken_out_of_distillation(session_key)

    def _leave_out_hand_distilled(
        self,
        run: WorkflowRunRecord,
        items: list[PlannedWrite],
        *,
        actor: str,
        documents_summary: str,
        items_summary: str,
        report_unknown_keys: bool = True,
    ) -> tuple[HandDistilledPlan, set[str]]:
        return self._ctx.leave_out_hand_distilled(
            run,
            items,
            actor=actor,
            documents_summary=documents_summary,
            items_summary=items_summary,
            report_unknown_keys=report_unknown_keys,
        )

    def _record_partial_writes(
        self,
        run: WorkflowRunRecord,
        write_receipts: list[dict[str, Any]],
        written_paths: list[str],
        error: BaseException,
    ) -> None:
        self._ctx.record_partial_writes(run, write_receipts, written_paths, error)

    def _approval_source_for(self, run: WorkflowRunRecord) -> str:
        return self._ctx.approval_source_for(run)

    # --- recovery delegations ---

    def _start_heartbeat(self, run_id: str) -> None:
        self._recovery.start_heartbeat(run_id)

    def _stop_heartbeat(self) -> None:
        self._recovery.stop_heartbeat()

    def _ensure_lock(self, run: WorkflowRunRecord) -> None:
        self._recovery.ensure_lock(run)

    def recover_interrupted_runs(self, *, now: str | None = None, stale_after_seconds: int = 300) -> list[str]:
        return self._recovery.recover_interrupted_runs(now=now, stale_after_seconds=stale_after_seconds)

    def _release_queue_items_for_run(
        self,
        run_id: str,
        *,
        error: str,
        increment_retry: bool,
        actor: str,
        reason_code: str,
    ) -> list[str]:
        return self._recovery.release_queue_items_for_run(
            run_id,
            error=error,
            increment_retry=increment_retry,
            actor=actor,
            reason_code=reason_code,
        )

    def _mark_remaining_nodes_skipped(
        self,
        run: WorkflowRunRecord,
        *,
        reason: str,
        node_ids: Iterable[str] | None = None,
    ) -> list[str]:
        return self._recovery.mark_remaining_nodes_skipped(run, reason=reason, node_ids=node_ids)

    def _finalize_terminal_artifacts(
        self,
        run: WorkflowRunRecord,
        *,
        status: RunStatus,
        receipt_name: str,
        event_type: str,
        error: str | None = None,
        extra: dict[str, Any] | None = None,
        release_sessions: bool = True,
        save_row: bool = True,
        continue_on_finalized: bool = False,
        notify: Callable[[], None] | None = None,
    ) -> WorkflowRunRecord:
        return self._recovery.finalize_terminal_artifacts(
            run,
            status=status,
            receipt_name=receipt_name,
            event_type=event_type,
            error=error,
            extra=extra,
            release_sessions=release_sessions,
            save_row=save_row,
            continue_on_finalized=continue_on_finalized,
            notify=notify,
        )

    def _fail_run(
        self,
        run: WorkflowRunRecord,
        failed_node_id: str,
        reason: str,
        t0: float,
        extra_payload: dict[str, Any] | None = None,
    ) -> WorkflowRunRecord:
        return self._recovery.fail_run(run, failed_node_id, reason, t0, extra_payload=extra_payload)

    # --- pre-approval stage delegations ---

    def _run_p00_prepare(
        self,
        run: WorkflowRunRecord,
        tracker: StageTracker,
        *,
        session_keys: list[str] | None,
        queue_ids: list[str] | None,
        simulate_fail_node: str | None,
    ) -> list[SessionRecord]:
        return self._pre_approval.run_p00_prepare(
            run,
            tracker,
            session_keys=session_keys,
            queue_ids=queue_ids,
            simulate_fail_node=simulate_fail_node,
        )

    def _run_p01_begin(
        self,
        run: WorkflowRunRecord,
        tracker: StageTracker,
        *,
        selected_sessions: list[SessionRecord],
        session_keys: list[str] | None,
        queue_ids: list[str] | None,
        runner_mode: str,
        simulate_fail_node: str | None,
    ) -> list[tuple[SessionRecord, str]]:
        return self._pre_approval.run_p01_begin(
            run,
            tracker,
            selected_sessions=selected_sessions,
            session_keys=session_keys,
            queue_ids=queue_ids,
            runner_mode=runner_mode,
            simulate_fail_node=simulate_fail_node,
        )

    def _offered_preflight_rules(
        self, admitted: list[tuple[SessionRecord, str]]
    ) -> tuple[list[dict[str, Any]], dict[str, dict[str, str]]]:
        return self._pre_approval.offered_preflight_rules(admitted)

    def _preflight_rules_for_review(
        self, admitted: list[tuple[SessionRecord, str]]
    ) -> list[dict[str, Any]]:
        return self._pre_approval.preflight_rules_for_review(admitted)

    def _run_p02_review(
        self,
        run: WorkflowRunRecord,
        tracker: StageTracker,
        *,
        admitted: list[tuple[SessionRecord, str]],
        resolved_phase: str,
        simulate_fail_node: str | None,
    ) -> tuple[Any, list[dict[str, Any]], dict[str, Any]]:
        return self._pre_approval.run_p02_review(
            run,
            tracker,
            admitted=admitted,
            resolved_phase=resolved_phase,
            simulate_fail_node=simulate_fail_node,
        )

    def _run_p03_route_plan(
        self,
        run: WorkflowRunRecord,
        tracker: StageTracker,
        *,
        admitted: list[tuple[SessionRecord, str]],
        runner: Any,
        existing_skills: list[dict[str, Any]],
        review_findings: dict[str, Any],
        resolved_phase: str,
        simulate_fail_node: str | None,
    ) -> list[PlannedWrite]:
        return self._pre_approval.run_p03_route_plan(
            run,
            tracker,
            admitted=admitted,
            runner=runner,
            existing_skills=existing_skills,
            review_findings=review_findings,
            resolved_phase=resolved_phase,
            simulate_fail_node=simulate_fail_node,
        )

    def _handle_approval_gate(
        self,
        run: WorkflowRunRecord,
        planned_writes: list[PlannedWrite],
        init_approval_mode: str,
    ) -> bool:
        return self._pre_approval.handle_approval_gate(run, planned_writes, init_approval_mode)

    # --- post-approval stage delegations ---

    def _commit_p04_writes(
        self,
        run: WorkflowRunRecord,
        written_docs: list[str],
        written_skills: list[str],
        *,
        approval_source: str,
    ) -> dict[str, Any]:
        return self._post_approval.commit_p04_writes(
            run, written_docs, written_skills, approval_source=approval_source
        )

    def _validate_p04_knowledge_scope(self, approved_items: list[PlannedWrite]) -> list[str]:
        return self._post_approval.validate_p04_knowledge_scope(approved_items)

    def _settle_rule_evaluations(
        self,
        run: WorkflowRunRecord,
        p02_payload: dict[str, Any],
        taken_out_sessions: set[str],
    ) -> list[dict[str, Any]]:
        return self._post_approval.settle_rule_evaluations(run, p02_payload, taken_out_sessions)

    def _run_p04_write_verify(
        self,
        run: WorkflowRunRecord,
        tracker: StageTracker,
        *,
        simulate_fail_node: str | None,
    ) -> P04Outcome:
        return self._post_approval.run_p04_write_verify(
            run, tracker, simulate_fail_node=simulate_fail_node
        )

    def _settled_session_text(self, run: WorkflowRunRecord, session_key: str) -> str:
        return self._post_approval.settled_session_text(run, session_key)

    def _attribute_passive_knowledge_citations(
        self,
        run: WorkflowRunRecord,
        settled_sessions: list[str],
        *,
        not_settled_as_processed: set[str],
    ) -> dict[str, Any]:
        return self._post_approval.attribute_passive_knowledge_citations(
            run, settled_sessions, not_settled_as_processed=not_settled_as_processed
        )

    def _run_p05_settle(
        self,
        run: WorkflowRunRecord,
        tracker: StageTracker,
        *,
        created_rules: list[str],
        simulate_fail_node: str | None,
    ) -> P05Outcome:
        return self._post_approval.run_p05_settle(
            run, tracker, created_rules=created_rules, simulate_fail_node=simulate_fail_node
        )

    def _run_p06_report(
        self,
        run: WorkflowRunRecord,
        tracker: StageTracker,
        *,
        p04: P04Outcome,
        p05: P05Outcome,
        simulate_fail_node: str | None,
    ) -> None:
        self._post_approval.run_p06_report(
            run, tracker, p04=p04, p05=p05, simulate_fail_node=simulate_fail_node
        )

    def _run_p07_deliver(
        self,
        run: WorkflowRunRecord,
        tracker: StageTracker,
        *,
        p04: P04Outcome,
        simulate_fail_node: str | None,
    ) -> WorkflowRunRecord:
        return self._post_approval.run_p07_deliver(
            run, tracker, p04=p04, simulate_fail_node=simulate_fail_node
        )

    # ---------------- the run: P00 through P03 and the approval gate ----------------

    def start_run(
        self,
        *,
        trigger: str = "manual",
        phase: str = "daily",
        session_keys: list[str] | None = None,
        queue_ids: list[str] | None = None,
        auto_approve_override: bool | None = None,
        simulate_fail_node: str | None = None,
        run_id: str | None = None,
    ) -> WorkflowRunRecord:
        if not self.cfg.safety_valves.workflow_enabled:
            raise RuntimeError("Workflow execution is disabled by safety valve WORKFLOW_ENABLED=false.")

        # A caller that already holds the lock for this id (the background
        # trigger takes the lock before handing the pipeline to a thread) may
        # pass the id in; taking the lock again for the same id just refreshes it.
        run_id = run_id or self.new_run_id()
        if not self.db.acquire_workflow_lock(run_id):
            lock = self.db.get_workflow_lock()
            raise WorkflowLockError(f"Another workflow run already holds the lock: {lock}")
        self._start_heartbeat(run_id)

        runner_mode = resolve_runner_mode(self.cfg)
        resolved_phase = self.resolve_phase(phase)
        if resolved_phase == "both" and not self.cfg.workflow.friday_weekly_enabled:
            resolved_phase = "daily"
        # The one reading of the approval mode, for this record, the gate below and every entry.
        init_approval_mode = resolve_approval_mode(self.cfg, auto_approve_override)
        run = WorkflowRunRecord(
            run_id=run_id,
            trigger=trigger,
            phase=resolved_phase,
            runner_mode=runner_mode,
            approval_mode=init_approval_mode,
            status=RunStatus.RUNNING,
            nodes=self._new_nodes(),
            lock_released=False,
        )
        self.db.save_workflow_run(run)
        self.db.append_audit_event(
            entity_type="workflow_run",
            entity_id=run_id,
            event_type="run_started",
            actor=trigger,
            summary=f"启动批次（阶段={resolved_phase}，审批模式={init_approval_mode}）",
            payload={"phase": resolved_phase, "approval_mode": init_approval_mode, "runner": runner_mode},
        )
        if auto_approve_override is True and init_approval_mode != "auto":
            self.db.append_audit_event(
                entity_type="workflow_run",
                entity_id=run_id,
                event_type="auto_approve_vetoed",
                actor="safety_valve",
                summary=(
                    "请求自动放行被安全阀否决（auto_approve_writes=false），"
                    "本批按 smart 审批：敏感写入与事故卡仍需人工确认"
                ),
                payload={"requested": "auto", "effective": init_approval_mode},
            )
        self._emit_run("run_started", run)

        tracker = StageTracker(active_node="P00_PREPARE", t0=time.perf_counter())
        deferred_sensitive_writes: list[PlannedWrite] = []
        try:
            selected_sessions = self._run_p00_prepare(
                run,
                tracker,
                session_keys=session_keys,
                queue_ids=queue_ids,
                simulate_fail_node=simulate_fail_node,
            )
            admitted = self._run_p01_begin(
                run,
                tracker,
                selected_sessions=selected_sessions,
                session_keys=session_keys,
                queue_ids=queue_ids,
                runner_mode=runner_mode,
                simulate_fail_node=simulate_fail_node,
            )
            runner, existing_skills, review_findings = self._run_p02_review(
                run,
                tracker,
                admitted=admitted,
                resolved_phase=resolved_phase,
                simulate_fail_node=simulate_fail_node,
            )
            planned_writes = self._run_p03_route_plan(
                run,
                tracker,
                admitted=admitted,
                runner=runner,
                existing_skills=existing_skills,
                review_findings=review_findings,
                resolved_phase=resolved_phase,
                simulate_fail_node=simulate_fail_node,
            )
            if init_approval_mode == "smart" and self.cfg.workflow.split_routine_and_sensitive:
                allow_incidents = bool(self.cfg.workflow.smart_auto_approve_incidents)
                allow_project_config = bool(self.cfg.workflow.smart_auto_approve_project_config)
                routine_writes = [
                    w
                    for w in planned_writes
                    if not is_sensitive_write(
                        w,
                        allow_auto_incidents=allow_incidents,
                        allow_auto_project_config=allow_project_config,
                    )
                ]
                sensitive_writes = [
                    w.model_copy(deep=True)
                    for w in planned_writes
                    if is_sensitive_write(
                        w,
                        allow_auto_incidents=allow_incidents,
                        allow_auto_project_config=allow_project_config,
                    )
                ]
                if (
                    routine_writes
                    and sensitive_writes
                    and len(routine_writes) <= self.cfg.workflow.high_write_count_threshold
                ):
                    run.planned_writes = routine_writes
                    self.db.append_audit_event(
                        entity_type="workflow_run",
                        entity_id=run.run_id,
                        event_type="approval_split_routine_pass",
                        actor="smart_gate",
                        summary=(
                            f"同批分流：先自动放行 {len(routine_writes)} 项常规变更，"
                            f"其余 {len(sensitive_writes)} 项敏感情项将在主批次完成后进入独立审批"
                        ),
                        payload={
                            "routine_count": len(routine_writes),
                            "sensitive_count": len(sensitive_writes),
                            "routine_titles": [w.title for w in routine_writes],
                            "sensitive_titles": [w.title for w in sensitive_writes],
                        },
                    )
                    self.db.save_workflow_run(run)
                    planned_writes = routine_writes
                    deferred_sensitive_writes = sensitive_writes
            if self._handle_approval_gate(run, planned_writes, init_approval_mode):
                return run
            completed = self._execute_post_approval(run, simulate_fail_node=simulate_fail_node)
        except Exception as exc:
            return self._fail_run(
                run, tracker.active_node, str(exc), tracker.t0, extra_payload=_error_payload_with_telemetry(exc)
            )
        finally:
            self._stop_heartbeat()

        if deferred_sensitive_writes and completed.status == RunStatus.PASS:
            self._spawn_sensitive_followup_run(
                parent_run=completed,
                sensitive_writes=deferred_sensitive_writes,
                init_approval_mode=init_approval_mode,
            )
        return completed

    def _spawn_sensitive_followup_run(
        self,
        *,
        parent_run: WorkflowRunRecord,
        sensitive_writes: list[PlannedWrite],
        init_approval_mode: str,
    ) -> WorkflowRunRecord | None:
        """Spawn an isolated ``approval_split`` follow-up run holding ONLY the sensitive writes."""
        child_run_id = self.new_run_id()
        if not self.db.acquire_workflow_lock(child_run_id):
            lock = self.db.get_workflow_lock()
            logger.warning(
                "Run %s: could not acquire lock for approval_split follow-up %s (held by %s)",
                parent_run.run_id,
                child_run_id,
                lock,
            )
            self.db.append_audit_event(
                entity_type="workflow_run",
                entity_id=parent_run.run_id,
                event_type="approval_split_followup_lock_busy",
                actor="smart_gate",
                summary=f"无法为 {len(sensitive_writes)} 项敏感情项创建分流审批批次（独占锁被占用）",
                payload={"child_run_id": child_run_id, "lock": lock},
            )
            return None

        child_writes = [w.model_copy(deep=True) for w in sensitive_writes]
        child_run = WorkflowRunRecord(
            run_id=child_run_id,
            trigger="approval_split",
            phase="daily",
            runner_mode=parent_run.runner_mode,
            approval_mode=init_approval_mode,
            status=RunStatus.RUNNING,
            admitted_sessions=[],
            planned_writes=child_writes,
            nodes=self._new_nodes(),
            lock_released=False,
        )
        try:
            self.db.save_workflow_run(child_run)
            self.db.append_audit_event(
                entity_type="workflow_run",
                entity_id=child_run_id,
                event_type="run_started",
                actor="approval_split",
                summary=(
                    f"启动敏感情项分流审批批次（来源父批次={parent_run.run_id}，"
                    f"待审批={len(child_writes)} 项）"
                ),
                payload={
                    "parent_run_id": parent_run.run_id,
                    "phase": "daily",
                    "approval_mode": init_approval_mode,
                    "runner": parent_run.runner_mode,
                    "sensitive_count": len(child_writes),
                },
            )
            self._emit_run("run_started", child_run, {"parent_run_id": parent_run.run_id})

            t0 = self._begin_node(child_run, "P00_PREPARE")
            self._finish_node(
                child_run,
                "P00_PREPARE",
                t0,
                status=NodeStatus.PASS,
                summary=f"继承父批次 {parent_run.run_id} 拆分出的 {len(child_writes)} 项敏感情项",
                payload={"parent_run_id": parent_run.run_id, "split_followup": True},
            )
            t0 = self._begin_node(child_run, "P01_BEGIN")
            self._finish_node(
                child_run,
                "P01_BEGIN",
                t0,
                status=NodeStatus.PASS,
                summary=f"独占锁已获取，不重复认领会话（父批次 {parent_run.run_id} 已结算常规项）",
                payload={
                    "admitted_sessions": [],
                    "claimed_queue_ids": [],
                    "parent_run_id": parent_run.run_id,
                    "parent_admitted_sessions": list(parent_run.admitted_sessions),
                },
            )
            t0 = self._begin_node(child_run, "P02_REVIEW")
            self._finish_node(
                child_run,
                "P02_REVIEW",
                t0,
                status=NodeStatus.PASS,
                summary=f"复用父批次 {parent_run.run_id} 审查结果（错题与分歧不重复写入）",
                payload={
                    "parent_run_id": parent_run.run_id,
                    "findings": [],
                    "candidate_mistakes": [],
                    "candidate_dissents": [],
                    "rule_evaluations": [],
                    "preflight_rule_ids": [],
                    "preflight_rule_sessions": {},
                    "preflight_rule_versions": {},
                    "sent_session_keys": [],
                },
            )
            t0 = self._begin_node(child_run, "P03_ROUTE_PLAN")
            self._finish_node(
                child_run,
                "P03_ROUTE_PLAN",
                t0,
                status=NodeStatus.PASS,
                summary=f"待人工确认敏感情项共 {len(child_writes)} 项（父批次 {parent_run.run_id}）",
                payload={
                    "parent_run_id": parent_run.run_id,
                    "planned_count": len(child_writes),
                    "routine_writes_count": len(parent_run.planned_writes),
                    "parent_admitted_sessions": list(parent_run.admitted_sessions),
                },
            )
            paused = self._handle_approval_gate(child_run, child_writes, init_approval_mode)
            if not paused:
                self.db.release_workflow_lock(child_run_id)
            self.db.append_audit_event(
                entity_type="workflow_run",
                entity_id=parent_run.run_id,
                event_type="approval_split_followup_created",
                actor="smart_gate",
                summary=f"已为 {len(child_writes)} 项敏感情项创建独立审批批次 {child_run.run_id}",
                payload={
                    "child_run_id": child_run.run_id,
                    "sensitive_count": len(child_writes),
                    "sensitive_titles": [w.title for w in child_writes],
                },
            )
            return child_run
        except Exception as exc:
            logger.exception(
                "Run %s: failed spawning approval_split follow-up %s",
                parent_run.run_id,
                child_run_id,
            )
            self.db.release_workflow_lock(child_run_id)
            self.db.append_audit_event(
                entity_type="workflow_run",
                entity_id=parent_run.run_id,
                event_type="approval_split_followup_failed",
                actor="smart_gate",
                summary=f"创建敏感情项分流审批批次失败：{exc}",
                payload={"child_run_id": child_run_id, "error": str(exc)},
            )
            return None

    def start_run_async(
        self,
        *,
        trigger: str = "api",
        phase: str = "daily",
        session_keys: list[str] | None = None,
        queue_ids: list[str] | None = None,
        auto_approve_override: bool | None = None,
        simulate_fail_node: str | None = None,
        run_id: str | None = None,
    ) -> str:
        """Acquire the workflow lock synchronously, launch the run on a daemon thread, and return ``run_id``.

        Taking the lock on the caller's thread guarantees a busy lock surfaces
        immediately as :class:`WorkflowLockError` instead of failing silently
        on a background thread. If the worker thread fails to start, the lock is
        released before raising :class:`BackgroundRunStartError`.
        """
        if not self.cfg.safety_valves.workflow_enabled:
            raise RuntimeError("Workflow execution is disabled by safety valve WORKFLOW_ENABLED=false.")
        resolved_run_id = run_id or self.new_run_id()
        if not self.db.acquire_workflow_lock(resolved_run_id):
            lock = self.db.get_workflow_lock()
            raise WorkflowLockError(f"Another workflow run already holds the lock: {lock}")

        def _runner() -> None:
            try:
                self.start_run(
                    trigger=trigger,
                    phase=phase,
                    session_keys=session_keys,
                    queue_ids=queue_ids,
                    auto_approve_override=auto_approve_override,
                    simulate_fail_node=simulate_fail_node,
                    run_id=resolved_run_id,
                )
            except Exception as exc:  # the thread is the last line of defence
                background_logger.exception("background run %s failed", resolved_run_id)
                self.db.release_workflow_lock(resolved_run_id)
                self.broker.publish(
                    "run_failed",
                    {
                        "run_id": resolved_run_id,
                        "status": "FAILED",
                        "error": str(exc),
                        "nodes": [],
                        "planned_writes": [],
                    },
                )

        try:
            threading.Thread(
                target=_runner, name=f"flywheel-run-{resolved_run_id}", daemon=True
            ).start()
        except Exception as exc:
            # The worker never started: the lock this request took must not stay.
            self.db.release_workflow_lock(resolved_run_id)
            raise BackgroundRunStartError(f"Cannot start the background run: {exc}") from exc
        return resolved_run_id

    # ---------------- approval: claim, resume, reject ----------------

    def approve_and_resume(
        self,
        run_id: str,
        approved_indices: list[int] | None = None,
        simulate_fail_node: str | None = None,
        *,
        source: str = "portal",
        selected_option: str = "同意并写入",
    ) -> WorkflowRunRecord:
        run = self.claim_approval_for_resume(
            run_id, approved_indices=approved_indices, source=source, selected_option=selected_option
        )
        return self.resume_claimed_run(run, simulate_fail_node=simulate_fail_node)

    def approve_and_resume_async(
        self,
        run_id: str,
        approved_indices: list[int] | None = None,
        simulate_fail_node: str | None = None,
        *,
        source: str = "portal",
        selected_option: str = "同意并写入",
    ) -> WorkflowRunRecord:
        """Atomically claim approval on the caller's thread, then resume P04–P07 on a daemon thread.

        The claim takes the exclusive lock and validates state synchronously so
        :class:`ApprovalLockBusy`, :class:`KeyError`, and :class:`ValueError`
        propagate before returning the claimed run record. If the worker thread
        cannot start, the claimed run is closed as ``FAILED`` before raising
        :class:`BackgroundRunStartError`.
        """
        run = self.claim_approval_for_resume(
            run_id, approved_indices=approved_indices, source=source, selected_option=selected_option
        )

        def _runner() -> None:
            try:
                self.resume_claimed_run(run, simulate_fail_node=simulate_fail_node)
            except Exception as exc:  # the thread is the last line of defence
                background_logger.exception("background approval %s failed", run_id)
                self.broker.publish(
                    "run_failed",
                    {
                        "run_id": run_id,
                        "status": "FAILED",
                        "error": str(exc),
                        "nodes": [],
                        "planned_writes": [],
                    },
                )

        try:
            threading.Thread(
                target=_runner, name=f"flywheel-approve-{run_id}", daemon=True
            ).start()
        except Exception as exc:
            # The worker never started: the claimed run must not stay half-open.
            self.db.finish_run_terminal(
                run_id,
                status="FAILED",
                card_state="failed",
                error=f"background approval could not start: {exc}",
                source=source,
            )
            raise BackgroundRunStartError(f"Cannot start the background approval: {exc}") from exc
        return run

    def claim_approval_for_resume(
        self,
        run_id: str,
        approved_indices: list[int] | None = None,
        *,
        source: str = "portal",
        selected_option: str = "同意并写入",
    ) -> WorkflowRunRecord:
        """The fast half of an approval: validate, claim atomically, return the fresh run.

        The claim is one transaction and one lock acquisition; the pipeline that
        follows is slow, so a caller that wants to answer the HTTP request
        immediately (the background trigger) can claim first and resume on a
        worker thread.
        """
        run = self.db.get_workflow_run(run_id)
        if not run:
            raise KeyError(f"Workflow run not found: {run_id}")
        if run.status != RunStatus.AWAITING_APPROVAL:
            raise ValueError(f"Run {run_id} is in status {run.status.value}, not AWAITING_APPROVAL.")

        if approved_indices is not None:
            keep = set(approved_indices)
            mask = [idx in keep for idx in range(len(run.planned_writes))]
        else:
            mask = [True] * len(run.planned_writes)

        res = self.db.claim_approval(
            run_id, approved_mask=mask, selected_option=selected_option, source=source
        )
        if not res["claimed"]:
            if res["reason"] == "lock_busy":
                raise ApprovalLockBusy(
                    f"另一个运行 {res['lock_run_id']} 持有独占锁，预计 {res['lock_expires_at']} 后可重试",
                    lock_run_id=res["lock_run_id"],
                    lock_expires_at=res["lock_expires_at"],
                )
            raise ValueError(f"Run {run_id} is no longer awaiting approval.")

        # The claim transaction's writes are the single source of truth.
        return self.db.get_workflow_run(run_id) or run

    def resume_claimed_run(
        self, run: WorkflowRunRecord, simulate_fail_node: str | None = None
    ) -> WorkflowRunRecord:
        """The slow half of an approval: the post-approval pipeline, under the heartbeat."""
        self._start_heartbeat(run.run_id)
        try:
            return self._execute_post_approval(run, simulate_fail_node=simulate_fail_node)
        finally:
            self._stop_heartbeat()

    def reject_run(
        self,
        run_id: str,
        reason: str = "用户取消放行",
        *,
        source: str = "portal",
    ) -> WorkflowRunRecord:
        run = self.db.get_workflow_run(run_id)
        if not run:
            raise KeyError(f"Workflow run not found: {run_id}")
        if run.status != RunStatus.AWAITING_APPROVAL:
            raise ValueError(f"Run {run_id} is not awaiting approval.")

        self._mark_remaining_nodes_skipped(
            run,
            node_ids=("P04_WRITE_VERIFY", "P05_SETTLE", "P06_REPORT", "P07_DELIVER"),
            reason=f"审核拒绝放行：{reason}",
        )
        nodes_json = json.dumps([n.model_dump(mode="json") for n in run.nodes], ensure_ascii=False)
        digest_markdown = (
            f"## AI Flywheel 运行已取消放行（{run.run_id}）\n\n"
            f"- 原因：{reason}\n- 已安全释放锁并将入队会话恢复为 `pending`。\n"
        )
        ok = self.db.claim_rejection(
            run_id,
            reason=reason,
            source=source,
            nodes_json=nodes_json,
            digest_markdown=digest_markdown,
        )
        if not ok:
            raise ValueError(f"Run {run_id} is no longer awaiting approval.")

        # A cancelled batch is not a failure: every claimed queue item returns to
        # `queued` untouched, without a retry penalty.
        self._release_queue_items_for_run(
            run_id,
            error="",
            increment_retry=False,
            actor="approval_gate",
            reason_code="APPROVAL_REJECTED",
        )

        fresh = self.db.get_workflow_run(run_id) or run
        # The claim transaction already wrote the terminal row, released the lock
        # and put the admitted sessions back to pending; only the receipt and the
        # event are left.
        return self._finalize_terminal_artifacts(
            fresh,
            status=RunStatus.CANCELLED,
            error=reason,
            receipt_name=f"{run_id}-cancelled",
            event_type="run_rejected",
            extra={"reason": reason},
            release_sessions=False,
            save_row=False,
        )

    # ---------------- P04 through P07 ----------------

    def _execute_post_approval(
        self, run: WorkflowRunRecord, simulate_fail_node: str | None = None
    ) -> WorkflowRunRecord:
        tracker = StageTracker(active_node="P04_WRITE_VERIFY", t0=time.perf_counter())
        try:
            p04 = self._run_p04_write_verify(run, tracker, simulate_fail_node=simulate_fail_node)
            p05 = self._run_p05_settle(
                run,
                tracker,
                created_rules=p04.created_rules,
                simulate_fail_node=simulate_fail_node,
            )
            self._run_p06_report(run, tracker, p04=p04, p05=p05, simulate_fail_node=simulate_fail_node)
            return self._run_p07_deliver(run, tracker, p04=p04, simulate_fail_node=simulate_fail_node)
        except Exception as exc:
            return self._fail_run(
                run, tracker.active_node, str(exc), tracker.t0, extra_payload=_error_payload_with_telemetry(exc)
            )
