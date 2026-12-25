"""Pre-approval pipeline stages: P00 (Prepare), P01 (Begin), P02 (Review), P03 (Route & Plan), and Approval Gate.

P02 and P03 are strictly read-only with respect to knowledge documents, rules, Skills,
mistake observations, and dissent records: candidates and plans stay inside the run record
until approved and executed by P04.
"""
from __future__ import annotations

import inspect
import logging
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from ai_flywheel.adapters.runners import (
    P02_MAX_SESSIONS,
    PLAN_SOURCE_CLI,
    PLAN_SOURCE_MODEL,
    PLAN_SOURCE_SHORT_CIRCUIT,
    REVIEW_SOURCE_UNDECLARED,
    PlanUnavailableError,
    ReviewUnavailableError,
)
from ai_flywheel.adapters.runners.contracts import (
    PlanDiagnostics,
    PlanOutcome,
    is_single_project_rule_projects,
)
from ai_flywheel.adapters.runners.normalizers import normalize_rule_evaluations
from ai_flywheel.adapters.runners.prompts import (
    P02_EXISTING_OBSERVATIONS_LIMIT,
    P02_PREFLIGHT_RULES_LIMIT,
    p03_has_writable_input,
)
from ai_flywheel.core.activation import rule_content_version
from ai_flywheel.core.markdown_utils import parse_frontmatter
from ai_flywheel.core.pipeline.constants import (
    LANDING_FAILED_REASON,
    PLAN_SOURCE_LABELS,
    REVIEW_SOURCE_LABELS,
)
from ai_flywheel.core.pipeline.context import PipelineContext, StageTracker  # noqa: F401
from ai_flywheel.core.pipeline.helpers import (
    HandDistilledPlan,
    _active_rule_root_cause_keys,
    apply_route_decision,
    candidate_dissents,
    candidate_mistakes,
    domain_signal_names,
    eligible_promotions,
    route_knowledge_doc,
    select_relevant_observations,
    unrouted_reason_breakdown,
)
from ai_flywheel.core.queue_service import (
    DISTILL_MODE_GOVERNANCE_ONLY,
    DISTILL_MODE_SKIPPED,
)
from ai_flywheel.models import (
    INCIDENT_PAGE_TYPE,
    SENSITIVE_ACTIONS,
    SENSITIVE_CONFIG_PAGE_TYPE,
    DistillQueueItem,
    NodeStatus,
    PlannedWrite,
    QueueStatus,
    RetroStatus,
    RuleRecord,
    RuleStatus,
    RunStatus,
    SessionRecord,
    SessionStatus,
    WorkflowRunRecord,
    declares_private_page,
    is_incident_write,
)
from ai_flywheel.plugins.wiki_schema import (
    PRACTICE_CARD_TYPES,
    ROUTE_DECLARED,
    ROUTE_EVIDENCE,
    build_practice_fingerprint,
)

logger = logging.getLogger(__name__)


def _facade_module() -> Any:
    """The public facade module ``ai_flywheel.core.orchestrator`` (monkeypatch seam)."""
    from ai_flywheel.core import orchestrator as facade

    return facade


def _accepts_keyword_argument(callable_obj: Any, name: str) -> bool:
    """Whether ``callable_obj`` takes the keyword ``name``, explicitly or through ``**kwargs``.

    The orchestrator also runs runner stubs written before a parameter existed: one that does
    not take it is called exactly as it was, so a test double cannot break on a new keyword.
    """
    try:
        parameters = inspect.signature(callable_obj).parameters
    except (TypeError, ValueError):
        return False
    return name in parameters or any(
        parameter.kind is inspect.Parameter.VAR_KEYWORD for parameter in parameters.values()
    )


def _p03_nothing_to_plan(run: WorkflowRunRecord, review_findings: dict[str, Any]) -> bool:
    """Whether P03 may answer an empty plan without asking the planner.

    True only when a model or a CLI reviewed the batch — a dry run goes to the local planner,
    which costs nothing, and a runner that does not say where its review came from is not
    taken at its word — and that review holds nothing a write plan item can come from.
    """
    if run.runner_mode == "dry_run":
        return False
    if review_findings.get("review_source") not in (PLAN_SOURCE_MODEL, PLAN_SOURCE_CLI):
        return False
    return not p03_has_writable_input(review_findings)


def _empty_archive_sync_report() -> dict[str, Any]:
    """The no-op archive report: P00 always records the field, configured or not."""
    return {
        "sources": [],
        "scanned": 0,
        "enqueued": 0,
        "excluded": 0,
        "unchanged": 0,
        "withdrawn": 0,
        "errors": [],
    }


@dataclass
class _P03RoutingContext:
    """Prepared inputs for P03 planning and routing."""

    existing_rules: list[RuleRecord]
    max_write_set: int
    max_physical_paths: int
    default_prefix: str
    routing_candidates: Any


@dataclass
class _P03GovernanceGateResult:
    """Outputs of deterministic P03 hand-distilled filtering and high-order rule gates."""

    planned_writes: list[PlannedWrite]
    governance_only_keys: list[str]
    hand_plan: HandDistilledPlan
    taken_out_sessions: set[str]
    cap_blocked_rules: list[dict[str, Any]]
    single_project_demoted: list[dict[str, Any]]
    max_active_rules: int


@dataclass
class _P03WikiRoutingResult:
    """Outputs of schema-governed Wiki routing and write-set capacity checks."""

    planned_writes: list[PlannedWrite]
    routed_docs: list[dict[str, Any]] = field(default_factory=list)
    unrouted_docs: list[dict[str, Any]] = field(default_factory=list)
    index_capacity_drops: list[dict[str, Any]] = field(default_factory=list)
    knowledge_write_paths: set[str] = field(default_factory=set)
    domain_docs: list[dict[str, Any]] = field(default_factory=list)


class PreApprovalStageRunner:
    """Typed collaborator executing P00–P03 and the approval gate over :class:`PipelineContext`."""

    def __init__(self, ctx: PipelineContext) -> None:
        self.ctx = ctx

    def run_p00_prepare(
        self,
        run: WorkflowRunRecord,
        tracker: StageTracker,
        *,
        session_keys: list[str] | None,
        queue_ids: list[str] | None,
        simulate_fail_node: str | None,
    ) -> list[SessionRecord]:
        t0 = self.ctx.enter_stage(run, tracker, "P00_PREPARE", simulate_fail_node, "Simulated P00 failure")
        # A configured schema-governed Wiki must have its root and contract before the batch
        # admits anything; a missing contract fails the run instead of degrading to no gate.
        self.ctx.knowledge.wiki_gate.check_contract_present()
        policies = self.ctx.policies.list_policies()
        explicit_batch = bool(session_keys or queue_ids)
        explicit_targets_present = False
        if queue_ids:
            explicit_targets_present = True
        elif session_keys:
            explicit_targets_present = all(
                self.ctx.db.get_session(str(sk)) is not None for sk in session_keys
            )
        if explicit_batch and explicit_targets_present:
            scan_report = {
                "sources": [],
                "scanned": 0,
                "newly_registered": 0,
                "updated": 0,
                "skipped_unchanged": 0,
                "skipped_active": 0,
                "errors": [],
            }
            archive_sync = _empty_archive_sync_report()
        else:
            scan_report = self.ctx.sessions.reconcile_scan_sources()
            # Codex is strict-archive only: the archive directories are reconciled
            # here, before the batch decides what to admit.
            archive_sync = (
                self.ctx.queue.reconcile_codex_archives()
                if self.ctx.cfg.sessions.codex_archive_sources
                else _empty_archive_sync_report()
            )
        open_retro_keys = {
            r.session_key for r in self.ctx.db.list_retro_items(status=RetroStatus.OPEN.value, limit=200)
        }
        triage_report = (
            self.ctx.sessions.sweep_pending_triage(open_retro_keys)
            if not explicit_batch
            else {"checked": 0, "admitted": 0, "skipped": 0, "reasons": {}}
        )
        if triage_report["skipped"] > 0:
            self.ctx.db.append_audit_event(
                entity_type="workflow_run",
                entity_id=run.run_id,
                event_type="triage_skipped",
                actor="triage_gate",
                summary=f"规则初筛自动跳过 {triage_report['skipped']} 条临时/碎片会话",
                payload=triage_report,
            )
        # Legacy `register_session` callers have no queue row yet: a normal
        # batch bridges the still-pending profiles into `distill_queue` so the
        # queue stays the one source of work inventory.
        bridged_to_queue = (
            0 if explicit_batch else self.ctx.queue.bridge_pending_sessions_to_queue()
        )
        if session_keys:
            # Explicitly named sessions are fetched one by one: filtering a recency-limited
            # page would silently drop the ones that are not among the most recent.
            wanted = list(dict.fromkeys(str(sk) for sk in session_keys))
            selected_sessions = [
                record for sk in wanted if (record := self.ctx.db.get_session(sk)) is not None
            ]
        elif queue_ids:
            # An explicit queue_ids batch claims exactly those items in P01.
            selected_sessions = []
        else:
            # The priority order lives in SQL, so a P0_CORE session beyond the recency
            # window is never starved by a flood of P1_GENERAL sessions.
            selected_sessions = self.ctx.db.list_pending_sessions_prioritized(limit=50)
        queue_summary = self.ctx.db.summarize_queue(
            max_sessions_per_run=self.ctx.cfg.workflow.max_sessions_per_run
        )
        queued_total = int(queue_summary.get("by_status", {}).get("queued", 0))
        if session_keys:
            candidate_count = len(selected_sessions)
        elif queue_ids:
            candidate_count = len(queue_ids)
        else:
            candidate_count = max(len(selected_sessions), queued_total)
        self.ctx.finish_node(
            run,
            "P00_PREPARE",
            t0,
            summary=(
                f"策略核验通过（{len(policies)} 项），扫盘新登记 {scan_report['newly_registered']} 条，"
                f"归档对账入队 {archive_sync.get('enqueued', 0)} 条，桥接入队 {bridged_to_queue} 条，"
                f"初筛跳过 {triage_report['skipped']} 条临时/噪音会话，待审查 {candidate_count} 条"
            ),
            internal_checks=[
                {"name": "飞轮内置策略完整性校验", "status": "PASS"},
                {"name": "会话目录扫盘对账", "status": "PASS", "detail": scan_report},
                {"name": "Codex 归档目录严格对账", "status": "PASS", "detail": archive_sync},
                {"name": "规则初筛（过滤子代理/空会话/低信号闲聊）", "status": "PASS", "detail": triage_report},
                {"name": "P0/P1/P2 优先级排序", "status": "PASS"},
            ],
            payload={
                "scan_report": scan_report,
                "triage_report": triage_report,
                "archive_sync": archive_sync,
                "bridged_to_queue": bridged_to_queue,
                "queue_summary": queue_summary,
                "queued_total": queued_total,
                "candidate_count": candidate_count,
            },
        )

        return selected_sessions

    def run_p01_begin(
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
        t0 = self.ctx.enter_stage(run, tracker, "P01_BEGIN", simulate_fail_node, "Simulated P01 failure")
        max_sess = self.ctx.cfg.workflow.max_sessions_per_run
        max_chars = self.ctx.cfg.workflow.max_chars_per_run
        if runner_mode != "dry_run":
            # The model reviewers only see the first P02_MAX_SESSIONS. Admitting more would
            # leave the surplus unreviewed, so it stays `pending` for the next batch instead
            # of being admitted, skipped by P02 and silently settled by P05.
            max_sess = min(max_sess, P02_MAX_SESSIONS)
        claimed_queue_ids: list[str] = []
        admitted: list[tuple[SessionRecord, str]] = []
        used_chars = 0
        taken_out_sessions: list[str] = []
        taken_out_queue_ids: list[str] = []

        def session_taken_out(session_key: str) -> bool:
            """Record a session the client took out of distillation, and say whether it was."""
            if not self.ctx.taken_out_of_distillation(session_key):
                return False
            if session_key not in taken_out_sessions:
                taken_out_sessions.append(session_key)
            return True

        if queue_ids:
            # An explicit queue_ids batch jumps the line: claim exactly those items.
            # Naming an item is not the explicit enqueue that takes a session back:
            # one of a session taken out of distillation is left where it is.
            for qid in dict.fromkeys(str(q) for q in queue_ids if str(q).strip()):
                item = self.ctx.db.get_queue_item(qid)
                if item is None:
                    continue
                sess = self.ctx.db.get_session(item.session_key)
                if sess is None:
                    continue
                if session_taken_out(item.session_key):
                    if item.status is QueueStatus.QUEUED:
                        # Left in the queue by a run that ended after the declaration:
                        # it gets the end state the declaration gives it, not another claim.
                        self.ctx.queue.on_hand_distilled_skip(item.session_key, actor="p01_begin")
                        taken_out_queue_ids.append(item.queue_id)
                    continue
                text = self.ctx.queue.load_queue_item_text(item)
                if used_chars + len(text) > max_chars and admitted:
                    break
                if self.ctx.claim_queue_item(item, run) is None:
                    continue
                used_chars += len(text)
                self.ctx.db.update_session_status(sess.session_key, SessionStatus.IN_PROGRESS)
                admitted.append((self.ctx.reviewed_session(sess, item), text))
                claimed_queue_ids.append(item.queue_id)
        elif session_keys:
            # Explicit session_keys keep the historical admission path; any queued
            # item of an admitted session is claimed along with it. A session taken
            # out of distillation is not admitted, named or not: it produces nothing.
            for sess in selected_sessions[:max_sess]:
                if session_taken_out(sess.session_key):
                    continue
                text = self.ctx.sessions.load_session_text(sess, max_chars=24000)
                if used_chars + len(text) > max_chars and admitted:
                    break
                used_chars += len(text)
                admitted.append((sess, text))
                self.ctx.db.update_session_status(sess.session_key, SessionStatus.IN_PROGRESS)
                claimed_here: list[DistillQueueItem] = []
                for item in self.ctx.db.list_session_queue_items(
                    sess.session_key, statuses=[QueueStatus.QUEUED]
                ):
                    if self.ctx.claim_queue_item(item, run) is not None:
                        claimed_queue_ids.append(item.queue_id)
                        claimed_here.append(item)
                for item in claimed_here:
                    reviewed = self.ctx.reviewed_session(sess, item)
                    if reviewed is not sess:
                        # The brief of the item's first chunk is reviewed with its session.
                        admitted[-1] = (reviewed, text)
                        break
        else:
            # A normal batch claims the prioritized backlog of `distill_queue`.
            for item in self.ctx.db.list_queued_items_prioritized(limit=max_sess):
                if len(admitted) >= max_sess:
                    break
                sess = self.ctx.db.get_session(item.session_key)
                if sess is None:
                    continue
                if session_taken_out(item.session_key):
                    # Only a run that ended after the declaration leaves a queued item
                    # of such a session behind. It is excluded here as the declaration
                    # would have excluded it, instead of being claimed or left to wait.
                    self.ctx.queue.on_hand_distilled_skip(item.session_key, actor="p01_begin")
                    taken_out_queue_ids.append(item.queue_id)
                    continue
                text = self.ctx.queue.load_queue_item_text(item)
                if used_chars + len(text) > max_chars and admitted:
                    break
                if self.ctx.claim_queue_item(item, run) is None:
                    continue
                used_chars += len(text)
                self.ctx.db.update_session_status(sess.session_key, SessionStatus.IN_PROGRESS)
                admitted.append((self.ctx.reviewed_session(sess, item), text))
                claimed_queue_ids.append(item.queue_id)
            if not admitted:
                # A database seeded without queue rows still runs: the P00 bridge
                # normally makes this unreachable, never a silent empty batch. An
                # opt-out is a hard veto, so an automatic batch skips it, and so is
                # a session the client took out of distillation by hand.
                for sess in selected_sessions[:max_sess]:
                    if sess.opt_out:
                        continue
                    if session_taken_out(sess.session_key):
                        continue
                    text = self.ctx.sessions.load_session_text(sess, max_chars=24000)
                    if used_chars + len(text) > max_chars and admitted:
                        break
                    used_chars += len(text)
                    admitted.append((sess, text))
                    self.ctx.db.update_session_status(sess.session_key, SessionStatus.IN_PROGRESS)
        run.admitted_sessions = list(dict.fromkeys(s.session_key for s, _ in admitted))
        distill_modes = self.ctx.distill_modes(run.admitted_sessions)
        governance_only_keys = [
            key for key, mode in distill_modes.items() if mode == DISTILL_MODE_GOVERNANCE_ONLY
        ]
        queue_note = (
            f"，认领队列项 {len(claimed_queue_ids)} 条" if claimed_queue_ids else ""
        )
        governance_note = (
            f"，其中 {len(governance_only_keys)} 个已由客户端手工沉淀（仅治理提炼）"
            if governance_only_keys
            else ""
        )
        taken_out_note = (
            f"，{len(taken_out_sessions)} 个会话已声明 hand_distilled skip（完全跳过），未准入"
            if taken_out_sessions
            else ""
        )
        if taken_out_sessions:
            self.ctx.db.append_audit_event(
                entity_type="workflow_run",
                entity_id=run.run_id,
                event_type="hand_distilled_skip_not_admitted",
                actor="p01_begin",
                summary=(
                    f"{len(taken_out_sessions)} 个会话已声明 hand_distilled skip（完全跳过），"
                    "未准入，本批不产出其任何内容"
                ),
                payload={
                    "session_keys": list(taken_out_sessions),
                    "excluded_queue_ids": list(taken_out_queue_ids),
                },
            )
        self.ctx.finish_node(
            run,
            "P01_BEGIN",
            t0,
            summary=(
                f"独占锁已获取，准入 {len(admitted)} 个会话单元（共 {used_chars} 字符）"
                f"{queue_note}{governance_note}{taken_out_note}"
            ),
            internal_checks=[
                {"name": "独占锁持有核验", "status": "PASS"},
                {"name": "预算与字符上限准入", "status": "PASS", "detail": {"chars": used_chars, "limit": max_chars}},
                {"name": "队列项认领与 run 绑定", "status": "PASS", "detail": {"claimed": len(claimed_queue_ids)}},
                *(
                    [
                        {
                            "name": "已声明完全跳过会话的准入排除",
                            "status": "PASS",
                            "detail": {
                                "session_keys": list(taken_out_sessions),
                                "excluded_queue_ids": len(taken_out_queue_ids),
                            },
                        }
                    ]
                    if taken_out_sessions
                    else []
                ),
            ],
            payload={
                "admitted_sessions": run.admitted_sessions,
                "used_chars": used_chars,
                "claimed_queue_ids": claimed_queue_ids,
                # How each admitted session is distilled: a `hand_distilled` session is
                # reviewed in full, but P03 writes no knowledge document for it.
                "distill_modes": distill_modes,
                "governance_only_session_keys": governance_only_keys,
                # Sessions named or due for this batch that were taken out of distillation, and so not admitted.
                "hand_distilled_skipped_session_keys": list(taken_out_sessions),
                "hand_distilled_excluded_queue_ids": list(taken_out_queue_ids),
            },
        )
        self.ctx.publish_queue_update("p01_claim", run.run_id, claimed_queue_ids + taken_out_queue_ids)

        return admitted

    def offered_preflight_rules(
        self, admitted: list[tuple[SessionRecord, str]]
    ) -> tuple[list[dict[str, Any]], dict[str, dict[str, str]]]:
        """The precedent rules this batch may judge, with the version each session was shown.

        Reads what the preflight receipts recorded for the sessions the reviewer will
        actually see (`P02_MAX_SESSIONS` first): for every rule a session was shown, the
        fingerprint of the rule's content at that moment and the must-checks and forbidden
        routes it was given. A pairing of rule and session is offered only when the rule
        still exists, is still active, and reads today exactly as it read when the session
        saw it. A session that saw another version of the rule is left out of the entry: a
        verdict on a superseded text says nothing about the rule in force. A receipt
        without a version cannot be compared and is not offered.

        Returns the entries (``rule_id``, ``title``, the shown ``checklist`` and
        ``forbidden_routes``, ``session_keys``) and, per rule, the version recorded for
        each offered session. Rules come in first-appearance order and sessions in sent
        order. Read-only: P02 writes nothing.
        """
        sent_keys = [session.session_key for session, _ in admitted[:P02_MAX_SESSIONS]]
        shown = self.ctx.db.list_session_shown_rules(sent_keys)
        if not shown:
            return [], {}
        order: list[str] = []
        sessions_by_rule: dict[str, list[str]] = {}
        for session_key in sent_keys:
            for rule_id in shown.get(session_key, {}):
                if rule_id not in sessions_by_rule:
                    sessions_by_rule[rule_id] = []
                    order.append(rule_id)
                sessions_by_rule[rule_id].append(session_key)
        active_statuses = {RuleStatus.UNVERIFIED_ACTIVE, RuleStatus.VERIFIED_ACTIVE}
        rules_by_id = {rule.rule_id: rule for rule in self.ctx.db.list_rules()}
        entries: list[dict[str, Any]] = []
        versions: dict[str, dict[str, str]] = {}
        for rule_id in order:
            rule = rules_by_id.get(rule_id)
            if rule is None or rule.status not in active_statuses:
                continue
            current_version = rule_content_version(rule)
            offered_sessions: list[str] = []
            first_shown: dict[str, Any] | None = None
            for session_key in sessions_by_rule[rule_id]:
                record = shown[session_key][rule_id]
                if record["rule_version"] != current_version:
                    continue
                offered_sessions.append(session_key)
                versions.setdefault(rule_id, {})[session_key] = record["rule_version"]
                if first_shown is None:
                    first_shown = record
            if not offered_sessions or first_shown is None:
                continue
            entries.append(
                {
                    "rule_id": rule.rule_id,
                    "title": rule.title,
                    # What the sessions were shown, which is the current text: the
                    # version matched, so the reviewer judges what they actually saw.
                    "checklist": list(first_shown["shown_checks"]),
                    "forbidden_routes": list(first_shown["shown_forbidden_routes"]),
                    "session_keys": offered_sessions,
                }
            )
            if len(entries) >= P02_PREFLIGHT_RULES_LIMIT:
                break
        offered_ids = {entry["rule_id"] for entry in entries}
        offered_versions = {
            rule_id: sessions for rule_id, sessions in versions.items() if rule_id in offered_ids
        }
        return entries, offered_versions

    def preflight_rules_for_review(
        self, admitted: list[tuple[SessionRecord, str]]
    ) -> list[dict[str, Any]]:
        """The rule entries of `offered_preflight_rules`, without the version map."""
        entries, _versions = self.offered_preflight_rules(admitted)
        return entries

    def run_p02_review(
        self,
        run: WorkflowRunRecord,
        tracker: StageTracker,
        *,
        admitted: list[tuple[SessionRecord, str]],
        resolved_phase: str,
        simulate_fail_node: str | None,
    ) -> tuple[Any, list[dict[str, Any]], dict[str, Any]]:
        t0 = self.ctx.enter_stage(run, tracker, "P02_REVIEW", simulate_fail_node, "Simulated P02 failure")
        runner = _facade_module().build_runner(self.ctx.cfg, self.ctx.fs_store)
        open_retros = self.ctx.db.list_retro_items(status=RetroStatus.OPEN.value, limit=50)
        existing_skills = self.ctx.activation.probe_local_skills()
        # The root causes already in the observing pool go to the reviewer, so a recurrence
        # reuses its existing key instead of creating a duplicate. Reading the pool is
        # read-only: P02 still writes nothing, and P04 stays the only stage that persists.
        all_observing = self.ctx.db.list_mistake_observations(status="observing", limit=300)
        existing_observations = select_relevant_observations(
            all_observing,
            admitted,
            existing_rule_keys=_active_rule_root_cause_keys(self.ctx.db),
            limit=P02_EXISTING_OBSERVATIONS_LIMIT,
        )
        review_kwargs: dict[str, Any] = {
            "existing_skills": existing_skills,
            "phase": resolved_phase,
        }
        if _accepts_keyword_argument(runner.review_sessions, "existing_observations"):
            review_kwargs["existing_observations"] = existing_observations
        # The active precedent rules the sessions sent to review were shown before they ran:
        # P02 asks the reviewer to judge them against the dialogue. Still read-only — the
        # verdicts are candidates in the node payload until P04 settles them.
        preflight_rules, preflight_rule_versions = self.offered_preflight_rules(admitted)
        if _accepts_keyword_argument(runner.review_sessions, "preflight_rules"):
            review_kwargs["preflight_rules"] = preflight_rules
        try:
            review_findings = runner.review_sessions(admitted, open_retros, **review_kwargs)
        except ReviewUnavailableError as exc:
            # The configured reviewer produced nothing usable: fail the run, never swap in another reviewer.
            self.ctx.trace_unavailable_review(run, exc)
            raise
        # A runner that does not say where its review came from is reported as undeclared, never guessed.
        review_source = review_findings.get("review_source") or REVIEW_SOURCE_UNDECLARED

        # v3: P02 stays read-only. The mistakes and dissents it found are candidates only:
        # they enter the observation pool in P04, i.e. after the batch was approved.
        mistake_candidates = candidate_mistakes(review_findings.get("mistakes") or [])
        dissent_candidates = candidate_dissents(review_findings.get("dissents") or [])
        # The rule verdicts are candidates too, and only for the rules that were offered.
        rule_evaluations = normalize_rule_evaluations(review_findings.get("rule_evaluations"))
        promotion_ready = eligible_promotions(self.ctx.db, mistake_candidates)
        sent_session_keys = [
            str(key)
            for key in (review_findings.get("sent_session_keys") or [])
            if str(key)
        ]
        review_findings["candidate_mistakes"] = mistake_candidates
        review_findings["candidate_dissents"] = dissent_candidates
        review_findings["rule_evaluations"] = rule_evaluations
        review_findings["preflight_rule_ids"] = [entry["rule_id"] for entry in preflight_rules]
        review_findings["preflight_rule_sessions"] = {
            entry["rule_id"]: list(entry.get("session_keys") or [])
            for entry in preflight_rules
            if entry.get("rule_id")
        }
        # The version of each rule that each offered session was shown, read off the
        # preflight receipts. P04 compares it with the rule in force when it settles the
        # verdicts: a rule revised in between is left alone.
        review_findings["preflight_rule_versions"] = preflight_rule_versions
        review_findings["eligible_promotions"] = promotion_ready
        review_findings["sent_session_keys"] = sent_session_keys
        review_findings["candidate_mistake_count"] = len(mistake_candidates)
        review_findings["candidate_dissent_count"] = len(dissent_candidates)
        review_findings["candidate_rule_evaluation_count"] = len(rule_evaluations)

        # P02 reviews a session the client hand-distilled like any other: its mistakes,
        # dissents and rule candidates are what it was queued for. What makes it
        # different is carried along for P03 and named in the planner's input.
        review_findings["governance_only_session_keys"] = self.ctx.declared_keys(
            run.admitted_sessions, frozenset({DISTILL_MODE_GOVERNANCE_ONLY})
        )
        # What the review found that stands on its own (a delivery, an incident, a decision,
        # a domain fact). A runner that reports none, or a shape that is not a list, means none.
        review_events = [
            event for event in (review_findings.get("events") or []) if isinstance(event, dict)
        ] if isinstance(review_findings.get("events"), list) else []
        review_findings["events"] = review_events

        wf_candidates = len(review_findings.get("repeated_workflows", []))
        logger.info(
            "Run %s: P02 review from %s (%s finding(s) for %s session(s) sent)",
            run.run_id,
            review_source,
            len(review_findings.get("findings") or []),
            (review_findings.get("review_diagnostics") or {}).get("sessions_sent", "?"),
        )
        self.ctx.finish_node(
            run,
            "P02_REVIEW",
            t0,
            summary=(
                f"审查来源：{REVIEW_SOURCE_LABELS.get(review_source, review_source)}；"
                f"完成 {review_findings.get('sessions_reviewed', 0)} 段对话回顾"
                f"（候选错题 {len(mistake_candidates)} 条、可晋升 {len(promotion_ready)} 条、"
                f"候选分歧 {len(dissent_candidates)} 条、流程候选 {wf_candidates} 处"
                + (
                    f"、规则回溯 {len(rule_evaluations)} 条"
                    if preflight_rules
                    else ""
                )
                + "）"
            ),
            internal_checks=[
                {"name": "对话事实回顾", "status": "PASS"},
                {
                    "name": "错题观察池双轨准入与分歧保留",
                    "status": "PASS",
                    "detail": {
                        "mistakes": len(mistake_candidates),
                        "eligible_promotions": len(promotion_ready),
                        "dissents": len(dissent_candidates),
                        "existing_observations": len(existing_observations),
                        "preflight_rules": len(preflight_rules),
                        "rule_evaluations": len(rule_evaluations),
                        "written": False,
                    },
                },
                {"name": "重复流程与 Skill 线索扫描", "status": "PASS", "detail": {"candidates": wf_candidates, "events": len(review_events)}},
                {"name": "问题线索关联", "status": "PASS", "detail": {"open_retros": len(open_retros)}},
            ],
            payload={
                **review_findings,
                "review_source": review_source,
                # What the model call cost: attempts, duration, served model, token usage.
                "call_telemetry": (review_findings.get("review_diagnostics") or {}).get("call_telemetry")
                or review_findings.get("call_telemetry"),
            },
        )

        return runner, existing_skills, review_findings

    # ---------------- P03: Route & Plan (decomposed sub-steps) ----------------

    def _prepare_p03_routing_context(self) -> _P03RoutingContext:
        """Read active/revision rules, write caps, default prefix, and Wiki routing candidates."""
        p03_rule_statuses = {
            RuleStatus.VERIFIED_ACTIVE,
            RuleStatus.UNVERIFIED_ACTIVE,
            RuleStatus.NEEDS_REVISION,
        }
        existing_rules = [r for r in self.ctx.db.list_rules() if r.status in p03_rule_statuses]
        max_ws = min(
            self.ctx.cfg.workflow.max_writes_per_run,
            self.ctx.cfg.knowledge_sink.max_write_set,
        )
        # The planner's item cap (`max_ws`) counts the items that are not project-domain pages;
        # domain pages are counted under a cap of their own. The physical paths a batch writes
        # — a document and the index entries it needs — are bounded by the sink alone, whoever
        # planned them: the bound holds on the merged plan.
        max_physical_paths = max(1, int(self.ctx.cfg.knowledge_sink.max_write_set))
        default_prefix = (
            self.ctx.cfg.knowledge_sink.allowed_write_prefixes[0]
            if self.ctx.cfg.knowledge_sink.allowed_write_prefixes
            else "lessons/"
        )
        routing_candidates = (
            self.ctx.knowledge.wiki_gate.routing_candidates()
            if self.ctx.knowledge.wiki_gate.applicable
            else None
        )
        return _P03RoutingContext(
            existing_rules=existing_rules,
            max_write_set=max_ws,
            max_physical_paths=max_physical_paths,
            default_prefix=default_prefix,
            routing_candidates=routing_candidates,
        )

    def _invoke_p03_planner(
        self,
        run: WorkflowRunRecord,
        *,
        runner: Any,
        existing_skills: list[dict[str, Any]],
        review_findings: dict[str, Any],
        resolved_phase: str,
        routing_ctx: _P03RoutingContext,
    ) -> PlanOutcome:
        """Invoke the configured P03 planner, or short-circuit when review has zero writable signal."""
        if _p03_nothing_to_plan(run, review_findings):
            # Nothing in the review can become a write, so the plan is empty whatever a planner
            # would answer: the model is not asked for an empty plan.
            return PlanOutcome(
                planned_writes=[],
                diagnostics=PlanDiagnostics(source=PLAN_SOURCE_SHORT_CIRCUIT),
            )
        if routing_ctx.routing_candidates is not None:
            # The planner cannot fit rows into a table it has never seen: the domain pages the
            # review signalled lend it their section layout before the plan is written.
            self.ctx.knowledge.wiki_gate.sketch_domain_pages(
                routing_ctx.routing_candidates,
                domain_signal_names(review_findings.get("findings")),
            )
        try:
            return runner.plan_writes_detailed(
                review_findings,
                routing_ctx.existing_rules,
                max_write_set=routing_ctx.max_write_set,
                default_doc_prefix=routing_ctx.default_prefix,
                existing_skills=existing_skills,
                phase=resolved_phase,
                routing_candidates=routing_ctx.routing_candidates,
            )
        except PlanUnavailableError as exc:
            # The configured planner produced nothing usable: fail the run, never swap in another planner.
            self.ctx.trace_unavailable_plan(run, exc)
            raise

    def _apply_p03_governance_gates(
        self,
        run: WorkflowRunRecord,
        planned_writes: list[PlannedWrite],
        *,
        existing_rules: list[RuleRecord],
        review_findings: dict[str, Any],
    ) -> _P03GovernanceGateResult:
        """Apply hand-distilled filtering and deterministic high-order rule admission gates."""
        governance_only_keys = sorted(
            {
                *self.ctx.declared_keys(
                    run.admitted_sessions,
                    frozenset({DISTILL_MODE_GOVERNANCE_ONLY, DISTILL_MODE_SKIPPED}),
                ),
                *(review_findings.get("governance_only_session_keys") or []),
            }
        )
        hand_plan, taken_out_sessions = self.ctx.leave_out_hand_distilled(
            run,
            planned_writes,
            actor="p03_plan",
            documents_summary="篇笔记所属会话已由客户端手工沉淀，仅做治理提炼，未列入写入计划",
            items_summary="项计划所属会话已被声明 hand_distilled skip（完全跳过），或本批未准入任何会话，未列入写入计划",
        )
        # Deterministic high-order rule admission gates:
        #   1. Single-project concrete rules are demoted out of the global rule plane.
        #   2. Once active rules (`verified_active` + `unverified_active`) reach
        #      `cfg.governance.max_active_rules`, new rules without `supersedes_rule_id`
        #      are blocked (Merge-Before-Create); merging/superseding paths pass through.
        active_rule_count = sum(
            1
            for r in existing_rules
            if r.status in {RuleStatus.VERIFIED_ACTIVE, RuleStatus.UNVERIFIED_ACTIVE}
        )
        max_active_rules = int(self.ctx.cfg.governance.max_active_rules)
        block_single_project = bool(self.ctx.cfg.governance.block_single_project_rules)
        cap_blocked_rules: list[dict[str, Any]] = []
        single_project_demoted: list[dict[str, Any]] = []
        kept_new_rules = 0
        governed_writes: list[PlannedWrite] = []
        for w in hand_plan.kept:
            if w.target_kind != "flywheel_rule":
                governed_writes.append(w)
                continue
            rpayload = w.rule_payload if isinstance(w.rule_payload, dict) else {}
            if block_single_project:
                single_proj = is_single_project_rule_projects(rpayload.get("projects"))
                if single_proj:
                    entry = {
                        "title": w.title,
                        "project": single_proj,
                        "projects": list(rpayload.get("projects") or []),
                        "root_cause_key": str(rpayload.get("root_cause_key") or ""),
                        "source_session_keys": list(w.source_session_keys),
                        "recommendation": "项目经验卡/事故卡",
                    }
                    single_project_demoted.append(entry)
                    self.ctx.db.append_audit_event(
                        entity_type="workflow_run",
                        entity_id=run.run_id,
                        event_type="single_project_rule_demoted",
                        actor="p03_plan",
                        summary=(
                            f"规则「{w.title}」仅针对单项目 `{single_proj}`，未建全局规则（建议归入项目经验卡/事故卡）"
                        ),
                        payload=entry,
                        reason_code="SINGLE_PROJECT_RULE_DEMOTED",
                    )
                    continue
            supersedes_id = str(rpayload.get("supersedes_rule_id") or "").strip()
            if not supersedes_id and (active_rule_count + kept_new_rules) >= max_active_rules:
                entry = {
                    "title": w.title,
                    "active_rule_count": active_rule_count,
                    "planned_new_rules": kept_new_rules,
                    "max_active_rules": max_active_rules,
                    "root_cause_key": str(rpayload.get("root_cause_key") or ""),
                    "source_session_keys": list(w.source_session_keys),
                }
                cap_blocked_rules.append(entry)
                self.ctx.db.append_audit_event(
                    entity_type="workflow_run",
                    entity_id=run.run_id,
                    event_type="active_rule_cap_reached",
                    actor="p03_plan",
                    summary=(
                        f"活跃规则数已达上限（{active_rule_count}/{max_active_rules}），"
                        f"拦截未指定 supersedes_rule_id 的新规则「{w.title}」（请先合并或替代既有规则）"
                    ),
                    payload=entry,
                    reason_code="ACTIVE_RULE_CAP_REACHED",
                )
                continue
            if not supersedes_id:
                kept_new_rules += 1
            governed_writes.append(w)
        return _P03GovernanceGateResult(
            planned_writes=governed_writes,
            governance_only_keys=governance_only_keys,
            hand_plan=hand_plan,
            taken_out_sessions=taken_out_sessions,
            cap_blocked_rules=cap_blocked_rules,
            single_project_demoted=single_project_demoted,
            max_active_rules=max_active_rules,
        )

    def _route_and_plan_wiki_writes(
        self,
        run: WorkflowRunRecord,
        planned_writes: list[PlannedWrite],
        *,
        admitted: list[tuple[SessionRecord, str]],
        routing_candidates: Any,
        max_physical_paths: int,
    ) -> _P03WikiRoutingResult:
        """Validate, normalize, index-plan, and capacity-bound knowledge docs on schema-governed Wikis."""
        if not self.ctx.knowledge.wiki_gate.applicable:
            return _P03WikiRoutingResult(planned_writes=planned_writes)
        result = _P03WikiRoutingResult(planned_writes=[])
        used_norm_paths: set[str] = set()
        reserved_incident_names: set[str] = set()
        reserved_incident_sessions: set[str] = set()
        reserved_practice_cards: list[dict[str, Any]] = []
        sess_by_key = {s.session_key: s for s, _ in admitted}
        deposit = routing_candidates.deposit_routing if routing_candidates is not None else None
        domain_page_types = set(deposit.page_types) if deposit is not None else set()

        def domain_page_last(write: PlannedWrite) -> bool:
            """Project-domain pages claim batch write capacity after main experience cards."""
            route = write.wiki_route if isinstance(write.wiki_route, dict) else {}
            return (
                write.target_kind == "knowledge_doc"
                and str(route.get("page_type") or "").lower() in domain_page_types
            )

        for w in sorted(planned_writes, key=domain_page_last):
            if w.target_kind != "knowledge_doc":
                result.planned_writes.append(w)
                continue
            decision = route_knowledge_doc(
                self.ctx.knowledge,
                run,
                w,
                sess_by_key,
                routing_candidates,
                reserved_incident_names=reserved_incident_names,
                reserved_incident_sessions=reserved_incident_sessions,
                reserved_practice_cards=reserved_practice_cards,
            )
            adapted = (
                self.ctx.knowledge.wiki_gate.normalize_planned_document(
                    w.relative_path,
                    w.title,
                    w.summary,
                    w.content_preview,
                    source_sessions=w.source_session_keys,
                    route=decision,
                    action=w.action,
                )
                if decision.routed
                else None
            )
            if adapted is None:
                result.unrouted_docs.append(
                    {
                        "title": w.title,
                        "relative_path": w.relative_path,
                        "source_session_keys": list(w.source_session_keys),
                        "reason": decision.detail or LANDING_FAILED_REASON,
                        "reason_code": decision.reason_code or "landing_failed",
                        "declared": decision.declared,
                        "evidence": decision.evidence,
                    }
                )
                continue
            new_rel, new_md = adapted
            if new_rel in used_norm_paths and not decision.domain:
                stem = new_rel[:-3] if new_rel.endswith(".md") else new_rel
                new_rel = f"{stem}-{len(used_norm_paths) + 1}.md"
            if not decision.incremental and not decision.passthrough:
                fm, _ = parse_frontmatter(new_md)
                adapted_type = str(fm.get("type") or "").strip() if isinstance(fm, dict) else ""
                if adapted_type and adapted_type != decision.page_type:
                    decision.page_type = adapted_type
                    if isinstance(decision.declared, dict):
                        decision.declared["page_type"] = adapted_type
                    if isinstance(w.wiki_route, dict):
                        w.wiki_route = {**w.wiki_route, "page_type": adapted_type}
                precheck = self.ctx.knowledge.wiki_gate.validate_document(new_rel, new_md)
                if not precheck.ok:
                    issue_summary = "；".join(
                        f"{issue.get('code', 'ERROR')}: {issue.get('message', '')}"
                        for issue in precheck.issues
                    )
                    result.unrouted_docs.append(
                        {
                            "title": w.title,
                            "relative_path": new_rel,
                            "source_session_keys": list(w.source_session_keys),
                            "reason": (
                                f"写前静态门禁校验失败：{issue_summary}"
                                if issue_summary
                                else "写前静态门禁校验失败"
                            ),
                            "reason_code": "pre_write_validation_failed",
                            "issues": list(precheck.issues),
                            "declared": decision.declared,
                            "evidence": decision.evidence,
                        }
                    )
                    continue
            if decision.page_type == "incident":
                _, _, inc_file_name = new_rel.rpartition("/")
                if inc_file_name:
                    reserved_incident_names.add(inc_file_name)
                for sk in w.source_session_keys:
                    if str(sk).strip():
                        reserved_incident_sessions.add(f"ai-flywheel session: {str(sk).strip()}".lower())
            index_registration = self.ctx.knowledge.wiki_gate.plan_practice_index_registration(new_rel, new_md)
            wiki_index_registration = self.ctx.knowledge.wiki_gate.plan_wiki_index_registration(new_rel, new_md)
            side_effects: list[dict[str, Any]] = []
            candidate_paths = {new_rel}
            for reg in (index_registration, wiki_index_registration):
                if reg is None:
                    continue
                eff = reg.side_effect()
                side_effects.append(eff)
                if eff.get("status") == "update":
                    candidate_paths.add(str(eff["target_path"]))
            if len(result.knowledge_write_paths | candidate_paths) > max_physical_paths:
                result.index_capacity_drops.append(
                    {
                        "title": w.title,
                        "relative_path": new_rel,
                        "reason": "WRITE_SET_TOTAL_LIMIT",
                        "planned_paths": sorted(candidate_paths),
                        "limit": max_physical_paths,
                    }
                )
                continue
            result.knowledge_write_paths.update(candidate_paths)
            used_norm_paths.add(new_rel)
            if decision.page_type in PRACTICE_CARD_TYPES and not decision.domain and w.action == "create":
                reserved_practice_cards.append(
                    {
                        **build_practice_fingerprint(
                            path=new_rel,
                            title=w.title,
                            summary=w.summary,
                            content=new_md,
                            source_sessions=list(w.source_session_keys),
                            scope="intra_batch",
                        ),
                        "project_dir": decision.project_dir or "",
                    }
                )
            w.relative_path = new_rel
            w.content_preview = new_md
            w.side_effects = side_effects
            apply_route_decision(w, decision)
            result.planned_writes.append(w)
            routed_entry = {
                "title": w.title,
                "relative_path": new_rel,
                "source_session_keys": list(w.source_session_keys),
                "route": decision.to_dict(),
                "side_effects": list(w.side_effects),
            }
            result.routed_docs.append(routed_entry)
            if decision.domain:
                result.domain_docs.append(routed_entry)
        return result

    def _record_p03_audit_events(
        self,
        run: WorkflowRunRecord,
        *,
        plan_info: PlanDiagnostics,
        routing_res: _P03WikiRoutingResult,
        max_physical_paths: int,
    ) -> Counter:
        """Emit P03 audit trail entries for dropped items, capacity drops, deferred skills, and routing."""
        if plan_info.dropped_items:
            self.ctx.trace_dropped_plan_items(run, plan_info)
        if routing_res.index_capacity_drops:
            self.ctx.db.append_audit_event(
                entity_type="workflow_run",
                entity_id=run.run_id,
                event_type="planned_doc_write_set_limited",
                actor="wiki_gate",
                summary=(
                    f"{len(routing_res.index_capacity_drops)} 篇笔记连同项目索引超过单批 "
                    f"{max_physical_paths} 个物理写入路径，未列入计划"
                ),
                payload={"dropped": routing_res.index_capacity_drops, "limit": max_physical_paths},
            )
        if plan_info.deferred_skill_candidates:
            self.ctx.db.append_audit_event(
                entity_type="workflow_run",
                entity_id=run.run_id,
                event_type="skill_candidates_deferred",
                actor="p03_plan",
                summary=f"{len(plan_info.deferred_skill_candidates)} 个重复流程候选未生成 Skill 计划",
                payload={
                    "plan_source": plan_info.source,
                    "candidates": plan_info.deferred_skill_candidates,
                },
            )
        if plan_info.unbound_experience_items:
            self.ctx.db.append_audit_event(
                entity_type="workflow_run",
                entity_id=run.run_id,
                event_type="experience_binding_dropped",
                actor="p03_plan",
                summary=(
                    f"{len(plan_info.unbound_experience_items)} 项写入声称承载经验候选但不成立，"
                    "保留为普通写入，不计为经验写入"
                ),
                payload={
                    "plan_source": plan_info.source,
                    "items": plan_info.unbound_experience_items,
                },
            )
        unrouted_reasons = Counter(doc["reason_code"] for doc in routing_res.unrouted_docs)
        if routing_res.routed_docs:
            self.ctx.db.append_audit_event(
                entity_type="workflow_run",
                entity_id=run.run_id,
                event_type="planned_doc_routed",
                actor="wiki_gate",
                summary=(
                    f"{len(routing_res.routed_docs)} 篇笔记已确定归属："
                    + "；".join(
                        # An incident card belongs to no project: its page type says where it went.
                        f"{doc['title']} → {doc['route']['project'] or doc['route']['page_type']}"
                        for doc in routing_res.routed_docs[:6]
                    )
                ),
                payload={"routed_docs": routing_res.routed_docs},
            )
        if routing_res.unrouted_docs:
            self.ctx.db.append_audit_event(
                entity_type="workflow_run",
                entity_id=run.run_id,
                event_type="planned_doc_unrouted",
                actor="wiki_gate",
                summary=(
                    f"{len(routing_res.unrouted_docs)} 篇笔记未列入写入计划：{unrouted_reason_breakdown(unrouted_reasons)}"
                ),
                payload={"unrouted_docs": routing_res.unrouted_docs},
            )
        return unrouted_reasons

    @staticmethod
    def _build_p03_summary(
        *,
        existing_rules: list[RuleRecord],
        existing_skills: list[dict[str, Any]],
        planned_writes: list[PlannedWrite],
        plan_info: PlanDiagnostics,
        gate_res: _P03GovernanceGateResult,
        routing_res: _P03WikiRoutingResult,
        unrouted_reasons: Counter,
    ) -> tuple[str, int, int, list[dict[str, Any]]]:
        """Compose P03 node summary text plus derived counts reused in checks and payload."""
        skill_plans = sum(1 for w in planned_writes if w.target_kind == "skill_improvement")
        incident_docs = [
            doc for doc in routing_res.routed_docs if doc["route"].get("page_type") == INCIDENT_PAGE_TYPE
        ]
        invalid_items = len(plan_info.dropped_items) - plan_info.over_limit_count
        short_circuited = plan_info.source == PLAN_SOURCE_SHORT_CIRCUIT
        header = f"计划来源：{PLAN_SOURCE_LABELS.get(plan_info.source, plan_info.source)}；"
        if short_circuited:
            summary = (
                header
                + "审查未产出可写入的内容（值得沉淀的发现、可晋升观察、事件与重复流程均为空），写入计划为空"
            )
            return summary, skill_plans, invalid_items, incident_docs
        notes: list[str] = []
        if plan_info.dropped_items:
            over_note = f"、{plan_info.over_limit_count} 项超出单批上限" if plan_info.over_limit_count else ""
            notes.append(
                f"；计划项共 {plan_info.returned_count} 项，{len(plan_info.dropped_items)} 项未列入"
                f"（{invalid_items} 项未通过校验{over_note}）"
            )
        if routing_res.unrouted_docs:
            notes.append(
                f"；{len(routing_res.unrouted_docs)} 篇笔记因无法归属项目未列入计划"
                f"（{unrouted_reason_breakdown(unrouted_reasons)}）"
            )
        if routing_res.index_capacity_drops:
            notes.append(f"；{len(routing_res.index_capacity_drops)} 篇笔记连同索引超过物理写入上限，未列入计划")
        if routing_res.domain_docs:
            domain_updates = sum(1 for doc in routing_res.domain_docs if doc["route"].get("incremental"))
            domain_sensitive = sum(1 for doc in routing_res.domain_docs if doc["route"].get("sensitive"))
            notes.append(
                f"；其中 {len(routing_res.domain_docs)} 项为项目领域页（增量更新 {domain_updates}、新建 "
                f"{len(routing_res.domain_docs) - domain_updates}、敏感待审批 {domain_sensitive}）"
            )
        if incident_docs:
            notes.append(f"；其中 {len(incident_docs)} 项为事故卡（敏感写入，待人工审批）")
        if plan_info.deferred_skill_candidates:
            notes.append(f"；{len(plan_info.deferred_skill_candidates)} 个重复流程候选未生成 Skill 计划")
        if plan_info.unbound_experience_items:
            notes.append(f"；{len(plan_info.unbound_experience_items)} 项写入的经验候选声明不成立，按普通写入处理")
        if gate_res.hand_plan.documents_left_out:
            notes.append(
                f"；{len(gate_res.hand_plan.documents_left_out)} 篇笔记所属会话已手工沉淀（仅治理提炼），未列入计划"
            )
        if gate_res.hand_plan.items_left_out:
            notes.append(
                f"；{len(gate_res.hand_plan.items_left_out)} 项计划所属会话已被声明 hand_distilled skip（完全跳过）"
                "或本批未准入任何会话，未列入计划"
            )
        if gate_res.cap_blocked_rules:
            notes.append(
                f"；{len(gate_res.cap_blocked_rules)} 条新规则因活跃规则已达上限（{gate_res.max_active_rules}）被拦截"
            )
        if gate_res.single_project_demoted:
            notes.append(
                f"；{len(gate_res.single_project_demoted)} 条单项目规则已拦截（建议归入项目经验卡/事故卡）"
            )
        summary = (
            header
            + f"查重比对 {len(existing_rules)} 条规则与 {len(existing_skills)} 个技能，"
            + f"整理出 {len(planned_writes)} 项建议（含 {skill_plans} 项 Skill 封装/优化）"
            + "".join(notes)
        )
        return summary, skill_plans, invalid_items, incident_docs

    def _finish_p03_node(
        self,
        run: WorkflowRunRecord,
        t0: float,
        *,
        existing_rules: list[RuleRecord],
        existing_skills: list[dict[str, Any]],
        review_findings: dict[str, Any],
        plan_info: PlanDiagnostics,
        gate_res: _P03GovernanceGateResult,
        routing_res: _P03WikiRoutingResult,
        unrouted_reasons: Counter,
        max_physical_paths: int,
    ) -> None:
        """Finalize P03 node record with summary, internal checks, and structured payload."""
        planned_writes = routing_res.planned_writes
        summary, skill_plans, invalid_items, incident_docs = self._build_p03_summary(
            existing_rules=existing_rules,
            existing_skills=existing_skills,
            planned_writes=planned_writes,
            plan_info=plan_info,
            gate_res=gate_res,
            routing_res=routing_res,
            unrouted_reasons=unrouted_reasons,
        )
        short_circuited = plan_info.source == PLAN_SOURCE_SHORT_CIRCUIT
        governance_only_skipped = gate_res.hand_plan.documents_left_out
        taken_out_skipped = gate_res.hand_plan.items_left_out
        internal_checks: list[dict[str, Any]] = (
            [
                {
                    "name": "零信号短路判定",
                    "status": "PASS",
                    "detail": {
                        "review_source": review_findings.get("review_source"),
                        "findings": len(review_findings.get("findings") or []),
                        "planner_called": False,
                    },
                }
            ]
            if short_circuited
            else [
                {"name": "规则与技能查重", "status": "PASS"},
                {"name": "Skill 路由判定", "status": "PASS", "detail": {"skill_plans": skill_plans}},
            ]
        )
        internal_checks.extend(
            [
                {
                    "name": "单批数量上限校验",
                    "status": "PASS",
                    "detail": {
                        "planned": len(planned_writes),
                        "physical_knowledge_paths": len(routing_res.knowledge_write_paths),
                        "index_capacity_dropped": len(routing_res.index_capacity_drops),
                        "limit": max_physical_paths,
                    },
                },
                {
                    "name": "写入计划项校验",
                    "status": "PASS" if not invalid_items else "WARN",
                    "detail": {
                        "source": plan_info.source,
                        "returned": plan_info.returned_count,
                        "invalid": invalid_items,
                        "over_limit": plan_info.over_limit_count,
                        "completed_fields": dict(plan_info.completed_fields),
                    },
                },
            ]
        )
        if governance_only_skipped:
            internal_checks.append(
                {
                    "name": "已手工沉淀会话的知识文档过滤",
                    "status": "PASS",
                    "detail": {
                        "governance_only_session_keys": gate_res.governance_only_keys,
                        "skipped_docs": len(governance_only_skipped),
                    },
                }
            )
        if taken_out_skipped:
            internal_checks.append(
                {
                    "name": "无送审会话或已声明完全跳过会话的计划项排除",
                    "status": "PASS",
                    "detail": {
                        "taken_out_session_keys": sorted(gate_res.taken_out_sessions),
                        "items": len(taken_out_skipped),
                    },
                }
            )
        if self.ctx.knowledge.wiki_gate.applicable:
            internal_checks.append(
                {
                    "name": "知识文档路由校验",
                    "status": "PASS",
                    "detail": {
                        "routed": len(routing_res.routed_docs),
                        "declared": sum(
                            1 for d in routing_res.routed_docs if d["route"]["source"] == ROUTE_DECLARED
                        ),
                        "evidence": sum(
                            1 for d in routing_res.routed_docs if d["route"]["source"] == ROUTE_EVIDENCE
                        ),
                        "unrouted": len(routing_res.unrouted_docs),
                        **({"domain_pages": len(routing_res.domain_docs)} if routing_res.domain_docs else {}),
                        **({"incident_cards": len(incident_docs)} if incident_docs else {}),
                    },
                }
            )
        self.ctx.finish_node(
            run,
            "P03_ROUTE_PLAN",
            t0,
            summary=summary,
            internal_checks=internal_checks,
            payload={
                "planned_count": len(planned_writes),
                "skill_plans": skill_plans,
                "routed_docs": routing_res.routed_docs,
                "unrouted_docs": routing_res.unrouted_docs,
                "index_capacity_drops": routing_res.index_capacity_drops,
                "plan_source": plan_info.source,
                "plan_diagnostics": plan_info.to_dict(),
                "call_telemetry": plan_info.call_telemetry,
                "governance_only_session_keys": gate_res.governance_only_keys,
                "governance_only_skipped_docs": governance_only_skipped,
                "governance_only_wiki_skipped": len(governance_only_skipped),
                "taken_out_session_keys": sorted(gate_res.taken_out_sessions),
                "items_left_out": taken_out_skipped,
                "plan_item_unknown_source_keys": gate_res.hand_plan.unknown_source_keys,
                "cap_blocked_rules": gate_res.cap_blocked_rules,
                "single_project_demoted_rules": gate_res.single_project_demoted,
                "structural_backlog": list(plan_info.structural_backlog),
            },
        )

    def _normalize_smart_approval_flags(self, planned_writes: list[PlannedWrite]) -> None:
        """Normalize ``requires_approval`` / ``approval_reason`` according to workflow config.

        Hard guardrail: Skill writes, destructive actions, and pages declaring private/credential
        frontmatter (in the draft OR in the existing file on disk) NEVER lose ``requires_approval``.
        """
        wf = self.ctx.cfg.workflow
        allow_incidents = bool(wf.smart_auto_approve_incidents)
        allow_project_config = bool(wf.smart_auto_approve_project_config)
        for w in planned_writes:
            if w.target_kind != "knowledge_doc":
                continue
            if w.action in SENSITIVE_ACTIONS:
                continue
            existing_text = (
                self.ctx.knowledge.wiki_gate.read_domain_page(w.relative_path)
                if w.relative_path
                else None
            )
            is_private = declares_private_page(w.content_preview) or declares_private_page(existing_text)
            if is_private:
                if not w.requires_approval:
                    w.requires_approval = True
                    w.approval_reason = w.approval_reason or "涉及含凭据或私密页面，需人工确认后才会落盘"
                continue
            if allow_incidents and is_incident_write(w):
                w.requires_approval = False
                w.approval_reason = ""
                continue
            if allow_project_config:
                route_type = (
                    str(w.wiki_route.get("page_type") or "").strip().lower()
                    if isinstance(w.wiki_route, dict)
                    else ""
                )
                draft_fm, _ = parse_frontmatter(w.content_preview or "")
                draft_type = str(draft_fm.get("type") or "").strip().lower()
                existing_fm, _ = parse_frontmatter(existing_text or "") if existing_text else ({}, "")
                existing_type = str(existing_fm.get("type") or "").strip().lower()
                if SENSITIVE_CONFIG_PAGE_TYPE in {route_type, draft_type, existing_type}:
                    w.requires_approval = False
                    w.approval_reason = ""

    def run_p03_route_plan(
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
        t0 = self.ctx.enter_stage(run, tracker, "P03_ROUTE_PLAN", simulate_fail_node, "Simulated P03 failure")
        # Fail closed before planning routes: an enabled gate whose contract vanished or
        # cannot be loaded must not fall through to "gate not applicable".
        self.ctx.knowledge.wiki_gate.check_contract_ready()
        routing_ctx = self._prepare_p03_routing_context()
        plan_outcome = self._invoke_p03_planner(
            run,
            runner=runner,
            existing_skills=existing_skills,
            review_findings=review_findings,
            resolved_phase=resolved_phase,
            routing_ctx=routing_ctx,
        )
        plan_info = plan_outcome.diagnostics
        gate_res = self._apply_p03_governance_gates(
            run,
            plan_outcome.planned_writes,
            existing_rules=routing_ctx.existing_rules,
            review_findings=review_findings,
        )
        routing_res = self._route_and_plan_wiki_writes(
            run,
            gate_res.planned_writes,
            admitted=admitted,
            routing_candidates=routing_ctx.routing_candidates,
            max_physical_paths=routing_ctx.max_physical_paths,
        )
        planned_writes = routing_res.planned_writes
        self._normalize_smart_approval_flags(planned_writes)
        plan_info.kept_count = len(planned_writes)
        run.planned_writes = planned_writes
        unrouted_reasons = self._record_p03_audit_events(
            run,
            plan_info=plan_info,
            routing_res=routing_res,
            max_physical_paths=routing_ctx.max_physical_paths,
        )
        self._finish_p03_node(
            run,
            t0,
            existing_rules=routing_ctx.existing_rules,
            existing_skills=existing_skills,
            review_findings=review_findings,
            plan_info=plan_info,
            gate_res=gate_res,
            routing_res=routing_res,
            unrouted_reasons=unrouted_reasons,
            max_physical_paths=routing_ctx.max_physical_paths,
        )
        return planned_writes

    def handle_approval_gate(
        self,
        run: WorkflowRunRecord,
        planned_writes: list[PlannedWrite],
        init_approval_mode: str,
    ) -> bool:
        """Return ``True`` if the run paused awaiting manual approval, ``False`` to proceed to P04."""
        # Check Approval Gate (supports smart | always | auto). The mode is the one this
        # batch was started under — valve and all — not a second reading of the request.
        effective_mode = init_approval_mode

        should_pause, pause_reasons = self.ctx.needs_manual_approval(
            planned_writes,
            effective_mode,
            high_write_threshold=self.ctx.cfg.workflow.high_write_count_threshold,
            allow_auto_incidents=bool(self.ctx.cfg.workflow.smart_auto_approve_incidents),
            allow_auto_project_config=bool(self.ctx.cfg.workflow.smart_auto_approve_project_config),
        )
        if should_pause:
            p04 = self.ctx.get_node(run, "P04_WRITE_VERIFY")
            p04.status = NodeStatus.AWAITING_APPROVAL
            reason_text = "；".join(pause_reasons[:2])
            p04.summary = f"已暂停等待确认（{reason_text}）"
            run.status = RunStatus.AWAITING_APPROVAL
            self.ctx.db.save_workflow_run(run)
            self.ctx.db.append_audit_event(
                entity_type="workflow_run",
                entity_id=run.run_id,
                event_type="awaiting_approval",
                actor="orchestrator",
                summary=f"挂起等待人工审批：{reason_text}",
                payload={"reasons": pause_reasons, "planned_count": len(planned_writes)},
            )
            # Create structured 'ask' decision card & notify via Feishu CLI when enabled
            card_id = f"card-{run.run_id}"
            portal_url = f"http://{self.ctx.cfg.server.host}:{self.ctx.cfg.server.port}/runs"
            items_md = "\n".join(
                f"- [{('Skill' if w.target_kind == 'skill_improvement' else '规则' if w.target_kind == 'flywheel_rule' else '笔记')}] **{w.title}**：{w.summary}"
                for w in planned_writes[:6]
            )
            card_body = (
                f"批次 `{run.batch_date} #{run.batch_seq:02d}` 触发了重要变更确认：\n"
                f"- 触发原因：{reason_text}\n\n"
                f"{items_md}\n\n"
                f"请打开控制台确认放行或取消：{portal_url}"
            )
            self.ctx.db.save_decision_card(
                card_id=card_id,
                run_id=run.run_id,
                kind="ask",
                state="open",
                title=f"AI 飞轮待审批（{run.batch_date} #{run.batch_seq:02d}）",
                body_markdown=card_body,
                options=["同意并写入", "取消本次写入"],
            )
            self.ctx.db.record_card_delivery(
                delivery_id=f"del-{card_id}-portal",
                card_id=card_id,
                channel="portal",
                status="sent",
            )
            # The webhook channel is independent of Feishu: either, both or
            # neither may be enabled. The adapter checks its own config.
            self.ctx.delivery.notify_approval_needed(
                run=run,
                reasons=pause_reasons,
                planned_writes=planned_writes,
                portal_url=portal_url,
                title=f"AI 飞轮待审批（{run.batch_date} #{run.batch_seq:02d}）",
            )
            if self.ctx.cfg.delivery.feishu_cli.enabled:
                if self.ctx.feishu_channel is not None:
                    self.ctx.feishu_channel.first_send(
                        card_id=card_id, run=run, reasons=pause_reasons, portal_url=portal_url
                    )
                else:
                    fres = self.ctx.delivery.send_feishu_text_notice(
                        title=f"AI 飞轮待审批（{run.batch_date} #{run.batch_seq:02d}）",
                        markdown=card_body,
                        kind="ask",
                        idempotency_key=f"flywheel-ask-{run.run_id}",
                    )
                    if fres["status"] != "SKIPPED":
                        self.ctx.db.record_card_delivery(
                            delivery_id=f"del-{card_id}-feishu_cli",
                            card_id=card_id,
                            channel="feishu_cli",
                            status=fres["status"],
                            external_ref=fres.get("external_ref"),
                            last_error=fres.get("error"),
                        )
            self.ctx.emit_run("awaiting_approval", run)
            self.ctx.stop_heartbeat()
            return True

        if planned_writes:
            self.ctx.db.append_audit_event(
                entity_type="workflow_run",
                entity_id=run.run_id,
                event_type="auto_approved",
                actor="smart_gate",
                summary=f"智能审批自动放行 {len(planned_writes)} 项常规变更",
                payload={"approval_mode": effective_mode, "planned_count": len(planned_writes)},
            )

        return False
