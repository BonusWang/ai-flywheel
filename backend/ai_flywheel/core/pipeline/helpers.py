"""Pure and database-backed helpers the P00–P07 stages share.

Everything here is deterministic: normalisation of a review's mistake and dissent
candidates, the two-track promotion rule, routing validation for a knowledge
document, the plan items a batch leaves out because of what the client declared about
the sessions behind them, and the payload a half-done P04 batch leaves behind. Nothing in
this module writes knowledge documents, observations, dissents or Skills — the stage
that calls a helper owns the side effect.
"""
from __future__ import annotations

import re
from collections import Counter
from collections.abc import Collection
from dataclasses import dataclass, field
from typing import Any

from ai_flywheel.adapters.knowledge import KnowledgeSinkAdapter
from ai_flywheel.adapters.runners.contracts import observation_promotion_missing_fields
from ai_flywheel.plugins.wiki_schema import (
    CREATE_TARGET_EXISTS,
    UNROUTED_REASON_LABEL,
    RouteDecision,
    RoutingCandidates,
)
from ai_flywheel.models import INCIDENT_APPROVAL_REASON, PlannedWrite, SessionRecord, WorkflowRunRecord
from ai_flywheel.storage.db import FlywheelDB, SEVERITY_RANK, normalize_root_cause_key


_PIPELINE_UNROUTED_LABELS = {
    "pre_write_validation_failed": "写前门禁未通过",
}


def unrouted_reason_breakdown(reason_counts: Counter) -> str:
    """``<label> <count>`` per reason code, in order of first appearance."""
    return "、".join(
        f"{UNROUTED_REASON_LABEL.get(code) or _PIPELINE_UNROUTED_LABELS.get(code, code)} {count}"
        for code, count in reason_counts.items()
    )


# ---------------- P02: read-only mistake & dissent candidates ----------------


def normalize_candidate_mistake(raw: Any) -> dict[str, Any] | None:
    """One mistake a review found, normalized into the shape the observation pool uses."""
    if not isinstance(raw, dict) or not raw.get("root_cause_key"):
        return None
    key = normalize_root_cause_key(str(raw["root_cause_key"]))
    if not key:
        return None
    grade = str(raw.get("severity_grade") or "yellow_caught")
    if grade not in SEVERITY_RANK:
        grade = "yellow_caught"
    caught_by = str(raw.get("caught_by") or "self")
    if caught_by not in {"user", "tool", "self"}:
        caught_by = "self"
    raw_truth = raw.get("truth")
    raw_cause = raw.get("thinking_root_cause")
    return {
        "root_cause_key": key,
        "severity_grade": grade,
        "title": str(raw.get("title") or key),
        "phenomenon": str(raw.get("phenomenon") or ""),
        "truth": raw_truth.strip() if isinstance(raw_truth, str) else "",
        "thinking_root_cause": raw_cause.strip() if isinstance(raw_cause, str) else "",
        "caught_by": caught_by,
        "session_key": str(raw.get("session_key") or ""),
    }


def candidate_mistakes(raw_mistakes: list[Any]) -> list[dict[str, Any]]:
    """The mistakes this review found, normalized. Nothing is written to the pool here."""
    candidates: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in raw_mistakes:
        candidate = normalize_candidate_mistake(raw)
        if candidate is None:
            continue
        key = candidate["root_cause_key"]
        if key in seen:
            continue
        seen.add(key)
        candidates.append(candidate)
    return candidates


def candidate_dissents(raw_dissents: list[Any]) -> list[dict[str, Any]]:
    """The counter-evidence this review found, normalized. Nothing is written here."""
    candidates: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for raw in raw_dissents:
        if not isinstance(raw, dict) or not raw.get("target_id") or not raw.get("counter_claim"):
            continue
        target_type = str(raw.get("target_type") or "rule")
        if target_type not in {"rule", "knowledge_doc", "skill"}:
            target_type = "rule"
        entry = {
            "target_type": target_type,
            "target_id": str(raw["target_id"]),
            "counter_claim": str(raw["counter_claim"]),
            "condition_scope": str(raw.get("condition_scope") or ""),
            "evidence_pointer": str(raw.get("evidence_pointer") or ""),
            "session_key": str(raw.get("session_key") or ""),
        }
        fingerprint = (entry["target_type"], entry["target_id"], entry["counter_claim"])
        if fingerprint in seen:
            continue
        seen.add(fingerprint)
        candidates.append(entry)
    return candidates


def qualifies_for_promotion(severity_grade: str, occurrence_count: int) -> bool:
    """The two-track rule: a red silent mistake promotes at once, a self-caught one after three."""
    if severity_grade == "red_silent":
        return True
    return severity_grade == "yellow_caught" and occurrence_count >= 3


def _active_rule_root_cause_keys(db: FlywheelDB) -> set[str]:
    """Return normalized root_cause_keys already backed by a non-retired rule."""
    return {
        str(rule.root_cause_key).strip()
        for rule in db.list_rules()
        if rule.root_cause_key and rule.status.value != "retired"
    }


def _observation_tokens(text: str) -> set[str]:
    """Extract lowercase ASCII tokens (len>=3) and CJK 2-grams for lightweight matching."""
    lower = (text or "").lower()
    tokens: set[str] = {
        tok
        for tok in re.findall(r"[a-z0-9][a-z0-9_-]{2,}", lower)
        if len(tok) >= 3
    }
    for run in re.findall(r"[\u4e00-\u9fff]{2,}", lower):
        if len(run) <= 2:
            tokens.add(run)
        else:
            for idx in range(len(run) - 1):
                tokens.add(run[idx : idx + 2])
    return tokens


def select_relevant_observations(
    observations: list[dict[str, Any]],
    admitted: list[tuple[SessionRecord, str]],
    *,
    existing_rule_keys: set[str] | None = None,
    limit: int = 30,
    priority_reserve: int = 8,
) -> list[dict[str, Any]]:
    """Rank observing mistakes for P02 key reuse: batch relevance first, plus high-priority reserve.

    Keeps the total list within ``limit`` (the prompt's compact 30-item cap) while avoiding
    blind DB-order truncation of a large observing pool:
    1. Excludes any observation whose ``root_cause_key`` is already covered by an active rule.
    2. Computes token overlap between the admitted sessions and each observation's key/title/
       phenomenon/root-cause fields (read-only; only the 4 compact fields enter the prompt later).
    3. Reserves up to ``priority_reserve`` slots for highest-severity/recurring observations
       (``red_silent`` or ``occurrence_count >= 2``) ordered by batch relevance then priority,
       and fills the remaining slots strictly by batch relevance then recency/count.
    """
    if not observations or limit <= 0:
        return []
    blocked_keys = existing_rule_keys or set()
    pool = [
        obs
        for obs in observations
        if str(obs.get("root_cause_key") or "").strip()
        and str(obs.get("root_cause_key") or "").strip() not in blocked_keys
    ]
    if len(pool) <= limit:
        return pool

    batch_chunks: list[str] = []
    for sess, text in admitted:
        batch_chunks.append(sess.title or "")
        batch_chunks.append(sess.project or "")
        batch_chunks.append(sess.workspace or "")
        batch_chunks.append((text or "")[:4000])
    batch_tokens = _observation_tokens("\n".join(batch_chunks))

    scored: list[tuple[int, int, int, int, dict[str, Any]]] = []
    for idx, obs in enumerate(pool):
        obs_text = " ".join(
            [
                str(obs.get("root_cause_key") or "").replace("-", " "),
                str(obs.get("title") or ""),
                str(obs.get("phenomenon") or "")[:200],
                str(obs.get("thinking_root_cause") or "")[:200],
            ]
        )
        overlap = len(batch_tokens & _observation_tokens(obs_text)) if batch_tokens else 0
        grade = str(obs.get("severity_grade") or "yellow_caught")
        sev_rank = SEVERITY_RANK.get(grade, 1)
        occ = max(1, int(obs.get("occurrence_count") or 1))
        scored.append((overlap, sev_rank, occ, -idx, obs))

    selected: list[dict[str, Any]] = []
    selected_keys: set[str] = set()

    # Reserve top slots for high-priority (red_silent / recurring) observations,
    # preferring ones relevant to the current batch.
    high_priority = [
        row for row in scored if row[1] >= 3 or row[2] >= 2
    ]
    high_priority.sort(key=lambda r: (r[0] > 0, r[0], r[1], r[2], r[3]), reverse=True)
    for row in high_priority[: max(0, min(priority_reserve, limit))]:
        key = str(row[4].get("root_cause_key") or "")
        if key not in selected_keys:
            selected.append(row[4])
            selected_keys.add(key)

    # Fill the remaining slots strictly by batch token overlap, then severity/occurrence/recency.
    remaining = [
        row for row in scored if str(row[4].get("root_cause_key") or "") not in selected_keys
    ]
    remaining.sort(key=lambda r: (r[0], r[1], r[2], r[3]), reverse=True)
    for row in remaining:
        if len(selected) >= limit:
            break
        key = str(row[4].get("root_cause_key") or "")
        selected.append(row[4])
        selected_keys.add(key)
    return selected


def eligible_promotions(db: FlywheelDB, candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The mistakes that may become rules this batch — computed without writing anything.

    Two sources: the observations already in the pool that qualify, and the mistakes this
    review found whose *projected* occurrence count qualifies them (the count they would
    reach once P04 persists them). Any ``root_cause_key`` already backed by a non-retired
    rule is excluded so ghost observing rows never re-enter promotion.
    """
    eligible: list[dict[str, Any]] = []
    seen: set[str] = set()
    active_rule_keys = _active_rule_root_cause_keys(db)

    for obs in db.list_mistake_observations(status="observing", limit=200):
        key = str(obs.get("root_cause_key") or "")
        if not key or key in seen or key in active_rule_keys:
            continue
        if not qualifies_for_promotion(
            str(obs.get("severity_grade") or ""), int(obs.get("occurrence_count") or 1)
        ):
            continue
        if observation_promotion_missing_fields(obs):
            continue
        seen.add(key)
        eligible.append(dict(obs))

    for candidate in candidates:
        key = candidate["root_cause_key"]
        if key in seen or key in active_rule_keys:
            continue
        existing = db.get_mistake_observation_by_root_cause_key(key)
        if existing and str(existing.get("status")) != "observing":
            # Already promoted or archived: it never re-enters the promotion list.
            continue
        grade = candidate["severity_grade"]
        count = 1
        session_keys: list[str] = []
        obs_id: str | None = None
        if existing:
            obs_id = str(existing.get("obs_id") or "") or None
            existing_grade = str(existing.get("severity_grade") or "")
            if SEVERITY_RANK.get(existing_grade, 1) > SEVERITY_RANK.get(grade, 1):
                # The pool only ever upgrades a severity, never downgrades it.
                grade = existing_grade
            session_keys = [str(k) for k in (existing.get("session_keys") or [])]
            count = int(existing.get("occurrence_count") or 1)
            # The same session seen again does not add an occurrence.
            if candidate["session_key"] and candidate["session_key"] in session_keys:
                count += 0
            else:
                count += 1
            if candidate["session_key"]:
                session_keys = list(dict.fromkeys([*session_keys, candidate["session_key"]]))
        if not qualifies_for_promotion(grade, count):
            continue
        projected = {
            "obs_id": obs_id,
            "root_cause_key": key,
            "severity_grade": grade,
            "title": candidate["title"] or (existing or {}).get("title") or key,
            "phenomenon": candidate["phenomenon"] or (existing or {}).get("phenomenon") or "",
            "truth": candidate["truth"] or (existing or {}).get("truth") or "",
            "thinking_root_cause": candidate["thinking_root_cause"]
            or (existing or {}).get("thinking_root_cause")
            or "",
            "caught_by": candidate["caught_by"],
            "occurrence_count": count,
            "session_keys": session_keys,
            "status": "observing",
            "is_candidate": True,
        }
        if observation_promotion_missing_fields(projected):
            continue
        seen.add(key)
        eligible.append(projected)
    return eligible


def link_rule_to_observation(db: FlywheelDB, rule_id: str, obs_id: Any, root_cause_key: Any) -> str | None:
    """Link a freshly registered rule to the mistake observation it came from.

    When both ``obs_id`` and ``root_cause_key`` are supplied, they must resolve to the
    same observation; otherwise linking is refused so a mismatched payload cannot promote
    an unrelated observation. Returns the observation id that was promoted, if any.
    """
    obs_by_id = db.get_mistake_observation(str(obs_id).strip()) if obs_id and str(obs_id).strip() else None
    key = normalize_root_cause_key(str(root_cause_key or ""))
    obs_by_key = db.get_mistake_observation_by_root_cause_key(key) if key else None
    if obs_id and str(obs_id).strip():
        if obs_by_id is None:
            return None
        if key:
            if normalize_root_cause_key(str(obs_by_id.get("root_cause_key") or "")) != key:
                return None
            if obs_by_key is not None and obs_by_key.get("obs_id") != obs_by_id.get("obs_id"):
                return None
        target_obs_id = str(obs_by_id.get("obs_id") or "")
    elif obs_by_key is not None:
        target_obs_id = str(obs_by_key.get("obs_id") or "")
    else:
        return None
    if not target_obs_id:
        return None
    updated = db.update_mistake_observation_status(target_obs_id, "promoted", promoted_rule_id=rule_id)
    return target_obs_id if updated else None


# ---------------- routing & partial writes ----------------


def route_knowledge_doc(
    knowledge: KnowledgeSinkAdapter,
    run: WorkflowRunRecord,
    item: PlannedWrite,
    sessions_by_key: dict[str, SessionRecord],
    candidates: RoutingCandidates | None,
    *,
    allow_renumber: bool = True,
    reserved_incident_names: set[str] | None = None,
    reserved_incident_sessions: set[str] | None = None,
    reserved_practice_cards: list[dict[str, Any]] | None = None,
) -> RouteDecision:
    """Validate a knowledge document's routing declaration against the mounted Wiki contract.

    Only the dry-run planner's plans fall back to evidence-based routing; a model plan must
    declare where every knowledge document lives. ``allow_renumber`` off is the re-check
    before a write: an incident card lands on the path its plan was approved with.
    """
    project_hint: list[str] = []
    workspaces: list[str] = []
    for sk in item.source_session_keys:
        record = sessions_by_key.get(sk)
        if record:
            project_hint.extend([record.project, record.workspace])
            if record.workspace:
                workspaces.append(record.workspace)
    return knowledge.wiki_gate.evaluate_route(
        relative_path=item.relative_path,
        title=item.title,
        summary=item.summary,
        content=item.content_preview,
        wiki_route=item.wiki_route,
        source_workspaces=workspaces,
        project_hint=" ".join(project_hint),
        allow_evidence_fallback=run.runner_mode == "dry_run",
        candidates=candidates,
        # A project-domain page is routed by its action: an update is merged into the page
        # that exists, a create is built from the template, and records where it came from.
        action=item.action,
        source_sessions=list(item.source_session_keys),
        allow_renumber=allow_renumber,
        reserved_incident_names=reserved_incident_names,
        reserved_incident_sessions=reserved_incident_sessions,
        reserved_practice_cards=reserved_practice_cards,
    )


def apply_route_decision(write: PlannedWrite, decision: RouteDecision) -> list[str]:
    """Carry what the route verdict decided onto the planned write; returns the traces it leaves.

    A project-domain page is what changes most. A sensitive page is flagged for the
    approval gate: the mounted contract knows which directory that is, and the write then
    carries the flag, so the gate, the portal and the Feishu card read one answer. A
    create that met an existing page is shown as the update it became.

    An incident card is sensitive by the kind of page it is. The plan was already flagged
    when its routing declaration named the incident page type; this is the same flag for a
    card the contract recognised by another road, and it leaves no trace of its own.
    """
    if not decision.routed:
        return []
    if not decision.domain:
        if decision.sensitive and not write.requires_approval:
            write.requires_approval = True
            base = write.approval_reason.strip().rstrip("。；; ")
            write.approval_reason = "；".join(part for part in (base, INCIDENT_APPROVAL_REASON) if part)
        return []
    traces: list[str] = []
    reasons: list[str] = []
    if decision.relabel == CREATE_TARGET_EXISTS:
        write.action = "update"
        traces.append(f"{CREATE_TARGET_EXISTS}: {write.relative_path}")
        reasons.append("目标页已存在，按增量更新处理，原有内容完整保留")
    if decision.sensitive and not write.requires_approval:
        # The contract's directory made it sensitive, not the page type or the draft (those
        # were flagged when the plan was normalised): the write now carries the one flag the
        # gate, the portal and the card all read.
        write.requires_approval = True
        reasons.append(f"「{decision.domain}」页属于敏感写入，需人工确认后才会落盘")
    if reasons:
        base = write.approval_reason.strip().rstrip("。；; ")
        write.approval_reason = "；".join(part for part in (base, *reasons) if part)
    return traces


def domain_signal_names(findings: Any) -> list[str]:
    """The page names a review's ``domain_signals`` name: tables, configuration topics and service cards."""
    names: list[str] = []
    for finding in findings if isinstance(findings, list) else []:
        signals = finding.get("domain_signals") if isinstance(finding, dict) else None
        if not isinstance(signals, dict):
            continue
        for key, name in (
            ("database_tables", "table"),
            ("project_configs", "topic"),
            ("service_cards", "service_id"),
        ):
            entries = signals.get(key)
            for entry in entries if isinstance(entries, list) else []:
                value = str(entry.get(name) or "").strip() if isinstance(entry, dict) else ""
                if value and value not in names:
                    names.append(value)
    return names


def partial_write_payload(
    existing: dict[str, Any] | None,
    write_receipts: list[dict[str, Any]],
    written_paths: list[str],
    error: BaseException,
) -> dict[str, Any]:
    """The receipts of a half-done batch, left on the P04 node before the run fails."""
    return {
        **(existing or {}),
        "partial_write_receipts": list(write_receipts),
        "partial_written_paths": list(written_paths),
        "partial_write_error": str(error),
    }


# ---------------- P03 / P04: sessions the client hand-distilled ----------------

#: Status and reason P04 puts on the receipt of an approved document it did not write,
#: because the sessions behind it had their knowledge written up by hand.
GOVERNANCE_ONLY_SKIP_STATUS = "SKIPPED_GOVERNANCE_ONLY"
GOVERNANCE_ONLY_SKIP_REASON = "governance_only_session"
#: The same for any approved item behind a session taken out of distillation entirely
#: (``hand_distilled`` with ``governance_only=false``): such a session produces nothing.
HAND_DISTILLED_SKIP_STATUS = "SKIPPED_HAND_DISTILLED"
HAND_DISTILLED_SKIP_REASON = "hand_distilled_skip_session"
#: The same for an approved item of a batch that admitted no session at all: nothing was
#: reviewed, so nothing stands behind it.
NO_SESSION_STATUS = "SKIPPED_NO_SESSION"
NO_SESSION_REASON = "no_session_admitted"

#: Status and wording of the receipt P04 leaves for an approved item it did not write.
ITEM_LEFT_OUT_RECEIPTS: dict[str, tuple[str, str]] = {
    HAND_DISTILLED_SKIP_REASON: (
        HAND_DISTILLED_SKIP_STATUS,
        "会话已被声明 hand_distilled skip（完全跳过），本批不产出任何内容",
    ),
    NO_SESSION_REASON: (
        NO_SESSION_STATUS,
        "本批没有准入任何会话，该项没有可依托的送审会话，未写入",
    ),
}


@dataclass
class HandDistilledPlan:
    """A plan after what may not be written was read out of it, by the declarations on record."""

    kept: list[PlannedWrite] = field(default_factory=list)
    #: Knowledge documents not written: the client wrote their knowledge up by hand.
    documents_left_out: list[dict[str, Any]] = field(default_factory=list)
    #: Items of any kind not written: a session taken out of distillation is behind them, or
    #: the batch admitted no session to stand behind them.
    items_left_out: list[dict[str, Any]] = field(default_factory=list)
    #: Items citing a session that is not in the batch — a key the planner misspelt, or one
    #: it made up. Reported, never trusted to stand for a session of the batch.
    unknown_source_keys: list[dict[str, Any]] = field(default_factory=list)


def _left_out(write: PlannedWrite, sources: list[str], reason_code: str, *, with_kind: bool = False) -> dict[str, Any]:
    """What the node payload and the audit trail record about an item that was not written."""
    return {
        "title": write.title,
        **({"target_kind": write.target_kind} if with_kind else {}),
        "relative_path": write.relative_path,
        "action": write.action,
        "source_session_keys": sources,
        "reason_code": reason_code,
    }


def filter_hand_distilled_plan(
    planned_writes: list[PlannedWrite],
    *,
    governance_only_keys: Collection[str],
    taken_out_keys: Collection[str],
    admitted_keys: list[str],
) -> HandDistilledPlan:
    """Take what a batch may not write out of a plan. Nothing is written here.

    Two kinds of session are read out of the database by the caller:

    * one declared ``hand_distilled`` with ``governance_only`` had its knowledge written
      by the client itself. It is queued for its rules, mistakes and dissents, so only a
      knowledge document is left out when every session of the batch that stands behind
      the document is such a session.
    * one taken out of distillation entirely produces nothing: an item of any kind — a
      document, a rule, a Skill plan — is left out when such sessions are all that stand
      behind it.

    Which sessions stand behind an item is read strictly. A cited key that names no session
    of the batch is taken off the item and reported, never taken for a session of its own:
    under the older reading a misspelt key made a document look like it spoke for an
    ordinary session, and the document of a hand-distilled batch was written. And when
    every session the batch admitted is hand-distilled, there is no ordinary session a
    document could speak for, so every knowledge document is left out whatever it cites.
    A batch that admitted nothing leaves every item out: nothing was reviewed, so no item
    has a session to stand on.
    """
    admitted = [str(key) for key in dict.fromkeys(admitted_keys)]
    governance = {str(key) for key in governance_only_keys}
    taken_out = {str(key) for key in taken_out_keys}
    hand_written = governance | taken_out
    # A declared session counts by its declaration even when the batch did not admit it.
    known = set(admitted) | hand_written
    whole_batch_hand_written = bool(admitted) and all(key in hand_written for key in admitted)
    whole_batch_taken_out = bool(admitted) and all(key in taken_out for key in admitted)

    result = HandDistilledPlan()
    for write in planned_writes:
        sources = [str(key) for key in write.source_session_keys]
        unknown = [key for key in sources if key not in known]
        if unknown:
            result.unknown_source_keys.append(
                {"title": write.title, "target_kind": write.target_kind, "source_session_keys": sources, "unknown_source_keys": unknown}
            )
            # Taken off the item: what it cites must be a session of the batch, whole. The
            # declaration of a cited session counts even when the batch did not admit it:
            # the batch does not admit such sessions, and an item that cites one is still theirs.
            write.source_session_keys = [key for key in sources if key in known]
        standing = [str(key) for key in write.source_session_keys]
        only_taken_out = all(key in taken_out for key in standing) if standing else whole_batch_taken_out
        if only_taken_out:
            result.items_left_out.append(_left_out(write, sources, HAND_DISTILLED_SKIP_REASON, with_kind=True))
            continue
        if not admitted:
            result.items_left_out.append(_left_out(write, sources, NO_SESSION_REASON, with_kind=True))
            continue
        if write.target_kind == "knowledge_doc" and (
            whole_batch_hand_written
            or (bool(standing) and all(key in hand_written for key in standing))
        ):
            result.documents_left_out.append(_left_out(write, sources, GOVERNANCE_ONLY_SKIP_REASON))
            continue
        result.kept.append(write)
    return result


def governance_only_skip_receipt(skipped_doc: dict[str, Any]) -> dict[str, Any]:
    """The write receipt P04 leaves for an approved document it did not write."""
    return {
        "relative_path": skipped_doc.get("relative_path"),
        "title": skipped_doc.get("title"),
        "status": GOVERNANCE_ONLY_SKIP_STATUS,
        "skipped": True,
        "written": False,
        "reason_code": GOVERNANCE_ONLY_SKIP_REASON,
        "reason": "会话已由客户端手工沉淀，知识文档不重复写入",
        "source_session_keys": [str(key) for key in skipped_doc.get("source_session_keys") or []],
    }


def left_out_item_receipt(skipped_item: dict[str, Any]) -> dict[str, Any]:
    """The write receipt P04 leaves for an approved item it did not write, saying which kind.

    ``reason_code`` is the one the plan filter recorded for the item (see
    ``filter_hand_distilled_plan``): a session taken out of distillation, or a batch that
    admitted no session.
    """
    reason_code = str(skipped_item.get("reason_code") or HAND_DISTILLED_SKIP_REASON)
    status, reason = ITEM_LEFT_OUT_RECEIPTS.get(reason_code, ITEM_LEFT_OUT_RECEIPTS[HAND_DISTILLED_SKIP_REASON])
    return {
        "relative_path": skipped_item.get("relative_path"),
        "title": skipped_item.get("title"),
        "target_kind": skipped_item.get("target_kind"),
        "status": status,
        "skipped": True,
        "written": False,
        "reason_code": reason_code,
        "reason": reason,
        "source_session_keys": [str(key) for key in skipped_item.get("source_session_keys") or []],
    }


# ---------------- P05: passive knowledge-card attribution ----------------

#: A bare filename is only attributed when it names something specific. These stems are
#: too common to say which card a session meant, and a stem shorter than the minimum may
#: appear inside unrelated prose (`ai.md`, `db.md`).
GENERIC_CARD_FILENAME_STEMS = frozenset(
    {
        "readme",
        "index",
        "changelog",
        "skill",
        "agents",
        "claude",
        "todo",
        "notes",
        "note",
        "guide",
        "overview",
        "summary",
        "config",
        "setup",
        "faq",
        "license",
        "main",
        "about",
        "home",
        "draft",
    }
)
MIN_UNIQUE_CARD_STEM_LENGTH = 6

#: One path component boundary: a hit may start after a path separator (an absolute path
#: ends with the relative one) and must end before anything that would make it a longer
#: path or a longer filename.
_CARD_HIT_PREFIX = r"(?<![A-Za-z0-9_.-])"
_CARD_HIT_SUFFIX = r"(?![A-Za-z0-9_.\-/])"


def _card_hit_pattern(candidate: str) -> re.Pattern[str]:
    return re.compile(f"{_CARD_HIT_PREFIX}{re.escape(candidate)}{_CARD_HIT_SUFFIX}")


def extract_cited_knowledge_paths(
    transcript_text: str, surfaced_paths: list[str]
) -> list[str]:
    """The surfaced cards this text really cites, in the order they were surfaced.

    Two ways count as a citation:

    * the whole relative path appears, with ``/`` and ``\\`` treated as the same
      separator (a Windows absolute path ends with the relative one);
    * a bare filename appears as a whole path component, for files whose stem is
      specific enough to identify a card: at least ``MIN_UNIQUE_CARD_STEM_LENGTH``
      characters, not one of ``GENERIC_CARD_FILENAME_STEMS``, ``.md`` included, and
      carried by exactly one surfaced path (otherwise the name is ambiguous).

    A short word, a generic name such as ``README.md``, or a filename that is a suffix
    of a longer filename is never a hit. Duplicates collapse; the first occurrence of a
    path in ``surfaced_paths`` decides its place in the result.
    """
    haystack = (transcript_text or "").replace("\\", "/")
    if not haystack:
        return []

    entries: list[tuple[str, str, str]] = []
    for raw in surfaced_paths:
        path = str(raw or "").replace("\\", "/").strip()
        if not path:
            continue
        entries.append((str(raw), path, path.rsplit("/", 1)[-1]))
    filename_counts = Counter(filename for _, __, filename in entries)

    hits: list[str] = []
    seen: set[str] = set()
    for raw, path, filename in entries:
        if path in seen:
            continue
        matched = bool(_card_hit_pattern(path).search(haystack))
        if not matched and "/" in path and filename.lower().endswith(".md"):
            stem = filename[:-3]
            if (
                len(stem) >= MIN_UNIQUE_CARD_STEM_LENGTH
                and stem.casefold() not in GENERIC_CARD_FILENAME_STEMS
                and filename_counts[filename] == 1
            ):
                matched = bool(_card_hit_pattern(filename).search(haystack))
        if matched:
            seen.add(path)
            hits.append(raw)
    return hits

