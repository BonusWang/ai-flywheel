"""Regression gates for scoped recurrence and approved experience writes."""

import json

import pytest

from ai_flywheel.adapters.runners.clients import OpenAICompatibleRunner
from ai_flywheel.adapters.runners.experience import (
    EXPERIENCE_CARRY_FIELDS,
    bind_experience_writes,
    bind_experiences,
)
from ai_flywheel.core.experience_feedback import (
    diagnose, experience_metrics, project_experience, shadow_ranking,
)
from ai_flywheel.core.receipts import OutcomeGateError
from ai_flywheel.models import (
    NodeExecution,
    NodeStatus,
    OutcomeCheck,
    OutcomeStatus,
    PreflightRequest,
    RecordOutcomeRequest,
    RegisterSessionRequest,
    RunStatus,
    WorkflowRunRecord,
)
from ai_flywheel.storage.db.session_repo import review_evidence, settled_experiences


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


# ---------------------------------------------------------------- experience writes in a plan
# An `experience_id` on a planned write claims that the write carries one P02 experience
# candidate whole. What happens to a claim that does not hold is the contract under test:
# the claim is dropped and put on record, the write stays in the plan as an ordinary one,
# and the batch is never lost over it. The examples below are fictional.


def _candidate(session_key="p", **overrides):
    """A complete correction candidate, in the shape P02 validates."""
    base = dict(
        session_key=session_key,
        kind="correction",
        root_cause_key="skip-real-check",
        scope=["交付代码改动"],
        exclusions=["只读排查"],
        positive_examples=["先运行回归测试再交付"],
        negative_examples=["只看日志就宣称通过"],
        recommended_action="交付前运行真实回归测试",
        verification_method="运行 pytest 并核对失败数为零",
        source="会话中被用户指出后补跑",
        recurrence_condition="下次准备交付代码改动时",
    )
    base.update(overrides)
    return base


def _bound(candidates, keys):
    """``candidates`` bound the way P02 binds them: each with its ``experience_id``."""
    review = {"experience_candidates": [dict(item) for item in candidates]}
    bind_experiences(review, set(keys), {key: [] for key in keys})
    return review["experience_candidates"]


#: How a practice card states each carried field, in the order the contract reads them.
_CARD_LINES = (
    ("scope", "- 适用：{}"),
    ("exclusions", "- 排除：{}"),
    ("positive_examples", "- 正例：{}"),
    ("negative_examples", "- 反例：{}"),
    ("recommended_action", "- 推荐动作：{}"),
    ("verification_method", "- 验证：{}"),
    ("recurrence_condition", "- 复发条件：{}"),
)


def _card(candidate, path, *, omit=()):
    """A practice card for the candidate's session, carrying every field but those in ``omit``."""
    lines = [
        line.format("；".join(candidate[field] if isinstance(candidate[field], list) else [candidate[field]]))
        for field, line in _CARD_LINES
        if field not in omit
    ]
    return {
        "target_kind": "knowledge_doc",
        "action": "create",
        "title": "交付前跑真实回归",
        "summary": "记录一次只看日志就声称通过的纠偏",
        "relative_path": path,
        "source_session_keys": [candidate["session_key"]],
        "content_preview": (
            "---\ntitle: 交付前跑真实回归\nfreshness_tier: evolving\nlast_verified: 2026-12-25\n"
            "valid_until: 2027-03-25\n---\n\n# 交付前跑真实回归\n\n## 做法\n" + "\n".join(lines) + "\n"
        ),
    }


def _carrying(candidate, **extra):
    """The plainest write that carries every field of ``candidate`` verbatim."""
    parts = [
        *candidate["scope"], *candidate["exclusions"], *candidate["positive_examples"],
        *candidate["negative_examples"], candidate["recommended_action"],
        candidate["verification_method"], candidate["recurrence_condition"],
    ]
    return {
        "target_kind": "knowledge_doc", "action": "create", "title": "经验卡", "summary": "摘要",
        "relative_path": "lessons/card.md", "source_session_keys": [candidate["session_key"]],
        "content_preview": "；".join(parts), **extra,
    }


class _Gateway:
    """Stands in for the model gateway: a canned review for P02, a canned plan for P03."""

    def __init__(self, review: dict, plan: dict) -> None:
        self.review = json.dumps(review, ensure_ascii=False)
        self.plan = json.dumps(plan, ensure_ascii=False)

    def __call__(self, prompt: str, system_prompt: str) -> str:
        return self.review if prompt.startswith("You are the P02 Review Worker") else self.plan


def _node(run: WorkflowRunRecord, node_id: str) -> NodeExecution:
    return next(n for n in run.nodes if n.node_id == node_id)


def _events(rt, run: WorkflowRunRecord, event_type: str) -> list[dict]:
    return [
        e for e in rt.db.list_audit_events(entity_type="workflow_run", entity_id=run.run_id, limit=50)
        if e["event_type"] == event_type
    ]


def test_bound_write_is_counted_once_and_a_settled_experience_is_not_rewritten():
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
    # The same experience twice in one plan is bound once.
    assert bind_experience_writes(parsed, candidates, set()) == ({"planned_writes": [write]}, [])
    # An experience an earlier approved batch already wrote is not written twice.
    assert bind_experience_writes(parsed, candidates, {ref}) == ({"planned_writes": []}, [])
    assert parsed["planned_writes"] == [write, write]  # the planner's reply is never edited in place


def test_a_claim_that_does_not_hold_drops_the_tag_and_is_on_record():
    (candidate,) = _bound([_candidate()], keys=("p",))
    ref = candidate["experience_id"]
    carrying = dict(_carrying(candidate), experience_id=ref)
    invented = dict(carrying, experience_id="exp-not-of-this-review")
    misbound = dict(carrying, source_session_keys=["c"])
    rule = {
        "target_kind": "flywheel_rule", "action": "register_rule", "experience_id": ref,
        "source_session_keys": ["p"], "rule_payload": {"checklist": [carrying["content_preview"]]},
    }

    planned, dropped = bind_experience_writes(
        {"planned_writes": [invented, misbound, carrying, rule]}, [candidate], set()
    )

    # Each write stays in the plan; only the claim that holds keeps its tag.
    assert [w.get("experience_id") for w in planned["planned_writes"]] == [None, None, ref]
    # `carrying` bound the experience first, so the rule for the same experience is left out.
    assert dropped == [(0, ["EXPERIENCE_UNKNOWN"]), (1, ["EXPERIENCE_SOURCE_MISMATCH"])]
    assert "experience_id" not in planned["planned_writes"][0]
    # A rule carries the candidate in its payload.
    (bound_rule,) = bind_experience_writes({"planned_writes": [rule]}, [candidate], set())[0]["planned_writes"]
    assert bound_rule is rule


def test_a_rule_that_leaves_a_field_out_of_its_payload_is_not_bound():
    (candidate,) = _bound([_candidate()], keys=("p",))
    rule = {
        "target_kind": "flywheel_rule", "action": "register_rule",
        "experience_id": candidate["experience_id"], "source_session_keys": ["p"],
        # The body would carry every field; a rule is read by its payload, which carries none.
        "content_preview": _carrying(candidate)["content_preview"], "rule_payload": {"checklist": ["跑测试"]},
    }

    planned, dropped = bind_experience_writes({"planned_writes": [rule]}, [candidate], set())

    assert "experience_id" not in planned["planned_writes"][0]
    assert dropped == [(0, [f"EXPERIENCE_FIELD_MISSING: {field}" for field in EXPERIENCE_CARRY_FIELDS])]


def test_a_reply_without_a_plan_has_nothing_to_bind():
    assert bind_experience_writes({"planned_writes": "not a list"}, [], set()) == (
        {"planned_writes": "not a list"}, []
    )
    assert bind_experience_writes(None, [], set()) == (None, [])


def test_unknown_execution_and_untagged_write_do_not_count():
    cards = project_experience([observation("pass", adopted=True)], set(),
                               ["guide.md"], {"guide.md"}, None)["cards"]
    assert not cards["guide.md"]["effective"]
    # An ordinary write for a reviewed session is never an experience write.
    untagged = {"target_kind": "knowledge_doc", "source_session_keys": ["p"]}
    assert bind_experience_writes({"planned_writes": [untagged]}, [dict(session_key="p")], set()) == (
        {"planned_writes": [untagged]}, []
    )


def test_planner_keeps_an_unproven_experience_write_and_reports_it(make_runtime):
    rt = make_runtime(runner_mode="api")
    (candidate,) = _bound([_candidate(session_key="codex:s1")], keys=("codex:s1",))
    ref = candidate["experience_id"]
    review = {"findings": [], "experience_candidates": [candidate]}
    rewritten = _card(candidate, "lessons/2026-12-25-card.md", omit=("negative_examples",))
    rewritten["experience_id"] = ref
    runner = OpenAICompatibleRunner(rt.cfg, rt.fs_store)
    runner._call_chat_completion = _Gateway(review, {"planned_writes": [rewritten]})

    outcome = runner.plan_writes_detailed(review, [], 8)

    # The planner paraphrased one field away: that costs the claim, never the plan or the node.
    assert [w.experience_id for w in outcome.planned_writes] == [""]
    assert outcome.diagnostics.kept_count == 1 and outcome.diagnostics.dropped_items == []
    assert outcome.diagnostics.unbound_experience_items == [{
        "index": 0, "target_kind": "knowledge_doc", "action": "create",
        "relative_path": "lessons/2026-12-25-card.md", "title": "交付前跑真实回归",
        "experience_id": ref, "reasons": ["EXPERIENCE_FIELD_MISSING: negative_examples"],
    }]
    assert outcome.diagnostics.to_dict()["unbound_experience_items"] == outcome.diagnostics.unbound_experience_items


def test_p03_passes_with_an_unproven_experience_claim_and_only_the_proven_one_settles(make_runtime, monkeypatch):
    rt = make_runtime(runner_mode="api", approval_mode="smart")
    rt.register_session(RegisterSessionRequest(
        client="codex", session_id="exp-1", title="交付前跑真实回归", project="demo",
        summary="记录一次只看日志就声称通过后被纠偏的交付",
        content="用户：交付前要跑真实回归。助手：只看日志就声称通过，被指出后补跑。",
    ))
    (candidate,) = _bound([_candidate(session_key="codex:exp-1")], keys=("codex:exp-1",))
    ref = candidate["experience_id"]
    finding = {
        "session_key": "codex:exp-1", "client": "codex", "project": "demo", "title": "交付前跑真实回归",
        "worthy": True, "category": "project", "skip_reason": "",
        "facts": ["助手只看日志就声称通过，被用户指出后补跑"], "anomalies": [], "tags": ["demo"],
        "suggest_rule": False,
        "skill_route": {"hit": False, "action": "none", "target_skill": "", "reason": "单次任务"},
    }
    review = {"findings": [finding], "mistakes": [], "dissents": [], "repeated_workflows": [],
              "experience_candidates": [candidate]}
    unproven = _card(candidate, "lessons/2026-12-25-paraphrased.md", omit=("negative_examples",))
    unproven["experience_id"] = ref
    proven = _card(candidate, "lessons/2026-12-25-carried.md")
    proven["experience_id"] = ref
    monkeypatch.setattr(
        OpenAICompatibleRunner, "_call_chat_completion", _Gateway(review, {"planned_writes": [unproven, proven]})
    )

    run = rt.orchestrator.start_run(trigger="test", phase="daily", session_keys=["codex:exp-1"])

    # Before the fix either claim failed the node and the batch wrote nothing.
    assert run.status == RunStatus.PASS, run.error
    assert [(w.relative_path, w.experience_id) for w in run.planned_writes] == [
        ("lessons/2026-12-25-paraphrased.md", ""),
        ("lessons/2026-12-25-carried.md", ref),
    ]
    p03 = _node(run, "P03_ROUTE_PLAN")
    assert p03.status == NodeStatus.PASS
    assert "1 项写入未完整携带经验候选，按普通写入处理" in p03.summary
    (record,) = p03.payload["plan_diagnostics"]["unbound_experience_items"]
    assert (record["index"], record["title"], record["reasons"]) == (
        0, "交付前跑真实回归", ["EXPERIENCE_FIELD_MISSING: negative_examples"]
    )
    (event,) = _events(rt, run, "experience_binding_dropped")
    assert event["actor"] == "p03_plan" and event["payload"]["items"] == [record]
    # Only the write that carried the candidate whole counts as the experience's write.
    assert settled_experiences(rt.cfg.db_path) == {ref}
