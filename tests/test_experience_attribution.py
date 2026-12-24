"""逐项知识归因与续期（feat-experience-feedback-loop 引擎 A）。

只改 OutcomeCheck.knowledge_paths 与 receipts：只有自然来源、real、PASS、带证据且明确关联
used_knowledge_paths 的检查项所列路径才续期；旧历史可读，旧版 fingerprint 与同版重放不破。
"""
from __future__ import annotations

import json

import pytest

from ai_flywheel.core.receipts import OutcomeGateError
from ai_flywheel.core.time_utils import shanghai_today_ymd
from ai_flywheel.models import (
    CheckResult,
    OutcomeCheck,
    OutcomeOrigin,
    OutcomeStatus,
    PreflightRequest,
    RecordOutcomeRequest,
    SubEvidenceItem,
    VerificationKind,
)
from ai_flywheel.storage.fs_store import canonical_hash

CARD_A = "lessons/card-a.md"
CARD_B = "lessons/card-b.md"


def _check(
    name: str = "real check",
    *,
    result: CheckResult = CheckResult.PASS,
    kind: VerificationKind = VerificationKind.REAL,
    evidence: list[str] | None = None,
    knowledge_paths: list[str] | None = None,
    required: bool = True,
) -> OutcomeCheck:
    return OutcomeCheck(
        name=name,
        result=result,
        kind=kind,
        required=required,
        evidence=["pytest -q: 12 passed"] if evidence is None else evidence,
        knowledge_paths=[] if knowledge_paths is None else knowledge_paths,
    )


def _preflight(rt) -> str:
    return rt.activation.preflight_activate(
        PreflightRequest(task="verify attribution", client="claude-code", session_id="sess-1")
    ).receipt_id


def _delivery_request(
    *,
    delivery_id: str = "deliv-attr",
    delivery_version: str = "1",
    origin: OutcomeOrigin = OutcomeOrigin.NATURAL,
    checks: list[OutcomeCheck] | None = None,
    sub_evidence: list[SubEvidenceItem] | None = None,
    used_knowledge_paths: list[str] | None = None,
    preflight_receipt_ids: list[str] | None = None,
    summary: str = "delivery verified",
) -> RecordOutcomeRequest:
    return RecordOutcomeRequest(
        client="claude-code",
        session_id="sess-1",
        origin=origin,
        status=OutcomeStatus.SUCCESS,
        summary=summary,
        checks=checks if checks is not None else [_check()],
        used_knowledge_paths=used_knowledge_paths or [],
        delivery_id=delivery_id,
        delivery_version=delivery_version,
        preflight_receipt_ids=preflight_receipt_ids or [],
        sub_evidence=sub_evidence or [],
    )


def _seed_stale(rt, *paths: str) -> None:
    for path in paths:
        rt.db.upsert_knowledge_freshness(
            path,
            freshness_tier="evolving",
            last_verified_at="2020-01-01",
            valid_until="2020-02-01",
            freshness_state="needs_recheck",
        )


def _freshness(rt, path: str) -> dict:
    return rt.db.get_knowledge_freshness_map([path])[path]


def test_outcome_check_defaults_knowledge_paths_empty_and_old_dict_reads():
    old = OutcomeCheck.model_validate(
        {"name": "旧检查", "result": "pass", "kind": "real", "evidence": ["pytest: 1 passed"]}
    )
    assert old.knowledge_paths == []
    old_sub = SubEvidenceItem.model_validate(
        {
            "subtask_id": "sub-old",
            "checks": [{"name": "子检查", "result": "pass", "kind": "test", "evidence": ["ok"]}],
        }
    )
    assert old_sub.checks[0].knowledge_paths == []


def test_only_linked_real_pass_path_is_renewed_and_replay_does_not_double_count(make_runtime) -> None:
    rt = make_runtime()
    receipt_id = _preflight(rt)
    _seed_stale(rt, CARD_A, CARD_B)

    req = _delivery_request(
        preflight_receipt_ids=[receipt_id],
        used_knowledge_paths=[CARD_A, CARD_B],
        checks=[
            _check(
                "多篇知识只验证一篇",
                evidence=["pytest -q: 12 passed"],
                knowledge_paths=[CARD_A],
            )
        ],
    )
    first = rt.receipts.record_outcome(req)
    assert first.duplicate is False
    today = shanghai_today_ymd()
    assert _freshness(rt, CARD_A)["freshness_state"] == "fresh"
    assert _freshness(rt, CARD_A)["last_verified_at"] == today
    assert _freshness(rt, CARD_B)["freshness_state"] == "needs_recheck"
    assert _freshness(rt, CARD_B)["last_verified_at"] == "2020-01-01"

    replay = rt.receipts.record_outcome(req)
    assert replay.duplicate is True
    assert replay.outcome_id == first.outcome_id
    assert _freshness(rt, CARD_A)["helped_count"] == 1
    assert _freshness(rt, CARD_B)["helped_count"] == 1


def test_sub_evidence_check_renews_its_linked_path(make_runtime) -> None:
    rt = make_runtime()
    receipt_id = _preflight(rt)
    _seed_stale(rt, CARD_A, CARD_B)

    rt.receipts.record_outcome(
        _delivery_request(
            preflight_receipt_ids=[receipt_id],
            used_knowledge_paths=[CARD_A, CARD_B],
            checks=[_check("主检查无归因", knowledge_paths=[])],
            sub_evidence=[
                SubEvidenceItem(
                    subtask_id="sub-1",
                    evidence=["subtask done"],
                    checks=[
                        _check(
                            "子检查归因",
                            evidence=["pytest tests/sub: 3 passed"],
                            knowledge_paths=[CARD_B],
                        )
                    ],
                )
            ],
        )
    )
    assert _freshness(rt, CARD_B)["freshness_state"] == "fresh"
    assert _freshness(rt, CARD_A)["freshness_state"] == "needs_recheck"


@pytest.mark.parametrize(
    ("origin", "kind", "result"),
    [
        (OutcomeOrigin.REPLAY, VerificationKind.REAL, CheckResult.PASS),
        (OutcomeOrigin.SYNTHETIC, VerificationKind.REAL, CheckResult.PASS),
        (OutcomeOrigin.NATURAL, VerificationKind.TEST, CheckResult.PASS),
        (OutcomeOrigin.NATURAL, VerificationKind.STATIC, CheckResult.PASS),
        (OutcomeOrigin.NATURAL, VerificationKind.REAL, CheckResult.FAIL),
        (OutcomeOrigin.NATURAL, VerificationKind.REAL, CheckResult.UNKNOWN),
    ],
)
def test_non_natural_non_real_or_non_pass_check_does_not_renew(make_runtime, origin, kind, result) -> None:
    rt = make_runtime()
    receipt_id = _preflight(rt)
    _seed_stale(rt, CARD_A)

    rt.receipts.record_outcome(
        _delivery_request(
            preflight_receipt_ids=[receipt_id],
            used_knowledge_paths=[CARD_A],
            origin=origin,
            checks=[
                _check("基准检查不关联知识", evidence=["pytest -q: 1 passed"], knowledge_paths=[]),
                _check(
                    "不续期",
                    kind=kind,
                    result=result,
                    evidence=["ran something"],
                    knowledge_paths=[CARD_A],
                    required=False,
                ),
            ],
        )
    )
    assert _freshness(rt, CARD_A)["freshness_state"] == "needs_recheck"
    assert _freshness(rt, CARD_A)["last_verified_at"] == "2020-01-01"


def test_real_pass_without_evidence_is_refused_and_renews_nothing(make_runtime) -> None:
    rt = make_runtime()
    receipt_id = _preflight(rt)
    _seed_stale(rt, CARD_A)

    with pytest.raises(OutcomeGateError, match="without evidence"):
        rt.receipts.record_outcome(
            _delivery_request(
                preflight_receipt_ids=[receipt_id],
                used_knowledge_paths=[CARD_A],
                checks=[
                    _check(
                        "空证据",
                        evidence=["  "],
                        knowledge_paths=[CARD_A],
                    )
                ],
            )
        )
    assert _freshness(rt, CARD_A)["freshness_state"] == "needs_recheck"


def test_misbound_or_invalid_knowledge_path_is_refused(make_runtime) -> None:
    rt = make_runtime()
    receipt_id = _preflight(rt)
    _seed_stale(rt, CARD_A, CARD_B)

    with pytest.raises(OutcomeGateError, match="mis-bound knowledge attribution"):
        rt.receipts.record_outcome(
            _delivery_request(
                preflight_receipt_ids=[receipt_id],
                used_knowledge_paths=[CARD_A],
                checks=[_check(knowledge_paths=[CARD_B])],
            )
        )

    with pytest.raises(OutcomeGateError, match="invalid knowledge path"):
        rt.receipts.record_outcome(
            _delivery_request(
                preflight_receipt_ids=[receipt_id],
                used_knowledge_paths=[CARD_A],
                checks=[_check(knowledge_paths=["D:/elsewhere/card-a.md"])],
            )
        )
    assert _freshness(rt, CARD_A)["freshness_state"] == "needs_recheck"


def test_legacy_delivery_fingerprint_and_replay_stay_valid(make_runtime) -> None:
    rt = make_runtime()
    receipt_id = _preflight(rt)
    req = _delivery_request(preflight_receipt_ids=[receipt_id])
    first = rt.receipts.record_outcome(req)
    history = rt.db.delivery_history("deliv-attr")
    assert len(history) == 1

    # The fingerprint an old process computed before `knowledge_paths` existed: the check
    # dict carries no such key. The new empty default must produce the same digest.
    old_check = {
        "name": "real check",
        "result": "pass",
        "kind": "real",
        "required": True,
        "evidence": ["pytest -q: 12 passed"],
        "rule_id": None,
        "note": "",
    }
    expected = canonical_hash(
        {
            "delivery_id": "deliv-attr",
            "delivery_version": "1",
            "session_key": "claude-code:sess-1",
            "status": "success",
            "preflight_receipt_ids": [receipt_id],
            "sub_evidence": [],
            "open_items": [],
            "user_confirmation_status": "unknown",
            "overall_accepted": True,
            "origin": "natural",
            "summary": "delivery verified",
            "checks": [old_check],
            "applied_rule_ids": [],
            "used_knowledge_paths": [],
            "used_skills": [],
            "artifacts": [],
            "rule_attributions": [],
        }
    )
    assert history[0]["fingerprint"] == expected

    replay = rt.receipts.record_outcome(req)
    assert replay.duplicate is True
    assert replay.outcome_id == first.outcome_id
    assert replay.receipt_hash == first.receipt_hash
    assert rt.db.count_outcomes() == 1

    # Explicit attribution is part of the fingerprint: the same version with a new
    # attribution is different evidence and must be submitted under a new version.
    with pytest.raises(OutcomeGateError, match="different evidence"):
        rt.receipts.record_outcome(
            _delivery_request(
                preflight_receipt_ids=[receipt_id],
                used_knowledge_paths=[CARD_A],
                checks=[_check(knowledge_paths=[CARD_A])],
            )
        )


def test_old_outcome_row_without_knowledge_paths_is_still_readable(make_runtime) -> None:
    rt = make_runtime()
    receipt_id = _preflight(rt)
    first = rt.receipts.record_outcome(_delivery_request(preflight_receipt_ids=[receipt_id]))
    old_check = {
        "name": "real check",
        "result": "pass",
        "kind": "real",
        "required": True,
        "evidence": ["pytest -q: 12 passed"],
        "rule_id": None,
        "note": "",
    }
    with rt.db.connect() as conn:
        conn.execute(
            "UPDATE outcomes SET checks_json = ? WHERE outcome_id = ?",
            (json.dumps([old_check], ensure_ascii=False), first.outcome_id),
        )
    stored = next(o for o in rt.db.list_outcomes(limit=5) if o.outcome_id == first.outcome_id)
    assert len(stored.checks) == 1
    assert stored.checks[0].knowledge_paths == []
