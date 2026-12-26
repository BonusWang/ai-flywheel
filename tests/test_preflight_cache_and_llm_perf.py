"""Preflight hot-path caching, P02/P03 LLM token & prefix-cache savings, and incremental FTS5 sync tests."""
from __future__ import annotations

import json
import os
import shutil
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from ai_flywheel.adapters import knowledge_index
from ai_flywheel.adapters.runners import clients as runner_clients
from ai_flywheel.adapters.runners.clients import OpenAICompatibleRunner
from ai_flywheel.adapters.runners.contracts import (
    PLAN_SOURCE_MODEL,
    PLAN_SOURCE_SHORT_CIRCUIT,
    PlanDiagnostics,
    PlanOutcome,
)
from ai_flywheel.adapters.runners.prompts import (
    DEFAULT_WORKER_SYSTEM_PROMPT,
    TODAY_PLACEHOLDER,
    _build_p02_prompt,
    _build_p03_prompt,
    p03_has_writable_input,
    split_prompt_for_prefix_cache,
)
from ai_flywheel.config import FlywheelConfig
from ai_flywheel.core.time_utils import compute_valid_until, shanghai_today_ymd
from ai_flywheel.models import (
    CreateRuleRequest,
    PreflightRequest,
    RuleRecord,
    RuleStatus,
    RunStatus,
    SessionRecord,
    SessionStatus,
)
from ai_flywheel.runtime import FlywheelRuntime

REPO_ROOT = Path(__file__).resolve().parents[1]


def _make_runtime(
    tmp_path: Path, *, runner_mode: str = "dry_run", skills: bool = False
) -> Any:
    if not (tmp_path / "profile").is_dir():
        shutil.copytree(REPO_ROOT / "profile", tmp_path / "profile")
    (tmp_path / "kb" / "lessons").mkdir(parents=True, exist_ok=True)
    if skills:
        (tmp_path / "skills").mkdir(exist_ok=True)
    cfg = FlywheelConfig(base_dir=tmp_path)
    cfg.knowledge_sink.root = str(tmp_path / "kb")
    cfg.capabilities.skills_dirs = [str(tmp_path / "skills")] if skills else []
    cfg.runner.mode = runner_mode
    if runner_mode == "api":
        cfg.safety_valves.model_execution_enabled = True
        cfg.runner.api.base_url = "https://example.invalid/v1"
        cfg.runner.api.model = "test-model"
        cfg.runner.api.transport_retries = 0
    return FlywheelRuntime(cfg)


# ---------------- 1. Preflight hot-path caching & batching ----------------


def _write_skill(root: Path, name: str, description: str) -> Path:
    folder = root / name
    folder.mkdir(parents=True, exist_ok=True)
    skill_file = folder / "SKILL.md"
    skill_file.write_text(f"---\nname: {name}\ndescription: {description}\n---\n# {name}\n", encoding="utf-8")
    return skill_file


def test_probe_local_skills_cache_hits_and_invalidates_on_change(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    skills_dir = tmp_path / "skills"
    skill_file = _write_skill(skills_dir, "alpha", "first version")
    rt = _make_runtime(tmp_path, skills=True)

    parse_calls = 0
    import ai_flywheel.core.activation as act_mod

    real_parse = act_mod.parse_frontmatter_file

    def counting_parse(path: Path) -> dict[str, Any]:
        nonlocal parse_calls
        parse_calls += 1
        return real_parse(path)

    monkeypatch.setattr(act_mod, "parse_frontmatter_file", counting_parse)
    rt.activation._skills_cache = None

    first = rt.activation.probe_local_skills()
    assert [entry["description"] for entry in first] == ["first version"]
    assert parse_calls == 1

    # Second call with unchanged files hits cache (no re-parse) ...
    second = rt.activation.probe_local_skills()
    assert second == first
    assert parse_calls == 1
    # ... and what a caller gets is its own copy: changing it does not change what is cached.
    second[0]["description"] = "changed by the caller"
    assert rt.activation.probe_local_skills() == first

    # Modifying SKILL.md invalidates the cache.
    skill_file.write_text("---\nname: alpha\ndescription: updated version longer\n---\n# Alpha\n", encoding="utf-8")
    third = rt.activation.probe_local_skills()
    assert [entry["description"] for entry in third] == ["updated version longer"]
    assert parse_calls == 2

    # The cache is keyed on the whole set of Skill files: one appearing invalidates all of it.
    _write_skill(skills_dir, "beta", "second skill")
    assert [entry["name"] for entry in rt.activation.probe_local_skills()] == ["alpha", "beta"]
    assert parse_calls == 4

    # A Skill directory that disappears is noticed too.
    shutil.rmtree(skills_dir / "alpha")
    assert [entry["name"] for entry in rt.activation.probe_local_skills()] == ["beta"]
    assert parse_calls == 5


def test_active_rules_cache_and_batch_hit_increment(tmp_path: Path):
    rt = _make_runtime(tmp_path)
    rt.activation.register_rule(
        CreateRuleRequest(rule_id="rule-act-1", title="Active deployment rule", triggers=["deploy-check", "deploy"], checklist=["verify config"])
    )
    rt.db.upsert_rule(
        RuleRecord(rule_id="rule-ret-1", title="Retired deployment rule", triggers=["deploy-check"], status=RuleStatus.RETIRED)
    )
    assert [rule.rule_id for rule in rt.db.list_active_rules()] == ["rule-act-1"]

    # A preflight counts the hit once, in a batch, and the returned record already carries it.
    resp = rt.activation.preflight_activate(
        PreflightRequest(client="claude-code", session_id="s-batch", task="run deploy-check now")
    )
    assert [rule.rule_id for rule in resp.matched_rules] == ["rule-act-1"]
    assert resp.matched_rules[0].hit_count == 1
    assert resp.matched_rules[0].last_hit_at
    assert rt.db.get_rule("rule-act-1").hit_count == 1

    # A second preflight counts on top of it, reading the active rules from memory.
    resp2 = rt.activation.preflight_activate(
        PreflightRequest(client="claude-code", session_id="s-batch-2", task="run deploy-check again")
    )
    assert resp2.matched_rules[0].hit_count == 2
    assert rt.db.get_rule("rule-act-1").hit_count == 2

    # The rules a caller gets are its own copies: the ones held in memory are not changed.
    resp2.matched_rules[0].title = "changed by the caller"
    assert rt.activation.match_rules("run deploy-check again")[0].title == "Active deployment rule"

    # A write through the same store drops the rules held in memory at once.
    retired = rt.db.get_rule("rule-act-1")
    retired.status = RuleStatus.RETIRED
    rt.db.upsert_rule(retired)
    assert rt.activation.match_rules("run deploy-check again") == []
    assert rt.db.list_active_rules() == []


def test_increment_rule_hits_counts_each_rule_once_and_skips_empty_input(tmp_path: Path):
    rt = _make_runtime(tmp_path)
    for rule_id in ("hit-a", "hit-b"):
        rt.db.upsert_rule(RuleRecord(rule_id=rule_id, title=f"Rule {rule_id}", triggers=["probe"]))

    assert rt.db.increment_rule_hits([]) == ""
    assert rt.db.increment_rule_hits(["", None]) == ""  # type: ignore[list-item]
    assert rt.db.get_rule("hit-a").hit_count == 0

    stamped = rt.db.increment_rule_hits(["hit-a", "hit-b", "hit-a", "no-such-rule"])
    assert stamped
    assert rt.db.get_rule("hit-a").hit_count == 1
    assert rt.db.get_rule("hit-b").hit_count == 1
    assert rt.db.get_rule("hit-a").last_hit_at == stamped

    # A single-element batch counts one more hit.
    rt.db.increment_rule_hits(["hit-a"])
    assert rt.db.get_rule("hit-a").hit_count == 2


def _receipt(receipt_id: str, created_at: str, mode: str, matched: Any, payload: Any, raw_payload: str | None = None) -> tuple:
    return (
        receipt_id,
        "hash",
        "claude-code",
        "merged-1",
        receipt_id,
        "generic",
        "fp",
        mode,
        matched if isinstance(matched, str) else json.dumps(matched, ensure_ascii=False),
        raw_payload if raw_payload is not None else json.dumps(payload, ensure_ascii=False),
        created_at,
    )


def test_session_preflight_state_matches_the_three_reads_it_replaces(tmp_path: Path):
    rt = _make_runtime(tmp_path)
    key = "claude-code:merged-1"
    # Two receipts share a created_at (the tie is broken by rowid for "the last one told");
    # one payload is not JSON; one carries no preferences hash; pointers repeat and need trimming.
    rows = [
        _receipt("pf-1", "2026-12-01T00:00:00+00:00", "baseline", ["rule-a"], {"user_preferences_hash": "hash-A", "knowledge_pointers": [" lessons/one.md ", "lessons/one.md"]}),
        _receipt("pf-2", "2026-12-01T00:00:00+00:00", "execution", "not-a-list", {"knowledge_pointers": ["lessons/two.md"]}),
        _receipt("pf-3", "2026-12-01T00:00:00+00:00", "execution", [" rule-b ", ""], {"user_preferences_hash": "", "knowledge_pointers": "lessons/not-a-list.md"}, raw_payload=None),
        _receipt("pf-4", "2026-12-02T00:00:00+00:00", "baseline", [], None, raw_payload="{not json"),
        _receipt("pf-5", "2026-12-03T00:00:00+00:00", "execution", ["rule-a"], {"user_preferences_hash": "hash-B", "knowledge_pointers": ["lessons/three.md"]}),
        # Another session's receipt: never read for this one.
        ("pf-other", "hash", "claude-code", "other", "t", "generic", "fp", "execution", '["rule-z"]', '{"user_preferences_hash": "hash-Z", "knowledge_pointers": ["lessons/other.md"]}', "2026-12-04T00:00:00+00:00"),
    ]
    with rt.db.connect() as conn:
        conn.executemany(
            """
            INSERT INTO preflight_receipts (
                receipt_id, receipt_hash, client, session_id, turn_id, project, task_fingerprint,
                anti_laziness_mode, matched_rule_ids_json, payload_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )

    state = rt.db.get_session_preflight_state(key)
    history = rt.db.list_session_preflight_history(key)
    assert state.has_history is True
    assert state.prior_modes == {str(entry.get("anti_laziness_mode") or "") for entry in history} == {
        "baseline",
        "execution",
    }
    # Rule ids come out as that reader gives them: blanks dropped, the rest as they were written.
    assert state.prior_rule_ids == {rid for entry in history for rid in (entry.get("matched_rule_ids") or [])}
    assert state.prior_rule_ids == {"rule-a", " rule-b "}
    # The card the session was told *last*, with no page limit: pf-5 is newer than pf-1.
    assert state.last_prefs_hash == "hash-B"
    assert state.last_prefs_hash == (rt.db.get_latest_preflight_preferences(key) or {}).get("user_preferences_hash")
    assert state.already_surfaced == set(rt.db.list_session_preflight_knowledge_pointers(key)) == {
        "lessons/one.md",
        "lessons/two.md",
        "lessons/three.md",
    }

    # The oldest `limit` receipts say what the session was already told. They are ordered by
    # `created_at` and then by `receipt_id`, so the limit cuts inside the first second here:
    # the state agrees with the reader it replaces, whichever rows that leaves.
    narrow = rt.db.get_session_preflight_state(key, limit=2)
    short_history = rt.db.list_session_preflight_history(key, limit=2)
    assert len(short_history) == 2
    assert narrow.prior_modes == {str(entry.get("anti_laziness_mode") or "") for entry in short_history}
    assert narrow.prior_rule_ids == {rid for entry in short_history for rid in (entry.get("matched_rule_ids") or [])}
    assert narrow.last_prefs_hash == "hash-B"  # still the newest receipt that carries one, whatever the limit
    assert narrow.already_surfaced == state.already_surfaced  # and every pointer is still remembered

    # A key that names no session, and a session without receipts, are the empty state.
    for empty_key in ("", "no-colon", ":only-session", "claude-code:", "claude-code:unknown"):
        empty = rt.db.get_session_preflight_state(empty_key)
        assert (empty.has_history, empty.prior_modes, empty.prior_rule_ids, empty.last_prefs_hash, empty.already_surfaced) == (
            False,
            set(),
            set(),
            "",
            set(),
        )


def test_policy_card_render_cache_and_invalidation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    rt = _make_runtime(tmp_path)
    calls = 0
    real_get_policy = rt.policies.get_policy

    def counting_get_policy(pid: str) -> dict[str, Any] | None:
        nonlocal calls
        calls += 1
        return real_get_policy(pid)

    monkeypatch.setattr(rt.policies, "get_policy", counting_get_policy)

    c1 = rt.policies.render_anti_laziness_card("execution")
    c2 = rt.policies.render_anti_laziness_card("execution")
    assert c1 == c2 and c1
    assert calls == 1

    # The mode and the baseline are part of what is cached: each variant is rendered once.
    assert rt.policies.render_anti_laziness_card("baseline") != c1
    assert rt.policies.render_anti_laziness_card("execution", include_baseline=False) != c1
    assert calls == 3
    rt.policies.render_anti_laziness_card("execution")
    rt.policies.render_anti_laziness_card("baseline")
    assert calls == 3

    p1 = rt.policies.render_user_preferences_card()
    p2 = rt.policies.render_user_preferences_card()
    assert p1 == p2 and calls == 4

    # Invalidating cache forces a fresh render.
    rt.policies.invalidate_cache()
    rt.policies.render_anti_laziness_card("execution")
    assert calls == 5

    # A policy file edited on disk is picked up on the next render.
    policy_file = tmp_path / "profile" / "policies" / "user_preferences.yaml"
    policy_file.write_text(
        policy_file.read_text(encoding="utf-8").replace('address_as: "Developer"', 'address_as: "Reviewer"'),
        encoding="utf-8",
    )
    edited = rt.policies.render_user_preferences_card()
    assert edited != p1
    assert "称呼：Reviewer" in edited


# ---------------- 2. P02 / P03 LLM savings ----------------


def _session(key: str, content: str = "User: hello\nAssistant: world") -> SessionRecord:
    _, _, session_id = key.partition(":")
    return SessionRecord(
        session_key=key,
        client=key.split(":")[0],
        session_id=session_id,
        title=f"Session {session_id}",
        content=content,
        status=SessionStatus.PENDING,
    )


class _Runner:
    """A runner double: answers the review it was given and records whether P03 asked it for a plan."""

    def __init__(self, review: dict[str, Any]) -> None:
        self.review = review
        self.plan_calls = 0
        self.seen_rule_ids: list[str] = []

    def review_sessions(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return dict(self.review)

    def plan_writes_detailed(self, review_findings: Any, existing_rules: list[RuleRecord], *args: Any, **kwargs: Any) -> PlanOutcome:
        self.plan_calls += 1
        self.seen_rule_ids.extend(rule.rule_id for rule in existing_rules)
        return PlanOutcome(planned_writes=[], diagnostics=PlanDiagnostics(source=PLAN_SOURCE_MODEL))


def _run(rt: Any, runner: _Runner, key: str, *, monkeypatch: pytest.MonkeyPatch, auto: bool = True) -> Any:
    rt.db.upsert_session(_session(key))
    monkeypatch.setattr("ai_flywheel.core.orchestrator.build_runner", lambda cfg, fs: runner)
    run = rt.orchestrator.start_run(trigger="test", phase="daily", session_keys=[key], auto_approve_override=auto)
    return run


def _node(run: Any, node_id: str) -> Any:
    return next(node for node in run.nodes if node.node_id == node_id)


def test_p03_has_writable_input_is_exactly_what_the_planner_is_shown():
    finding = {"session_key": "codex:s1", "worthy": True}
    unworthy = {"session_key": "codex:s1", "worthy": False}

    assert p03_has_writable_input({}) is False
    assert p03_has_writable_input({"findings": []}) is False
    assert p03_has_writable_input({"findings": [unworthy, dict(unworthy)]}) is False
    # A finding whose `worthy` is anything but False is shown to the planner, as in the prompt.
    assert p03_has_writable_input({"findings": [{"session_key": "codex:s1"}]}) is True
    assert p03_has_writable_input({"findings": [dict(unworthy, worthy=0)]}) is True
    assert p03_has_writable_input({"findings": [finding]}) is True
    assert p03_has_writable_input({"findings": [unworthy], "eligible_promotions": [{"obs_id": "o1"}]}) is True
    assert p03_has_writable_input({"findings": [unworthy], "repeated_workflows": [{"name_hint": "x"}]}) is True
    assert p03_has_writable_input({"findings": [unworthy], "events": [{}]}) is True
    # A shape the prompt cannot read is not taken for "nothing".
    assert p03_has_writable_input({"findings": "not-a-list"}) is True
    assert p03_has_writable_input({"findings": [unworthy], "events": "not-a-list"}) is True


def test_p03_zero_signal_short_circuit_skips_model_call(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    rt = _make_runtime(tmp_path, runner_mode="api")
    runner = _Runner(
        {
            "review_source": "model",
            "findings": [{"session_key": "codex:zero-sig", "worthy": False, "summary": "nothing new"}],
            "events": [],
            "mistakes": [],
            "dissents": [],
            "repeated_workflows": [],
        }
    )
    run = _run(rt, runner, "codex:zero-sig", monkeypatch=monkeypatch)
    assert run.status == RunStatus.PASS, run.error
    assert runner.plan_calls == 0
    p03 = _node(run, "P03_ROUTE_PLAN")
    assert p03.payload.get("plan_source") == PLAN_SOURCE_SHORT_CIRCUIT
    assert p03.payload.get("planned_count") == 0
    # No planner was asked, so no call was paid for and no deduplication is claimed.
    assert p03.payload.get("call_telemetry") is None
    assert "零信号短路" in p03.summary and "查重比对" not in p03.summary
    assert [check["name"] for check in p03.internal_checks][0] == "零信号短路判定"


def test_p03_zero_signal_short_circuit_is_not_taken_on_a_guess(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    unworthy = {"session_key": "codex:s", "worthy": False}

    # A dry run has a planner that costs nothing to ask: it is asked, never short-circuited.
    rt = _make_runtime(tmp_path)
    dry_runner = _Runner({})
    run = _run(rt, dry_runner, "codex:dry-run", monkeypatch=monkeypatch)
    assert run.status == RunStatus.PASS, run.error
    assert dry_runner.plan_calls == 1
    assert _node(run, "P03_ROUTE_PLAN").payload.get("plan_source") == PLAN_SOURCE_MODEL

    # A runner that does not say where its review came from is not short-circuited ...
    cases = [
        ("codex:undeclared", {"findings": [unworthy], "events": []}),
        # ... nor is a finding that has no `worthy` at all (the planner is shown it) ...
        ("codex:no-worthy-key", {"review_source": "model", "findings": [{"session_key": "codex:no-worthy-key"}]}),
        # ... nor anything the planner can write from: an event, a repeated workflow.
        ("codex:event", {"review_source": "cli", "findings": [unworthy], "events": [{"kind": "delivery"}]}),
        ("codex:workflow", {"review_source": "model", "findings": [unworthy], "repeated_workflows": [{"name_hint": "x"}]}),
    ]
    rt = _make_runtime(tmp_path, runner_mode="api")
    for key, review in cases:
        runner = _Runner(review)
        run = _run(rt, runner, key, monkeypatch=monkeypatch)
        assert run.status == RunStatus.PASS, (key, run.error)
        assert runner.plan_calls == 1, key
        assert _node(run, "P03_ROUTE_PLAN").payload.get("plan_source") == PLAN_SOURCE_MODEL


def test_p03_still_plans_for_a_promotion_the_pool_already_holds(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    # The planner is shown the observations that reached promotion before this batch, whoever
    # found them: an empty review is not "nothing to write" while one of them is waiting.
    rt = _make_runtime(tmp_path, runner_mode="api")
    rt.db.upsert_mistake_observation(
        root_cause_key="retry-without-backoff",
        title="限流后立即重试",
        severity_grade="red_silent",
        phenomenon="接口返回 429 后原样立即重试，直到被封禁",
        truth="调用失败先看错误类型，限流时按 1 秒、2 秒、4 秒退避后再重试，最多 3 次",
        thinking_root_cause="没有区分限流错误与其它错误，所有失败都走同一条立即重试分支",
        session_key="codex:earlier",
    )
    runner = _Runner({"review_source": "model", "findings": [{"session_key": "codex:pool", "worthy": False}]})
    run = _run(rt, runner, "codex:pool", monkeypatch=monkeypatch)
    assert run.status == RunStatus.PASS, run.error
    assert len(_node(run, "P02_REVIEW").payload.get("eligible_promotions")) == 1
    assert runner.plan_calls == 1
    assert _node(run, "P03_ROUTE_PLAN").payload.get("plan_source") == PLAN_SOURCE_MODEL


def test_p03_filters_out_retired_and_dormant_rules(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    rt = _make_runtime(tmp_path, runner_mode="api")
    for rid, status in [
        ("r-verified", RuleStatus.VERIFIED_ACTIVE),
        ("r-unverified", RuleStatus.UNVERIFIED_ACTIVE),
        ("r-revision", RuleStatus.NEEDS_REVISION),
        ("r-dormant", RuleStatus.DORMANT),
        ("r-retired", RuleStatus.RETIRED),
    ]:
        rt.db.upsert_rule(RuleRecord(rule_id=rid, title=f"Rule {rid}", status=status))

    runner = _Runner({"review_source": "model", "findings": [{"session_key": "codex:rule-filter", "worthy": True}]})
    run = _run(rt, runner, "codex:rule-filter", monkeypatch=monkeypatch)
    assert run.status == RunStatus.PASS, run.error
    assert runner.plan_calls == 1
    assert set(runner.seen_rule_ids) == {"r-verified", "r-unverified", "r-revision"}


def test_prefix_cache_split_keeps_instructions_in_system_and_the_batch_in_user():
    session = _session("codex:prefix-1")
    p02_prompt = _build_p02_prompt([(session, session.content)], [], [], "daily")
    p02_json = p02_prompt[p02_prompt.rfind(chr(10) * 2 + "{") + 2 :]

    system_p02, user_p02 = split_prompt_for_prefix_cache(p02_prompt, today="2026-12-13")
    assert system_p02 == DEFAULT_WORKER_SYSTEM_PROMPT + chr(10) * 2 + p02_prompt[: len(p02_prompt) - len(p02_json) - 2]
    assert user_p02 == p02_json
    assert "codex:prefix-1" in user_p02 and "codex:prefix-1" not in system_p02

    # The P03 instructions name today's date; it moves to the user message so the prefix holds.
    today = shanghai_today_ymd()
    p03_prompt = _build_p03_prompt({"findings": [{"session_key": "codex:prefix-1", "worthy": True}]}, [], [], 3, "lessons/", "daily")
    system_p03, user_p03 = split_prompt_for_prefix_cache(p03_prompt, today=today)
    assert today not in system_p03
    assert TODAY_PLACEHOLDER in system_p03
    assert user_p03.startswith(f"Today's date (Asia/Shanghai) is {today}.")
    assert user_p03.endswith(p03_prompt[p03_prompt.rfind(chr(10) * 2 + "{") + 2 :])
    # The same instructions on another day give the same prefix.
    other_prompt = p03_prompt.replace(today, "2099-01-01")
    other_system, other_user = split_prompt_for_prefix_cache(other_prompt, today="2099-01-01")
    assert other_system == system_p03
    assert other_user != user_p03

    # Anything else a runner sends is not split: the format-repair request, an unrelated text,
    # and a stage prompt whose ending is not a JSON object.
    repair = (
        "The previous output was malformed JSON. Fix ONLY the JSON syntax/structure and return STRICT JSON ONLY.\n\n"
        '{"planned_writes": []}'
    )
    assert split_prompt_for_prefix_cache(repair) is None
    assert split_prompt_for_prefix_cache("hello") is None
    assert split_prompt_for_prefix_cache(p02_prompt + chr(10) + "trailing text") is None
    assert split_prompt_for_prefix_cache("You are the P02 Review Worker of AI Flywheel." + chr(10) + "no payload") is None


def test_the_call_sends_the_split_and_records_cached_tokens(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    rt = _make_runtime(tmp_path, runner_mode="api")
    runner = OpenAICompatibleRunner(rt.cfg, rt.fs_store)
    bodies: list[dict[str, Any]] = []
    usage_shapes = [
        {"prompt_tokens": 1000, "completion_tokens": 50, "prompt_tokens_details": {"cached_tokens": 800}},
        {"prompt_tokens": 1000, "completion_tokens": 50, "prompt_cache_hit_tokens": 650},
        {"prompt_tokens": 1000, "completion_tokens": 50},
    ]

    def fake_post(url: str, headers: Any = None, json: Any = None, timeout: Any = None) -> httpx.Response:
        bodies.append(json)
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={"model": "m", "choices": [{"message": {"content": "{}"}}], "usage": usage_shapes[len(bodies) - 1]},
        )

    monkeypatch.setattr(httpx, "post", fake_post)
    session = _session("codex:prefix-1")
    p02_prompt = _build_p02_prompt([(session, session.content)], [], [], "daily")
    runner._call_chat_completion(p02_prompt, DEFAULT_WORKER_SYSTEM_PROMPT)
    system_message, user_message = bodies[0]["messages"]
    assert system_message["role"] == "system" and user_message["role"] == "user"
    assert system_message["content"].startswith(DEFAULT_WORKER_SYSTEM_PROMPT + chr(10) * 2 + "You are the P02 Review Worker")
    assert user_message["content"] == p02_prompt[p02_prompt.rfind(chr(10) * 2 + "{") + 2 :]
    assert runner._last_call_telemetry["cached_tokens"] == 800

    # `cached_tokens` is read from either usage shape, and is None when the gateway does not say.
    runner._call_chat_completion("p", "s")
    assert runner._last_call_telemetry["cached_tokens"] == 650
    runner._call_chat_completion("p", "s")
    assert runner._last_call_telemetry["cached_tokens"] is None
    # A text that is not a stage prompt goes out exactly as before.
    assert bodies[1]["messages"] == [{"role": "system", "content": "s"}, {"role": "user", "content": "p"}]


def _rejecting_gateway(seen: list[dict[str, Any]], reject: str | None, *, always: bool = False):
    """A gateway that answers `response_format` with a 400 whose body is `reject`, and 200 otherwise.

    With `always` it answers every request with that 400, whatever it carries.
    """

    def post(url: str, headers: Any = None, json: Any = None, timeout: Any = None) -> httpx.Response:
        seen.append(dict(json or {}))
        request = httpx.Request("POST", url)
        if reject is not None and (always or "response_format" in (json or {})):
            return httpx.Response(400, request=request, text=reject)
        return httpx.Response(200, request=request, json={"model": "m", "choices": [{"message": {"content": '{"ok":true}'}}]})

    return post


def test_json_mode_auto_downgrades_once_per_endpoint_and_model(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(runner_clients, "_NO_JSON_MODE_TARGETS", set())
    rt = _make_runtime(tmp_path, runner_mode="api")
    rt.cfg.runner.api.base_url = "https://json-mode.invalid/v1"
    seen: list[dict[str, Any]] = []
    monkeypatch.setattr(httpx, "post", _rejecting_gateway(seen, '{"error":"response_format json_object is not supported"}'))
    runner = OpenAICompatibleRunner(rt.cfg, rt.fs_store)
    target = ("https://json-mode.invalid/v1/chat/completions", "test-model")

    # First call sends response_format, gets a 400 naming it, and is answered once more without it.
    assert runner._call_chat_completion("hello", "sys") == '{"ok":true}'
    assert ["response_format" in body for body in seen] == [True, False]
    assert runner._last_call_telemetry["attempts"] == 2
    assert runner._last_call_telemetry["json_mode_downgraded"] is True
    assert target in runner_clients._NO_JSON_MODE_TARGETS

    # The next call leaves it out from the start; the rejected request used up no transport retry.
    assert runner._call_chat_completion("hello2", "sys") == '{"ok":true}'
    assert [len(seen), "response_format" in seen[-1]] == [3, False]
    assert runner._last_call_telemetry["attempts"] == 1
    assert runner._last_call_telemetry["json_mode_downgraded"] is False

    # Another model on the same endpoint is asked on its own behalf.
    rt.cfg.runner.api.model = "other-model"
    assert runner._call_chat_completion("hello3", "sys") == '{"ok":true}'
    assert ["response_format" in body for body in seen[3:]] == [True, False]


def test_json_mode_auto_remembers_an_endpoint_only_when_the_retry_proves_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(runner_clients, "_NO_JSON_MODE_TARGETS", set())
    rt = _make_runtime(tmp_path, runner_mode="api")
    rt.cfg.runner.api.base_url = "https://generic-400.invalid/v1"
    runner = OpenAICompatibleRunner(rt.cfg, rt.fs_store)
    target = ("https://generic-400.invalid/v1/chat/completions", "test-model")

    # A 400 that does not name the parameter: asked once more without it, and that gets through,
    # so the parameter was the problem.
    seen: list[dict[str, Any]] = []
    monkeypatch.setattr(httpx, "post", _rejecting_gateway(seen, '{"error":"invalid request"}'))
    assert runner._call_chat_completion("hello", "sys") == '{"ok":true}'
    assert len(seen) == 2 and target in runner_clients._NO_JSON_MODE_TARGETS

    # The same 400 without the parameter: something else is wrong. It is not pinned on
    # `response_format`, the call fails as any HTTP error does, and the endpoint is not remembered.
    monkeypatch.setattr(runner_clients, "_NO_JSON_MODE_TARGETS", set())
    seen = []
    monkeypatch.setattr(httpx, "post", _rejecting_gateway(seen, '{"error":"context length exceeded"}', always=True))
    with pytest.raises(RuntimeError, match="Model API returned HTTP 400"):
        runner._call_chat_completion("hello", "sys")
    assert len(seen) == 2
    assert target not in runner_clients._NO_JSON_MODE_TARGETS


def test_json_mode_json_object_is_never_downgraded_and_off_never_sends(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(runner_clients, "_NO_JSON_MODE_TARGETS", set())
    rt = _make_runtime(tmp_path, runner_mode="api")
    rt.cfg.runner.api.base_url = "https://strict-mode.invalid/v1"
    runner = OpenAICompatibleRunner(rt.cfg, rt.fs_store)

    seen: list[dict[str, Any]] = []
    monkeypatch.setattr(httpx, "post", _rejecting_gateway(seen, '{"error":"response_format is not supported"}'))
    rt.cfg.runner.api.json_mode = "json_object"
    with pytest.raises(RuntimeError, match="Model API returned HTTP 400"):
        runner._call_chat_completion("hello", "sys")
    assert len(seen) == 1 and "response_format" in seen[0]

    # `off` is the wire behaviour from before the key existed.
    seen = []
    monkeypatch.setattr(httpx, "post", _rejecting_gateway(seen, None))
    rt.cfg.runner.api.json_mode = "off"
    runner._call_chat_completion("hello", "sys")
    assert ["response_format" in body for body in seen] == [False]


def test_json_mode_is_an_api_runner_key_with_its_default_in_the_example_config():
    from ai_flywheel.config import ApiRunnerConfig

    assert ApiRunnerConfig.model_fields["json_mode"].default == "auto"
    example = (REPO_ROOT / "flywheel.yaml.example").read_text(encoding="utf-8")
    assert any(line.strip() == "json_mode: auto" for line in example.splitlines())


def test_the_runner_reuses_its_own_client_and_falls_back_to_httpx_post_when_it_is_replaced(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    rt = _make_runtime(tmp_path, runner_mode="api")
    rt.cfg.runner.api.transport_retries = 1
    runner = OpenAICompatibleRunner(rt.cfg, rt.fs_store)
    assert runner._http_client is None  # nothing is opened before the first real call

    class _FakeClient:
        made: list["_FakeClient"] = []
        fail_next_with: Exception | None = None

        def __init__(self) -> None:
            self.posts = 0
            self.is_closed = False
            self.closed = False
            _FakeClient.made.append(self)

        def post(self, url: str, headers: Any = None, json: Any = None, timeout: Any = None) -> httpx.Response:
            self.posts += 1
            if _FakeClient.fail_next_with is not None:
                error, _FakeClient.fail_next_with = _FakeClient.fail_next_with, None
                raise error
            return httpx.Response(200, request=httpx.Request("POST", url), json={"choices": [{"message": {"content": "{}"}}]})

        def close(self) -> None:
            self.closed = True

    monkeypatch.setattr(runner_clients.httpx, "Client", _FakeClient)
    monkeypatch.setattr(runner_clients, "_ORIGINAL_HTTPX_POST", runner_clients.httpx.post)

    runner._call_chat_completion("first", "sys")
    runner._call_chat_completion("second", "sys")
    assert len(_FakeClient.made) == 1 and _FakeClient.made[0].posts == 2

    # The server closed the kept-alive connection: the pool is dropped and the retry opens a new one.
    _FakeClient.fail_next_with = httpx.RemoteProtocolError("Server disconnected without sending a response.")
    assert runner._call_chat_completion("third", "sys") == "{}"
    assert [client.closed for client in _FakeClient.made] == [True, False]
    assert _FakeClient.made[1].posts == 1
    assert runner._last_call_telemetry["attempts"] == 2

    # A test's stand-in for `httpx.post` is called as `httpx.post` was, and no client is made.
    monkeypatch.setattr(
        runner_clients.httpx,
        "post",
        lambda *args, **kwargs: httpx.Response(
            200, request=httpx.Request("POST", "u"), json={"choices": [{"message": {"content": "{}"}}]}
        ),
    )
    assert runner._call_chat_completion("fourth", "sys") == "{}"
    assert len(_FakeClient.made) == 2


def test_a_disconnect_on_the_last_attempt_is_reported_like_any_transport_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from ai_flywheel.adapters.runners.contracts import ModelCallError

    rt = _make_runtime(tmp_path, runner_mode="api")
    runner = OpenAICompatibleRunner(rt.cfg, rt.fs_store)

    def post(url: str, headers: Any = None, json: Any = None, timeout: Any = None) -> httpx.Response:
        raise httpx.RemoteProtocolError("Server disconnected without sending a response.", request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", post)
    with pytest.raises(ModelCallError) as excinfo:
        runner.plan_writes_detailed({"findings": [{"session_key": "codex:s", "worthy": True}]}, [], 8)
    assert excinfo.value.error_type == "RemoteProtocolError"
    assert "127.0.0.1" not in str(excinfo.value) and "example.invalid" not in str(excinfo.value)


# ---------------- 3. Incremental FTS5 sync ----------------


def _doc(title: str, token: str, *, status: str = "active", **frontmatter: str) -> str:
    extra = "".join(f"{key}: {value}{chr(10)}" for key, value in frontmatter.items())
    return f"---\ntitle: {title}\nstatus: {status}\n{extra}---\n{token}\n"


def _changed(path: Path, text: str) -> None:
    """Rewrite a document so that the sync cannot miss that it changed."""
    previous = path.stat().st_mtime_ns if path.exists() else None
    path.write_text(text, encoding="utf-8")
    stat = path.stat()
    mtime = stat.st_mtime_ns if previous != stat.st_mtime_ns else stat.st_mtime_ns + 1_000_000
    os.utime(path, ns=(stat.st_atime_ns, mtime))


def _hits(rt: Any, token: str) -> list[str]:
    return [str(hit.get("doc_path")) for hit in rt.db.search_knowledge_fts(token)]


def _index_state(rt: Any) -> tuple[set[str], dict[str, tuple[str, str, str, str]]]:
    with rt.db.connect() as conn:
        indexed = {row[0] for row in conn.execute("SELECT doc_path FROM knowledge_fts").fetchall()}
        ledger = {
            row["doc_path"]: (
                row["freshness_tier"],
                row["last_verified_at"],
                row["valid_until"],
                row["freshness_state"],
            )
            for row in conn.execute(
                "SELECT doc_path, freshness_tier, last_verified_at, valid_until, freshness_state FROM knowledge_card_metrics"
            ).fetchall()
        }
    return indexed, ledger


def _assert_index_matches_a_full_rebuild(rt: Any) -> None:
    """What the incremental syncs left must be what one full rebuild would leave."""
    incremental = _index_state(rt)
    rt.knowledge._fts_snapshot = None
    rt.knowledge.sync_fts_index()
    assert _index_state(rt) == incremental


def test_incremental_fts_sync_add_modify_delete_and_archive(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    rt = _make_runtime(tmp_path)
    lessons = tmp_path / "kb" / "lessons"
    doc_a, doc_b = lessons / "a.md", lessons / "b.md"
    _changed(doc_a, _doc("Alpha Guide", "alpha-unique-token"))
    _changed(doc_b, _doc("Beta Guide", "beta-unique-token"))

    # Initial sync: full rebuild.
    assert rt.knowledge.sync_fts_index() == 2
    assert _hits(rt, "alpha-unique-token") == ["lessons/a.md"]

    rebuild_calls = inc_calls = 0
    real_rebuild, real_inc = rt.db.rebuild_knowledge_fts, rt.db.update_knowledge_fts_incremental

    def spy_rebuild(docs: Any) -> int:
        nonlocal rebuild_calls
        rebuild_calls += 1
        return real_rebuild(docs)

    def spy_inc(upserts: Any, deletes: Any) -> Any:
        nonlocal inc_calls
        inc_calls += 1
        return real_inc(upserts, deletes)

    monkeypatch.setattr(rt.db, "rebuild_knowledge_fts", spy_rebuild)
    monkeypatch.setattr(rt.db, "update_knowledge_fts_incremental", spy_inc)

    # Second sync with no changes touches neither the table nor the rows.
    assert rt.knowledge.sync_fts_index() == 2
    assert (rebuild_calls, inc_calls) == (0, 0)

    # Add doc_c -> one incremental upsert, nothing rebuilt.
    doc_c = lessons / "c.md"
    _changed(doc_c, _doc("Gamma Guide", "gamma-unique-token"))
    assert rt.knowledge.sync_fts_index() == 3
    assert (rebuild_calls, inc_calls) == (0, 1)
    assert _hits(rt, "gamma-unique-token") == ["lessons/c.md"]
    _assert_index_matches_a_full_rebuild(rt)
    assert rebuild_calls == 1

    # Modify doc_a (still active) -> its row alone is replaced.
    _changed(doc_a, _doc("Alpha Guide", "alpha-unique-token alpha-revised-token"))
    assert rt.knowledge.sync_fts_index() == 3
    assert _hits(rt, "alpha-revised-token") == ["lessons/a.md"]
    assert len(rt.db.search_knowledge_fts("alpha-unique-token")) == 1
    assert (rebuild_calls, inc_calls) == (1, 2)

    # Modify doc_a to archived -> out of the index, retired in the ledger.
    _changed(doc_a, _doc("Alpha Guide", "alpha-unique-token", status="archived", freshness_tier="evolving"))
    assert rt.knowledge.sync_fts_index() == 2
    assert _hits(rt, "alpha-unique-token") == []
    assert rt.db.get_knowledge_freshness_map(["lessons/a.md"])["lessons/a.md"]["freshness_state"] == "archived"
    _assert_index_matches_a_full_rebuild(rt)

    # Delete doc_b -> removed from FTS.
    doc_b.unlink()
    assert rt.knowledge.sync_fts_index() == 1
    assert _hits(rt, "beta-unique-token") == []
    assert _hits(rt, "gamma-unique-token") == ["lessons/c.md"]
    _assert_index_matches_a_full_rebuild(rt)


def test_fts_sync_keeps_restamping_undated_cards_without_rereading_them(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    rt = _make_runtime(tmp_path)
    lessons = tmp_path / "kb" / "lessons"
    # A card without `last_verified` is taken as verified whenever it is seen; one with it is fixed.
    _changed(lessons / "sliding.md", _doc("Sliding", "sliding-token", freshness_tier="volatile"))
    _changed(lessons / "dated.md", _doc("Dated", "dated-token", freshness_tier="volatile", last_verified="2000-01-01"))
    assert rt.knowledge.sync_fts_index() == 2
    today = shanghai_today_ymd()
    rows = rt.db.get_knowledge_freshness_map(["lessons/sliding.md", "lessons/dated.md"])
    assert rows["lessons/sliding.md"]["last_verified_at"] == today
    assert rows["lessons/dated.md"]["last_verified_at"] == "2000-01-01"

    reads = 0
    real_build = rt.knowledge._build_search_doc

    def counting_build(*args: Any, **kwargs: Any) -> Any:
        nonlocal reads
        reads += 1
        return real_build(*args, **kwargs)

    monkeypatch.setattr(rt.knowledge, "_build_search_doc", counting_build)

    # A day passes and neither file changed: the undated card is stamped with the new day, the
    # dated one keeps its dates, and no page is read for it.
    tomorrow = (date.fromisoformat(today) + timedelta(days=1)).isoformat()
    monkeypatch.setattr(knowledge_index, "shanghai_today_ymd", lambda: tomorrow)
    assert rt.knowledge.sync_fts_index() == 2
    assert reads == 0
    rows = rt.db.get_knowledge_freshness_map(["lessons/sliding.md", "lessons/dated.md"])
    assert rows["lessons/sliding.md"]["last_verified_at"] == tomorrow
    assert rows["lessons/sliding.md"]["valid_until"] == compute_valid_until("volatile", tomorrow)
    assert rows["lessons/dated.md"]["last_verified_at"] == "2000-01-01"
    # The day that moved does not make the file look changed to the sync after it.
    assert rt.knowledge.sync_fts_index() == 2
    assert reads == 0
    _assert_index_matches_a_full_rebuild(rt)


def test_fts_sync_keeps_the_archived_and_superseded_rules(tmp_path: Path):
    rt = _make_runtime(tmp_path)
    lessons = tmp_path / "kb" / "lessons"
    _changed(lessons / "live.md", _doc("Live", "live-token", freshness_tier="evolving", last_verified="2000-01-01"))
    _changed(lessons / "sup.md", _doc("Sup", "sup-token", status="superseded", freshness_tier="evolving", last_verified="2000-01-01"))
    assert rt.knowledge.sync_fts_index() == 1
    assert _hits(rt, "sup-token") == []
    assert rt.db.get_knowledge_freshness_map(["lessons/sup.md"])["lessons/sup.md"]["freshness_state"] == "superseded"

    # Active again, but verified no later than the ledger already says: it stays out.
    _changed(lessons / "sup.md", _doc("Sup", "sup-token", freshness_tier="evolving", last_verified="2000-01-01"))
    assert rt.knowledge.sync_fts_index() == 1
    assert _hits(rt, "sup-token") == []

    # Verified later than the ledger says: it is back in the index and fresh in the ledger.
    _changed(lessons / "sup.md", _doc("Sup", "sup-token", freshness_tier="evolving", last_verified=shanghai_today_ymd()))
    assert rt.knowledge.sync_fts_index() == 2
    assert _hits(rt, "sup-token") == ["lessons/sup.md"]
    assert rt.db.get_knowledge_freshness_map(["lessons/sup.md"])["lessons/sup.md"]["freshness_state"] == "fresh"
    _assert_index_matches_a_full_rebuild(rt)

    # The ledger retires a document on its own (a later settlement, not a file change): the next
    # sync takes it out of the index, as a full rebuild would.
    with rt.db.connect() as conn:
        conn.execute("UPDATE knowledge_card_metrics SET freshness_state = 'archived' WHERE doc_path = 'lessons/live.md'")
    assert rt.knowledge.sync_fts_index() == 1
    assert _hits(rt, "live-token") == []
    _assert_index_matches_a_full_rebuild(rt)


def test_fts_sync_rebuilds_when_the_index_no_longer_matches_what_it_wrote(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    rt = _make_runtime(tmp_path)
    lessons = tmp_path / "kb" / "lessons"
    _changed(lessons / "a.md", _doc("Alpha", "alpha-unique-token"))
    assert rt.knowledge.sync_fts_index() == 1

    rebuild_calls = 0
    real_rebuild = rt.db.rebuild_knowledge_fts

    def spy_rebuild(docs: Any) -> int:
        nonlocal rebuild_calls
        rebuild_calls += 1
        return real_rebuild(docs)

    monkeypatch.setattr(rt.db, "rebuild_knowledge_fts", spy_rebuild)

    # The table was emptied underneath this process: the snapshot is not trusted.
    with rt.db.connect() as conn:
        conn.execute("DELETE FROM knowledge_fts")
    assert rt.knowledge.sync_fts_index() == 1
    assert rebuild_calls == 1
    assert _hits(rt, "alpha-unique-token") == ["lessons/a.md"]

    # The Wiki schema changed: every page is read again under the new one.
    monkeypatch.setattr(rt.knowledge, "_schema_signature", lambda: (True, 1, 2))
    assert rt.knowledge.sync_fts_index() == 1
    assert rebuild_calls == 2


def test_fts_sync_reads_a_file_again_that_it_could_not_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    rt = _make_runtime(tmp_path)
    lessons = tmp_path / "kb" / "lessons"
    _changed(lessons / "a.md", _doc("Alpha", "alpha-unique-token"))
    assert rt.knowledge.sync_fts_index() == 1

    # A new page that cannot be read right now (a writer holds it) is left out, as in a full
    # rebuild, and is not remembered as "seen": the next sync reads it again.
    doc_b = lessons / "b.md"
    _changed(doc_b, _doc("Beta", "beta-unique-token"))
    monkeypatch.setattr(rt.knowledge, "_build_search_doc", lambda *args, **kwargs: None)
    monkeypatch.setattr(rt.knowledge, "_retired_file_fields", lambda md: (False, None))
    assert rt.knowledge.sync_fts_index() == 1
    assert "lessons/b.md" not in rt.knowledge._fts_snapshot

    monkeypatch.undo()
    assert rt.knowledge.sync_fts_index() == 2
    assert _hits(rt, "beta-unique-token") == ["lessons/b.md"]


def test_structured_stage_prompt_avoids_flat_reparse_in_prefix_cache_split(monkeypatch: pytest.MonkeyPatch):
    """P02/P03 builders return StagePrompt so OpenAICompatibleRunner splits directly without json.loads reparse."""
    from ai_flywheel.adapters.runners import prompts as prompts_mod

    session = _session("codex:struct-1")
    p02_prompt = _build_p02_prompt([(session, session.content)], [], [], "daily")
    p03_prompt = _build_p03_prompt(
        {"findings": [{"session_key": "codex:struct-1", "worthy": True}]},
        [],
        [],
        3,
        "lessons/",
        "daily",
    )
    assert isinstance(p02_prompt, prompts_mod.StagePrompt)
    assert isinstance(p03_prompt, prompts_mod.StagePrompt)
    assert str(p02_prompt) == f"{p02_prompt.instructions}\n\n{p02_prompt.payload_json}"
    assert str(p03_prompt) == f"{p03_prompt.instructions}\n\n{p03_prompt.payload_json}"

    # Flat-string fallback path parses JSON; structured StagePrompt path must not call json.loads.
    def _forbidden_loads(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("StagePrompt should not be reparsed via json.loads")

    monkeypatch.setattr(prompts_mod.json, "loads", _forbidden_loads)
    sys_p02, usr_p02 = split_prompt_for_prefix_cache(p02_prompt)
    sys_p03, usr_p03 = split_prompt_for_prefix_cache(p03_prompt)
    assert usr_p02 == p02_prompt.payload_json
    assert sys_p02 == f"{DEFAULT_WORKER_SYSTEM_PROMPT}\n\n{p02_prompt.instructions}"
    assert TODAY_PLACEHOLDER in sys_p03
    assert usr_p03.endswith(p03_prompt.payload_json)
    monkeypatch.undo()

    # Flat strings stripped of StagePrompt still split identically via the fallback parser.
    assert split_prompt_for_prefix_cache(str(p02_prompt)) == (sys_p02, usr_p02)
    assert split_prompt_for_prefix_cache(str(p03_prompt)) == (sys_p03, usr_p03)
