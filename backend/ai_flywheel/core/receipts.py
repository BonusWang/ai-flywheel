from __future__ import annotations

import json
import logging
import uuid
from typing import Callable

from ai_flywheel.config import FlywheelConfig
from ai_flywheel.core.activation import ActivationEngine
from ai_flywheel.core.experience_feedback import project_experience
from ai_flywheel.core.policies import PolicyEngine
from ai_flywheel.core.retro_advisory import normalize_retro_summary
from ai_flywheel.core.time_utils import shanghai_today_ymd
from ai_flywheel.models import (
    CheckResult,
    OutcomeCheck,
    OutcomeOrigin,
    OutcomeRecord,
    OutcomeStatus,
    RecordOutcomeRequest,
    ReportSignalRequest,
    RetroItem,
    SignalKind,
    SubEvidenceItem,
    UserConfirmationStatus,
    VerificationKind,
    normalize_session_key,
    utc_now_iso,
)
from ai_flywheel.storage.db import FlywheelDB
from ai_flywheel.storage.db.knowledge_repo import normalize_knowledge_doc_path
from ai_flywheel.storage.fs_store import ImmutableFileStore, canonical_hash, redact_text


class OutcomeGateError(ValueError):
    """Raised when record_outcome fails submission-time hard gate validation."""


def _dedupe_ids(values: list[str]) -> list[str]:
    out: list[str] = []
    for raw in values:
        value = str(raw or "").strip()
        if value and value not in out:
            out.append(value)
    return out


def _all_checks(checks: list[OutcomeCheck], sub_evidence: list[SubEvidenceItem]) -> list[OutcomeCheck]:
    flat = list(checks)
    for sub in sub_evidence:
        flat.extend(sub.checks)
    return flat




def _normalized_knowledge_paths(raw_paths: list[str], knowledge_root) -> list[str]:
    out: list[str] = []
    for raw_path in raw_paths:
        path = normalize_knowledge_doc_path(raw_path, knowledge_root)
        if path and path not in out:
            out.append(path)
    return out


def _check_dump_without_empty_knowledge_paths(check: OutcomeCheck) -> dict:
    """Check payload for the delivery fingerprint, stable against the new empty default.

    Old deliveries were fingerprinted before ``knowledge_paths`` existed: dropping the field
    when it is empty keeps their fingerprint and same-version replay readable.
    """
    dumped = check.model_dump(mode="json")
    if dumped.get("experience") is None:
        dumped.pop("experience", None)
    if not dumped.get("knowledge_paths"):
        dumped.pop("knowledge_paths", None)
    return dumped


def _sub_evidence_dump_without_empty_knowledge_paths(req: RecordOutcomeRequest) -> list[dict]:
    out: list[dict] = []
    for item in req.sub_evidence:
        dumped = item.model_dump(mode="json")
        dumped["checks"] = [
            _check_dump_without_empty_knowledge_paths(check) for check in item.checks
        ]
        out.append(dumped)
    return out


def _attributed_knowledge_paths(
    req: RecordOutcomeRequest,
    used_knowledge_paths: list[str],
    knowledge_root,
) -> list[str]:
    """Paths a natural, real PASS check with evidence explicitly links and the task used.

    A check that names no path attributes nothing; an unlinked real PASS no longer renews
    every used card. Main checks and sub-evidence checks are read alike.
    """
    used = set(used_knowledge_paths)
    out: list[str] = []
    for check in _all_checks(req.checks, req.sub_evidence):
        if check.kind != VerificationKind.REAL or check.result != CheckResult.PASS:
            continue
        if not any(str(item).strip() for item in check.evidence):
            continue
        for raw_path in check.knowledge_paths:
            path = normalize_knowledge_doc_path(raw_path, knowledge_root)
            if path and path in used and path not in out:
                out.append(path)
    return out


def is_delivery_request(req: RecordOutcomeRequest) -> bool:
    """True when any opt-in delivery field is present (legacy calls stay untouched)."""
    return bool(
        req.delivery_id
        or req.delivery_version
        or req.preflight_receipt_ids
        or req.sub_evidence
        or req.open_items
        or req.user_confirmation_status != UserConfirmationStatus.UNKNOWN
    )


class ReceiptService:
    """Enforces outcome submission hard gates, immutable receipts, and anomaly retro queueing."""

    def __init__(
        self,
        db: FlywheelDB,
        fs_store: ImmutableFileStore,
        policies: PolicyEngine,
        activation: ActivationEngine,
        *,
        cfg: FlywheelConfig | None = None,
    ) -> None:
        self.db = db
        self.fs_store = fs_store
        self.policies = policies
        self.activation = activation
        # The knowledge root turns an absolute card path an agent reports into the
        # relative POSIX key the ledger is written and read under.
        self.cfg = cfg
        self._state_change_hook: Callable[[], None] | None = None

    def set_state_change_hook(self, hook: Callable[[], None] | None) -> None:
        """Register the callback that re-derives whatever mirrors the store.

        An outcome or a signal changes rules, dissents and freshness; the
        derived core card is a projection of those, so it is refreshed with them.
        """
        self._state_change_hook = hook

    def _notify_state_change(self) -> None:
        hook = self._state_change_hook
        if hook is None:
            return
        try:
            hook()
        except Exception:
            # A failed refresh must never lose the outcome that caused it.
            logging.getLogger("ai_flywheel.receipts").exception("state change hook failed")

    def validate_outcome_request(self, req: RecordOutcomeRequest) -> None:
        hard_gates = self.policies.get_hard_gates()
        gates = hard_gates.get("outcome_gate", {})
        if not isinstance(gates, dict):
            gates = {}
        # The one configurable switch, and only while the top-level gate is on. The two
        # invariants below are not switches: no configuration turns them off.
        require_rule_evidence = bool(hard_gates.get("enabled", True)) and bool(
            gates.get("require_evidence_for_applied_rules", True)
        )

        delivery_mode = is_delivery_request(req)
        if any(c.experience for c in _all_checks(req.checks, req.sub_evidence)):
            delivery_mode = True
        if delivery_mode and (not req.delivery_id or not req.delivery_version):
            raise OutcomeGateError(
                "Delivery evidence fields require both delivery_id and delivery_version."
            )

        # 1. Submission-time hard gate for applied_rule_ids
        if require_rule_evidence and req.applied_rule_ids:
            checks_by_rule = {c.rule_id: c for c in req.checks if c.rule_id}
            for rid in req.applied_rule_ids:
                chk = checks_by_rule.get(rid)
                if chk is None:
                    raise OutcomeGateError(
                        f"applied_rule_ids contains '{rid}', but no matching check carries rule_id='{rid}'. "
                        "If no rule was exercised, pass applied_rule_ids=[]."
                    )
                if chk.result not in {CheckResult.PASS, CheckResult.FAIL}:
                    raise OutcomeGateError(
                        f"Check for rule '{rid}' must have result 'pass' or 'fail', got '{chk.result.value}'."
                    )
                if not any(item.strip() for item in chk.evidence):
                    raise OutcomeGateError(
                        f"Check for rule '{rid}' requires non-empty evidence."
                    )

        # 2. Fixed invariant: cannot claim `real` verification without evidence
        every_check = _all_checks(req.checks, req.sub_evidence)
        for chk in every_check:
            if chk.kind == VerificationKind.REAL and chk.result == CheckResult.PASS and not any(item.strip() for item in chk.evidence):
                raise OutcomeGateError(
                    f"Check '{chk.name}' claims real verification pass without evidence."
                )

        # 3. Fixed invariant: overall status == success requires all required checks to pass
        if req.status == OutcomeStatus.SUCCESS:
            required_checks = [c for c in req.checks if c.required]
            for chk in required_checks:
                if chk.result != CheckResult.PASS:
                    raise OutcomeGateError(
                        f"Cannot mark outcome 'success' when required check '{chk.name}' is '{chk.result.value}'. "
                        "Use 'partial', 'failed', or 'unverified'."
                    )

        # 3b. Knowledge attribution binding: a check may only name a knowledge card the
        #     outcome itself records as used; a path outside used_knowledge_paths is a
        #     mis-bound attribution, never silently dropped.
        used_knowledge_paths = _normalized_knowledge_paths(
            req.used_knowledge_paths,
            self.cfg.knowledge_root_path if self.cfg is not None else None,
        )
        used_set = set(used_knowledge_paths)
        for chk in every_check:
            for raw_path in chk.knowledge_paths:
                if not str(raw_path or "").strip():
                    continue
                path = normalize_knowledge_doc_path(
                    raw_path,
                    self.cfg.knowledge_root_path if self.cfg is not None else None,
                )
                if not path:
                    raise OutcomeGateError(
                        f"Check '{chk.name}' links an invalid knowledge path '{str(raw_path)[:120]}'."
                    )
                if path not in used_set:
                    raise OutcomeGateError(
                        f"Check '{chk.name}' links knowledge path '{path}' that is not in "
                        "used_knowledge_paths; refusing mis-bound knowledge attribution."
                    )

        if not delivery_mode:
            return

        # 4. Delivery binding: every referenced preflight receipt must exist and belong
        #    to the same normalized main-task session; a receipt from another session
        #    is a mis-bound reference, never silently ignored.
        session_key = normalize_session_key(req.client, req.session_key, req.session_id)
        if session_key.endswith(":adhoc") or not session_key.partition(":")[2].strip():
            raise OutcomeGateError("Delivery requires an identified main session.")
        if req.session_id and normalize_session_key(req.client, "", req.session_id) != session_key:
            raise OutcomeGateError("Conflicting session_key and session_id for delivery.")
        if req.client != "generic" and session_key.partition(":")[0] != req.client:
            raise OutcomeGateError("Conflicting client and main session.")
        receipt_ids = _dedupe_ids([*req.preflight_receipt_ids, req.preflight_receipt_id or ""])
        if not receipt_ids:
            raise OutcomeGateError("Delivery requires a preflight receipt from the main session.")
        for receipt_id in receipt_ids:
            binding = self.db.get_preflight_receipt_binding(receipt_id)
            if binding is None:
                raise OutcomeGateError(
                    f"Preflight receipt '{receipt_id}' does not exist; cannot bind it to delivery '{req.delivery_id}'."
                )
            receipt_session = normalize_session_key(
                binding["client"], "", binding["session_id"]
            )
            if not binding["session_id"].strip():
                raise OutcomeGateError(
                    f"Preflight receipt '{receipt_id}' is not bound to a session; refusing mis-bound delivery evidence."
                )
            if receipt_session != session_key:
                raise OutcomeGateError(
                    f"Preflight receipt '{receipt_id}' belongs to session '{receipt_session}', "
                    f"not main-task session '{session_key}'; refusing mis-bound delivery evidence."
                )

        for sub in req.sub_evidence:
            if not (sub.subtask_id.strip() or sub.session_key.strip()):
                raise OutcomeGateError("Sub-evidence requires a subtask_id or session_key.")
            if not (any(item.strip() for item in sub.evidence) or sub.checks):
                raise OutcomeGateError(
                    f"Sub-evidence '{sub.subtask_id or sub.session_key or 'unnamed'}' carries neither evidence nor checks."
                )

        # 5. A delivery can only be accepted overall with evidence and no unresolved items.
        if req.status == OutcomeStatus.SUCCESS:
            if req.open_items:
                raise OutcomeGateError(
                    f"Cannot mark delivery '{req.delivery_id}' version '{req.delivery_version}' "
                    f"'success' while open_items remain: {', '.join(req.open_items[:5])}."
                )
            if req.user_confirmation_status in {
                UserConfirmationStatus.PENDING,
                UserConfirmationStatus.REJECTED,
            }:
                raise OutcomeGateError(
                    f"Cannot mark delivery 'success' while user_confirmation_status is "
                    f"'{req.user_confirmation_status.value}'."
                )
            required_checks = [c for c in req.checks if c.required]
            if not required_checks:
                raise OutcomeGateError(
                    "Cannot mark delivery 'success' without at least one required check carrying evidence."
                )
            for chk in required_checks:
                if chk.kind == VerificationKind.UNKNOWN or not any(item.strip() for item in chk.evidence):
                    raise OutcomeGateError(
                        f"Check '{chk.name}' claims pass without evidence; delivery success requires evidence."
                    )
            for sub in req.sub_evidence:
                for chk in sub.checks:
                    if chk.required and chk.result != CheckResult.PASS:
                        raise OutcomeGateError(
                            f"Cannot mark delivery 'success' when sub-evidence check '{chk.name}' is '{chk.result.value}'."
                        )
                    if chk.required and (chk.kind == VerificationKind.UNKNOWN or not any(item.strip() for item in chk.evidence)):
                        raise OutcomeGateError(
                            f"Sub-evidence check '{chk.name}' claims pass without evidence; delivery success requires evidence."
                        )

    def record_outcome(self, req: RecordOutcomeRequest) -> OutcomeRecord:
        if req.delivery_id:
            req = req.model_copy(update={"applied_rule_ids": _dedupe_ids(req.applied_rule_ids)})
        self.validate_outcome_request(req)
        if req.delivery_id:
            with self.db.outcome_transaction():
                record = self._persist_outcome(req)
        else:
            record = self._persist_outcome(req)
        if not record.duplicate:
            self._notify_state_change()
        return record

    def _persist_outcome(self, req: RecordOutcomeRequest) -> OutcomeRecord:
        delivery_mode = bool(req.delivery_id and req.delivery_version)
        delivery_id = req.delivery_id.strip()
        delivery_version = req.delivery_version.strip()
        session_key = normalize_session_key(req.client, req.session_key, req.session_id)
        outcome_id = f"out-{uuid.uuid4().hex[:12]}"
        knowledge_root = self.cfg.knowledge_root_path if self.cfg is not None else None
        used_knowledge_paths = _normalized_knowledge_paths(req.used_knowledge_paths, knowledge_root)
        used_skills = _dedupe_ids(req.used_skills)
        rule_attributions = [
            {
                str(k).strip(): redact_text(str(v).strip())
                for k, v in entry.items()
                if str(k).strip()
            }
            for entry in (req.rule_attributions or [])
            if isinstance(entry, dict) and entry
        ]
        preflight_receipt_ids = _dedupe_ids(
            [*req.preflight_receipt_ids, req.preflight_receipt_id or ""]
        )
        open_items = [redact_text(str(item).strip()) for item in req.open_items if str(item or "").strip()]
        overall_accepted = req.status == OutcomeStatus.SUCCESS
        delivery_meta = {
            "delivery_id": delivery_id,
            "delivery_version": delivery_version,
            "session_key": session_key,
            "status": req.status.value,
            "preflight_receipt_ids": preflight_receipt_ids,
            "sub_evidence": [item.model_dump(mode="json") for item in req.sub_evidence],
            "open_items": open_items,
            "user_confirmation_status": req.user_confirmation_status.value,
            "overall_accepted": overall_accepted,
        }
        first_acceptance = False
        if delivery_mode:
            fingerprint = canonical_hash({
                **{
                    **delivery_meta,
                    "sub_evidence": _sub_evidence_dump_without_empty_knowledge_paths(req),
                },
                "origin": req.origin.value,
                "summary": redact_text(req.summary),
                "checks": [_check_dump_without_empty_knowledge_paths(c) for c in req.checks],
                "applied_rule_ids": req.applied_rule_ids,
                "used_knowledge_paths": used_knowledge_paths,
                "used_skills": used_skills,
                "artifacts": req.artifacts,
                "rule_attributions": rule_attributions,
            })
            history = self.db.delivery_history(delivery_id)
            for version in history:
                if version["session_key"] != session_key or version["origin"] != req.origin.value:
                    raise OutcomeGateError("Delivery already belongs to a different session or origin.")
                if version["delivery_version"] != delivery_version:
                    continue
                if version["fingerprint"] != fingerprint:
                    raise OutcomeGateError(
                        "Delivery version was already recorded with different evidence. Submit a new delivery_version."
                    )
                existing = self.db.get_outcome(version["outcome_id"])
                if existing is None:
                    raise OutcomeGateError("Recorded delivery has no corresponding outcome.")
                return existing.model_copy(update={"duplicate": True, "first_acceptance": False})
            first_acceptance = overall_accepted and not any(
                v["status"] != "unverified" and v["user_confirmation_status"] != "pending"
                for v in history
            )

        pointers: set[str] = set()
        if delivery_mode or used_knowledge_paths:
            for receipt_id in preflight_receipt_ids:
                pointers.update(self.db.get_preflight_knowledge_pointers(receipt_id))
        attributed = set(_attributed_knowledge_paths(req, used_knowledge_paths, knowledge_root))
        if attributed:
            freshness = self.db.get_knowledge_freshness_map(sorted(attributed))
            attributed = {
                path for path in attributed
                if freshness.get(path, {}).get("freshness_state") not in {"archived", "superseded"}
            }
        if delivery_mode:
            try:
                delivery_meta["experience"] = project_experience(
                    _all_checks(req.checks, req.sub_evidence), pointers,
                    used_knowledge_paths, attributed, knowledge_root,
                )
            except ValueError as exc:
                raise OutcomeGateError(str(exc)) from exc
            cards = delivery_meta["experience"]["cards"]
            for check in _all_checks(req.checks, req.sub_evidence):
                if check.experience:
                    path = normalize_knowledge_doc_path(check.experience.path, knowledge_root)
                    if not cards.get(path, {}).get("effective"):
                        attributed.discard(path)
        payload = {
            "outcome_id": outcome_id,
            "session_key": session_key,
            "client": req.client,
            "session_id": req.session_id,
            "turn_id": req.turn_id,
            "preflight_receipt_id": req.preflight_receipt_id,
            "preflight_receipt_ids": preflight_receipt_ids,
            "origin": req.origin.value,
            "status": req.status.value,
            "summary": redact_text(req.summary),
            "checks": [c.model_dump(mode="json") for c in req.checks],
            "applied_rule_ids": req.applied_rule_ids,
            "used_skills": used_skills,
            "artifacts": req.artifacts,
            "used_knowledge_paths": used_knowledge_paths,
            "rule_attributions": rule_attributions,
            "delivery_id": delivery_id,
            "delivery_version": delivery_version,
            "sub_evidence": [s.model_dump(mode="json") for s in req.sub_evidence],
            "open_items": open_items,
            "user_confirmation_status": req.user_confirmation_status.value,
            "overall_accepted": overall_accepted,
            "first_acceptance": first_acceptance,
            "created_at": utc_now_iso(),
        }
        if delivery_mode:
            receipt_hash = canonical_hash(payload)
        else:
            _, receipt_hash = self.fs_store.write_receipt("outcomes", outcome_id, payload)

        record = OutcomeRecord(
            outcome_id=outcome_id,
            receipt_hash=receipt_hash,
            session_key=session_key,
            client=req.client,
            preflight_receipt_id=req.preflight_receipt_id,
            origin=req.origin,
            status=req.status,
            summary=redact_text(req.summary),
            checks=req.checks,
            applied_rule_ids=req.applied_rule_ids,
            used_skills=used_skills,
            artifacts=req.artifacts,
            used_knowledge_paths=used_knowledge_paths,
            rule_attributions=rule_attributions,
            delivery_id=delivery_id,
            delivery_version=delivery_version,
            preflight_receipt_ids=preflight_receipt_ids,
            sub_evidence=req.sub_evidence,
            open_items=open_items,
            user_confirmation_status=req.user_confirmation_status,
            overall_accepted=overall_accepted,
            first_acceptance=first_acceptance,
            duplicate=False,
            created_at=payload["created_at"],
        )
        effects = self.activation.revalidate_from_outcome(record)
        record.revalidation_effects = effects
        self.db.save_outcome(record)

        # v3: Attribute Skill invocation & pass/fail outcomes (anti-Skill-theater).
        # Only explicit `failed` outcomes increment `fail_count`; `partial` / `unverified`
        # still record the invocation without penalizing failure counters.
        if used_skills:
            self.db.record_skill_usage(
                used_skills,
                status=req.status.value,
                at=payload["created_at"],
            )

        # D6 (2026-11-23): helped_count for cards the agent re-read and used.
        # cited_count only when the card also appeared in this task's preflight
        # receipt, so a citation without prior surfacing is still distinguishable.
        if used_knowledge_paths:
            cited_paths = [p for p in used_knowledge_paths if p in pointers]
            self.db.record_knowledge_usage(
                used_knowledge_paths,
                payload["created_at"],
                cited_paths=cited_paths,
            )
            if req.origin == OutcomeOrigin.NATURAL and attributed:
                self.db.refresh_knowledge_freshness(sorted(attributed), shanghai_today_ymd())

        # Any failed rule check also enqueues a retro item AND records traceable counter-evidence dissent
        # `revalidate_from_outcome` already counted the recurrence for the rules it downgraded: counting it
        # a second time here would make one failed check look like two.
        revalidated_rules = {
            str(effect.get("rule_id"))
            for effect in effects
            if effect.get("action") in {"downgraded_on_recurrence", "restored_from_parked"}
        }
        for chk in _all_checks(req.checks, req.sub_evidence):
            if chk.result == CheckResult.FAIL and chk.rule_id:
                claim_text = redact_text(
                    chk.note or req.summary or f"验证项 {chk.name} 未通过"
                )
                self.db.add_dissent_record(
                    target_type="rule",
                    target_id=chk.rule_id,
                    counter_claim=claim_text,
                    condition_scope=f"check={chk.name}",
                    evidence_pointer=outcome_id,
                    session_key=session_key,
                )
                self.report_signal(
                    ReportSignalRequest(
                        session_key=session_key,
                        client=req.client,
                        session_id=req.session_id,
                        turn_id=req.turn_id,
                        kind=SignalKind.RULE_RECURRENCE,
                        severity="high",
                        summary=f"Rule {chk.rule_id} failed verification in check '{chk.name}': {chk.note or req.summary}",
                        rule_id=chk.rule_id,
                        detail={"outcome_id": outcome_id, "evidence": chk.evidence},
                    ),
                    skip_rule_mutation=chk.rule_id in revalidated_rules,
                    _notify=False,
                )
        if delivery_mode:
            self.db.record_delivery_version(delivery_id, {
                **delivery_meta,
                "outcome_id": outcome_id,
                "origin": req.origin.value,
                "fingerprint": fingerprint,
                "first_acceptance": first_acceptance,
            })
            # Publish the immutable envelope only after all database writes succeed.
            # A failed file write or read-back still aborts the enclosing transaction.
            path, _ = self.fs_store.write_receipt("outcomes", outcome_id, payload)
            saved = json.loads(path.read_text(encoding="utf-8"))
            if saved["receipt_hash"] != receipt_hash or canonical_hash(saved["payload"]) != receipt_hash:
                raise OSError("Delivery receipt read-back failed.")
        return record

    def report_signal(
        self,
        req: ReportSignalRequest,
        *,
        skip_rule_mutation: bool = False,
        _notify: bool = True,
    ) -> tuple[RetroItem, bool]:
        """Enqueue a retro item for a signal.

        ``skip_rule_mutation`` still enqueues the item but leaves the rule's counters alone:
        the caller already counted the recurrence (one failed check, one recurrence).
        """
        session_key = req.session_key or (f"{req.client}:{req.session_id}" if req.session_id else f"{req.client}:adhoc")
        dedupe_key = canonical_hash(
            {
                "session_key": session_key,
                "turn_id": req.turn_id,
                "kind": req.kind.value,
                "tool_name": req.tool_name,
                "rule_id": req.rule_id,
                "summary": normalize_retro_summary(req.summary)[:120],
            }
        )[:24]
        item = RetroItem(
            retro_id=f"retro-{uuid.uuid4().hex[:10]}",
            session_key=session_key,
            client=req.client,
            kind=req.kind,
            severity=req.severity,
            summary=redact_text(req.summary),
            tool_name=req.tool_name,
            rule_id=req.rule_id,
            detail=req.detail,
        )
        saved, created = self.db.enqueue_retro(item, dedupe_key=dedupe_key)
        if (
            created
            and not skip_rule_mutation
            and req.kind == SignalKind.RULE_RECURRENCE
            and req.rule_id
        ):
            self.activation.mark_rule_recurrence(req.rule_id, req.summary, session_key=session_key)
        if created and _notify:
            # A new signal can downgrade a rule: the derived views follow.
            self._notify_state_change()
        return saved, created
