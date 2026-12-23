from __future__ import annotations

import json
import threading
import time

import pytest

from ai_flywheel.core.receipts import OutcomeGateError
from ai_flywheel.mcp_server import build_mcp_server
from ai_flywheel.models import (
    CheckResult,
    CreateRuleRequest,
    OutcomeCheck,
    OutcomeStatus,
    PreflightRequest,
    RecordOutcomeRequest,
    SubEvidenceItem,
    UserConfirmationStatus,
    VerificationKind,
)


def _check(
    name: str = "real check",
    *,
    result: CheckResult = CheckResult.PASS,
    kind: VerificationKind = VerificationKind.REAL,
    evidence: list[str] | None = None,
    required: bool = True,
    rule_id: str | None = None,
) -> OutcomeCheck:
    return OutcomeCheck(
        name=name,
        result=result,
        kind=kind,
        required=required,
        evidence=[] if evidence is None else evidence,
        rule_id=rule_id,
    )


def _delivery_request(
    *,
    delivery_id: str = "deliv-1",
    delivery_version: str = "1",
    session_key: str = "",
    session_id: str = "sess-1",
    client: str = "claude-code",
    status: OutcomeStatus = OutcomeStatus.SUCCESS,
    checks: list[OutcomeCheck] | None = None,
    preflight_receipt_ids: list[str] | None = None,
    sub_evidence: list[SubEvidenceItem] | None = None,
    open_items: list[str] | None = None,
    user_confirmation_status: UserConfirmationStatus = UserConfirmationStatus.UNKNOWN,
    applied_rule_ids: list[str] | None = None,
    summary: str = "delivery verified",
) -> RecordOutcomeRequest:
    return RecordOutcomeRequest(
        client=client,
        session_id=session_id,
        session_key=session_key,
        status=status,
        summary=summary,
        checks=checks if checks is not None else [_check(evidence=["pytest -q: 12 passed"])],
        applied_rule_ids=applied_rule_ids or [],
        delivery_id=delivery_id,
        delivery_version=delivery_version,
        preflight_receipt_ids=preflight_receipt_ids or [],
        sub_evidence=sub_evidence or [],
        open_items=open_items or [],
        user_confirmation_status=user_confirmation_status,
    )


def _rule(rt, rule_id: str = "rule-delivery") -> str:
    rt.activation.register_rule(
        CreateRuleRequest(
            rule_id=rule_id,
            title="Delivery evidence rule",
            triggers=["delivery"],
            checklist=["run real check"],
        )
    )
    return rule_id


def _preflight(rt, session_id: str = "sess-1", client: str = "claude-code") -> str:
    resp = rt.activation.preflight_activate(
        PreflightRequest(task="deliver evidence change", client=client, session_id=session_id)
    )
    return resp.receipt_id


def test_same_delivery_version_replays_without_double_credit(make_runtime) -> None:
    rt = make_runtime()
    rule_id = _rule(rt)
    receipt_id = _preflight(rt)
    req = _delivery_request(
        checks=[_check(evidence=["pytest: 12 passed"], rule_id=rule_id)],
        applied_rule_ids=[rule_id],
        preflight_receipt_ids=[receipt_id],
    )
    first = rt.receipts.record_outcome(req)
    assert first.duplicate is False
    assert first.first_acceptance is True
    assert first.overall_accepted is True
    assert first.delivery_id == "deliv-1"
    assert first.delivery_version == "1"
    assert first.session_key == "claude-code:sess-1"
    assert rt.db.get_rule(rule_id).natural_pass_count == 1
    assert rt.db.count_outcomes() == 1

    replay = rt.receipts.record_outcome(req)
    assert replay.duplicate is True
    assert replay.first_acceptance is False
    assert replay.overall_accepted is True
    assert replay.outcome_id == first.outcome_id
    assert replay.receipt_hash == first.receipt_hash
    assert rt.db.get_rule(rule_id).natural_pass_count == 1
    assert rt.db.count_outcomes() == 1

    stored = rt.db.list_outcomes(limit=5)
    assert len(stored) == 1
    assert stored[0].delivery_id == "deliv-1"
    assert stored[0].delivery_version == "1"
    assert stored[0].first_acceptance is True
    assert stored[0].preflight_receipt_ids == [receipt_id]

    # Same version with conflicting evidence is rejected and changes nothing.
    with pytest.raises(OutcomeGateError, match="different evidence"):
        rt.receipts.record_outcome(
            _delivery_request(
                checks=[_check(evidence=["pytest: 13 passed"], rule_id=rule_id)],
                applied_rule_ids=[rule_id],
                preflight_receipt_ids=[receipt_id],
                summary="changed payload",
            )
        )
    assert rt.db.count_outcomes() == 1

    # A new version is a new record, but it is no longer the first overall acceptance.
    second_version = rt.receipts.record_outcome(
        _delivery_request(
            delivery_version="2",
            checks=[_check(evidence=["pytest: 13 passed"], rule_id=rule_id)],
            applied_rule_ids=[rule_id],
            preflight_receipt_ids=[receipt_id],
        )
    )
    assert second_version.duplicate is False
    assert second_version.overall_accepted is True
    assert second_version.first_acceptance is False
    assert second_version.outcome_id != first.outcome_id
    assert rt.db.count_outcomes() == 2
    assert rt.db.get_rule(rule_id).natural_pass_count == 2
    metrics = rt.db.delivery_metrics()
    assert metrics["total"] == 1
    assert metrics["first_decisions"] == 1
    assert metrics["first_passed"] == 1
    assert metrics["first_pass_rate"] == 100.0
    assert metrics["pending_confirmation"] == 0


def test_partial_item_pass_is_not_overall_acceptance(make_runtime) -> None:
    rt = make_runtime()
    receipt_id = _preflight(rt)
    partial = rt.receipts.record_outcome(
        _delivery_request(
            status=OutcomeStatus.PARTIAL,
            preflight_receipt_ids=[receipt_id],
            checks=[
                _check(
                    name="unit test",
                    kind=VerificationKind.TEST,
                    result=CheckResult.PASS,
                    evidence=["pytest: 8 passed"],
                ),
                _check(
                    name="integration check",
                    kind=VerificationKind.TEST,
                    result=CheckResult.FAIL,
                    evidence=["500 response"],
                ),
            ],
            open_items=["integration endpoint still failing"],
        )
    )
    assert partial.overall_accepted is False
    assert partial.first_acceptance is False
    assert [c.name for c in partial.checks if c.result == CheckResult.PASS] == ["unit test"]
    assert partial.open_items == ["integration endpoint still failing"]
    stored = rt.db.get_outcome(partial.outcome_id)
    assert stored is not None and stored.overall_accepted is False


def test_delivery_success_requires_evidence_no_open_items_and_confirmation(make_runtime) -> None:
    rt = make_runtime()
    receipt_id = _preflight(rt)

    with pytest.raises(OutcomeGateError, match="at least one required check"):
        rt.receipts.record_outcome(
            _delivery_request(checks=[], preflight_receipt_ids=[receipt_id])
        )

    with pytest.raises(OutcomeGateError, match="requires evidence"):
        rt.receipts.record_outcome(
            _delivery_request(
                checks=[
                    _check(
                        kind=VerificationKind.TEST,
                        evidence=[],
                    )
                ],
                preflight_receipt_ids=[receipt_id],
            )
        )

    with pytest.raises(OutcomeGateError, match="real verification pass without evidence"):
        rt.receipts.record_outcome(
            _delivery_request(
                checks=[_check(kind=VerificationKind.REAL, evidence=[])],
                preflight_receipt_ids=[receipt_id],
            )
        )

    with pytest.raises(OutcomeGateError, match="open_items"):
        rt.receipts.record_outcome(
            _delivery_request(
                preflight_receipt_ids=[receipt_id],
                open_items=["unresolved migration"],
            )
        )

    with pytest.raises(OutcomeGateError, match="user_confirmation_status"):
        rt.receipts.record_outcome(
            _delivery_request(
                preflight_receipt_ids=[receipt_id],
                user_confirmation_status=UserConfirmationStatus.PENDING,
            )
        )

    with pytest.raises(OutcomeGateError, match="sub-evidence check"):
        rt.receipts.record_outcome(
            _delivery_request(
                preflight_receipt_ids=[receipt_id],
                sub_evidence=[
                    SubEvidenceItem(
                        subtask_id="sub-1",
                        session_key="claude-code:child",
                        checks=[
                            _check(
                                name="child check",
                                result=CheckResult.FAIL,
                                kind=VerificationKind.TEST,
                                evidence=["child failed"],
                            )
                        ],
                    )
                ],
            )
        )

    with pytest.raises(OutcomeGateError, match="real verification pass without evidence"):
        rt.receipts.record_outcome(
            _delivery_request(
                preflight_receipt_ids=[receipt_id],
                sub_evidence=[
                    SubEvidenceItem(
                        subtask_id="sub-1",
                        session_key="claude-code:child",
                        checks=[_check(name="child real", kind=VerificationKind.REAL, evidence=[])],
                    )
                ],
            )
        )

    accepted = rt.receipts.record_outcome(
        _delivery_request(
            preflight_receipt_ids=[receipt_id],
            user_confirmation_status=UserConfirmationStatus.CONFIRMED,
            sub_evidence=[
                SubEvidenceItem(
                    subtask_id="sub-1",
                    session_key="claude-code:child",
                    summary="child run",
                    checks=[
                        _check(
                            name="child test",
                            kind=VerificationKind.TEST,
                            evidence=["pytest: 4 passed"],
                        )
                    ],
                )
            ],
        )
    )
    assert accepted.overall_accepted is True
    assert accepted.first_acceptance is True
    assert accepted.user_confirmation_status == UserConfirmationStatus.CONFIRMED
    assert accepted.sub_evidence[0].subtask_id == "sub-1"


def test_preflight_misbinding_and_unknown_receipt_are_rejected(make_runtime) -> None:
    rt = make_runtime()
    other_session_receipt = _preflight(rt, session_id="sess-other")
    own_receipt = _preflight(rt, session_id="sess-1")

    with pytest.raises(OutcomeGateError, match="does not exist"):
        rt.receipts.record_outcome(
            _delivery_request(preflight_receipt_ids=["pf-missing"])
        )

    with pytest.raises(OutcomeGateError, match="belongs to session"):
        rt.receipts.record_outcome(
            _delivery_request(preflight_receipt_ids=[other_session_receipt])
        )

    # legacy single receipt field is validated too when delivery mode is on
    with pytest.raises(OutcomeGateError, match="belongs to session"):
        rt.receipts.record_outcome(
            RecordOutcomeRequest(
                client="claude-code",
                session_id="sess-1",
                status=OutcomeStatus.SUCCESS,
                summary="misbound legacy field",
                checks=[_check(evidence=["ok"])],
                preflight_receipt_id=other_session_receipt,
                delivery_id="deliv-1",
                delivery_version="1",
            )
        )

    ok = rt.receipts.record_outcome(
        _delivery_request(preflight_receipt_ids=[own_receipt])
    )
    assert ok.overall_accepted is True


def test_main_task_session_key_normalizes_duplicate_prefix(make_runtime) -> None:
    rt = make_runtime()
    receipt_id = _preflight(rt, session_id="sess-9")

    first = rt.receipts.record_outcome(
        _delivery_request(
            delivery_id="deliv-norm",
            delivery_version="1",
            session_id="",
            session_key="claude-code:claude-code:sess-9",
            preflight_receipt_ids=[receipt_id],
        )
    )
    assert first.session_key == "claude-code:sess-9"
    assert rt.db.get_preflight_receipt_binding(receipt_id)["session_id"] == "sess-9"

    second = rt.receipts.record_outcome(
        _delivery_request(
            delivery_id="deliv-norm",
            delivery_version="2",
            session_id="claude-code:sess-9",
            session_key="",
            preflight_receipt_ids=[receipt_id],
        )
    )
    assert second.session_key == "claude-code:sess-9"


def test_concurrent_replay_counts_only_once(make_runtime, monkeypatch) -> None:
    rt = make_runtime()
    rule_id = _rule(rt, "rule-concurrent")
    receipt_id = _preflight(rt)
    original_revalidate = rt.activation.revalidate_from_outcome

    def slow_revalidate(outcome):
        time.sleep(0.2)
        return original_revalidate(outcome)

    monkeypatch.setattr(rt.activation, "revalidate_from_outcome", slow_revalidate)
    barrier = threading.Barrier(2)
    results: list = []
    errors: list = []

    def worker() -> None:
        request = _delivery_request(
            delivery_id="deliv-race",
            checks=[_check(evidence=["pytest: 3 passed"], rule_id=rule_id)],
            applied_rule_ids=[rule_id],
            preflight_receipt_ids=[receipt_id],
        )
        barrier.wait(timeout=5)
        try:
            results.append(rt.receipts.record_outcome(request))
        except Exception as exc:  # pragma: no cover - surfaced by the assertion below
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=15)

    assert errors == []
    assert len(results) == 2
    assert len({record.outcome_id for record in results}) == 1
    assert sorted(record.duplicate for record in results) == [False, True]
    assert rt.db.count_outcomes() == 1
    assert rt.db.get_rule(rule_id).natural_pass_count == 1


@pytest.mark.asyncio
async def test_mcp_record_outcome_exposes_delivery_fields_and_legacy_still_works(make_runtime) -> None:
    rt = make_runtime()
    mcp = build_mcp_server(rt)
    tool_map = {tool.name: tool for tool in await mcp.list_tools()}
    tool = tool_map["flywheel_record_outcome"]
    schema = tool.input_schema
    properties = schema.get("properties", {})
    for field in (
        "delivery_id",
        "delivery_version",
        "preflight_receipt_ids",
        "sub_evidence",
        "open_items",
        "user_confirmation_status",
    ):
        assert field in properties
    schema_json = json.dumps(schema)
    assert "OutcomeCheck" in schema_json and "VerificationKind" in schema_json

    # Legacy call without any delivery field keeps the old response shape.
    legacy = rt.receipts.record_outcome(
        RecordOutcomeRequest(
            session_key="codex:legacy",
            client="codex",
            status=OutcomeStatus.SUCCESS,
            summary="legacy success",
        )
    )
    assert legacy.delivery_id == ""
    assert legacy.overall_accepted is True
    legacy_stored = rt.db.get_outcome(legacy.outcome_id)
    assert legacy_stored is not None
    assert legacy_stored.delivery_id == ""
    assert legacy_stored.overall_accepted is True

    # MCP call with delivery fields records and returns the delivery metadata.
    receipt_id = _preflight(rt, session_id="sess-mcp")
    result = await mcp.call_tool(
        "flywheel_record_outcome",
        {
            "status": "success",
            "summary": "mcp delivery",
            "checks": [
                {
                    "name": "mcp check",
                    "result": "pass",
                    "kind": "real",
                    "evidence": ["observed 200"],
                }
            ],
            "client": "claude-code",
            "session_id": "sess-mcp",
            "delivery_id": "deliv-mcp",
            "delivery_version": "1",
            "preflight_receipt_ids": [receipt_id],
            "sub_evidence": [
                {
                    "subtask_id": "sub",
                    "evidence": ["child log"],
                }
            ],
            "open_items": [],
            "user_confirmation_status": "confirmed",
        },
    )
    assert result is not None
    stored = rt.db.list_outcomes(limit=5)
    delivery_row = next(row for row in stored if row.delivery_id == "deliv-mcp")
    assert delivery_row.overall_accepted is True
    assert delivery_row.first_acceptance is True
    assert delivery_row.user_confirmation_status == UserConfirmationStatus.CONFIRMED


def test_rollback_then_retry_credits_once(make_runtime, monkeypatch):
    rt = make_runtime()
    rule = _rule(rt)
    request = _delivery_request(
        checks=[_check(evidence=["verified"], rule_id=rule)],
        applied_rule_ids=[rule, rule],
        preflight_receipt_ids=[_preflight(rt)],
    )

    def interrupt(*args):
        raise RuntimeError("interrupted")

    with monkeypatch.context() as m:
        m.setattr(rt.db, "record_delivery_version", interrupt)
        with pytest.raises(RuntimeError, match="interrupted"):
            rt.receipts.record_outcome(request)
    assert rt.db.count_outcomes() == 0
    assert rt.db.get_rule(rule).natural_pass_count == 0
    assert rt.db.delivery_history(request.delivery_id) == []
    rt.receipts.record_outcome(request)
    assert rt.db.get_rule(rule).natural_pass_count == 1
    assert rt.db.count_outcomes() == 1


def test_rework_does_not_count_as_first_pass(make_runtime):
    rt = make_runtime()
    ids = [_preflight(rt)]
    rt.receipts.record_outcome(_delivery_request(status=OutcomeStatus.PARTIAL, preflight_receipt_ids=ids))
    fixed = rt.receipts.record_outcome(_delivery_request(delivery_version="2", preflight_receipt_ids=ids))
    assert fixed.overall_accepted and not fixed.first_acceptance
    metrics = rt.db.delivery_metrics()
    assert metrics["first_decisions"] == metrics["total"] == 1
    assert metrics["first_pass_rate"] == 0


def test_delivery_requires_main_and_child_identity(make_runtime):
    rt = make_runtime()
    with pytest.raises(OutcomeGateError, match="preflight receipt"):
        rt.receipts.record_outcome(_delivery_request())
    with pytest.raises(OutcomeGateError, match="subtask_id"):
        rt.receipts.record_outcome(_delivery_request(
            preflight_receipt_ids=[_preflight(rt)],
            sub_evidence=[SubEvidenceItem(evidence=["verified"])],
        ))
