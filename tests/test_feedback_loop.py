"""Regression gates for scoped recurrence and approved experience writes."""

import pytest

from ai_flywheel.adapters.runners.experience import bind_experience_writes, bind_experiences
from ai_flywheel.core.experience_feedback import (
    diagnose, experience_metrics, project_experience, shadow_ranking,
)
from ai_flywheel.core.receipts import OutcomeGateError
from ai_flywheel.models import OutcomeCheck, OutcomeStatus, PreflightRequest, RecordOutcomeRequest
from ai_flywheel.storage.db.session_repo import review_evidence


def observation(result="fail", **overrides):
    data = dict(root_cause_key="check", scope="visible", history_ref="issue-1",
                applicable=True, opportunity=True, path="guide.md")
    data.update(overrides)
    return OutcomeCheck(name="verify", result=result, kind="real",
                        evidence=["row count observed"], experience=data)


@pytest.mark.parametrize("stage,expected", [
    ("captured", "R01"), ("approved", "R02"), ("recommended", "R03"),
    ("delivered", "R04"), ("read", "R05"), ("adopted", "R06"), ("executed", "R07"),
    ("invalid_method", "R08"), ("missed_check", "R09"), ("unknown", "R10"),
])
def test_recurrence_stage(stage, expected):
    values = {"executed": True}
    if stage in {"invalid_method", "missed_check"}:
        values[stage] = True
    elif stage not in {"recommended", "unknown"}:
        values = {stage: False}
    assert diagnose(observation(**values), stage != "recommended") == ("recurred", expected)


def test_aggregate_scoped_roots_and_separate_unknowns():
    checks = [observation(), observation(), observation(scope="hidden", applicable=False),
              observation(scope="second", scope_change=True), observation(scope="third", opportunity=None),
              observation(scope="fourth", history_ref=""), observation(scope="fifth", result="pass")]
    for check in checks:
        check.experience.path = ""
    data = project_experience(checks, {"guide.md"}, [], set(), None)
    metrics = experience_metrics([{"experience": data}, {}])
    assert metrics["recurred"] == metrics["unobserved"] == metrics["delivery_unknown"] == 1
    assert metrics["excluded"] == 2
    assert metrics["unknown"] == 3
    assert metrics.get("clear", 0) == metrics.get("read", 0) == 0


def test_shadow_is_observation_only_and_keeps_protected_hits():
    hits = [{"doc_path": "other.md", "project_id": "other"}, {"doc_path": "a.md"},
            {"doc_path": "b.md"}, {"doc_path": "old.md", "is_expired": True}]
    samples = [{"experience": {"cards": {"b.md": {"effective": True}}}}] * 2
    rows = shadow_ranking(hits, "task", "demo", samples)
    assert [r["path"] for r in rows if not r["omit"]] == ["b.md", "a.md"]
    assert hits[0]["doc_path"] == "other.md"
    assert shadow_ranking(hits, "old.md", "demo", samples)[0]["path"] == "old.md"
    assert not any(r["omit"] for r in shadow_ranking(hits, "", "demo", samples, protected=True))


def test_real_receipt_latest_version_bound_and_missing_evidence(make_runtime):
    rt = make_runtime()
    pf = rt.activation.preflight_activate(PreflightRequest(client="codex", session_id="x", task="count"))
    check = observation("pass", delivered=True, read=True, adopted=True, executed=True)
    check.knowledge_paths = ["guide.md"]
    req = RecordOutcomeRequest(client="codex", session_id="x", delivery_id="test-delivery",
                               delivery_version="1", preflight_receipt_id=pf.receipt_id,
                               used_knowledge_paths=["guide.md"], status="success", checks=[check])
    with pytest.raises(OutcomeGateError):
        rt.receipts.record_outcome(req)
    assert not rt.db.delivery_history(req.delivery_id)
    check.experience.delivered = None
    first = rt.receipts.record_outcome(req)
    assert rt.receipts.record_outcome(req).duplicate
    assert rt.db.get_outcome(first.outcome_id).checks[0].experience.executed
    assert experience_metrics(rt.db.experience_deliveries())["effective"] == 1
    ledger = review_evidence(rt.cfg.db_path, {"codex:x"})
    assert ledger["codex:x"][0]["verified"] == ["verify"]
    req.delivery_version = "2"
    req.status = OutcomeStatus.FAILED
    req.checks = [observation(adopted=True, executed=True, invalid_method=True)]
    rt.receipts.record_outcome(req)
    metrics = experience_metrics(rt.db.experience_deliveries())
    assert metrics["deliveries"] == metrics["recurred"] == metrics["review"] == 1
    assert metrics["effective"] == 0
    assert review_evidence(rt.cfg.db_path, {"codex:x"})["codex:x"][0]["verified"] == []


def test_bind_parent_children_reject_invented_method_and_deduplicate_writes():
    item = dict(session_key="p", source="out-1", root_cause_key="check", scope=["range"],
                kind="success", verification_kind="real", acceptance_evidence=["count"],
                exclusions=["other"], positive_examples=["yes"], negative_examples=["no"],
                recommended_action="sum", verification_method="run", recurrence_condition="new")
    correction = {**item, "kind": "correction"}
    review = {"experience_candidates": [
        item, {**item, "source": "forged"}, correction, {**correction, "session_key": "c"},
        {**item, "kind": "preference"}, {**item, "kind": "new_requirement"},
    ]}
    evidence = dict(outcome="out-1", verified=["count"], first=True, confirmation="confirmed")
    bind_experiences(review, {"p", "c"}, {"p": [evidence], "c": [evidence]})
    candidates = review["experience_candidates"]
    assert len(candidates) == len(review["scope_observations"]) == 2
    assert review["experience_counts"] == {"refused": 1, "merged": 1}
    ref = candidates[0]["experience_id"]
    write = dict(experience_id=ref, source_session_keys=["p"],
                 content_preview="range other yes no sum run new")
    parsed = {"planned_writes": [write, write]}
    assert bind_experience_writes(parsed, candidates, set())["planned_writes"] == [write]
    assert bind_experience_writes(parsed, candidates, {ref})["planned_writes"] == []
    with pytest.raises(ValueError):
        bind_experience_writes(parsed, [], set())
    write["content_preview"] = "incomplete"
    with pytest.raises(ValueError):
        bind_experience_writes(parsed, candidates, set())

def test_unknown_execution_and_untagged_write_do_not_count():
    cards = project_experience([observation("pass", adopted=True)], set(),
                               ["guide.md"], {"guide.md"}, None)["cards"]
    assert not cards["guide.md"]["effective"]
    # An ordinary write for a reviewed session stays untagged and is not an experience write;
    # a tagged write must still name a candidate bound to its own source sessions.
    untagged = {"target_kind": "knowledge_doc", "source_session_keys": ["p"]}
    candidates = [dict(session_key="p", scope=["range"], kind="correction")]
    assert bind_experience_writes({"planned_writes": [untagged]}, candidates, set()) == {
        "planned_writes": [untagged]
    }
    with pytest.raises(ValueError, match="Unknown or misbound"):
        bind_experience_writes(
            {"planned_writes": [{"experience_id": "exp-unknown", "source_session_keys": ["p"]}]},
            candidates, set(),
        )
