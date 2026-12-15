"""Post-approval pipeline stages: P04 (Controlled Write & Verify), P05 (Settle), P06 (Report), and P07 (Deliver & Unlock).

P04 is the single controlled write stage allowed to write knowledge documents, rules,
Skills, mistake observations, and dissent records. P07 is the terminal stage that
releases the exclusive workflow lock.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from ai_flywheel.adapters.runners import normalize_rule_payload
from ai_flywheel.adapters.runners.contracts import (
    concrete_check_items,
    observation_promotion_missing_fields,
)
from ai_flywheel.core.activation import rule_content_version
from ai_flywheel.core.pipeline.constants import LANDING_FAILED_REASON
from ai_flywheel.core.pipeline.context import PipelineContext, StageTracker
from ai_flywheel.core.pipeline.git_commit import commit_p04_written_files
from ai_flywheel.core.pipeline.helpers import (
    extract_cited_knowledge_paths,
    governance_only_skip_receipt,
    left_out_item_receipt,
    link_rule_to_observation,
    route_knowledge_doc,
)
from ai_flywheel.core.pipeline.stage_pre_approval import (
    _accepts_keyword_argument,
    _facade_module,
)
from ai_flywheel.core.queue_service import (
    DISTILL_MODE_SKIPPED,
    HAND_DISTILLED_SKIP,
)
from ai_flywheel.models import (
    CreateRuleRequest,
    PlannedWrite,
    QueueStatus,
    RuleStatus,
    RunStatus,
    SessionStatus,
    WorkflowRunRecord,
    utc_now_iso,
)
from ai_flywheel.plugins.wiki_schema import (
    UPDATE_NO_NEW_CONTENT,
    WIKI_INDEX_SIDE_EFFECT_KIND,
    approved_registration_matches,
    approved_wiki_index_registration_matches,
)
from ai_flywheel.storage.db import normalize_root_cause_key

logger = logging.getLogger(__name__)


@dataclass
class P04Outcome:
    """Artifacts produced by P04 and consumed by P05, P06, and P07."""

    written_paths: list[str] = field(default_factory=list)
    created_rules: list[str] = field(default_factory=list)
    written_skills: list[str] = field(default_factory=list)


@dataclass
class P05Outcome:
    """Settlement outputs produced by P05 and summarized by P06."""

    settled_sessions: list[str]
    returned_sessions: list[str]
    skipped_sessions: list[str]
    core_card_info: dict[str, Any]
    dream_report: dict[str, Any] | None


@dataclass
class _P04WriteState:
    """Mutable accumulators threaded across P04 write sub-steps."""

    written_paths: list[str] = field(default_factory=list)
    written_index_paths: list[str] = field(default_factory=list)
    created_rules: list[str] = field(default_factory=list)
    written_skills: list[str] = field(default_factory=list)
    skipped_docs: list[dict[str, Any]] = field(default_factory=list)
    write_receipts: list[dict[str, Any]] = field(default_factory=list)
    governance_only_skipped: list[dict[str, Any]] = field(default_factory=list)
    taken_out_skipped: list[dict[str, Any]] = field(default_factory=list)
    merged_domain_pages: int = 0
    persisted_observations: list[dict[str, Any]] = field(default_factory=list)
    persisted_dissents: int = 0
    orphan_dissent_targets: list[str] = field(default_factory=list)
    green_minor_skipped: list[dict[str, Any]] = field(default_factory=list)
    mistakes_left_out: int = 0
    dissents_left_out: int = 0
    rule_evaluation_effects: list[dict[str, Any]] = field(default_factory=list)
    deferred_writes: list[Any] = field(default_factory=list)
    deferred_receipts: list[dict[str, Any]] = field(default_factory=list)
    deferred_rolled_back: bool = False


class PostApprovalStageRunner:
    """Typed collaborator executing P04–P07 over :class:`PipelineContext`."""

    def __init__(self, ctx: PipelineContext) -> None:
        self.ctx = ctx

    def commit_p04_writes(
        self,
        run: WorkflowRunRecord,
        written_docs: list[str],
        written_skills: list[str],
        *,
        approval_source: str,
    ) -> dict[str, Any]:
        """Commit the files P04 just wrote (opt-in) and leave the outcome in the audit trail.

        A Git problem never fails P04: the write already passed its gates, so the
        result is recorded (``committed`` / ``skipped`` / ``failed``) and the batch
        continues.
        """
        absolute_paths = [self.ctx.cfg.knowledge_root_path / rel for rel in written_docs]
        absolute_paths += [self.ctx.skill_writer.root / rel for rel in written_skills]
        try:
            result = commit_p04_written_files(
                absolute_paths,
                run_id=run.run_id,
                approval_source=approval_source,
                summary=f"P04 受控写入：笔记 {len(written_docs)} 篇、Skill {len(written_skills)} 个",
            )
        except Exception as exc:  # the audit trail must never break a verified write
            logger.warning("Run %s: P04 git commit raised", run.run_id, exc_info=True)
            result = {
                "status": "failed",
                "reason": "exception",
                "commits": [],
                "skipped_paths": [],
                "skipped_repos": [],
                "error": str(exc),
            }
        status = str(result.get("status") or "failed")
        if status == "committed":
            event_type = "p04_git_commit"
            summary = (
                f"P04 写入已本地提交（{len(result['commits'])} 个仓库，"
                f"{sum(len(c['files']) for c in result['commits'])} 个文件）"
            )
        elif status == "skipped":
            event_type = "p04_git_commit_skipped"
            summary = f"P04 未生成本地提交（{result.get('reason') or 'skipped'}）"
        else:
            event_type = "p04_git_commit_failed"
            summary = f"P04 本地提交失败：{result.get('error') or result.get('reason') or 'unknown'}"
        self.ctx.db.append_audit_event(
            entity_type="workflow_run",
            entity_id=run.run_id,
            event_type=event_type,
            actor="p04_write",
            summary=summary,
            payload=result,
        )
        return result

    def validate_p04_knowledge_scope(
        self,
        approved_items: list[PlannedWrite],
    ) -> list[str]:
        """Fail before any P04 side effect when the approved physical set is stale."""
        if not self.ctx.knowledge.wiki_gate.applicable:
            return []
        physical_paths: set[str] = set()
        for item in approved_items:
            if item.target_kind != "knowledge_doc":
                continue
            if not item.relative_path:
                raise ValueError(
                    f"知识文档写入项缺少 relative_path，无法落盘：{item.title}"
                )
            physical_paths.add(item.relative_path)
            physical_paths.update(
                str(effect["target_path"])
                for effect in item.side_effects
                if effect.get("kind") in {"practice_index_entry", WIKI_INDEX_SIDE_EFFECT_KIND}
                and effect.get("status") == "update"
                and effect.get("target_path")
            )
            registration = self.ctx.knowledge.wiki_gate.plan_practice_index_registration(
                item.relative_path,
                item.content_preview,
            )
            if registration is not None and registration.status == "update":
                if not approved_registration_matches(registration, item.side_effects):
                    raise ValueError(
                        "P04 practice-index side effect is outside the approved scope "
                        f"for '{item.title}'. Re-plan and approve the batch."
                    )
                physical_paths.add(registration.target_relative_path)
            wiki_index_reg = self.ctx.knowledge.wiki_gate.plan_wiki_index_registration(
                item.relative_path,
                item.content_preview,
            )
            if wiki_index_reg is not None and wiki_index_reg.status == "update":
                if not approved_wiki_index_registration_matches(wiki_index_reg, item.side_effects):
                    raise ValueError(
                        "P04 wiki-index side effect is outside the approved scope "
                        f"for '{item.title}'. Re-plan and approve the batch."
                    )
                physical_paths.add(wiki_index_reg.target_relative_path)
        limit = max(1, int(self.ctx.cfg.knowledge_sink.max_write_set))
        if len(physical_paths) > limit:
            raise ValueError(
                f"P04 approved physical write set has {len(physical_paths)} paths; "
                f"the configured maximum is {limit}."
            )
        return sorted(physical_paths)

    def settle_rule_evaluations(
        self,
        run: WorkflowRunRecord,
        p02_payload: dict[str, Any],
        taken_out_sessions: set[str],
    ) -> list[dict[str, Any]]:
        """Settle the precedent-rule verdicts P02 produced as candidates.

        P02 only ever wrote the verdicts into its node payload; P04 is the stage that may
        change a rule. A verdict counts only for a rule P02 actually offered, judged
        against a session of this batch that is still in it, **and against the version of
        the rule that session was shown** — which must still be the one in force. The
        verdict was reached on the checks the session was given, so it says nothing about
        a rule revised since: a verdict with no recorded version is reported as
        ``skipped_version_unknown``, one whose version is no longer current as
        ``skipped_version_mismatch``; each leaves the rule untouched and an audit event.

        Of the verdicts that count, one violation **with evidence** downgrades the rule
        through ``mark_rule_recurrence``. A violation whose ``evidence`` is empty is a
        claim, not a finding: it is reported as ``skipped_violation_without_evidence`` and
        audited, and otherwise ignored — it neither downgrades the rule nor keeps a pass
        with evidence, or a violation with evidence, from another session of the same batch
        from settling. Such a pass, from a session that is not the rule's own origin
        session, advances the natural pass count by one per batch and promotes an
        ``unverified_active`` rule to ``verified_active``. A rule that left the active set
        while the batch waited for approval is reported and left alone.
        """
        offered = {
            str(rule_id)
            for rule_id in (p02_payload.get("preflight_rule_ids") or [])
            if str(rule_id)
        }
        admitted = {str(key) for key in run.admitted_sessions}
        raw_rule_sessions = p02_payload.get("preflight_rule_sessions")
        if not isinstance(raw_rule_sessions, dict):
            # Legacy P02 payloads lack an authoritative snapshot of which session saw
            # which rule at P02 time: fail closed rather than reading later receipts.
            return []
        offered_sessions: dict[str, set[str]] = {
            str(rid): {str(sk) for sk in (skeys or []) if str(sk)}
            for rid, skeys in raw_rule_sessions.items()
            if str(rid)
        }
        offered |= set(offered_sessions.keys())
        recorded_versions: dict[str, dict[str, str]] = {}
        raw_versions = p02_payload.get("preflight_rule_versions")
        if isinstance(raw_versions, dict):
            for rid, sessions in raw_versions.items():
                if str(rid) and isinstance(sessions, dict):
                    recorded_versions[str(rid)] = {
                        str(sk): str(version) for sk, version in sessions.items() if str(sk)
                    }
        by_rule: dict[str, list[dict[str, Any]]] = {}
        parked_blind_violations: dict[str, list[dict[str, Any]]] = {}
        for entry in p02_payload.get("rule_evaluations") or []:
            if not isinstance(entry, dict):
                continue
            rule_id = str(entry.get("rule_id") or "")
            session_key = str(entry.get("session_key") or "")
            if not rule_id or session_key not in admitted or session_key in taken_out_sessions:
                continue
            if rule_id in offered and session_key in offered_sessions.get(rule_id, set()):
                by_rule.setdefault(rule_id, []).append(entry)
            elif (
                str(entry.get("verdict") or "") == "violated"
                and str(entry.get("evidence") or "").strip()
            ):
                # Blind-test recovery: a parked rule was intentionally withheld from preflight,
                # so it will not appear in `offered`, yet an evidenced P02 violation must
                # restore it immediately to `verified_active`.
                parked_candidate = self.ctx.db.get_rule(rule_id)
                if parked_candidate is not None and parked_candidate.status == RuleStatus.PARKED:
                    parked_blind_violations.setdefault(rule_id, []).append(entry)

        active_statuses = {RuleStatus.UNVERIFIED_ACTIVE, RuleStatus.VERIFIED_ACTIVE}
        settled_history_events = {"p02_review_pass", "signal_recurrence", "restored_from_parked"}
        effects: list[dict[str, Any]] = []
        for rule_id, entries in by_rule.items():
            rule = self.ctx.db.get_rule(rule_id)
            if rule is None:
                effects.append({"rule_id": rule_id, "action": "skipped_missing"})
                continue
            if any(
                isinstance(h, dict)
                and h.get("run_id") == run.run_id
                and h.get("event") in settled_history_events
                for h in (rule.revalidation_history or [])
            ):
                effects.append({"rule_id": rule_id, "action": "skipped_already_settled"})
                continue
            is_parked = rule.status == RuleStatus.PARKED
            if rule.status not in active_statuses and not is_parked:
                effects.append(
                    {"rule_id": rule_id, "action": "skipped_inactive", "status": rule.status.value}
                )
                continue

            current_version = rule_content_version(rule)
            judged: list[dict[str, Any]] = []
            version_unknown: list[dict[str, Any]] = []
            version_stale: list[dict[str, Any]] = []
            for entry in entries:
                recorded = recorded_versions.get(rule_id, {}).get(str(entry.get("session_key") or ""))
                if not recorded:
                    version_unknown.append(entry)
                elif recorded != current_version:
                    version_stale.append(entry)
                else:
                    judged.append(entry)
            if version_unknown:
                self.ctx.db.append_audit_event(
                    entity_type="rule",
                    entity_id=rule_id,
                    event_type="rule_p02_rule_version_unknown",
                    actor="p04_write",
                    summary=f"规则 {rule_id} 的审查判定没有会话所见版本的记录，保持原状态",
                    payload={
                        "run_id": run.run_id,
                        "session_keys": list(dict.fromkeys(str(e.get("session_key") or "") for e in version_unknown)),
                        "current_version": current_version,
                    },
                )
                effects.append({"rule_id": rule_id, "action": "skipped_version_unknown"})
            if version_stale:
                self.ctx.db.append_audit_event(
                    entity_type="rule",
                    entity_id=rule_id,
                    event_type="rule_p02_rule_version_mismatch",
                    actor="p04_write",
                    summary=f"规则 {rule_id} 在会话看到之后已被修订，旧版本的审查判定不改变现行规则",
                    payload={
                        "run_id": run.run_id,
                        "session_keys": list(dict.fromkeys(str(e.get("session_key") or "") for e in version_stale)),
                        "current_version": current_version,
                        "recorded_versions": {
                            str(e.get("session_key") or ""): recorded_versions.get(rule_id, {}).get(
                                str(e.get("session_key") or "")
                            )
                            for e in version_stale
                        },
                    },
                )
                effects.append({"rule_id": rule_id, "action": "skipped_version_mismatch"})
            if not judged:
                continue
            entries = judged

            violated = [e for e in entries if str(e.get("verdict") or "") == "violated"]
            evidenced = [e for e in violated if str(e.get("evidence") or "").strip()]
            unevidenced = [e for e in violated if not str(e.get("evidence") or "").strip()]
            if unevidenced:
                self.ctx.db.append_audit_event(
                    entity_type="rule",
                    entity_id=rule_id,
                    event_type="rule_p02_violation_without_evidence",
                    actor="p04_write",
                    summary=f"规则 {rule_id} 被判违反但未附会话证据，保持原状态",
                    payload={
                        "run_id": run.run_id,
                        "session_keys": [str(e.get("session_key") or "") for e in unevidenced],
                    },
                )
                effects.append({"rule_id": rule_id, "action": "skipped_violation_without_evidence"})
            if evidenced:
                first = evidenced[0]
                session_key = str(first.get("session_key") or "")
                evidence = str(first.get("evidence") or "")
                prev_status = rule.status.value
                if is_parked:
                    self.ctx.activation.restore_rule_from_parked(
                        rule_id,
                        reason=f"p02_review_violation: {evidence[:160]}",
                        actor="p04_write",
                        session_key=session_key,
                        run_id=run.run_id,
                    )
                    effects.append(
                        {
                            "rule_id": rule_id,
                            "action": "restored_from_parked",
                            "from": prev_status,
                            "to": RuleStatus.VERIFIED_ACTIVE.value,
                            "session_key": session_key,
                        }
                    )
                    continue
                updated_rule = self.ctx.activation.mark_rule_recurrence(
                    rule_id,
                    reason=f"p02_review_violation: {evidence[:160]}",
                    session_key=session_key,
                )
                if updated_rule is not None and updated_rule.revalidation_history:
                    updated_rule.revalidation_history[-1]["run_id"] = run.run_id
                    self.ctx.db.upsert_rule(updated_rule)
                self.ctx.db.append_audit_event(
                    entity_type="rule",
                    entity_id=rule_id,
                    event_type="rule_p02_review_violation",
                    actor="p04_write",
                    summary=f"规则 {rule_id} 在会话 {session_key} 的审查中被判定违反，降级为待修订",
                    payload={
                        "run_id": run.run_id,
                        "session_key": session_key,
                        "from": prev_status,
                        "to": RuleStatus.NEEDS_REVISION.value,
                    },
                )
                effects.append(
                    {
                        "rule_id": rule_id,
                        "action": "downgraded_on_violation",
                        "from": prev_status,
                        "to": RuleStatus.NEEDS_REVISION.value,
                        "session_key": session_key,
                    }
                )
                continue
            if is_parked:
                effects.append(
                    {"rule_id": rule_id, "action": "skipped_inactive", "status": rule.status.value}
                )
                continue
            passed = [
                e
                for e in entries
                if str(e.get("verdict") or "") == "passed"
                and str(e.get("evidence") or "").strip()
                and str(e.get("session_key") or "") != (rule.origin_session_key or "")
            ]
            if not passed:
                continue
            first = passed[0]
            session_key = str(first.get("session_key") or "")
            evidence = str(first.get("evidence") or "")
            prev_status = rule.status
            rule.natural_pass_count += 1
            if rule.status == RuleStatus.UNVERIFIED_ACTIVE:
                rule.status = RuleStatus.VERIFIED_ACTIVE
            rule.revalidation_history.append(
                {
                    "at": utc_now_iso(),
                    "event": "p02_review_pass",
                    "run_id": run.run_id,
                    "session_key": session_key,
                    "evidence": evidence[:200],
                    "from": prev_status.value,
                    "to": rule.status.value,
                }
            )
            self.ctx.db.upsert_rule(rule)
            self.ctx.db.append_audit_event(
                entity_type="rule",
                entity_id=rule_id,
                event_type="rule_p02_review_pass",
                actor="p04_write",
                summary=f"规则 {rule_id} 在会话 {session_key} 的审查中被判定遵守，自然通过次数 +1",
                payload={
                    "run_id": run.run_id,
                    "session_key": session_key,
                    "natural_pass_count": rule.natural_pass_count,
                    "from": prev_status.value,
                    "to": rule.status.value,
                },
            )
            effects.append(
                {
                    "rule_id": rule_id,
                    "action": "promoted" if prev_status != rule.status else "confirmed",
                    "from": prev_status.value,
                    "to": rule.status.value,
                    "session_key": session_key,
                }
            )
        for rule_id, entries in parked_blind_violations.items():
            if rule_id in by_rule:
                continue
            rule = self.ctx.db.get_rule(rule_id)
            if rule is None or rule.status != RuleStatus.PARKED:
                continue
            if any(
                isinstance(h, dict)
                and h.get("run_id") == run.run_id
                and h.get("event") in settled_history_events
                for h in (rule.revalidation_history or [])
            ):
                effects.append({"rule_id": rule_id, "action": "skipped_already_settled"})
                continue
            first = entries[0]
            session_key = str(first.get("session_key") or "")
            evidence = str(first.get("evidence") or "")
            self.ctx.activation.restore_rule_from_parked(
                rule_id,
                reason=f"p02_review_violation: {evidence[:160]}",
                actor="p04_write",
                session_key=session_key,
                run_id=run.run_id,
            )
            effects.append(
                {
                    "rule_id": rule_id,
                    "action": "restored_from_parked",
                    "from": RuleStatus.PARKED.value,
                    "to": RuleStatus.VERIFIED_ACTIVE.value,
                    "session_key": session_key,
                }
            )
        return effects

    # ---------------- P04: Controlled Write & Verify (decomposed sub-steps) ----------------

    def _filter_p04_approved_and_candidates(
        self,
        run: WorkflowRunRecord,
        state: _P04WriteState,
    ) -> tuple[
        list[PlannedWrite],
        dict[str, Any],
        list[dict[str, Any]],
        list[dict[str, Any]],
        set[str],
        list[str],
    ]:
        """Re-read hand-distilled declarations, filter P02 candidates, and verify approved write scope."""
        approved_items = [w for w in run.planned_writes if w.approved]
        p02_payload = self.ctx.get_node(run, "P02_REVIEW").payload
        if not isinstance(p02_payload, dict):
            p02_payload = {}
        mistake_candidates = [
            c for c in (p02_payload.get("candidate_mistakes") or []) if isinstance(c, dict)
        ]
        dissent_candidates = [
            c for c in (p02_payload.get("candidate_dissents") or []) if isinstance(c, dict)
        ]
        # Re-read declarations from the DB: a session may have been declared hand-distilled
        # while the batch waited for approval.
        hand_plan, taken_out_sessions = self.ctx.leave_out_hand_distilled(
            run,
            approved_items,
            actor="p04_write",
            documents_summary="篇已批准笔记所属会话在等待审批期间被声明手工沉淀，未写入",
            items_summary=(
                "项已批准计划所属会话在等待审批期间被声明 hand_distilled skip（完全跳过），"
                "或本批未准入任何会话，未写入"
            ),
        )
        approved_items = hand_plan.kept
        state.governance_only_skipped = list(hand_plan.documents_left_out)
        state.taken_out_skipped = list(hand_plan.items_left_out)

        def candidate_left_out(candidate: dict[str, Any]) -> bool:
            if not run.admitted_sessions:
                return True
            key = str(candidate.get("session_key") or "")
            if key:
                return key in taken_out_sessions
            return all(admitted in taken_out_sessions for admitted in run.admitted_sessions)

        state.mistakes_left_out = sum(1 for c in mistake_candidates if candidate_left_out(c))
        state.dissents_left_out = sum(1 for c in dissent_candidates if candidate_left_out(c))
        mistake_candidates = [c for c in mistake_candidates if not candidate_left_out(c)]
        dissent_candidates = [c for c in dissent_candidates if not candidate_left_out(c)]
        state.green_minor_skipped = [
            c for c in mistake_candidates if str(c.get("severity_grade") or "") == "green_minor"
        ]
        mistake_candidates = [
            c for c in mistake_candidates if str(c.get("severity_grade") or "") != "green_minor"
        ]
        state.write_receipts = [
            governance_only_skip_receipt(doc) for doc in state.governance_only_skipped
        ] + [left_out_item_receipt(item) for item in state.taken_out_skipped]
        if state.mistakes_left_out or state.dissents_left_out:
            self.ctx.db.append_audit_event(
                entity_type="workflow_run",
                entity_id=run.run_id,
                event_type="review_candidates_left_out",
                actor="p04_write",
                summary=(
                    f"{state.mistakes_left_out + state.dissents_left_out} 条审查候选"
                    f"（错题 {state.mistakes_left_out}、分歧 {state.dissents_left_out}）"
                    "所属会话已被声明 hand_distilled skip，未入池"
                ),
                payload={
                    "mistakes": state.mistakes_left_out,
                    "dissents": state.dissents_left_out,
                    "taken_out_session_keys": sorted(taken_out_sessions),
                    "admitted_session_keys": list(run.admitted_sessions),
                },
            )
        approved_physical_paths = self.validate_p04_knowledge_scope(approved_items)
        return (
            approved_items,
            p02_payload,
            mistake_candidates,
            dissent_candidates,
            taken_out_sessions,
            approved_physical_paths,
        )

    def _persist_p04_review_candidates(
        self,
        run: WorkflowRunRecord,
        state: _P04WriteState,
        *,
        p02_payload: dict[str, Any],
        mistake_candidates: list[dict[str, Any]],
        dissent_candidates: list[dict[str, Any]],
        taken_out_sessions: set[str],
    ) -> None:
        """Persist P02 mistake observations, dissent records, and precedent-rule evaluations."""
        self.ctx.ensure_lock(run)
        for candidate in mistake_candidates:
            self.ctx.ensure_lock(run)
            raw_truth = candidate.get("truth")
            raw_cause = candidate.get("thinking_root_cause")
            obs, _created = self.ctx.db.upsert_mistake_observation(
                root_cause_key=str(candidate.get("root_cause_key") or ""),
                title=str(candidate.get("title") or ""),
                severity_grade=str(candidate.get("severity_grade") or "yellow_caught"),
                phenomenon=str(candidate.get("phenomenon") or ""),
                truth=raw_truth.strip() if isinstance(raw_truth, str) else "",
                thinking_root_cause=raw_cause.strip() if isinstance(raw_cause, str) else "",
                caught_by=str(candidate.get("caught_by") or "self"),
                session_key=str(candidate.get("session_key") or ""),
            )
            state.persisted_observations.append(obs)
        for candidate in dissent_candidates:
            self.ctx.ensure_lock(run)
            target_type = str(candidate.get("target_type") or "rule")
            target_id = str(candidate.get("target_id") or "")
            if target_type == "rule" and self.ctx.db.get_rule(target_id) is None:
                # A dissent about a rule that does not exist would be an orphan `rule:*`
                # row nothing can ever resolve: it is reported, never persisted.
                state.orphan_dissent_targets.append(target_id)
                continue
            self.ctx.db.add_dissent_record(
                target_type=target_type,
                target_id=target_id,
                counter_claim=str(candidate.get("counter_claim") or ""),
                condition_scope=str(candidate.get("condition_scope") or ""),
                evidence_pointer=str(candidate.get("evidence_pointer") or ""),
                session_key=str(candidate.get("session_key") or ""),
            )
            state.persisted_dissents += 1
        if state.orphan_dissent_targets:
            self.ctx.db.append_audit_event(
                entity_type="workflow_run",
                entity_id=run.run_id,
                event_type="dissent_target_missing",
                actor="p04_write",
                summary=f"{len(state.orphan_dissent_targets)} 条分歧候选指向不存在的规则，未落库",
                payload={
                    "target_ids": state.orphan_dissent_targets,
                    "admitted_session_keys": list(run.admitted_sessions),
                },
            )
        if state.green_minor_skipped:
            self.ctx.db.append_audit_event(
                entity_type="workflow_run",
                entity_id=run.run_id,
                event_type="review_green_minor_skipped",
                actor="p04_write",
                summary=f"{len(state.green_minor_skipped)} 条 green_minor 审查候选未自动入池",
                payload={
                    "count": len(state.green_minor_skipped),
                    "root_cause_keys": [
                        str(c.get("root_cause_key") or "") for c in state.green_minor_skipped
                    ],
                },
            )
        state.rule_evaluation_effects = self.settle_rule_evaluations(
            run, p02_payload, taken_out_sessions
        )

    def _prepare_p04_batch_preflight(
        self, approved_items: list[PlannedWrite]
    ) -> tuple[bool, str]:
        """Decide whether to defer D2 postflight to batch end and capture the baseline if so."""
        planned_doc_count = sum(1 for item in approved_items if item.target_kind == "knowledge_doc")
        use_batch_postflight = bool(
            self.ctx.cfg.knowledge_sink.batch_postflight
            and self.ctx.knowledge.wiki_gate.applicable
            and planned_doc_count > 1
        )
        batch_d2_baseline = ""
        if use_batch_postflight:
            preflight = self.ctx.knowledge.wiki_gate.run_preflight()
            if preflight.get("status") == "captured":
                batch_d2_baseline = str(preflight.get("evidence") or "")
        return use_batch_postflight, batch_d2_baseline

    def _execute_p04_knowledge_write(
        self,
        run: WorkflowRunRecord,
        item: PlannedWrite,
        state: _P04WriteState,
        *,
        use_batch_postflight: bool,
    ) -> None:
        """Re-check route against live disk state and write one approved knowledge document."""
        if not item.relative_path:
            raise ValueError(f"知识文档写入项缺少 relative_path，无法落盘：{item.title}")
        rel_to_write = item.relative_path
        content_to_write = item.content_preview
        merge_write: dict[str, Any] = {}
        if self.ctx.knowledge.wiki_gate.applicable:
            # P03 already routed every knowledge document; this re-check only catches a plan
            # that went stale between P03 and P04 (saved before routing, or edited since).
            decision = route_knowledge_doc(
                self.ctx.knowledge,
                run,
                item,
                self.ctx.stored_sessions(item.source_session_keys),
                None,
                allow_renumber=False,
            )
            adapted = (
                self.ctx.knowledge.wiki_gate.normalize_planned_document(
                    rel_to_write,
                    item.title,
                    item.summary,
                    content_to_write,
                    source_sessions=item.source_session_keys,
                    route=decision,
                    action=item.action,
                )
                if decision.routed
                else None
            )
            if adapted is None:
                already_there = decision.reason_code == "update_no_new_content"
                state.skipped_docs.append(
                    {
                        "relative_path": item.relative_path,
                        "title": item.title,
                        "status": UPDATE_NO_NEW_CONTENT if already_there else "SKIPPED_UNROUTED_PROJECT",
                        "skipped": True,
                        "written": False,
                        "reason": decision.detail or LANDING_FAILED_REASON,
                        "reason_code": decision.reason_code or "landing_failed",
                    }
                )
                state.write_receipts.append(state.skipped_docs[-1])
                return
            rel_to_write, content_to_write = adapted
            if decision.incremental:
                merge_write = {"merge_increment": True}
        res = self.ctx.knowledge.write_document_verified(
            rel_to_write,
            content_to_write,
            action=item.action,
            sync_fts=False,  # the batch rebuilds the search index once, at the end
            sync_practice_index=self.ctx.knowledge.wiki_gate.applicable,
            approved_side_effects=item.side_effects,
            defer_postflight=state.deferred_writes if use_batch_postflight else None,
            **merge_write,
        )
        if res.get("skipped"):
            state.skipped_docs.append(
                {
                    "relative_path": item.relative_path,
                    "title": item.title,
                    "status": str(res.get("status") or "SKIPPED"),
                    "skipped": True,
                    "written": False,
                    "reason_code": "update_no_new_content",
                    "reason": str(res.get("reason") or ""),
                }
            )
            state.write_receipts.append(res)
            return
        if res.get("merge"):
            state.merged_domain_pages += 1
        state.written_paths.append(res["relative_path"])
        for receipt_key in ("practice_index", "wiki_index"):
            index_receipt = res.get(receipt_key) or {}
            if (
                index_receipt.get("status") == "update"
                and index_receipt.get("target_path")
                and index_receipt["target_path"] not in state.written_index_paths
            ):
                state.written_index_paths.append(str(index_receipt["target_path"]))
        state.write_receipts.append(res)
        if use_batch_postflight:
            state.deferred_receipts.append(res)

    def _execute_p04_rule_write(
        self,
        run: WorkflowRunRecord,
        item: PlannedWrite,
        state: _P04WriteState,
    ) -> None:
        """Validate linked observation and concrete checks, then register one flywheel rule."""
        normalized_payload = normalize_rule_payload(item)
        raw_obs_id = normalized_payload.pop("obs_id", None)
        raw_rc_key = normalized_payload.pop("root_cause_key", None)
        obs_id_str = str(raw_obs_id).strip() if raw_obs_id else ""
        rc_key_norm = normalize_root_cause_key(str(raw_rc_key or "")) if raw_rc_key else ""
        obs_by_id = self.ctx.db.get_mistake_observation(obs_id_str) if obs_id_str else None
        obs_by_key = (
            self.ctx.db.get_mistake_observation_by_root_cause_key(rc_key_norm) if rc_key_norm else None
        )
        if obs_id_str and obs_by_id is None:
            self.ctx.db.append_audit_event(
                entity_type="workflow_run",
                entity_id=run.run_id,
                event_type="p04_promotion_blocked_invalid_link",
                actor="p04_write",
                summary=f"P04 阻止规则注册：指定的观察 ID {obs_id_str} 不存在",
                payload={
                    "run_id": run.run_id,
                    "obs_id": obs_id_str,
                    "root_cause_key": rc_key_norm or None,
                    "title": item.title,
                    "reason": "obs_id_not_found",
                },
            )
            state.write_receipts.append(
                {
                    "title": item.title,
                    "written": False,
                    "reason_code": "observation_link_not_found",
                    "observation_id": obs_id_str,
                }
            )
            return
        if obs_by_id is not None and rc_key_norm:
            id_rc_norm = normalize_root_cause_key(str(obs_by_id.get("root_cause_key") or ""))
            if id_rc_norm != rc_key_norm or (
                obs_by_key is not None and obs_by_key.get("obs_id") != obs_by_id.get("obs_id")
            ):
                self.ctx.db.append_audit_event(
                    entity_type="workflow_run",
                    entity_id=run.run_id,
                    event_type="p04_promotion_blocked_link_mismatch",
                    actor="p04_write",
                    summary=f"P04 阻止规则注册：观察 ID {obs_id_str} 与根因键 {rc_key_norm} 指向不同观察",
                    payload={
                        "run_id": run.run_id,
                        "obs_id": obs_id_str,
                        "obs_root_cause_key": id_rc_norm,
                        "payload_root_cause_key": rc_key_norm,
                        "key_matched_obs_id": obs_by_key.get("obs_id") if obs_by_key else None,
                        "title": item.title,
                    },
                )
                state.write_receipts.append(
                    {
                        "title": item.title,
                        "written": False,
                        "reason_code": "observation_link_mismatch",
                        "observation_id": obs_id_str,
                        "root_cause_key": rc_key_norm,
                    }
                )
                return
        resolved_obs = obs_by_id or obs_by_key
        if resolved_obs is not None:
            obs_missing = observation_promotion_missing_fields(resolved_obs)
            if obs_missing:
                self.ctx.db.append_audit_event(
                    entity_type="mistake_observation",
                    entity_id=str(resolved_obs["obs_id"]),
                    event_type="p04_promotion_blocked_incomplete",
                    actor="p04_write",
                    summary=f"P04 阻止将不完整观察 {resolved_obs['obs_id']} 晋升为规则（缺少：{', '.join(obs_missing)}）",
                    payload={
                        "run_id": run.run_id,
                        "missing_fields": obs_missing,
                        "title": item.title,
                    },
                )
                state.write_receipts.append(
                    {
                        "title": item.title,
                        "written": False,
                        "reason_code": "observation_not_promotable",
                        "missing_fields": obs_missing,
                        "observation_id": str(resolved_obs["obs_id"]),
                    }
                )
                return
            if not concrete_check_items(normalized_payload.get("checklist")):
                normalized_payload["checklist"] = concrete_check_items(resolved_obs.get("truth"))
            if not concrete_check_items(normalized_payload.get("forbidden_routes")):
                normalized_payload["forbidden_routes"] = concrete_check_items(
                    resolved_obs.get("thinking_root_cause")
                )
            effective_rc_key = str(resolved_obs.get("root_cause_key") or "") or None
        else:
            if not concrete_check_items(normalized_payload.get("checklist")):
                self.ctx.db.append_audit_event(
                    entity_type="workflow_run",
                    entity_id=run.run_id,
                    event_type="p04_rule_blocked_missing_checks",
                    actor="p04_write",
                    summary=f"P04 阻止空检查项规则注册：{item.title}",
                    payload={
                        "run_id": run.run_id,
                        "title": item.title,
                        "raw_checklist": normalized_payload.get("checklist") or [],
                    },
                )
                state.write_receipts.append(
                    {
                        "title": item.title,
                        "written": False,
                        "reason_code": "rule_missing_concrete_checks",
                    }
                )
                return
            effective_rc_key = rc_key_norm or None
        req = CreateRuleRequest.model_validate(normalized_payload)
        rule = self.ctx.activation.register_rule(req, root_cause_key=effective_rc_key)
        promoted_obs = (
            link_rule_to_observation(self.ctx.db, rule.rule_id, resolved_obs["obs_id"], effective_rc_key)
            if resolved_obs is not None
            else None
        )
        state.created_rules.append(rule.rule_id)
        state.write_receipts.append(
            {
                "rule_id": rule.rule_id,
                "title": rule.title,
                "status": rule.status.value,
                **({"promoted_observation_id": promoted_obs} if promoted_obs else {}),
            }
        )

    def _execute_p04_skill_write(
        self,
        run: WorkflowRunRecord,
        item: PlannedWrite,
        state: _P04WriteState,
    ) -> None:
        """Write one approved Skill (append-only on update) and record its asset metadata."""
        if not self.ctx.cfg.safety_valves.skill_write_enabled:
            state.write_receipts.append({"skill": item.title, "status": "SKIPPED_BY_SAFETY_VALVE"})
            return
        sres = self.ctx.skill_writer.write_skill_verified(
            item.relative_path,
            item.content_preview,
            action=item.action,
            run_id=run.run_id,
            fallback_title=item.title,
        )
        state.written_skills.append(sres["relative_path"])
        state.write_receipts.append(sres)
        self.ctx.db.upsert_skill_asset(
            skill_name=sres["skill_name"],
            source_dir=str(self.ctx.skill_writer.root),
            description=item.summary or item.title,
            origin="flywheel_created" if sres["action"] == "create" else "flywheel_updated",
            sha256=sres["sha256"],
            last_run_id=run.run_id,
            backup_path=sres.get("backup_path"),
        )

    def _finalize_p04_batch_postflight(
        self,
        run: WorkflowRunRecord,
        state: _P04WriteState,
        *,
        use_batch_postflight: bool,
        batch_d2_baseline: str,
    ) -> None:
        """Run deferred batch D2 postflight, rolling back written paths cleanly if it fails."""
        if not (use_batch_postflight and state.deferred_writes):
            return
        self.ctx.ensure_lock(run)
        try:
            self.ctx.knowledge.finalize_batch_postflight(
                state.deferred_writes,
                baseline=batch_d2_baseline,
                sync_fts=False,
            )
        except Exception:
            state.deferred_rolled_back = True
            rolled_paths = {p for entry in state.deferred_writes for p in entry.postflight_paths}
            state.written_paths[:] = [p for p in state.written_paths if p not in rolled_paths]
            state.written_index_paths[:] = [
                p for p in state.written_index_paths if p not in rolled_paths
            ]
            state.deferred_writes.clear()
            raise
        for entry, receipt in zip(state.deferred_writes, state.deferred_receipts):
            receipt["wiki_gate"] = entry.gate_result.to_dict()
        state.deferred_writes.clear()

    def _rollback_p04_on_error(
        self,
        run: WorkflowRunRecord,
        state: _P04WriteState,
        exc: Exception,
    ) -> None:
        """Rollback any unfinalized deferred writes and record partial-write receipts before failing."""
        if state.deferred_writes and not state.deferred_rolled_back:
            self.ctx.knowledge.rollback_deferred_writes(state.deferred_writes, sync_fts=False)
            rolled_paths = {p for entry in state.deferred_writes for p in entry.postflight_paths}
            state.written_paths[:] = [p for p in state.written_paths if p not in rolled_paths]
            state.written_index_paths[:] = [
                p for p in state.written_index_paths if p not in rolled_paths
            ]
            state.deferred_writes.clear()
        self.ctx.record_partial_writes(
            run,
            state.write_receipts,
            [*state.written_paths, *state.written_index_paths],
            exc,
        )

    def _commit_p04_git_audit(
        self, run: WorkflowRunRecord, state: _P04WriteState
    ) -> dict[str, Any] | None:
        """Optionally commit exactly the files P04 wrote locally; never fails the batch."""
        changed_knowledge_paths = [*state.written_paths, *state.written_index_paths]
        if not (
            self.ctx.cfg.knowledge_sink.auto_git_commit
            and (changed_knowledge_paths or state.written_skills)
        ):
            return None
        return self.commit_p04_writes(
            run,
            changed_knowledge_paths,
            state.written_skills,
            approval_source=self.ctx.approval_source_for(run),
        )

    @staticmethod
    def _build_p04_summary(
        state: _P04WriteState, git_commit_result: dict[str, Any] | None
    ) -> tuple[str, int]:
        """Compose P04 node summary text and return ``(summary, no_new_content_skips)``."""
        git_note = ""
        if git_commit_result is not None:
            if git_commit_result.get("status") == "committed":
                git_note = (
                    f"；已本地 Git 提交 "
                    f"{sum(len(c['files']) for c in git_commit_result['commits'])} 个文件"
                )
            elif git_commit_result.get("status") == "failed":
                git_note = "；本地 Git 提交失败（已留审计）"
        no_new_content_skips = sum(
            1 for doc in state.skipped_docs if doc["status"] == UPDATE_NO_NEW_CONTENT
        )
        unrouted_skips = len(state.skipped_docs) - no_new_content_skips
        parts = [
            f"写入 {len(state.written_paths)} 篇笔记、注册 {len(state.created_rules)} 条规则、"
            f"更新/新建 {len(state.written_skills)} 个 Skill（全部校验通过）"
        ]
        if state.written_index_paths:
            parts.append(f"；同步 {len(state.written_index_paths)} 个项目笔记索引")
        if unrouted_skips:
            parts.append(f"；{unrouted_skips} 篇笔记因无法归属项目跳过")
        if state.merged_domain_pages:
            parts.append(f"；{state.merged_domain_pages} 篇领域页按增量无损合并，原有内容完整保留")
        if no_new_content_skips:
            parts.append(f"；{no_new_content_skips} 篇领域页增量已存在于页面，未重复写入")
        if state.governance_only_skipped:
            parts.append(f"；{len(state.governance_only_skipped)} 篇笔记因所属会话已手工沉淀，未重复写入")
        if state.taken_out_skipped:
            parts.append(
                f"；{len(state.taken_out_skipped)} 项计划因所属会话已被声明 hand_distilled skip（完全跳过）"
                "或本批未准入任何会话，未写入"
            )
        if state.mistakes_left_out or state.dissents_left_out:
            parts.append(
                f"；{state.mistakes_left_out + state.dissents_left_out} 条审查候选因所属会话已被声明完全跳过，未入池"
            )
        if state.persisted_observations:
            parts.append(f"；错题观察池入池 {len(state.persisted_observations)} 条")
        if state.green_minor_skipped:
            parts.append(f"；{len(state.green_minor_skipped)} 条 green_minor 候选未自动入池")
        if state.orphan_dissent_targets:
            parts.append(f"；{len(state.orphan_dissent_targets)} 条指向不存在规则的分歧候选未落库")
        if state.rule_evaluation_effects:
            parts.append(f"；规则回溯 {len(state.rule_evaluation_effects)} 条")
        if git_note:
            parts.append(git_note)
        return "".join(parts), no_new_content_skips

    def _finish_p04_node(
        self,
        run: WorkflowRunRecord,
        t0: float,
        state: _P04WriteState,
        *,
        approved_physical_paths: list[str],
        git_commit_result: dict[str, Any] | None,
    ) -> None:
        """Finalize P04 node record with summary, checks, artifacts, and payload."""
        summary, no_new_content_skips = self._build_p04_summary(state, git_commit_result)
        changed_knowledge_paths = [*state.written_paths, *state.written_index_paths]
        internal_checks: list[dict[str, Any]] = [
            {"name": "路径安全与白名单校验", "status": "PASS"},
            {
                "name": "落盘回读一致性校验",
                "status": "PASS",
                "detail": {"docs": len(state.written_paths), "skills": len(state.written_skills)},
            },
            {
                "name": "实战卡项目笔记索引原子登记",
                "status": "PASS",
                "detail": {
                    "indexes_updated": len(state.written_index_paths),
                    "registered_or_already_present": sum(
                        1
                        for receipt in state.write_receipts
                        if isinstance(receipt.get("practice_index"), dict)
                    ),
                },
            },
            {
                "name": "错题观察池与分歧记录写入（审批后）",
                "status": "PASS",
                "detail": {
                    "observations": len(state.persisted_observations),
                    "dissents": state.persisted_dissents,
                    "green_minor_skipped": len(state.green_minor_skipped),
                    "orphan_dissent_targets": len(state.orphan_dissent_targets),
                    "rule_evaluations": len(state.rule_evaluation_effects),
                },
            },
        ]
        if state.taken_out_skipped or state.mistakes_left_out or state.dissents_left_out:
            internal_checks.append(
                {
                    "name": "无送审会话或已声明完全跳过会话的写入排除",
                    "status": "PASS",
                    "detail": {
                        "items": len(state.taken_out_skipped),
                        "mistakes": state.mistakes_left_out,
                        "dissents": state.dissents_left_out,
                    },
                }
            )
        if state.merged_domain_pages or no_new_content_skips:
            internal_checks.append(
                {
                    "name": "项目领域页增量无损合并",
                    "status": "PASS",
                    "detail": {
                        "merged": state.merged_domain_pages,
                        "no_new_content": no_new_content_skips,
                    },
                }
            )
        if git_commit_result is not None:
            internal_checks.append(
                {
                    "name": "P04 写入后本地 Git 审计提交（可选）",
                    "status": "PASS" if git_commit_result.get("status") == "committed" else "WARN",
                    "detail": {
                        "status": git_commit_result.get("status"),
                        "reason": git_commit_result.get("reason"),
                        "commits": len(git_commit_result.get("commits") or []),
                    },
                }
            )
        self.ctx.finish_node(
            run,
            "P04_WRITE_VERIFY",
            t0,
            summary=summary,
            internal_checks=internal_checks,
            artifacts=changed_knowledge_paths + state.created_rules + state.written_skills,
            payload={
                "write_receipts": state.write_receipts,
                "approved_physical_paths": approved_physical_paths,
                "written_paths": state.written_paths,
                "written_practice_index_paths": state.written_index_paths,
                "skipped_unrouted_docs": state.skipped_docs,
                **(
                    {"governance_only_skipped_docs": state.governance_only_skipped}
                    if state.governance_only_skipped
                    else {}
                ),
                **({"items_left_out": state.taken_out_skipped} if state.taken_out_skipped else {}),
                **(
                    {
                        "review_candidates_left_out": {
                            "mistakes": state.mistakes_left_out,
                            "dissents": state.dissents_left_out,
                        }
                    }
                    if state.mistakes_left_out or state.dissents_left_out
                    else {}
                ),
                **({"merged_domain_pages": state.merged_domain_pages} if state.merged_domain_pages else {}),
                "persisted_observation_ids": [
                    str(o.get("obs_id")) for o in state.persisted_observations if o.get("obs_id")
                ],
                "persisted_dissent_count": state.persisted_dissents,
                **({"green_minor_skipped": len(state.green_minor_skipped)} if state.green_minor_skipped else {}),
                **(
                    {"orphan_dissent_targets": state.orphan_dissent_targets}
                    if state.orphan_dissent_targets
                    else {}
                ),
                **(
                    {"rule_evaluation_effects": state.rule_evaluation_effects}
                    if state.rule_evaluation_effects
                    else {}
                ),
                **({"git_commit": git_commit_result} if git_commit_result is not None else {}),
            },
        )

    def run_p04_write_verify(
        self,
        run: WorkflowRunRecord,
        tracker: StageTracker,
        *,
        simulate_fail_node: str | None,
    ) -> P04Outcome:
        state = _P04WriteState()
        t0 = self.ctx.enter_stage(
            run, tracker, "P04_WRITE_VERIFY", simulate_fail_node, "Simulated P04 write verification failure"
        )
        (
            approved_items,
            p02_payload,
            mistake_candidates,
            dissent_candidates,
            taken_out_sessions,
            approved_physical_paths,
        ) = self._filter_p04_approved_and_candidates(run, state)

        index_error: Exception | None = None
        try:
            self._persist_p04_review_candidates(
                run,
                state,
                p02_payload=p02_payload,
                mistake_candidates=mistake_candidates,
                dissent_candidates=dissent_candidates,
                taken_out_sessions=taken_out_sessions,
            )
            use_batch_postflight, batch_d2_baseline = self._prepare_p04_batch_preflight(approved_items)
            for item in approved_items:
                self.ctx.ensure_lock(run)  # synchronous checkpoint before each write
                late_plan, _ = self.ctx.leave_out_hand_distilled(
                    run,
                    [item],
                    actor="p04_write",
                    documents_summary="篇已批准笔记所属会话在写入前被声明手工沉淀，未写入",
                    items_summary=(
                        "项已批准计划所属会话在写入前被声明 hand_distilled skip（完全跳过），未写入"
                    ),
                    report_unknown_keys=False,
                )
                if not late_plan.kept:
                    if late_plan.items_left_out:
                        state.taken_out_skipped.extend(late_plan.items_left_out)
                        state.write_receipts.append(left_out_item_receipt(late_plan.items_left_out[0]))
                    else:
                        state.governance_only_skipped.extend(late_plan.documents_left_out)
                        state.write_receipts.append(
                            governance_only_skip_receipt(late_plan.documents_left_out[0])
                        )
                    continue
                if item.target_kind == "knowledge_doc":
                    self._execute_p04_knowledge_write(
                        run, item, state, use_batch_postflight=use_batch_postflight
                    )
                elif item.target_kind == "flywheel_rule":
                    self._execute_p04_rule_write(run, item, state)
                elif item.target_kind == "skill_improvement":
                    self._execute_p04_skill_write(run, item, state)
                else:
                    raise ValueError(f"未知的写入目标类型，无法执行写入：{item.target_kind}")
            self._finalize_p04_batch_postflight(
                run,
                state,
                use_batch_postflight=use_batch_postflight,
                batch_d2_baseline=batch_d2_baseline,
            )
        except Exception as exc:
            self._rollback_p04_on_error(run, state, exc)
            raise
        finally:
            if state.written_paths or state.written_index_paths:
                # One index rebuild for the whole batch, not one per document.
                try:
                    self.ctx.knowledge.sync_fts_index()
                except Exception as exc:  # noqa: BLE001
                    index_error = exc
        if index_error is not None:
            self.ctx.record_partial_writes(run, state.write_receipts, state.written_paths, index_error)
            raise index_error

        git_commit_result = self._commit_p04_git_audit(run, state)
        self._finish_p04_node(
            run,
            t0,
            state,
            approved_physical_paths=approved_physical_paths,
            git_commit_result=git_commit_result,
        )
        return P04Outcome(
            written_paths=state.written_paths,
            created_rules=state.created_rules,
            written_skills=state.written_skills,
        )

    # ---------------- P05: Settle ----------------

    def settled_session_text(self, run: WorkflowRunRecord, session_key: str) -> str:
        """The text a settled session is attributed against, read-only and truncated.

        The session profile carries its content or a transcript path; the queue items
        this run claimed carry the exact chunk the review read. Both are ordinary reads
        of what was already stored — nothing is written here.
        """
        parts: list[str] = []
        session = self.ctx.db.get_session(session_key)
        if session is not None:
            try:
                parts.append(self.ctx.sessions.load_session_text(session, max_chars=24000))
            except Exception:  # a bad transcript path must not stop the settlement
                logger.warning("Run %s: cannot read session text for %s", run.run_id, session_key, exc_info=True)
        for item in self.ctx.db.list_session_queue_items(session_key):
            if item.run_id != run.run_id:
                continue
            try:
                parts.append(self.ctx.queue.load_queue_item_text(item))
            except Exception:
                logger.warning(
                    "Run %s: cannot read queue item %s for %s",
                    run.run_id,
                    item.queue_id,
                    session_key,
                    exc_info=True,
                )
        return "\n\n".join(part for part in parts if part)[:48000]

    def attribute_passive_knowledge_citations(
        self,
        run: WorkflowRunRecord,
        settled_sessions: list[str],
        *,
        not_settled_as_processed: set[str],
    ) -> dict[str, Any]:
        """Credit the cards a settled session really cited, without an explicit outcome.

        Only a session settled as ``processed`` is attributed; one archived as not
        worthy was not settled as distilled. A path already reported through an
        explicit outcome is left alone — the explicit report is the stronger evidence
        and already moved the ledger. Each session is attributed at most once: the
        ``passive_knowledge_attributed`` audit event is the idempotency marker, so a
        second settlement of the same session cannot count the same cards again.

        This is ledger bookkeeping inside P05's settlement, not a knowledge write: no
        document, rule, Skill, observation or dissent is touched. A failed read is
        contained to its own session and never blocks the settlement.
        """
        attributed_sessions: list[str] = []
        cited_paths: list[str] = []
        explicit_skips = 0
        for session_key in settled_sessions:
            if session_key in not_settled_as_processed:
                continue
            try:
                already_attributed = any(
                    event.get("event_type") == "passive_knowledge_attributed"
                    for event in self.ctx.db.list_audit_events(
                        entity_type="session", entity_id=session_key, limit=200
                    )
                )
                if already_attributed:
                    continue
                surfaced = self.ctx.db.list_session_preflight_knowledge_pointers(session_key)
                if not surfaced:
                    continue
                text = self.settled_session_text(run, session_key)
                if not text:
                    continue
                explicit = self.ctx.db.list_session_explicit_knowledge_paths(session_key)
                cited = extract_cited_knowledge_paths(text, surfaced)
                matched = [path for path in cited if path not in explicit]
                explicit_skips += len(cited) - len(matched)
                if not matched:
                    continue
            except Exception:  # one unreadable session never fails the batch
                logger.warning(
                    "Run %s: passive attribution for %s failed",
                    run.run_id,
                    session_key,
                    exc_info=True,
                )
                continue
            try:
                at = utc_now_iso()
                self.ctx.db.record_knowledge_usage(matched, at, cited_paths=matched)
                self.ctx.db.append_audit_event(
                    entity_type="session",
                    entity_id=session_key,
                    event_type="passive_knowledge_attributed",
                    actor="p05_settle",
                    summary=f"P05 被动归因补记 {len(matched)} 张知识卡片引用（该会话未显式上报）",
                    payload={"run_id": run.run_id, "paths": matched},
                )
            except Exception:  # the settlement itself already happened
                logger.warning(
                    "Run %s: passive attribution write for %s failed",
                    run.run_id,
                    session_key,
                    exc_info=True,
                )
                continue
            attributed_sessions.append(session_key)
            cited_paths.extend(matched)
        unique_paths = list(dict.fromkeys(cited_paths))
        return {
            "passive_cited_cards": len(unique_paths),
            "passive_attributed_sessions": attributed_sessions,
            "passive_cited_paths": unique_paths,
            "passive_explicit_paths_skipped": explicit_skips,
        }

    def run_p05_settle(
        self,
        run: WorkflowRunRecord,
        tracker: StageTracker,
        *,
        created_rules: list[str],
        simulate_fail_node: str | None,
    ) -> P05Outcome:
        t0 = self.ctx.enter_stage(run, tracker, "P05_SETTLE", simulate_fail_node, "Simulated P05 failure")
        p02_node = self.ctx.get_node(run, "P02_REVIEW")
        p02_payload = p02_node.payload if isinstance(p02_node.payload, dict) else {}
        p02_findings = p02_payload.get("findings", []) or []
        not_worthy_keys = {
            str(f.get("session_key"))
            for f in p02_findings
            if isinstance(f, dict) and f.get("worthy") is False and f.get("session_key")
        }
        sent_keys = p02_payload.get("sent_session_keys")
        if isinstance(sent_keys, list) and sent_keys:
            reviewed_keys = {str(k) for k in sent_keys if k}
        else:
            reviewed_keys = set(run.admitted_sessions)
        taken_out_sessions = {
            key
            for key, mode in self.ctx.distill_modes(run.admitted_sessions).items()
            if mode == DISTILL_MODE_SKIPPED
        }
        settled_queue_ids: list[str] = []
        requeued_queue_ids: list[str] = []
        excluded_queue_ids: list[str] = []
        for qid in dict.fromkeys(self.ctx.claimed_queue_ids(run)):
            self.ctx.ensure_lock(run)  # synchronous checkpoint before each settlement
            item = self.ctx.db.get_queue_item(qid)
            if item is None or item.status is not QueueStatus.PROCESSING:
                continue
            if item.session_key in taken_out_sessions:
                self.ctx.db.update_queue_item_status(
                    qid,
                    QueueStatus.EXCLUDED,
                    run_id=run.run_id,
                    actor="p05_settle",
                    exclude_reason_code=HAND_DISTILLED_SKIP,
                    exclude_reason_detail=(
                        "hand-distilled by the client while the batch ran: nothing was distilled"
                    ),
                    reason_code=HAND_DISTILLED_SKIP,
                    summary="session taken out of distillation before this item was settled",
                )
                excluded_queue_ids.append(qid)
            elif item.session_key in reviewed_keys:
                self.ctx.db.update_queue_item_status(
                    qid,
                    QueueStatus.PROCESSED,
                    run_id=run.run_id,
                    actor="p05_settle",
                    reason_code="RUN_SETTLED",
                    summary="reviewed and settled by this run",
                )
                session = self.ctx.db.get_session(item.session_key)
                self.ctx.db.update_session_watermark(
                    item.session_key,
                    last_consumed_turn=max(
                        session.last_consumed_turn if session else 0,
                        item.consumed_to_turn,
                    ),
                    last_consumed_hash=item.content_hash
                    or (session.last_consumed_hash if session else ""),
                )
                settled_queue_ids.append(qid)
            else:
                self.ctx.db.update_queue_item_status(
                    qid,
                    QueueStatus.QUEUED,
                    run_id=None,
                    clear_run_id=True,
                    actor="p05_settle",
                    reason_code="UNREVIEWED_REQUEUED",
                    summary="not reviewed by this run; returned to the queue",
                )
                requeued_queue_ids.append(qid)
        self.ctx.publish_queue_update(
            "p05_settle", run.run_id, settled_queue_ids + requeued_queue_ids + excluded_queue_ids
        )
        settled_sessions: list[str] = []
        returned_sessions: list[str] = []
        deferred_sessions: list[str] = []
        skipped_sessions = [sk for sk in run.admitted_sessions if sk in taken_out_sessions]
        for sk in run.admitted_sessions:
            self.ctx.ensure_lock(run)  # synchronous checkpoint before each settlement
            if sk in taken_out_sessions:
                self.ctx.db.update_session_status(sk, SessionStatus.ARCHIVED)
                continue
            if sk not in reviewed_keys:
                self.ctx.db.update_session_status(sk, SessionStatus.PENDING)
                returned_sessions.append(sk)
                continue
            if self.ctx.db.list_session_queue_items(
                sk, statuses=[QueueStatus.QUEUED, QueueStatus.PROCESSING]
            ):
                self.ctx.db.update_session_status(sk, SessionStatus.PENDING)
                deferred_sessions.append(sk)
                continue
            if sk in not_worthy_keys:
                self.ctx.db.update_session_status(sk, SessionStatus.ARCHIVED)
            else:
                self.ctx.db.update_session_status(sk, SessionStatus.PROCESSED)
            settled_sessions.append(sk)
        try:
            passive = self.attribute_passive_knowledge_citations(
                run, settled_sessions, not_settled_as_processed=not_worthy_keys
            )
        except Exception:  # attribution must never block a settlement
            logger.warning("Run %s: passive attribution block failed", run.run_id, exc_info=True)
            passive = {
                "passive_cited_cards": 0,
                "passive_attributed_sessions": [],
                "passive_cited_paths": [],
                "passive_explicit_paths_skipped": 0,
            }
        settled_retros = self.ctx.db.resolve_retros_for_sessions(settled_sessions, run.run_id)
        dream_report: dict[str, Any] | None = None
        if run.phase in {"both", "weekly"}:
            dream_fn = _facade_module().run_dream_consolidation
            dream_kwargs: dict[str, Any] = {"run_id": run.run_id}
            if _accepts_keyword_argument(dream_fn, "knowledge_sink"):
                dream_kwargs["knowledge_sink"] = self.ctx.knowledge
            dream_report = dream_fn(self.ctx.cfg, self.ctx.db, **dream_kwargs)
        core_card_info = _facade_module().rebuild_core_card(self.ctx.cfg, self.ctx.db)
        dream_note = ""
        if dream_report:
            parked_n = len(dream_report.get("auto_parked_rules") or [])
            retired_n = len(dream_report.get("auto_retired_parked_rules") or [])
            park_tail = (
                f"、停放 {parked_n} 条、盲测停用 {retired_n} 条"
                if (parked_n or retired_n)
                else ""
            )
            dream_note = (
                f"，周五蒸馏自动休眠 {len(dream_report['auto_dormant_rules'])} 条零命中规则"
                f"{park_tail}、标记 {len(dream_report['expired_cards'])} 篇过期经验卡"
            )
        queue_settle_note = (
            f"，队列结算 {len(settled_queue_ids)} 条"
            + (f"、退回 {len(requeued_queue_ids)} 条" if requeued_queue_ids else "")
            + (f"、排除 {len(excluded_queue_ids)} 条（会话已声明完全跳过）" if excluded_queue_ids else "")
            if settled_queue_ids or requeued_queue_ids or excluded_queue_ids
            else ""
        )
        deferred_note = (
            f"、{len(deferred_sessions)} 个会话仍有未结算分片保持 pending"
            if deferred_sessions
            else ""
        )
        taken_out_note = (
            f"、{len(skipped_sessions)} 个会话已声明 hand_distilled skip（未沉淀，队列项标记 excluded）"
            if skipped_sessions
            else ""
        )
        passive_note = (
            f"，被动归因补记 {passive['passive_cited_cards']} 张知识卡片引用"
            if passive["passive_cited_cards"]
            else ""
        )
        if passive["passive_cited_cards"]:
            self.ctx.db.append_audit_event(
                entity_type="workflow_run",
                entity_id=run.run_id,
                event_type="passive_knowledge_attribution",
                actor="p05_settle",
                summary=(
                    f"{len(passive['passive_attributed_sessions'])} 个已结算会话被动归因 "
                    f"{passive['passive_cited_cards']} 张知识卡片引用"
                ),
                payload={
                    "sessions": passive["passive_attributed_sessions"],
                    "paths": passive["passive_cited_paths"],
                    "explicit_paths_skipped": passive["passive_explicit_paths_skipped"],
                },
            )
        if skipped_sessions:
            self.ctx.db.append_audit_event(
                entity_type="workflow_run",
                entity_id=run.run_id,
                event_type="hand_distilled_skip_settled",
                actor="p05_settle",
                summary=(
                    f"{len(skipped_sessions)} 个会话已声明 hand_distilled skip（完全跳过），"
                    f"未按沉淀结算；{len(excluded_queue_ids)} 条队列项标记 excluded"
                ),
                payload={
                    "session_keys": list(skipped_sessions),
                    "excluded_queue_ids": list(excluded_queue_ids),
                    "reason_code": HAND_DISTILLED_SKIP,
                },
            )
        self.ctx.finish_node(
            run,
            "P05_SETTLE",
            t0,
            summary=(
                f"幂等结算 {len(settled_sessions)} 个会话为 processed"
                + (
                    f"、{len(returned_sessions)} 个未审查会话退回 pending"
                    if returned_sessions
                    else ""
                )
                + deferred_note
                + taken_out_note
                + f"，关闭 {settled_retros} 条待复盘项"
                + f"，核心索引卡已刷新（{core_card_info['lines']} 行）{queue_settle_note}{passive_note}{dream_note}"
            ),
            internal_checks=[
                {"name": "会话队列幂等回写", "status": "PASS"},
                {
                    "name": "沉淀队列结算与水位线推进",
                    "status": "PASS",
                    "detail": {
                        "settled": len(settled_queue_ids),
                        "requeued": len(requeued_queue_ids),
                        **({"excluded": len(excluded_queue_ids)} if excluded_queue_ids else {}),
                    },
                },
                {"name": "待复盘项结算", "status": "PASS", "detail": {"resolved_retros": settled_retros}},
                {"name": "核心索引卡 FLYWHEEL-CORE.md 刷新", "status": "PASS", "detail": {"lines": core_card_info["lines"], "bytes": core_card_info["bytes"]}},
                {"name": "P05 保留独占锁至 P07 终态校验", "status": "PASS"},
            ],
            payload={
                "settled_sessions": settled_sessions,
                "returned_sessions": returned_sessions,
                "deferred_sessions": deferred_sessions,
                "settled_queue_ids": settled_queue_ids,
                "requeued_queue_ids": requeued_queue_ids,
                "excluded_queue_ids": excluded_queue_ids,
                "hand_distilled_skipped_sessions": skipped_sessions,
                "settled_retro_count": settled_retros,
                "created_rules": created_rules,
                "passive_cited_cards": passive["passive_cited_cards"],
                "passive_attributed_sessions": passive["passive_attributed_sessions"],
                "passive_cited_paths": passive["passive_cited_paths"],
                "passive_explicit_paths_skipped": passive["passive_explicit_paths_skipped"],
                "core_card": {"path": core_card_info["path"], "lines": core_card_info["lines"]},
                "dream": dream_report,
            },
        )

        return P05Outcome(
            settled_sessions=settled_sessions,
            returned_sessions=returned_sessions,
            skipped_sessions=skipped_sessions,
            core_card_info=core_card_info,
            dream_report=dream_report,
        )

    # ---------------- P06: Report & P07: Deliver ----------------

    def run_p06_report(
        self,
        run: WorkflowRunRecord,
        tracker: StageTracker,
        *,
        p04: P04Outcome,
        p05: P05Outcome,
        simulate_fail_node: str | None,
    ) -> None:
        written_paths = p04.written_paths
        created_rules = p04.created_rules
        written_skills = p04.written_skills
        settled_sessions = p05.settled_sessions
        returned_sessions = p05.returned_sessions
        skipped_sessions = p05.skipped_sessions
        core_card_info = p05.core_card_info
        dream_report = p05.dream_report
        t0 = self.ctx.enter_stage(run, tracker, "P06_REPORT", simulate_fail_node, "Simulated P06 failure")
        digest_lines = [
            f"## 沉淀总结（{run.run_id}）",
            "",
            f"- **处理对话数**：{len(settled_sessions)} 段"
            + (
                f"（{len(returned_sessions)} 段未审查，退回队列）"
                if returned_sessions
                else ""
            )
            + (
                f"（另 {len(skipped_sessions)} 段已声明 hand_distilled skip，未沉淀）"
                if skipped_sessions
                else ""
            ),
            f"- **沉淀笔记**：{', '.join(f'`{p}`' for p in written_paths) if written_paths else '无新增'}",
            f"- **新增避坑规则**：{', '.join(f'`{r}`' for r in created_rules) if created_rules else '无新增'}",
            f"- **新建 / 优化 Skill**：{', '.join(f'`{s}`' for s in written_skills) if written_skills else '无新增'}",
            f"- **核心索引卡**：已同步至 `data/FLYWHEEL-CORE.md`（{core_card_info['lines']} 行）",
        ]
        if dream_report:
            digest_lines.extend(
                [
                    "",
                    f"### 周五蒸馏与减法摘要（{dream_report['period_key']}）",
                    f"- **自动休眠零命中规则**：{len(dream_report['auto_dormant_rules'])} 条",
                    f"- **超期需复核经验卡**：{len(dream_report['expired_cards'])} 篇",
                    f"- **待收敛分歧/反例**：{dream_report['open_dissents_count']} 条",
                ]
            )
            for prop in dream_report.get("proposals", []):
                digest_lines.append(f"- {prop}")
        digest_lines.extend(["", "### 各环节结果"])
        for n in run.nodes:
            if n.node_id in {"P06_REPORT", "P07_DELIVER"}:
                continue
            digest_lines.append(f"- `{n.node_id}` {n.name}：**{n.status.value}** — {n.summary}")
        run.digest_markdown = "\n".join(digest_lines) + "\n"
        self.ctx.finish_node(
            run,
            "P06_REPORT",
            t0,
            summary="生成机器运行报告与批次摘要",
            internal_checks=[
                {"name": "8 节点结构化报告生成", "status": "PASS"},
                {"name": "批次报告摘要", "status": "PASS"},
            ],
        )

    def run_p07_deliver(
        self,
        run: WorkflowRunRecord,
        tracker: StageTracker,
        *,
        p04: P04Outcome,
        simulate_fail_node: str | None,
    ) -> WorkflowRunRecord:
        written_paths = p04.written_paths
        created_rules = p04.created_rules
        written_skills = p04.written_skills
        t0 = self.ctx.enter_stage(
            run, tracker, "P07_DELIVER", simulate_fail_node, "Simulated P07 delivery failure"
        )
        self.ctx.ensure_lock(run)  # synchronous checkpoint before external delivery
        delivery_res = self.ctx.delivery.deliver(run, written_paths)
        self.ctx.finish_node(
            run,
            "P07_DELIVER",
            t0,
            summary=(
                f"交付完成（Portal={delivery_res['local_portal']}, "
                f"Webhook={delivery_res['webhook']}），全部节点终态校验 PASS 并释放锁"
            ),
            internal_checks=[
                {"name": "P06 预报告完备性检查", "status": "PASS"},
                {"name": "多通道交付状态核验", "status": "PASS", "detail": delivery_res},
                {"name": "全节点终态校验与安全释锁", "status": "PASS"},
            ],
            payload=delivery_res,
        )

        applied = self.ctx.db.finish_run_terminal(
            run.run_id,
            status="PASS",
            card_state="done",
            result_summary=f"笔记 {len(written_paths)} 篇，规则 {len(created_rules)} 条，Skill {len(written_skills)} 个",
            source="orchestrator",
            audit_event=(
                "run_completed",
                f"批次完成：笔记 {len(written_paths)} 篇，规则 {len(created_rules)} 条，Skill {len(written_skills)} 个",
                {"docs": written_paths, "rules": created_rules, "skills": written_skills},
            ),
        )
        if not applied:
            # Already finalized (e.g. reaped mid-execution): stored state wins.
            stored = self.ctx.db.get_workflow_run(run.run_id)
            if stored is not None:
                return stored
        run.status = RunStatus.PASS
        run.finished_at = utc_now_iso()
        run.lock_released = True
        self.ctx.db.save_workflow_run(run)
        self.ctx.fs_store.write_receipt("runs", f"{run.run_id}-final", run.model_dump(mode="json"))
        self.ctx.emit_run("run_completed", run)
        return run
