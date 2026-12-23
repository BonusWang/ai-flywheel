from __future__ import annotations

import json
from pathlib import Path

from ai_flywheel.core.queue_shadow import (
    SIGNAL_CORRECTION,
    SIGNAL_HIGH_RISK,
    SIGNAL_RETRY,
    build_shadow_comparison,
    classify_signal,
    load_from_db,
    main,
)
from ai_flywheel.models import (
    DistillQueueItem,
    IngressChannel,
    QueueStatus,
    RegisterSessionRequest,
    RetroItem,
    SignalKind,
)


def _item(queue_id: str, session_key: str, priority: str, enqueued_at: str, **kwargs) -> dict:
    return {
        "queue_id": queue_id,
        "session_key": session_key,
        "parent_session_key": kwargs.get("parent_session_key", ""),
        "priority": priority,
        "status": "queued",
        "enqueued_at": enqueued_at,
    }


def _signal(session_key: str, kind: SignalKind, summary: str, **kwargs) -> dict:
    return {
        "retro_id": kwargs.get("retro_id", "retro-1"),
        "session_key": session_key,
        "kind": kind.value,
        "summary": summary,
        "detail": kwargs.get("detail", {}),
        "status": kwargs.get("status", "open"),
    }


def test_signal_classification_distinguishes_kinds_and_corrections() -> None:
    assert classify_signal("high_risk_tool", "rm -rf") == SIGNAL_HIGH_RISK
    assert classify_signal("retry_loop", "same input tried 3 times") == SIGNAL_RETRY
    assert classify_signal("custom", "用户纠偏：应该用完整哈希") == SIGNAL_CORRECTION
    assert classify_signal("custom", "plain note", {"correction": True}) == SIGNAL_CORRECTION
    assert classify_signal("blocker", "stuck waiting for credentials") == "other"
    # high risk wins over a correction marker so risk priority is never displaced.
    assert (
        classify_signal("high_risk_tool", "纠偏", {"signal_class": "correction"})
        == SIGNAL_HIGH_RISK
    )


def test_shadow_ranking_protects_risk_and_promotes_correction_over_retry() -> None:
    items = [
        _item("q-p0", "codex:p0", "P0_CORE", "2026-12-01T01:00:00+00:00"),
        _item("q-retry", "codex:retry", "P1_GENERAL", "2026-12-01T02:00:00+00:00"),
        _item("q-corr-parent", "codex:parent", "P1_GENERAL", "2026-12-01T03:00:00+00:00"),
        _item("q-risk", "codex:risk", "P2_META", "2026-12-01T04:00:00+00:00"),
    ]
    signals = [
        _signal("codex:retry", SignalKind.RETRY_LOOP, "same input tried 3 times", retro_id="r-retry"),
        # Child session's correction is aggregated onto the parent task.
        _signal("codex:child", SignalKind.CUSTOM, "用户纠偏：目标不是这个", retro_id="r-corr"),
        _signal("codex:risk", SignalKind.HIGH_RISK_TOOL, "高危模式 rm -rf", retro_id="r-risk"),
    ]
    result = build_shadow_comparison(
        items,
        signals,
        session_parents={"codex:child": "codex:parent"},
    )
    assert result["read_only"] is True
    assert result["original_order"] == ["q-p0", "q-retry", "q-corr-parent", "q-risk"]
    # Protect core and high-risk work before promoting user corrections.
    assert result["shadow_order"] == ["q-p0", "q-risk", "q-corr-parent", "q-retry"]
    by_id = {entry["queue_id"]: entry for entry in result["items"]}
    assert by_id["q-risk"]["shadow_rank"] == 2
    assert by_id["q-risk"]["signals"]["high_risk"] == 1
    assert "high_risk_signal" in by_id["q-risk"]["shadow_reason"]
    assert by_id["q-corr-parent"]["shadow_rank"] == 3
    assert by_id["q-corr-parent"]["root_session_key"] == "codex:parent"
    assert by_id["q-corr-parent"]["signals"]["correction"] == 1
    assert "correction_signal" in by_id["q-corr-parent"]["shadow_reason"]
    assert by_id["q-retry"]["signals"]["retry"] == 1
    assert "retry_only_no_promotion" in by_id["q-retry"]["shadow_reason"]
    assert by_id["q-p0"]["original_rank"] == 1
    assert by_id["q-p0"]["shadow_rank"] == 1
    assert by_id["q-p0"]["original_reason"].startswith("priority=P0_CORE")
    # original order is untouched in the output structure
    assert result["changed_count"] == 2


def test_parent_signal_aggregation_follows_chain() -> None:
    items = [_item("q-child", "codex:child", "P1_GENERAL", "2026-12-01T01:00:00+00:00")]
    signals = [_signal("codex:grandchild", SignalKind.CUSTOM, "用户纠正", retro_id="r-block")]
    result = build_shadow_comparison(
        items,
        signals,
        session_parents={
            "codex:grandchild": "codex:child",
            "codex:child": "codex:root",
        },
    )
    entry = result["items"][0]
    assert entry["root_session_key"] == "codex:root"
    assert entry["signals"]["correction"] == 1
    assert "parent=codex:root" in entry["shadow_reason"]


def test_cli_shadow_compare_reads_sqlite_read_only(make_runtime, capsys) -> None:
    rt = make_runtime()
    for idx, (queue_id, session_key, priority) in enumerate(
        [
            ("q-p0", "codex:p0", "P0_CORE"),
            ("q-retry", "codex:retry", "P1_GENERAL"),
            ("q-risk", "codex:risk", "P1_GENERAL"),
        ],
        start=1,
    ):
        rt.register_session(
            RegisterSessionRequest(
                client="codex",
                session_id=session_key.split(":", 1)[1],
                title=queue_id,
            )
        )
        rt.db.upsert_queue_item(
            DistillQueueItem(
                queue_id=queue_id,
                session_key=session_key,
                client="codex",
                priority=priority,
                status=QueueStatus.QUEUED,
                ingress_channel=IngressChannel.CODEX_ARCHIVE,
                enqueued_at=f"2026-12-01T0{idx}:00:00+00:00",
            )
        )
    rt.db.enqueue_retro(
        RetroItem(
            retro_id="r-retry",
            session_key="codex:retry",
            client="codex",
            kind=SignalKind.RETRY_LOOP,
            severity="warning",
            summary="same input tried 3 times",
        )
    )
    rt.db.enqueue_retro(
        RetroItem(
            retro_id="r-risk",
            session_key="codex:risk",
            client="codex",
            kind=SignalKind.HIGH_RISK_TOOL,
            severity="high",
            summary="高危模式 rm -rf",
            tool_name="Bash",
            detail={"pattern": "rm -rf"},
        )
    )
    db_path = rt.cfg.db_path if hasattr(rt.cfg, "db_path") else Path(rt.cfg.base_dir) / "flywheel.db"
    before_original = [i.queue_id for i in rt.db.list_queued_items_prioritized(limit=10)]
    before_rows = {
        i.queue_id: i.status.value for i in rt.db.list_queue_items(status=QueueStatus.QUEUED)
    }

    rc = main(["--db", str(db_path), "--limit", "10"])
    assert rc == 0
    output = json.loads(capsys.readouterr().out)
    assert output["read_only"] is True
    assert output["original_order"] == before_original == ["q-p0", "q-retry", "q-risk"]
    assert output["shadow_order"][:2] == ["q-p0", "q-risk"]

    # readable text mode works too and nothing in the original claim order changed.
    assert main(["--db", str(db_path), "--limit", "10", "--text"]) == 0
    assert "shadow order:" in capsys.readouterr().out
    after_original = [i.queue_id for i in rt.db.list_queued_items_prioritized(limit=10)]
    after_rows = {
        i.queue_id: i.status.value for i in rt.db.list_queue_items(status=QueueStatus.QUEUED)
    }
    assert after_original == before_original
    assert after_rows == before_rows
    direct = load_from_db(db_path, limit=10)
    assert direct["shadow_order"][:2] == ["q-p0", "q-risk"]


def test_hidden_child_correction_contributes_to_visible_parent(make_runtime):
    rt = make_runtime()
    for name in ("root", "child"):
        rt.register_session(RegisterSessionRequest(client="codex", session_id=name, title=name))
        rt.db.upsert_queue_item(DistillQueueItem(
            queue_id=name, client="codex", session_key=f"codex:{name}",
            parent_session_key="codex:root" if name == "child" else "",
            is_subagent=name == "child",
            priority="P0_CORE" if name == "root" else "P1_GENERAL",
            payload={"chunk_text": "[user] 你理解错了，我只需要 A"} if name == "child" else {},
        ))
    for include in (True, False):
        result = load_from_db(rt.cfg.db_path, limit=1, include_subagents=include)
        assert result["original_order"] == ["root"]
        assert result["items"][0]["signals"]["correction"] == 1


def test_corrections_only_from_user_dialogue():
    from ai_flywheel.core.queue_shadow import correction_turns

    text = "[assistant] 我只需要 A\n[tool] 纠偏\n[user] <skill>纠正</skill>\n[user] 你理解错了，我只需要 A"
    assert correction_turns(text) == 1
