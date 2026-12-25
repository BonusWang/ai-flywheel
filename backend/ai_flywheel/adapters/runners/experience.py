"""Deterministic experience-candidate validation and de-duplication.

P02 reviews sessions read-only and may extract reusable experience candidates. A model
reply is untrusted: this module decides which candidate is complete enough to carry, masks
credentials, refuses a success claim without verifiable acceptance evidence, and collapses
duplicates by source, root cause / method and applicability scope. Nothing here calls a
model: the same reply always yields the same candidates in the same order.

The candidates stay in the review payload until an approved P03 write plan writes them
through the existing approval and write path — this module never persists anything.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from ai_flywheel.core.privacy import mask_credential_shapes, strip_private_tags

# The four classifications P02 must keep apart. A new requirement or a preference is not an
# execution deviation, and only a verified method is a success.
EXPERIENCE_KINDS = ("correction", "new_requirement", "preference", "success")

_KIND_ALIASES = {
    "correction": "correction",
    "execution_deviation": "correction",
    "deviation": "correction",
    "纠偏": "correction",
    "执行偏差": "correction",
    "new_requirement": "new_requirement",
    "proactive_change": "new_requirement",
    "requirement": "new_requirement",
    "新增需求": "new_requirement",
    "主动变化": "new_requirement",
    "preference": "preference",
    "偏好": "preference",
    "success": "success",
    "successful_method": "success",
    "verified_success": "success",
    "成功": "success",
    "成功方法": "success",
    "已验证成功方法": "success",
}

# A verified success must name how it was checked; "unknown" and model guesses are not checks.
VERIFIED_EVIDENCE_KINDS = ("real", "test", "static")

EXPERIENCE_CANDIDATE_LIMIT = 30
_ROOT_CAUSE_KEY_LIMIT = 80
_TEXT_LIMIT = 300
_ITEM_LIMIT = 12
_ITEMS_PER_FIELD_LIMIT = 8

_ROOT_CAUSE_KEY_RE = re.compile(r"[^0-9a-z一-鿿_-]+")
# Evidence that is only a model's guess is never acceptance evidence.
_GUESS_EVIDENCE_RE = re.compile(
    r"(模型(猜测|推断|认为|判断|说)|猜测|推测|臆测|想当然|大概率|应该(已经)?(通过|可行)|"
    r"assumed|assume|guess|speculat|probably|likely|should\s+pass)",
    re.IGNORECASE,
)

_FIELD_ALIASES: dict[str, tuple[str, ...]] = {
    "scope": ("scope", "applicability", "applicable_scope", "applicable_when", "when"),
    "exclusions": ("exclusions", "exclusion_conditions", "exclude_when", "exclusion"),
    "positive_examples": ("positive_examples", "positive_example", "positive"),
    "negative_examples": ("negative_examples", "negative_example", "negative", "counter_examples"),
    "recommended_action": ("recommended_action", "recommendation", "action"),
    "verification_method": ("verification_method", "verification", "validation_method"),
    "source": ("source", "provenance", "evidence_source"),
    "recurrence_condition": ("recurrence_condition", "recurrence_conditions", "recurrence", "recurrence_when"),
    "acceptance_evidence": ("acceptance_evidence", "verification_evidence", "verified_by", "acceptance_checks"),
}


def _text(value: Any, limit: int = _TEXT_LIMIT) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        value = "；".join(str(v) for v in value if str(v or "").strip())
    raw = strip_private_tags(str(value))
    return mask_credential_shapes(raw).strip()[:limit]


def _text_list(value: Any, *, limit_items: int = _ITEMS_PER_FIELD_LIMIT) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (str, int, float)):
        entries: list[Any] = [value]
    elif isinstance(value, (list, tuple)):
        entries = list(value)
    else:
        return []
    out: list[str] = []
    for entry in entries:
        text = _text(entry)
        if text and text not in out:
            out.append(text)
        if len(out) >= limit_items:
            break
    return out


def _pick(entry: dict[str, Any], field: str) -> Any:
    for key in _FIELD_ALIASES[field]:
        if key in entry and entry[key] not in (None, "", []):
            return entry[key]
    return None


def normalize_experience_kind(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    return _KIND_ALIASES.get(text.lower(), _KIND_ALIASES.get(text, ""))


def normalize_root_cause_key(value: Any) -> str:
    text = _text(value).lower().strip().strip("-")
    text = _ROOT_CAUSE_KEY_RE.sub("-", text.replace("_", "-"))
    text = re.sub(r"-{2,}", "-", text).strip("-")
    return text[:_ROOT_CAUSE_KEY_LIMIT]


def validate_experience_candidate(
    raw: Any,
    *,
    session_keys: set[str] | None = None,
) -> tuple[dict[str, Any] | None, list[str]]:
    """Validate one raw candidate. Returns ``(candidate, reasons)``; candidate is None when refused."""
    if not isinstance(raw, dict):
        return None, ["NOT_AN_OBJECT"]
    reasons: list[str] = []

    session_key = _text(raw.get("session_key"), 120)
    if not session_key:
        reasons.append("SESSION_KEY_MISSING")
    elif session_keys is not None and session_key not in session_keys:
        reasons.append("SESSION_KEY_UNKNOWN")

    kind_raw = raw.get("kind")
    if kind_raw in (None, ""):
        kind_raw = raw.get("category", raw.get("type"))
    kind = normalize_experience_kind(kind_raw)
    if not kind:
        reasons.append("KIND_UNKNOWN" if str(kind_raw or "").strip() else "KIND_MISSING")

    root_cause_key = normalize_root_cause_key(
        raw.get("root_cause_key", raw.get("method_key", raw.get("root_cause")))
    )
    if not root_cause_key:
        reasons.append("ROOT_CAUSE_KEY_MISSING")

    scope = _text_list(_pick(raw, "scope"))
    exclusions = _text_list(_pick(raw, "exclusions"))
    positive_examples = _text_list(_pick(raw, "positive_examples"))
    negative_examples = _text_list(_pick(raw, "negative_examples"))
    recommended_action = _text(_pick(raw, "recommended_action"))
    verification_method = _text(_pick(raw, "verification_method"))
    source = _text(_pick(raw, "source"))
    recurrence_condition = _text(_pick(raw, "recurrence_condition"))

    for reason, value in (
        ("SCOPE_MISSING", scope),
        ("EXCLUSIONS_MISSING", exclusions),
        ("POSITIVE_EXAMPLES_MISSING", positive_examples),
        ("NEGATIVE_EXAMPLES_MISSING", negative_examples),
        ("RECOMMENDED_ACTION_MISSING", recommended_action),
        ("VERIFICATION_METHOD_MISSING", verification_method),
        ("SOURCE_MISSING", source),
        ("RECURRENCE_CONDITION_MISSING", recurrence_condition),
    ):
        if not value:
            reasons.append(reason)

    acceptance_evidence = _text_list(_pick(raw, "acceptance_evidence"))
    verification_kind = str(
        raw.get("verification_kind", raw.get("evidence_kind", raw.get("check_kind", ""))) or ""
    ).strip().lower()

    if kind == "success":
        # A success claim without acceptance evidence is never accepted, and a model's guess
        # is never acceptance. It is not silently reclassified as a correction either.
        if not acceptance_evidence:
            reasons.append("SUCCESS_ACCEPTANCE_EVIDENCE_MISSING")
        if verification_kind not in VERIFIED_EVIDENCE_KINDS:
            reasons.append("SUCCESS_VERIFICATION_KIND_INVALID")
        if any(_GUESS_EVIDENCE_RE.search(item) for item in acceptance_evidence):
            reasons.append("SUCCESS_GUESS_EVIDENCE")

    if reasons:
        return None, reasons

    candidate = {
        "session_key": session_key,
        "kind": kind,
        "root_cause_key": root_cause_key,
        "scope": scope,
        "exclusions": exclusions,
        "positive_examples": positive_examples,
        "negative_examples": negative_examples,
        "recommended_action": recommended_action,
        "verification_method": verification_method,
        "source": source,
        "recurrence_condition": recurrence_condition,
        "acceptance_evidence": acceptance_evidence,
        "verification_kind": verification_kind if verification_kind in VERIFIED_EVIDENCE_KINDS else "unknown",
    }
    return candidate, []


def experience_dedupe_key(candidate: dict[str, Any]) -> tuple[str, str, str, str]:
    """Identity used to collapse duplicates: source, root cause / method and scope."""
    scope_key = "|".join(sorted({str(s).strip().lower() for s in candidate.get("scope") or [] if str(s).strip()}))
    # The source identity is the parent session when present; the free-text provenance is
    # evidence wording, not a second source.
    source_key = str(candidate.get("session_key") or candidate.get("source") or "").strip().lower()
    if candidate.get("kind") == "success":
        # Validate provenance before merging independent claims about the same method.
        source_key += ":" + str(candidate.get("source") or "")
    return (
        str(candidate.get("kind") or ""),
        str(candidate.get("root_cause_key") or ""),
        scope_key,
        source_key,
    )


def dedupe_experience_candidates(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """First candidate wins for an identical (kind, root cause, scope, source) key."""
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, str]] = set()
    for candidate in candidates:
        key = experience_dedupe_key(candidate)
        if key in seen:
            continue
        seen.add(key)
        out.append(candidate)
    return out


def normalize_experience_candidates(
    raw: Any,
    *,
    session_keys: set[str] | None = None,
    limit: int = EXPERIENCE_CANDIDATE_LIMIT,
) -> list[dict[str, Any]]:
    """Validate, sanitise and de-duplicate the optional ``experience_candidates`` of a review.

    Absent, malformed or refused entries are dropped; the result is deterministically ordered
    and idempotent — applying this to its own output changes nothing.
    """
    if not isinstance(raw, list):
        return []
    valid: list[dict[str, Any]] = []
    for entry in raw:
        candidate, reasons = validate_experience_candidate(entry, session_keys=session_keys)
        if candidate is not None and not reasons:
            valid.append(candidate)
        if len(valid) >= max(1, int(limit)):
            break
    return dedupe_experience_candidates(valid)[: max(1, int(limit))]


def bind_experiences(review, keys, ledger):
    """Accept only sent sources and verified methods. Keep scope changes out of P03."""
    accepted = []
    annotations = []
    seen = set()
    merged = refused = 0
    for item in review.get("experience_candidates", []):
        session = item["session_key"]
        if session not in keys:
            refused += 1
            continue
        if item["kind"] in {"new_requirement", "preference"}:
            annotations.append(item)
            continue
        receipts = ledger.get(session, [])
        source = next((r for r in receipts if r["outcome"] == item["source"]), None)
        if item["kind"] == "success":
            if not (source and source["verified"] and item["verification_kind"] == "real"
                    and set(item["acceptance_evidence"]).issubset(source["verified"])):
                refused += 1
                continue
            item["first_acceptance"] = source["first"]
            item["confirmation"] = source["confirmation"]
        parent = source or (receipts[0] if len(receipts) == 1 else None)
        key = (parent["outcome"] if parent else session, experience_id(item))
        if key in seen:
            merged += 1
            continue
        seen.add(key)
        item["experience_id"] = key[1]
        accepted.append(item)
    review["experience_candidates"] = accepted
    review["scope_observations"] = annotations
    review["experience_counts"] = {"merged": merged, "refused": refused}


def experience_id(item):
    identity = experience_dedupe_key(item)[:3]
    return "exp-" + hashlib.sha256(json.dumps(identity).encode()).hexdigest()[:20]


#: The candidate fields an experience write carries, and the reason codes of an
#: ``experience_id`` claim that does not hold. They are stable identifiers for the
#: engine-bound snapshot, the plan diagnostics and the audit trail, never prose.
EXPERIENCE_CARRY_FIELDS = (
    "scope", "exclusions", "positive_examples", "negative_examples",
    "recommended_action", "verification_method", "recurrence_condition",
)
EXPERIENCE_UNKNOWN = "EXPERIENCE_UNKNOWN"
EXPERIENCE_SOURCE_MISMATCH = "EXPERIENCE_SOURCE_MISMATCH"


def _copy_snapshot_value(value: Any) -> Any:
    """Copy a candidate value so the bound snapshot can never alias the review payload."""
    if isinstance(value, list):
        return [dict(item) if isinstance(item, dict) else item for item in value]
    if isinstance(value, dict):
        return dict(value)
    return value


def experience_snapshot(candidate: dict[str, Any], ref: str) -> dict[str, Any]:
    """The validated candidate as a structured snapshot bound to a planned write.

    The candidate already passed P02 validation and masking; its fields are copied, never
    shared, so later edits to the review payload cannot mutate a persisted plan.
    """
    snapshot: dict[str, Any] = {
        "experience_id": ref,
        "session_key": _copy_snapshot_value(candidate.get("session_key", "")),
        "kind": _copy_snapshot_value(candidate.get("kind", "")),
        "root_cause_key": _copy_snapshot_value(candidate.get("root_cause_key", "")),
    }
    for field in EXPERIENCE_CARRY_FIELDS:
        if field == "recurrence_condition":
            snapshot["source"] = _copy_snapshot_value(candidate.get("source", ""))
        snapshot[field] = _copy_snapshot_value(candidate.get(field))
    if candidate.get("kind") == "success":
        snapshot["acceptance_evidence"] = _copy_snapshot_value(candidate.get("acceptance_evidence") or [])
        snapshot["verification_kind"] = _copy_snapshot_value(candidate.get("verification_kind", "unknown"))
    for field in ("first_acceptance", "confirmation"):
        if field in candidate and candidate[field] is not None:
            snapshot[field] = _copy_snapshot_value(candidate[field])
    return snapshot


def bind_experience_writes(parsed, candidates, settled):
    """Bind the plan's experience claims to structured candidate snapshots.

    An ``experience_id`` on a write is a declaration that the write carries one experience
    candidate of this review, and is to be counted as that experience's write. The claim holds
    only when the id names a candidate of this review and the candidate's session is among the
    write's source sessions. When it holds the engine binds the candidate's full structured
    snapshot onto ``write["experience"]``; the planner never has to copy the candidate's fields
    verbatim into the body or payload. A write that names no candidate is an ordinary write and
    is never counted as an experience write.

    A claim that does not hold is dropped, not the batch: the write stays in the plan as an
    ordinary write, under the same approval and write gates as any other item, and is not
    counted. Each dropped claim is returned in ``unbound`` as ``(index, reasons)`` with the
    write's position in the planner's reply, so the drop is on record.

    An experience an earlier approved batch already wrote is not written twice: a valid claim
    on it is left out of the plan.

    A planner-supplied ``experience`` value is untrusted: it is always stripped and only ever
    replaced by the engine's snapshot.

    Returns ``(parsed, unbound)``.
    """
    if not isinstance(parsed, dict) or not isinstance(parsed.get("planned_writes"), list):
        return parsed, []
    offered = {experience_id(item): item for item in candidates}
    seen = set(settled)
    writes = []
    unbound: list[tuple[int, list[str]]] = []
    for index, write in enumerate(parsed["planned_writes"]):
        if not isinstance(write, dict):
            writes.append(write)
            continue
        item = {key: value for key, value in write.items() if key != "experience"}
        if not write.get("experience_id"):
            writes.append(item)
            continue
        ref = str(write["experience_id"])
        candidate = offered.get(ref)
        if candidate is None:
            reasons = [EXPERIENCE_UNKNOWN]
        elif candidate["session_key"] not in (write.get("source_session_keys") or []):
            reasons = [EXPERIENCE_SOURCE_MISMATCH]
        else:
            reasons = []
        if reasons:
            unbound.append((index, reasons))
            writes.append({key: value for key, value in item.items() if key != "experience_id"})
            continue
        if ref in seen:
            continue
        seen.add(ref)
        item["experience"] = experience_snapshot(candidate, ref)
        writes.append(item)
    return {**parsed, "planned_writes": writes}, unbound
