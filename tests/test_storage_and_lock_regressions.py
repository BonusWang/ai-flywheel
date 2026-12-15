"""Storage, session/FTS locking, clock consistency, config hygiene, and targeted regression tests."""
from __future__ import annotations

import contextlib
import json
import sqlite3
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient

from ai_flywheel import cli
from ai_flywheel.adapters.knowledge import KnowledgeSinkAdapter
from ai_flywheel.adapters.knowledge_index import KnowledgeIndexMixin
from ai_flywheel.app import create_app
from ai_flywheel.config import (
    FlywheelConfig,
    _leaf_paths,
    load_config,
    save_config,
)
from ai_flywheel.core.dream import run_dream_consolidation
from ai_flywheel.models import (
    CheckResult,
    CreateRuleRequest,
    OutcomeCheck,
    OutcomeOrigin,
    OutcomeRecord,
    OutcomeStatus,
    PlannedWrite,
    PreflightRequest,
    RecordOutcomeRequest,
    RuleStatus,
    RunStatus,
    VerificationKind,
    WorkflowRunRecord,
)
from ai_flywheel.plugins.feishu.channel import FeishuChannel
from ai_flywheel.plugins.feishu.listen import MAX_SEEN_EVENT_IDS, FeishuClickListener
from ai_flywheel.plugins.wiki_schema import t5_adapter
from ai_flywheel.storage.clock import FakeClock
from ai_flywheel.storage.db import FlywheelDB
from ai_flywheel.storage.outbox import OutboxDB

REPO_ROOT = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------- 1. outcomes.used_knowledge_paths


def test_outcomes_used_knowledge_paths_sqlite_roundtrip_and_fallback(make_runtime) -> None:
    rt = make_runtime(copy_profile=False, skills_dir=False, runner_mode="dry_run", skip_fts_sync=True)
    session_key = "codex:s-paths"
    paths = ["lessons/2026-12-01-alpha.md", "topics/cache-guard.md"]

    saved = rt.receipts.record_outcome(
        RecordOutcomeRequest(
            session_key=session_key,
            client="codex",
            status=OutcomeStatus.SUCCESS,
            summary="verified with cards",
            used_knowledge_paths=paths,
        )
    )
    assert saved.used_knowledge_paths == paths

    loaded = rt.db.list_outcomes(limit=10)
    assert len(loaded) == 1
    assert loaded[0].outcome_id == saved.outcome_id
    assert loaded[0].used_knowledge_paths == paths

    # Delete receipt files on disk: SQLite column alone must still serve explicit paths.
    receipts_dir = rt.cfg.data_path / "receipts" / "outcomes"
    for receipt_file in receipts_dir.glob("*.json"):
        receipt_file.unlink()
    assert rt.db.list_session_explicit_knowledge_paths(session_key) == set(paths)

    # Historical row fallback: empty DB column falls back to on-disk receipt JSON.
    legacy_key = "codex:s-legacy"
    legacy_card = "lessons/2026-11-01-historical.md"
    legacy = rt.receipts.record_outcome(
        RecordOutcomeRequest(
            session_key=legacy_key,
            client="codex",
            status=OutcomeStatus.SUCCESS,
            summary="legacy outcome",
            used_knowledge_paths=[legacy_card],
        )
    )
    with rt.db.connect() as conn:
        conn.execute(
            "UPDATE outcomes SET used_knowledge_paths_json = '[]' WHERE outcome_id = ?",
            (legacy.outcome_id,),
        )
    assert rt.db.list_session_explicit_knowledge_paths(legacy_key) == {legacy_card}


def test_migration_idempotently_adds_used_knowledge_paths_column(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.db"
    FlywheelDB(db_path)
    # Recreate `outcomes` without `used_knowledge_paths_json` to simulate a pre-Wave-0 v4 DB.
    with contextlib.closing(sqlite3.connect(db_path)) as conn:
        conn.execute("DROP TABLE outcomes")
        conn.execute(
            """
            CREATE TABLE outcomes (
                outcome_id TEXT PRIMARY KEY,
                receipt_hash TEXT NOT NULL,
                session_key TEXT NOT NULL,
                client TEXT NOT NULL,
                preflight_receipt_id TEXT,
                origin TEXT NOT NULL,
                status TEXT NOT NULL,
                summary TEXT NOT NULL DEFAULT '',
                checks_json TEXT NOT NULL,
                applied_rule_ids_json TEXT NOT NULL,
                artifacts_json TEXT NOT NULL,
                revalidation_effects_json TEXT NOT NULL DEFAULT '[]',
                rule_attributions_json TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL DEFAULT '',
                used_skills_json TEXT NOT NULL DEFAULT '[]'
            )
            """
        )
        conn.commit()

    db = FlywheelDB(db_path)
    with db.connect() as conn:
        cols = {row["name"] for row in conn.execute("PRAGMA table_info(outcomes)").fetchall()}
    assert "used_knowledge_paths_json" in cols

    # Second open is idempotent.
    db2 = FlywheelDB(db_path)
    rec = OutcomeRecord(
        outcome_id="out-migrated",
        receipt_hash="hash-1",
        session_key="codex:m1",
        client="codex",
        origin=OutcomeOrigin.NATURAL,
        status=OutcomeStatus.SUCCESS,
        summary="after migration",
        checks=[],
        applied_rule_ids=[],
        artifacts=[],
        used_knowledge_paths=["lessons/migrated.md"],
    )
    db2.save_outcome(rec)
    assert db2.list_outcomes()[0].used_knowledge_paths == ["lessons/migrated.md"]


# ---------------------------------------------------------------- 2. queue _session_lock


def test_on_opt_out_and_on_hand_distilled_skip_acquire_session_lock(
    make_runtime, monkeypatch: pytest.MonkeyPatch
) -> None:
    rt = make_runtime(copy_profile=False, skills_dir=False, runner_mode="dry_run", skip_fts_sync=True)
    locked_keys: list[str] = []
    original_lock = rt.queue._session_lock

    @contextlib.contextmanager
    def _spy_lock(session_key: str):
        locked_keys.append(session_key)
        with original_lock(session_key):
            yield

    monkeypatch.setattr(rt.queue, "_session_lock", _spy_lock)

    opt_res = rt.queue.on_opt_out("codex:opt-lock", reason="no distill", actor="test")
    assert opt_res["action"] == "excluded"
    assert "codex:opt-lock" in locked_keys

    locked_keys.clear()
    skip_res = rt.queue.on_hand_distilled_skip(
        "codex:skip-lock", wiki_paths=["lessons/hand.md"], actor="test"
    )
    assert skip_res["action"] == "excluded"
    assert "codex:skip-lock" in locked_keys


# ---------------------------------------------------------------- 3. per-instance _fts_sync_lock


def test_knowledge_adapter_uses_per_instance_fts_sync_lock(tmp_path: Path, make_runtime) -> None:
    rt_a = make_runtime(tmp_path / "a", copy_profile=False, skills_dir=False, runner_mode="dry_run", skip_fts_sync=True)
    rt_b = make_runtime(tmp_path / "b", copy_profile=False, skills_dir=False, runner_mode="dry_run", skip_fts_sync=True)

    assert isinstance(rt_a.knowledge, KnowledgeSinkAdapter)
    assert isinstance(rt_b.knowledge, KnowledgeSinkAdapter)
    assert rt_a.knowledge._fts_sync_lock is not None
    assert rt_b.knowledge._fts_sync_lock is not None
    assert rt_a.knowledge._fts_sync_lock is not rt_b.knowledge._fts_sync_lock
    assert KnowledgeIndexMixin._fts_sync_lock is None

    # Mixin-only subclasses without KnowledgeSinkAdapter.__init__ also get per-instance locks.
    class _BareIndex(KnowledgeIndexMixin):
        pass

    bare_a = _BareIndex()
    bare_b = _BareIndex()
    lock_a = bare_a._ensure_fts_sync_lock()
    lock_b = bare_b._ensure_fts_sync_lock()
    assert lock_a is not lock_b
    assert bare_a._ensure_fts_sync_lock() is lock_a


# ---------------------------------------------------------------- 4. save_config LF+atomic & config hygiene


def test_save_config_writes_lf_atomically_and_drops_dead_keys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FLYWHEEL_D2_WORK_ROOT_ENV", "CUSTOM_WORK_ROOT")
    legacy_path = tmp_path / "flywheel.yaml"
    legacy_path.write_text(
        "capabilities:\n"
        "  skills_dirs: []\n"
        "  agents_dirs: ['./agents']\n"
        "workflow:\n"
        "  daily_cron: '0 20 * * *'\n"
        "  weekly_exception_cron: '0 20 * * 5'\n",
        encoding="utf-8",
    )

    cfg = load_config(config_path=legacy_path)
    assert not hasattr(cfg.capabilities, "agents_dirs")
    assert not hasattr(cfg.workflow, "weekly_exception_cron")
    assert cfg.knowledge_sink.wiki_d2_work_root_env == "CUSTOM_WORK_ROOT"

    saved_path = save_config(cfg)
    raw_bytes = saved_path.read_bytes()
    assert b"\r\n" not in raw_bytes
    assert b"\r" not in raw_bytes
    assert list(tmp_path.glob("*.tmp")) == []

    reloaded = yaml.safe_load(raw_bytes.decode("utf-8"))
    assert "agents_dirs" not in reloaded["capabilities"]
    assert "weekly_exception_cron" not in reloaded["workflow"]


def test_flywheel_yaml_example_covers_all_config_keys_and_drops_dead_keys() -> None:
    example_raw = yaml.safe_load((REPO_ROOT / "flywheel.yaml.example").read_text(encoding="utf-8"))
    FlywheelConfig.model_validate(example_raw)
    assert "agents_dirs" not in example_raw["capabilities"]
    assert "weekly_exception_cron" not in example_raw["workflow"]
    assert _leaf_paths(example_raw) == _leaf_paths(FlywheelConfig().model_dump())


# ---------------------------------------------------------------- 5. growth metrics superseded & stale_skill_days


def test_compute_live_growth_metrics_excludes_superseded_and_accepts_stale_skill_days(
    make_runtime,
) -> None:
    now = datetime(2026, 12, 15, 12, 0, 0, tzinfo=timezone.utc)
    rt = make_runtime(
        copy_profile=False, skills_dir=False, runner_mode="dry_run", skip_fts_sync=True, clock=FakeClock(now)
    )

    # Cards with valid_until in the past across all four freshness states.
    rt.db.upsert_knowledge_freshness(
        "lessons/expired-fresh.md",
        freshness_tier="volatile",
        last_verified_at="2026-10-01",
        valid_until="2026-11-01",
        freshness_state="fresh",
    )
    rt.db.upsert_knowledge_freshness(
        "lessons/needs-recheck.md",
        freshness_tier="volatile",
        last_verified_at="2026-10-01",
        valid_until="2026-11-01",
        freshness_state="needs_recheck",
    )
    rt.db.upsert_knowledge_freshness(
        "lessons/archived.md",
        freshness_tier="volatile",
        last_verified_at="2026-10-01",
        valid_until="2026-11-01",
        freshness_state="archived",
    )
    rt.db.upsert_knowledge_freshness(
        "lessons/superseded.md",
        freshness_tier="volatile",
        last_verified_at="2026-10-01",
        valid_until="2026-11-01",
        freshness_state="superseded",
    )

    # A 15-day-old unused flywheel Skill: stale at 10 days, not stale at 21 days.
    rt.db.upsert_skill_asset(
        skill_name="fw-15d",
        source_dir="skills/fw-15d",
        description="test",
        origin="flywheel_created",
    )
    with rt.db.connect() as conn:
        conn.execute(
            "UPDATE skill_assets SET created_at = ? WHERE skill_name = ?",
            ((now - timedelta(days=15)).isoformat(), "fw-15d"),
        )

    metrics_default = rt.db.compute_live_growth_metrics(today_ymd="2026-12-15")
    assert metrics_default["expired_card_count"] == 2
    assert metrics_default["stale_skill_count"] == 0

    metrics_short = rt.db.compute_live_growth_metrics(today_ymd="2026-12-15", stale_skill_days=10)
    assert metrics_short["expired_card_count"] == 2
    assert metrics_short["stale_skill_count"] == 1


# ---------------------------------------------------------------- 6. clock consistency


def test_activation_and_dream_honor_injected_clock(make_runtime) -> None:
    t0 = datetime(2026, 6, 1, 8, 0, 0, tzinfo=timezone.utc)
    clock = FakeClock(t0)
    rt = make_runtime(copy_profile=False, skills_dir=False, runner_mode="dry_run", skip_fts_sync=True, clock=clock)

    rule = rt.activation.register_rule(
        CreateRuleRequest(
            rule_id="rule-clock",
            title="时钟一致性规则",
            triggers=["clocktest"],
            checklist=["核对时钟"],
        )
    )
    assert rule.effective_from == t0.isoformat()
    assert rule.created_at == t0.isoformat()

    clock.advance(2 * 3600)
    t1 = clock.now()
    pf = rt.activation.preflight_activate(
        PreflightRequest(task="运行 clocktest 核对", client="codex", session_id="s-clk")
    )
    assert pf.created_at == t1.isoformat()

    clock.advance(24 * 3600)
    t2 = clock.now()
    outcome = OutcomeRecord(
        outcome_id="out-clk",
        receipt_hash="hash-clk",
        session_key="codex:s-other",
        client="codex",
        origin=OutcomeOrigin.NATURAL,
        status=OutcomeStatus.SUCCESS,
        summary="passed",
        checks=[
            OutcomeCheck(
                name="c1",
                result=CheckResult.PASS,
                kind=VerificationKind.REAL,
                evidence=["ok"],
                rule_id="rule-clock",
            )
        ],
        applied_rule_ids=["rule-clock"],
        artifacts=[],
    )
    rt.activation.revalidate_from_outcome(outcome)
    refreshed = rt.db.get_rule("rule-clock")
    assert refreshed is not None
    assert refreshed.revalidation_history[-1]["at"] == t2.isoformat()

    clock.advance(24 * 3600)
    t3 = clock.now()
    retired = rt.activation.transition_rule_status("rule-clock", RuleStatus.RETIRED, note="done")
    assert retired is not None
    assert retired.effective_to == t3.isoformat()

    # Dream consolidation forwards now_utc into archive_stale_low_severity_observations.
    obs, _ = rt.db.upsert_mistake_observation(
        root_cause_key="clock-obs",
        severity_grade="yellow_caught",
        title="旧观察项",
    )
    # Observation updated_at is t3; running dream at t3 + 20 days must archive it even if DB clock stays at t3.
    dream_now = t3 + timedelta(days=20)
    dream_res = run_dream_consolidation(rt.cfg, rt.db, now_utc=dream_now)
    assert [o["obs_id"] for o in dream_res["auto_archived_observations"]] == [obs["obs_id"]]
    archived_obs = rt.db.get_mistake_observation(obs["obs_id"])
    assert archived_obs is not None and archived_obs["status"] == "archived"
    assert archived_obs["updated_at"] == dream_now.isoformat()


# ---------------------------------------------------------------- 7. targeted fixes


def test_feishu_listener_bounds_seen_event_ids() -> None:
    seen: list[str] = []
    listener = FeishuClickListener(
        runner=None,  # type: ignore[arg-type]
        on_click=lambda ev: seen.append(str(ev["event_id"])),
        max_seen_event_ids=5,
    )
    assert isinstance(listener._seen_event_ids, OrderedDict)
    assert FeishuClickListener._max_seen_event_ids == MAX_SEEN_EVENT_IDS == 10_000

    for idx in range(8):
        listener._handle_line(json.dumps({"event_id": f"ev-{idx}"}))
    assert len(listener._seen_event_ids) == 5
    assert list(listener._seen_event_ids.keys()) == ["ev-3", "ev-4", "ev-5", "ev-6", "ev-7"]
    assert seen == [f"ev-{i}" for i in range(8)]

    # Recent event is still deduplicated; evicted oldest event is accepted again.
    listener._handle_line(json.dumps({"event_id": "ev-7"}))
    assert len(seen) == 8
    listener._handle_line(json.dumps({"event_id": "ev-0"}))
    assert len(seen) == 9
    assert len(listener._seen_event_ids) == 5
    assert list(listener._seen_event_ids.keys()) == ["ev-4", "ev-5", "ev-6", "ev-7", "ev-0"]


def test_feishu_channel_routine_click_builds_card_writes_once(
    make_runtime, monkeypatch: pytest.MonkeyPatch
) -> None:
    rt = make_runtime(copy_profile=False, skills_dir=False, runner_mode="dry_run", skip_fts_sync=True)
    rt.cfg.delivery.feishu_cli.enabled = True
    rt.cfg.delivery.feishu_cli.user_id = "ou_approver"
    outbox = OutboxDB(rt.db)
    approved_calls: list[dict[str, Any]] = []

    run = WorkflowRunRecord(
        run_id="run-routine-1",
        batch_date="2026-12-15",
        batch_seq=1,
        status=RunStatus.AWAITING_APPROVAL,
        planned_writes=[
            PlannedWrite(
                target_kind="knowledge_doc",
                action="create",
                relative_path="lessons/a.md",
                title="A",
                summary="routine A",
            ),
            PlannedWrite(
                target_kind="skill_improvement",
                action="update",
                title="Skill B",
                summary="sensitive B",
            ),
            PlannedWrite(
                target_kind="knowledge_doc",
                action="create",
                relative_path="lessons/c.md",
                title="C",
                summary="routine C",
            ),
        ],
    )
    rt.db.save_workflow_run(run)
    card_id = "card-routine-1"
    rt.db.save_decision_card(
        card_id=card_id,
        run_id=run.run_id,
        kind="ask",
        state="open",
        title="Approval",
        body_markdown="",
        options=[],
    )
    outbox.register(card_id=card_id, channel="feishu_cli")

    ch = FeishuChannel(
        rt.cfg,
        rt.db,
        outbox,
        runner=None,  # type: ignore[arg-type]
        approve_fn=lambda run_id, **kw: approved_calls.append({"run_id": run_id, **kw}),
        process_role="cli",
    )
    card_writes_calls = 0
    orig_card_writes = ch._card_writes

    def _counted_card_writes(r: Any) -> list[dict[str, Any]]:
        nonlocal card_writes_calls
        card_writes_calls += 1
        return orig_card_writes(r)

    monkeypatch.setattr(ch, "_card_writes", _counted_card_writes)
    monkeypatch.setattr(ch, "_sync_soon", lambda: None)

    ch._handle_click(
        {
            "action_value": {"card": card_id, "action": "approve_routine"},
            "operator_id": "ou_approver",
            "message_id": "om_123",
        }
    )

    assert card_writes_calls == 1
    assert approved_calls and approved_calls[0]["approved_indices"] == [0, 2]


def test_site_list_dicts_queries_db_once(make_runtime, monkeypatch: pytest.MonkeyPatch) -> None:
    rt = make_runtime(copy_profile=False, skills_dir=False, runner_mode="dry_run", skip_fts_sync=True)
    list_calls = 0
    grouped_calls = 0
    orig_list = rt.db.list_dicts
    orig_grouped = rt.db.get_dicts_grouped

    def _spy_list(*args: Any, **kwargs: Any):
        nonlocal list_calls
        list_calls += 1
        return orig_list(*args, **kwargs)

    def _spy_grouped(*args: Any, **kwargs: Any):
        nonlocal grouped_calls
        grouped_calls += 1
        return orig_grouped(*args, **kwargs)

    monkeypatch.setattr(rt.db, "list_dicts", _spy_list)
    monkeypatch.setattr(rt.db, "get_dicts_grouped", _spy_grouped)

    with TestClient(create_app(runtime=rt, process_role="cli")) as client:
        resp = client.get("/api/site/dicts")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == len(body["items"]) > 0
    assert sum(len(v) for v in body["dicts"].values()) == body["total"]
    assert list_calls == 1
    assert grouped_calls == 0


def test_cli_hook_forward_help_includes_timeout(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(["hook-forward", "--help"])
    assert exc.value.code == 0
    assert "--timeout" in capsys.readouterr().out

    # Also verify the main argparse subparser includes --timeout (not only the fast-path parser).
    cli_src = (REPO_ROOT / "backend" / "ai_flywheel" / "cli.py").read_text(encoding="utf-8")
    assert 'p_hook.add_argument(\n        "--timeout"' in cli_src.replace("\r\n", "\n")


def test_t5_adapter_has_no_literal_if_true_and_splits_draft() -> None:
    src = Path(t5_adapter.__file__).read_text(encoding="utf-8")
    assert "if True:" not in src
    layout = t5_adapter._split_draft_body(
        "# Title\n适用触发：部署失败时\n背景与结论：先检查环境变量\n\n## 可执行做法\n- 检查日志\n"
    )
    assert layout.trigger == "部署失败时"
    assert layout.conclusion == "先检查环境变量"
    assert layout.sections == [("可执行做法", ["- 检查日志"])]
