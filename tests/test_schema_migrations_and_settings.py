"""Storage schema migrations, system settings, and one-shot repair regression tests.

Covers:
1. `SCHEMA_SQL` alone produces the exact same tables, columns, and indexes as
   `docs/schema.sql` and a freshly initialized `FlywheelDB` (no ALTER patches needed).
2. Zombie mirror tables `workflow_nodes` and `planned_writes` (plus their 3 indexes)
   are absent on fresh DBs and dropped idempotently on preexisting DBs without losing
   `workflow_runs` data.
3. `get_system_setting(key)` keyed lookup works cleanly, `AutomationManager` and
   `FeishuCheckService` read via `get_system_setting`, and `update_runtime_config`
   no longer mirrors `flywheel.yaml` into `system_settings`.
4. One-shot startup repair passes (v5 skill failure reconciliation & v6 ghost observing
   mistake reconciliation) are gated by `schema_migrations`, skipped on fresh DBs,
   run at most once on preexisting DBs, and skipped on subsequent opens.
5. `mcp_server.py` session tool docstrings accurately distinguish metadata registration
   vs immediate queueing, and `increment_rule_hit` is retired in favor of `increment_rule_hits`.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import pytest

from ai_flywheel.config import FeishuCliConfig, FlywheelConfig
from ai_flywheel.core.automation import FIRE_CLAIMS_KEY
from ai_flywheel.mcp_server import build_mcp_server
from ai_flywheel.models import (
    CreateRuleRequest,
    NodeExecution,
    NodeStatus,
    OutcomeStatus,
    PlannedWrite,
    RecordOutcomeRequest,
    RunStatus,
    WorkflowRunRecord,
)
from ai_flywheel.plugins.feishu.check import CHECK_SETTING_KEY, FeishuCheckService
from ai_flywheel.runtime import FlywheelRuntime
from ai_flywheel.storage.db import FlywheelDB
from ai_flywheel.storage.db.schema import SCHEMA_SQL


def _schema_detail(db_path: Path) -> tuple[dict[str, set[str]], set[str]]:
    """Return ({table: {col_name, ...}}, {explicit_index_name, ...}) minus SQLite/FTS internals."""
    conn = sqlite3.connect(str(db_path))
    try:
        tables = sorted(
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
            if not row[0].startswith("sqlite_") and not row[0].startswith("knowledge_fts_")
        )
        columns = {
            table: {row[1] for row in conn.execute(f"PRAGMA table_info('{table}')")}
            for table in tables
        }
        indexes = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index' AND sql IS NOT NULL"
            )
        }
        return columns, indexes
    finally:
        conn.close()


def test_schema_sql_alone_matches_docs_schema_sql_and_runtime_1_to_1(tmp_path: Path, repo_root: Path):
    """A fresh DB created from `SCHEMA_SQL` alone matches `docs/schema.sql` and `FlywheelDB` 1:1."""
    raw_db = tmp_path / "raw_schema_sql.db"
    conn = sqlite3.connect(str(raw_db))
    try:
        conn.executescript(SCHEMA_SQL)
    finally:
        conn.close()

    doc_db = tmp_path / "docs_schema_sql.db"
    ddl = (repo_root / "docs" / "schema.sql").read_text(encoding="utf-8")
    conn = sqlite3.connect(str(doc_db))
    try:
        conn.executescript(ddl)
    finally:
        conn.close()

    rt_db = tmp_path / "runtime.db"
    FlywheelDB(rt_db)

    raw_tables, raw_indexes = _schema_detail(raw_db)
    doc_tables, doc_indexes = _schema_detail(doc_db)
    rt_tables, rt_indexes = _schema_detail(rt_db)

    assert raw_tables == doc_tables
    assert raw_tables == rt_tables
    assert raw_indexes == doc_indexes
    assert raw_indexes == rt_indexes

    for retired in ("workflow_nodes", "planned_writes", "retry_counters", "policy_overrides"):
        assert retired not in raw_tables
        assert retired not in doc_tables
        assert retired not in rt_tables
    for retired_idx in ("idx_workflow_nodes_run", "idx_planned_writes_run", "idx_planned_writes_status"):
        assert retired_idx not in raw_indexes
        assert retired_idx not in doc_indexes
        assert retired_idx not in rt_indexes


def test_preexisting_db_drops_zombie_workflow_tables_without_losing_runs(tmp_path: Path):
    """Opening an older DB drops `workflow_nodes` & `planned_writes` idempotently while keeping runs intact."""
    db_path = tmp_path / "legacy.db"
    db = FlywheelDB(db_path)
    db.save_workflow_run(
        WorkflowRunRecord(
            run_id="run-legacy-keep",
            trigger="cli",
            phase="daily",
            runner_mode="dry_run",
            status=RunStatus.PASS,
            admitted_sessions=["codex:sess-keep"],
            nodes=[
                NodeExecution(
                    node_id="P00_PREPARE",
                    name="准备与对账",
                    actor="cli",
                    status=NodeStatus.PASS,
                    summary="ok",
                )
            ],
            planned_writes=[
                PlannedWrite(
                    target_kind="knowledge_doc",
                    action="create",
                    relative_path="lessons/2026-12-01-keep.md",
                    title="保留记录",
                    summary="确保主表快照不丢",
                )
            ],
        )
    )

    # Inject legacy zombie tables + indexes + rows and clear run_sessions / v2 marker
    # to exercise both the DROP TABLE cleanup and v2 backfill path.
    with sqlite3.connect(str(db_path)) as conn:
        conn.executescript(
            """
            CREATE TABLE workflow_nodes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL,
                step_order INTEGER NOT NULL DEFAULT 0,
                node_id TEXT NOT NULL
            );
            CREATE TABLE planned_writes (
                write_id TEXT PRIMARY KEY,
                run_id TEXT NOT NULL,
                seq_no INTEGER NOT NULL DEFAULT 0,
                decision_status TEXT NOT NULL DEFAULT 'pending',
                target_kind TEXT NOT NULL DEFAULT 'knowledge_doc'
            );
            CREATE INDEX idx_workflow_nodes_run ON workflow_nodes(run_id, step_order);
            CREATE INDEX idx_planned_writes_run ON planned_writes(run_id, seq_no);
            CREATE INDEX idx_planned_writes_status ON planned_writes(decision_status, target_kind);
            INSERT INTO workflow_nodes (run_id, step_order, node_id) VALUES ('run-legacy-keep', 0, 'P00_PREPARE');
            INSERT INTO planned_writes (write_id, run_id, seq_no) VALUES ('run-legacy-keep:w0', 'run-legacy-keep', 0);
            DELETE FROM run_sessions WHERE run_id = 'run-legacy-keep';
            DELETE FROM schema_migrations WHERE version = 2;
            """
        )

    reopened = FlywheelDB(db_path)
    tables, indexes = _schema_detail(db_path)
    assert "workflow_nodes" not in tables
    assert "planned_writes" not in tables
    assert "idx_workflow_nodes_run" not in indexes
    assert "idx_planned_writes_run" not in indexes
    assert "idx_planned_writes_status" not in indexes

    run = reopened.get_workflow_run("run-legacy-keep")
    assert run is not None
    assert run.status == RunStatus.PASS
    assert [n.node_id for n in run.nodes] == ["P00_PREPARE"]
    assert [w.relative_path for w in run.planned_writes] == ["lessons/2026-12-01-keep.md"]

    with reopened.connect() as conn:
        rs = conn.execute(
            "SELECT session_key FROM run_sessions WHERE run_id = ?", ("run-legacy-keep",)
        ).fetchall()
        assert [row["session_key"] for row in rs] == ["codex:sess-keep"]

    # Second open is idempotent and leaves everything intact.
    reopened_again = FlywheelDB(db_path)
    assert reopened_again.get_workflow_run("run-legacy-keep") is not None


def test_get_system_setting_and_config_update_no_longer_mirrors_into_system_settings(
    tmp_path: Path, make_runtime
):
    """Keyed `get_system_setting` works directly, and `update_runtime_config` writes zero config mirror rows."""
    rt = make_runtime(use_load_config=True, skip_fts_sync=True)

    # Missing key -> None
    assert rt.db.get_system_setting("nonexistent.key") is None

    # Set + keyed get + update round-trip
    rt.db.set_system_setting(
        FIRE_CLAIMS_KEY,
        "automation",
        {"2026-12-01T20:00:00+08:00": {"run_id": "run-claim-1", "source": "cron"}},
        updated_by="automation",
    )
    claim_row = rt.db.get_system_setting(FIRE_CLAIMS_KEY)
    assert claim_row is not None
    assert claim_row["key"] == FIRE_CLAIMS_KEY
    assert claim_row["category"] == "automation"
    assert claim_row["value"]["2026-12-01T20:00:00+08:00"]["run_id"] == "run-claim-1"

    # AutomationManager._read_fire_claims reads via get_system_setting (never requires list_system_settings)
    claims = rt.automation._read_fire_claims()
    assert claims["2026-12-01T20:00:00+08:00"]["run_id"] == "run-claim-1"

    # FeishuCheckService._read_setting reads via get_system_setting
    rt.db.set_system_setting(
        CHECK_SETTING_KEY,
        "feishu",
        {"state": "passed", "card_id": "fcheck-1"},
        updated_by="feishu_check",
    )

    class _MinimalRunner:
        target_path = ""

        def version(self) -> str:
            return "1.0.99"

    fcfg = FlywheelConfig(base_dir=tmp_path)
    fcfg.delivery.feishu_cli = FeishuCliConfig(enabled=True, interactive=True, user_id="ou_1")
    check_svc = FeishuCheckService(fcfg, _MinimalRunner(), {"state": "ready", "ready": True}, db=rt.db)  # type: ignore[arg-type]
    assert check_svc._read_setting() == {"state": "passed", "card_id": "fcheck-1"}

    # update_runtime_config writes flywheel.yaml + audit_events, NOT config mirrors in system_settings
    before_keys = {row["key"] for row in rt.db.list_system_settings()}
    rt.update_runtime_config(
        {
            "workflow": {"approval_mode": "smart"},
            "sessions": {"triage": {"min_chars": 950}},
        }
    )
    after_keys = {row["key"] for row in rt.db.list_system_settings()}
    assert after_keys == before_keys
    assert rt.db.get_system_setting("workflow.approval_mode") is None
    assert rt.db.get_system_setting("sessions.triage") is None

    events = rt.db.list_audit_events(entity_type="system_settings", entity_id="flywheel.yaml")
    assert any(e["event_type"] == "config_updated" for e in events)

    # _without_redacted_secrets strips both empty string and [REDACTED]
    cleaned = FlywheelRuntime._without_redacted_secrets(
        {
            "runner": {"api": {"api_key": "", "model": "m1"}},
            "delivery": {"webhook": {"secret": "[REDACTED]", "url": "https://example.invalid"}},
        }
    )
    assert "api_key" not in cleaned["runner"]["api"]
    assert cleaned["runner"]["api"]["model"] == "m1"
    assert "secret" not in cleaned["delivery"]["webhook"]
    assert cleaned["delivery"]["webhook"]["url"] == "https://example.invalid"


def test_one_shot_repair_migrations_v5_and_v6_record_and_skip_subsequent_opens(
    make_runtime, monkeypatch: pytest.MonkeyPatch
):
    """Fresh DBs record v5/v6 without scanning; preexisting pre-v5/v6 DBs repair once and skip thereafter."""
    calls: list[str] = []
    orig_v5 = FlywheelDB._run_reconcile_partial_skill_failures
    orig_v6 = FlywheelDB._run_reconcile_ghost_observing_mistakes

    def _spy_v5(self: FlywheelDB, conn: sqlite3.Connection, now: str) -> None:
        calls.append("v5")
        orig_v5(self, conn, now)

    def _spy_v6(self: FlywheelDB, conn: sqlite3.Connection, now: str) -> None:
        calls.append("v6")
        orig_v6(self, conn, now)

    monkeypatch.setattr(FlywheelDB, "_run_reconcile_partial_skill_failures", _spy_v5)
    monkeypatch.setattr(FlywheelDB, "_run_reconcile_ghost_observing_mistakes", _spy_v6)

    # 1. Fresh DB: records versions 5 & 6 and runs ZERO scan passes.
    rt = make_runtime(use_load_config=True, skip_fts_sync=True)
    assert calls == []
    with rt.db.connect() as conn:
        rows = {
            row["version"]: row["name"]
            for row in conn.execute("SELECT version, name FROM schema_migrations").fetchall()
        }
    assert rows[5] == "v5_reconcile_partial_skill_failures"
    assert rows[6] == "v6_reconcile_ghost_observing_mistakes"

    # 2. Reopening an already-migrated DB skips both scans completely.
    FlywheelDB(rt.db.db_path)
    assert calls == []

    # 3. Seed legacy data anomalies & clear v5/v6 markers to simulate a preexisting pre-v5/v6 DB.
    rt.receipts.record_outcome(
        RecordOutcomeRequest(
            session_key="codex:v5-partial",
            client="codex",
            status=OutcomeStatus.PARTIAL,
            summary="部分完成",
            used_skills=["partial-skill"],
        )
    )
    obs, _ = rt.db.upsert_mistake_observation(
        root_cause_key="ghost-v6-key",
        title="已有规则覆盖的旧错题",
        severity_grade="red_silent",
        session_key="codex:v6-sess",
    )
    rule = rt.activation.register_rule(
        CreateRuleRequest(
            title="避坑规则：v6 校准验证",
            triggers=["v6"],
            checklist=["核对迁移门禁"],
        ),
        root_cause_key="ghost-v6-key",
    )
    # Receipts no longer attribute used_skills, so the legacy ledger row is seeded
    # directly with the old-rule inflated shape (1 partial outcome -> invoke 1, fail 1).
    rt.db.upsert_skill_asset(
        skill_name="partial-skill", source_dir="", description="", origin="observed"
    )
    with rt.db.connect() as conn:
        conn.execute(
            "UPDATE skill_assets SET invoke_count = 1, verified_pass_count = 0, fail_count = 1, "
            "health_state = 'failing' WHERE skill_name = 'partial-skill'"
        )
        conn.execute("DELETE FROM schema_migrations WHERE version IN (5, 6)")

    # First reopen runs both repairs ONCE and repairs both rows.
    repaired_db = FlywheelDB(rt.db.db_path)
    assert calls == ["v5", "v6"]
    skill = {s["skill_name"]: s for s in repaired_db.list_skill_assets()}["partial-skill"]
    assert skill["fail_count"] == 0
    assert skill["health_state"] == "external"
    reconciled = repaired_db.get_mistake_observation_by_root_cause_key("ghost-v6-key")
    assert reconciled is not None
    assert reconciled["obs_id"] == obs["obs_id"]
    assert reconciled["status"] == "promoted"
    assert reconciled["promoted_rule_id"] == rule.rule_id

    # Subsequent reopen skips both scans again.
    FlywheelDB(rt.db.db_path)
    assert calls == ["v5", "v6"]


@pytest.mark.asyncio
async def test_mcp_session_tool_docstrings_and_retired_increment_rule_hit(make_runtime):
    """MCP session tool descriptions stay truthful and legacy `increment_rule_hit` is retired."""
    rt = make_runtime(use_load_config=True, skip_fts_sync=True)
    assert not hasattr(rt.db, "increment_rule_hit")
    assert hasattr(rt.db, "increment_rule_hits")

    mcp = build_mcp_server(rt)
    tools = {tool.name: tool for tool in await mcp.list_tools()}
    reg_desc = tools["flywheel_register_session"].description or ""
    assert "sessions" in reg_desc
    assert "flywheel_ingest_session" in reg_desc
    assert "flywheel_session_intent" in reg_desc

    intent_desc = tools["flywheel_session_intent"].description or ""
    assert "structured_brief" in intent_desc
    assert "flywheel_ingest_session" in intent_desc

    # flywheel_status calls get_overview() without public_mode kwarg
    status_res: Any = await mcp.call_tool("flywheel_status", {})
    assert status_res is not None
