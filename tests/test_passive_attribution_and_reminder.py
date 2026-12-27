"""P05 被动知识卡片归因与 execution 模式收尾提醒（feat-passive-card-attribution）。

覆盖三块契约：

1. `extract_cited_knowledge_paths` 的路径匹配：完整相对路径（兼容 `/` 与 `\\`）、
   唯一文件名回退、泛化名与短词防误报、保序去重；
2. P05 结算时的被动归因：只对结算为 `processed` 的会话补记 `record_knowledge_usage`，
   显式 outcome 已上报的路径不重复计数，同一会话二次结算幂等，节点载荷与摘要可见；
3. `preflight_activate`：仅当生效模式为 `execution` 且命中规则时追加一行收尾提醒，
   不改变 `ReceiptService` 的显式证据门槛。

模型回复全部为固定样例，知识库、回执与 Skill 目录都落在临时目录。
"""
from __future__ import annotations

import json

import pytest

from ai_flywheel.adapters.runners import OpenAICompatibleRunner
from ai_flywheel.core.pipeline.helpers import extract_cited_knowledge_paths
from ai_flywheel.models import (
    CreateRuleRequest,
    OutcomeStatus,
    PreflightRequest,
    RecordOutcomeRequest,
    RegisterSessionRequest,
    RunStatus,
    WorkflowRunRecord,
)
from ai_flywheel.runtime import FlywheelRuntime

SESSION_ID = "s-passive"
SESSION_KEY = f"codex:{SESSION_ID}"
CARD = "wiki-知识库/projects-项目/demo/2026-11-20-缓存雪崩根因.md"
REMINDER = (
    "[收尾提醒] 本任务命中先例规则，完成真实验证后请调用 "
    "flywheel_record_outcome 提交结构化回执以更新规则验证状态。"
)


# ---------------------------------------------------------------- path matching


def test_full_relative_paths_match_across_separators() -> None:
    surfaced = ["wiki-知识库/projects-项目/demo/2026-11-20-缓存雪崩根因.md"]
    text = "我按 E:\\wiki\\wiki-知识库\\projects-项目\\demo\\2026-11-20-缓存雪崩根因.md 的结论执行。"

    assert extract_cited_knowledge_paths(text, surfaced) == surfaced


def test_unique_filename_is_matched_as_a_whole_component() -> None:
    surfaced = ["wiki-知识库/projects-项目/demo/2026-11-20-缓存雪崩根因.md"]
    text = "可参考 2026-11-20-缓存雪崩根因.md 里的排查顺序。"

    assert extract_cited_knowledge_paths(text, surfaced) == surfaced
    # A filename glued into a longer filename is a different file.
    assert extract_cited_knowledge_paths("old-2026-11-20-缓存雪崩根因.md", surfaced) == []


def test_generic_and_short_filenames_never_match_alone() -> None:
    surfaced = [
        "wiki-知识库/README.md",
        "wiki-知识库/CHANGELOG.md",
        "skills/demo/SKILL.md",
        "repo/AGENTS.md",
        "wiki-知识库/index.md",
        "wiki-知识库/ai.md",
    ]
    text = "README.md CHANGELOG.md SKILL.md AGENTS.md index.md ai.md 都只是泛化名或短词。"

    assert extract_cited_knowledge_paths(text, surfaced) == []


def test_ambiguous_filename_is_not_attributed_to_two_cards() -> None:
    surfaced = [
        "wiki-知识库/a/2026-11-20-note.md",
        "wiki-知识库/b/2026-11-20-note.md",
    ]

    assert extract_cited_knowledge_paths("按 2026-11-20-note.md 执行", surfaced) == []


def test_hits_keep_the_surfaced_order_and_collapse_duplicates() -> None:
    alpha = "wiki-知识库/a/2026-11-20-alpha.md"
    beta = "wiki-知识库/b/2026-11-20-beta.md"
    text = f"先看 {alpha}，再看 {beta}，最后又回看 {alpha}。"

    assert extract_cited_knowledge_paths(text, [beta, alpha]) == [beta, alpha]


# ---------------------------------------------------------------- runtime fixture


def _content() -> str:
    return f"用户：缓存雪崩怎么排查。助手：按 {CARD} 的结论先看命中率曲线，再核对过期时间打散。"


def _register_and_enqueue(rt: FlywheelRuntime) -> None:
    rt.register_session(
        RegisterSessionRequest(
            client="codex",
            session_id=SESSION_ID,
            title="缓存雪崩排查",
            project="demo",
            summary="记录缓存雪崩根因",
            content=_content(),
        )
    )
    rt.queue.handle_session_intent("enqueue", session_key=SESSION_KEY, project="demo")


def _save_preflight(rt: FlywheelRuntime, pointers: list[str], receipt_id: str) -> str:
    rt.db.save_preflight_receipt(
        receipt_id=receipt_id,
        receipt_hash=f"hash-{receipt_id}",
        client="codex",
        session_id=SESSION_ID,
        turn_id="t1",
        project="demo",
        task_fingerprint=f"fp-{receipt_id}",
        anti_laziness_mode="execution",
        matched_rule_ids=[],
        payload={"knowledge_pointers": pointers},
    )
    return receipt_id


class _FakeModel:
    """P02 gets one worthy finding for the session; P03 gets an empty plan."""

    def __init__(self, session_key: str) -> None:
        self.review = {
            "findings": [
                {
                    "session_key": session_key,
                    "client": "codex",
                    "project": "demo",
                    "title": "缓存雪崩排查",
                    "worthy": True,
                    "category": "project",
                    "skip_reason": "",
                    "facts": ["连接池上限过小与过期时间未打散叠加导致雪崩"],
                    "anomalies": [],
                    "tags": ["demo"],
                    "suggest_rule": False,
                    "skill_route": {
                        "hit": False,
                        "action": "none",
                        "target_skill": "",
                        "reason": "单次任务",
                    },
                }
            ],
            "mistakes": [],
            "dissents": [],
            "repeated_workflows": [],
        }

    def __call__(self, prompt: str, system_prompt: str) -> str:
        if prompt.startswith("You are the P02 Review Worker"):
            return json.dumps(self.review, ensure_ascii=False)
        return json.dumps({"planned_writes": []}, ensure_ascii=False)


def _run(rt: FlywheelRuntime) -> WorkflowRunRecord:
    run = rt.orchestrator.start_run(trigger="test", phase="daily", auto_approve_override=True)
    assert run.status == RunStatus.PASS, run.error
    return run


def _p05(run: WorkflowRunRecord) -> dict:
    return next(n for n in run.nodes if n.node_id == "P05_SETTLE").payload


def _card_metrics(rt: FlywheelRuntime, path: str) -> dict:
    metrics = {row["doc_path"]: row for row in rt.db.get_knowledge_card_metrics()}
    return metrics[path]


def _seed_index_row(rt: FlywheelRuntime, path: str) -> None:
    """Put the card in ``knowledge_fts``: the attribution writers create a ledger row only for a
    document the full-text index holds."""
    with rt.db.connect() as conn:
        conn.execute(
            "INSERT INTO knowledge_fts (doc_path, title_index, description_index, body_index, tags_index, body) "
            "VALUES (?, '', '', '', '', '')",
            (path,),
        )


def _passive_audit_count(rt: FlywheelRuntime) -> int:
    return sum(
        1
        for event in rt.db.list_audit_events(
            entity_type="session", entity_id=SESSION_KEY, limit=200
        )
        if event["event_type"] == "passive_knowledge_attributed"
    )


# ---------------------------------------------------------------- read-only repo helpers


def test_repo_helpers_read_surfaced_pointers_and_explicit_outcome_paths(
    make_runtime,
) -> None:
    rt = make_runtime(runner_mode="api")
    _register_and_enqueue(rt)
    first = "wiki-知识库/a/2026-11-20-alpha.md"
    second = "wiki-知识库/b/2026-11-20-beta.md"
    third = "wiki-知识库/c/2026-11-20-gamma.md"
    _save_preflight(rt, [first, second], "pf-1")
    _save_preflight(rt, [second, third], "pf-2")
    # A different session's pointers never leak in.
    rt.db.save_preflight_receipt(
        receipt_id="pf-other",
        receipt_hash="hash-other",
        client="codex",
        session_id="s-other",
        turn_id="t1",
        project="demo",
        task_fingerprint="fp-other",
        anti_laziness_mode="baseline",
        matched_rule_ids=[],
        payload={"knowledge_pointers": ["wiki-知识库/other/2026-11-20-other.md"]},
    )

    assert rt.db.list_session_preflight_knowledge_pointers(SESSION_KEY) == [
        first,
        second,
        third,
    ]

    rt.receipts.record_outcome(
        RecordOutcomeRequest(
            session_key=SESSION_KEY,
            client="codex",
            preflight_receipt_id="pf-1",
            status=OutcomeStatus.SUCCESS,
            summary="按经验卡执行并验证通过",
            used_knowledge_paths=[second],
        )
    )
    assert rt.db.list_session_explicit_knowledge_paths(SESSION_KEY) == {second}


# ---------------------------------------------------------------- P05 passive attribution


def test_p05_passively_attributes_cited_cards_once(
    make_runtime, monkeypatch: pytest.MonkeyPatch
) -> None:
    rt = make_runtime(runner_mode="api")
    _register_and_enqueue(rt)
    _seed_index_row(rt, CARD)  # the cited card is an indexed document
    _save_preflight(rt, [CARD], "pf-passive")
    monkeypatch.setattr(OpenAICompatibleRunner, "_call_chat_completion", _FakeModel(SESSION_KEY))

    first = _run(rt)

    payload = _p05(first)
    assert payload["passive_cited_cards"] == 1
    assert payload["passive_attributed_sessions"] == [SESSION_KEY]
    assert payload["passive_cited_paths"] == [CARD]
    assert "被动归因补记 1 张知识卡片引用" in next(
        n for n in first.nodes if n.node_id == "P05_SETTLE"
    ).summary
    metrics = _card_metrics(rt, CARD)
    assert (metrics["helped_count"], metrics["cited_count"]) == (1, 1)
    assert _passive_audit_count(rt) == 1
    run_events = rt.db.list_audit_events(
        entity_type="workflow_run", entity_id=first.run_id, limit=100
    )
    assert any(e["event_type"] == "passive_knowledge_attribution" for e in run_events)

    # The same session settles a second time: the audit marker keeps the ledger at one.
    _register_and_enqueue(rt)
    second = _run(rt)

    payload = _p05(second)
    assert payload["passive_cited_cards"] == 0
    assert payload["passive_attributed_sessions"] == []
    metrics = _card_metrics(rt, CARD)
    assert (metrics["helped_count"], metrics["cited_count"]) == (1, 1)
    assert _passive_audit_count(rt) == 1


def test_p05_does_not_double_count_explicit_outcome_paths(
    make_runtime, monkeypatch: pytest.MonkeyPatch
) -> None:
    rt = make_runtime(runner_mode="api")
    _register_and_enqueue(rt)
    _seed_index_row(rt, CARD)  # the cited card is an indexed document
    receipt_id = _save_preflight(rt, [CARD], "pf-explicit")
    rt.receipts.record_outcome(
        RecordOutcomeRequest(
            session_key=SESSION_KEY,
            client="codex",
            preflight_receipt_id=receipt_id,
            status=OutcomeStatus.SUCCESS,
            summary="已按经验卡执行并真实验证",
            used_knowledge_paths=[CARD],
        )
    )
    assert (rt.db.get_knowledge_card_metrics()[0]["helped_count"]) == 1
    monkeypatch.setattr(OpenAICompatibleRunner, "_call_chat_completion", _FakeModel(SESSION_KEY))

    run = _run(rt)

    payload = _p05(run)
    assert payload["passive_cited_cards"] == 0
    assert payload["passive_explicit_paths_skipped"] == 1
    metrics = _card_metrics(rt, CARD)
    assert (metrics["helped_count"], metrics["cited_count"]) == (1, 1)
    assert _passive_audit_count(rt) == 0


# ---------------------------------------------------------------- closing reminder


def _rule(rt: FlywheelRuntime) -> str:
    rule = rt.activation.register_rule(
        CreateRuleRequest(
            title="缓存失效必须核对过期时间打散",
            domain="engineering",
            projects=["generic"],
            triggers=["缓存雪崩", "排查"],
            checklist=["核对过期时间是否打散", "核对连接池上限"],
            forbidden_routes=["只调大连接池不查过期时间"],
        )
    )
    return rule.rule_id


def test_reminder_is_appended_only_for_execution_with_matched_rules(
    make_runtime,
) -> None:
    rt = make_runtime(runner_mode="api")
    rule_id = _rule(rt)

    execution = rt.activation.preflight_activate(
        PreflightRequest(
            task="缓存雪崩排查与修复",
            client="codex",
            session_id="s-exec",
            mode="execution",
        )
    )
    assert rule_id in [rule.rule_id for rule in execution.matched_rules]
    assert execution.compact_context.splitlines()[-1] == REMINDER

    baseline = rt.activation.preflight_activate(
        PreflightRequest(
            task="缓存雪崩排查与修复",
            client="codex",
            session_id="s-base",
            mode="baseline",
        )
    )
    assert rule_id in [rule.rule_id for rule in baseline.matched_rules]
    assert REMINDER not in baseline.compact_context

    unmatched = rt.activation.preflight_activate(
        PreflightRequest(
            task="整理今天的会议记录",
            client="codex",
            session_id="s-none",
            mode="execution",
        )
    )
    assert unmatched.matched_rules == []
    assert REMINDER not in unmatched.compact_context
