"""经验候选：P02 分类、确定性校验去重、P03 实际候选指导（feat-experience-feedback-loop 引擎 A）。

全部为虚构示例，不含真实会话、项目或路径。
"""
from __future__ import annotations

import json

from ai_flywheel.adapters.runners import (
    _build_p02_prompt,
    _build_p03_prompt,
    normalize_experience_candidates,
)
from ai_flywheel.adapters.runners.outcomes import _review_from_runner_output
from ai_flywheel.adapters.runners.prompts import p03_has_writable_input
from ai_flywheel.core.experience import (
    EXPERIENCE_KINDS,
    dedupe_experience_candidates,
    experience_dedupe_key,
    validate_experience_candidate,
)


def _candidate(**overrides):
    base = {
        "session_key": "codex:s1",
        "kind": "correction",
        "root_cause_key": "Skip_Real_Check",
        "scope": ["改动涉及持久化写入"],
        "exclusions": ["只读排查"],
        "positive_examples": ["先运行回归测试再交付"],
        "negative_examples": ["只看日志就宣称通过"],
        "recommended_action": "交付前运行真实回归测试并保留输出",
        "verification_method": "运行 pytest 并核对失败数为零",
        "source": "会话中助手未运行测试即声称通过，被用户指出后补跑",
        "recurrence_condition": "下次准备交付代码改动时",
    }
    base.update(overrides)
    return base


def test_candidate_fields_are_normalized_and_chinese_kinds_map():
    for raw_kind, expected in (
        ("纠偏", "correction"),
        ("执行偏差", "correction"),
        ("新增需求", "new_requirement"),
        ("主动变化", "new_requirement"),
        ("偏好", "preference"),
        ("成功", "success"),
    ):
        extra = (
            {"acceptance_evidence": ["pytest -q: 12 passed"], "verification_kind": "real"}
            if expected == "success"
            else {}
        )
        candidate, reasons = validate_experience_candidate(_candidate(kind=raw_kind, **extra))
        assert reasons == []
        assert candidate is not None
        assert candidate["kind"] == expected in EXPERIENCE_KINDS
        assert candidate["root_cause_key"] == "skip-real-check"


def test_unknown_or_missing_kind_is_refused_not_defaulted():
    candidate, reasons = validate_experience_candidate(_candidate(kind="mystery"))
    assert candidate is None
    assert "KIND_UNKNOWN" in reasons
    candidate, reasons = validate_experience_candidate(_candidate(kind=""))
    assert candidate is None
    assert "KIND_MISSING" in reasons


def test_required_experience_content_fields_are_enforced():
    for field, code in (
        ("scope", "SCOPE_MISSING"),
        ("exclusions", "EXCLUSIONS_MISSING"),
        ("positive_examples", "POSITIVE_EXAMPLES_MISSING"),
        ("negative_examples", "NEGATIVE_EXAMPLES_MISSING"),
        ("recommended_action", "RECOMMENDED_ACTION_MISSING"),
        ("verification_method", "VERIFICATION_METHOD_MISSING"),
        ("source", "SOURCE_MISSING"),
        ("recurrence_condition", "RECURRENCE_CONDITION_MISSING"),
        ("root_cause_key", "ROOT_CAUSE_KEY_MISSING"),
    ):
        candidate, reasons = validate_experience_candidate(_candidate(**{field: ""}))
        assert candidate is None
        assert code in reasons


def test_success_without_acceptance_evidence_is_refused_not_reclassified():
    base = _candidate(kind="success")
    candidate, reasons = validate_experience_candidate(base)
    assert candidate is None
    assert "SUCCESS_ACCEPTANCE_EVIDENCE_MISSING" in reasons
    assert "SUCCESS_VERIFICATION_KIND_INVALID" in reasons

    # A model's guess is never acceptance evidence.
    guessed, reasons = validate_experience_candidate(
        _candidate(
            kind="success",
            acceptance_evidence=["模型认为应该已经通过"],
            verification_kind="real",
        )
    )
    assert guessed is None
    assert "SUCCESS_GUESS_EVIDENCE" in reasons

    # Unknown verification kind is refused even when evidence text is present.
    unknown, reasons = validate_experience_candidate(
        _candidate(kind="success", acceptance_evidence=["看起来没问题"], verification_kind="unknown")
    )
    assert unknown is None
    assert "SUCCESS_VERIFICATION_KIND_INVALID" in reasons

    ok, reasons = validate_experience_candidate(
        _candidate(
            kind="success",
            acceptance_evidence=["pytest -q: 12 passed"],
            verification_kind="test",
        )
    )
    assert reasons == [] and ok is not None
    assert ok["kind"] == "success"
    assert ok["acceptance_evidence"] == ["pytest -q: 12 passed"]
    assert ok["verification_kind"] == "test"


def test_credentials_are_masked_and_normalization_is_idempotent():
    secret = "sk-" + "-".join(["proj", "abcdefghij", "klmnopqrst"])
    raw = _candidate(source=f"会话里出现 {secret}，已纠正")
    first = normalize_experience_candidates([raw])
    assert len(first) == 1
    assert secret not in json.dumps(first, ensure_ascii=False)
    second = normalize_experience_candidates(first)
    assert second == first


def test_dedupe_by_source_root_cause_and_scope():
    first = _candidate()
    same_dup = _candidate(source="同源另一段措辞")
    other_scope = _candidate(scope=["只读排查", "无写入"])
    other_session = _candidate(session_key="codex:s2")
    other_root = _candidate(root_cause_key="other-root")

    out = normalize_experience_candidates([first, same_dup, other_scope, other_session, other_root])
    assert [c["session_key"] for c in out] == ["codex:s1", "codex:s1", "codex:s2", "codex:s1"]
    assert len(out) == 4  # same source+root+scope collapsed; other scope/session/root kept
    assert len(dedupe_experience_candidates([first, same_dup])) == 1
    assert experience_dedupe_key(first) == experience_dedupe_key(same_dup)
    assert experience_dedupe_key(first) != experience_dedupe_key(other_scope)
    assert experience_dedupe_key(first) != experience_dedupe_key(other_session)


def test_malformed_candidates_are_dropped_without_failing_the_review():
    review = _review_from_runner_output(
        {
            "findings": [{"session_key": "codex:s1", "client": "codex", "project": "demo", "title": "核对", "worthy": True}],
            "experience_candidates": [
                "not-an-object",
                _candidate(),
                _candidate(kind="success"),  # no acceptance evidence
                _candidate(kind="成功", acceptance_evidence=["npm test: 9 passed"], verification_kind="test"),
            ],
        },
        source="model",
        phase="daily",
        sessions_sent=1,
        output_chars=400,
        repair_attempted=False,
        cache_file=None,
        cache_hit=False,
    )
    kinds = [c["kind"] for c in review["experience_candidates"]]
    assert kinds == ["correction", "success"]
    assert review["experience_candidates"][0]["session_key"] == "codex:s1"


def test_review_without_candidates_carries_an_empty_list():
    review = _review_from_runner_output(
        {"findings": [{"session_key": "codex:s1", "client": "codex", "project": "demo", "title": "核对", "worthy": True}]},
        source="model",
        phase="daily",
        sessions_sent=1,
        output_chars=120,
        repair_attempted=False,
        cache_file=None,
        cache_hit=False,
    )
    assert review["experience_candidates"] == []


def test_p02_prompt_classifies_the_four_kinds_and_requires_success_evidence():
    prompt = _build_p02_prompt([], [], None, "daily")
    for needle in (
        "EXPERIENCE CANDIDATES",
        "correction",
        "new_requirement",
        "preference",
        "success",
        "must NOT be emitted",
        "model inference is never acceptance",
        '"experience_candidates":',
        '"root_cause_key":"kebab-case-key"',
        '"acceptance_evidence":["验收证据"]',
    ):
        assert needle in prompt, needle
    payload = json.loads(prompt.rsplit("\n\n", 1)[1])
    assert "experience_candidates" not in payload


def test_p03_prompt_uses_actual_candidates_to_guide_dedupe_and_writes():
    good = _candidate()
    review = {
        "findings": [],
        "experience_candidates": [
            good,
            _candidate(kind="success"),  # invalid, filtered before it reaches P03
            _candidate(kind="success", acceptance_evidence=["pytest -q: 5 passed"], verification_kind="test"),
        ],
    }
    prompt = _build_p03_prompt(review, [], [], 5, "lessons/", "daily")
    payload = json.loads(prompt.rsplit("\n\n", 1)[1])
    assert "experience_candidates" in payload
    assert [c["kind"] for c in payload["experience_candidates"]] == ["correction", "success"]
    assert "EXPERIENCE CANDIDATES" in prompt
    assert "deduplicate and guide the writes" in prompt
    assert "never invent acceptance evidence" in prompt
    assert "Candidates still go through" in prompt
    # The contract states when a write is an experience write, and what an unproven claim means.
    assert "An experience write is an item that carries one of these candidates" in prompt
    assert "the engine binds the" in prompt and "do NOT copy the seven candidate fields" in prompt
    assert "An ordinary write omits experience_id" in prompt
    assert 'add "experience_id" (copied verbatim from that entry)' in prompt


def test_p03_prompt_without_candidates_is_unchanged_and_has_no_key():
    prompt = _build_p03_prompt({"findings": []}, [], [], 5, "lessons/", "daily")
    payload = json.loads(prompt.rsplit("\n\n", 1)[1])
    assert "experience_candidates" not in payload
    assert "EXPERIENCE CANDIDATES" not in prompt


def test_candidates_alone_count_as_p03_writable_input():
    assert p03_has_writable_input({"findings": [{"worthy": False}], "experience_candidates": [_candidate()]}) is True
    # An invalid success-only candidate is filtered, so it is not a writable input.
    assert p03_has_writable_input({"findings": [{"worthy": False}], "experience_candidates": [_candidate(kind="success")]}) is False
