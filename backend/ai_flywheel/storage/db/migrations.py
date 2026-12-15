"""Schema creation and forward migrations.

Every migration is idempotent and runs on every start, so a database written by
an older build converges to the current column contract.
"""
from __future__ import annotations

import json
import shutil
import sqlite3

from ai_flywheel.storage.db.asset_repo import (
    aggregate_skill_usage_from_outcomes,
    classify_skill_health,
)
from ai_flywheel.storage.db.schema import (
    KNOWLEDGE_FTS_COLUMNS,
    SCHEMA_INDEXES_SQL,
    SCHEMA_SQL,
    SCHEMA_TABLES_SQL,
    _KNOWLEDGE_FTS_SQL,
    to_shanghai_date,
)


class MigrationsMixin:
    """Schema creation and forward migrations, applied once per database.

    Every step is idempotent: the migrations run on every start, so a database
    that was written by an older build converges to the current contract.
    """

    def _init_schema(self) -> None:
        preexisting = self.db_path.exists() and self.db_path.stat().st_size > 0
        with self.connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            # Fresh DBs execute the complete final-state DDL in one shot. Preexisting DBs
            # create missing tables first, run additive ALTER migrations, then assert indexes
            # so indexes on newly added columns never fail against older table layouts.
            conn.executescript(SCHEMA_TABLES_SQL if preexisting else SCHEMA_SQL)
            self._migrate_knowledge_fts(conn)
            # The PreToolUse retry counter lives in memory (`core/hooks.py`): a database
            # written before that still holds the table, and nothing reads it any more.
            conn.execute("DROP TABLE IF EXISTS retry_counters")
            # Web policy overrides now live as local YAML files under `<data_dir>/policies/*.yaml`:
            # drop the retired SQLite table on databases written by older builds.
            conn.execute("DROP TABLE IF EXISTS policy_overrides")
            # Legacy workflow mirror tables retired in Wave 2: authoritative run snapshots
            # live in `workflow_runs.nodes_json` and `workflow_runs.planned_writes_json`.
            conn.execute("DROP TABLE IF EXISTS workflow_nodes")
            conn.execute("DROP TABLE IF EXISTS planned_writes")
            self._migrate_to_v2(conn, preexisting=preexisting)
            self._migrate_to_v3(conn, preexisting=preexisting)
            self._migrate_approval_recovery(conn)
            # Bi-temporal rule lineage: additive columns only, so a database
            # written before lineage existed keeps every row it had.
            self._migrate_rule_lineage(conn)
            # High-order rule governance: why / apply_when / sunset_condition /
            # parked_at on `rules`, per-rule decision attribution on `outcomes`, and the
            # preflight index that turns the session-receipt read into an index seek.
            # Additive and idempotent, so it runs on every start.
            self._migrate_rule_governance(conn)
            # The delivery ledger gets its managed-delivery columns here, not in
            # the Feishu layer: the schema must be the same whether or not the
            # Feishu channel is enabled at startup.
            self._ensure_outbox_columns(conn)
            # v4: the unified dictionary, the distill queue and the structured
            # state-transition columns of the one generic trail table.
            self._migrate_to_v4(conn, preexisting=preexisting)
            # Additive queue hierarchy columns: must run even on preexisting v4 DBs.
            self._ensure_queue_hierarchy_columns(conn)
            # Additive outcome attribution columns: must run even on preexisting v4 DBs.
            self._ensure_outcome_columns(conn)
            # Ensure all final-state indexes exist once preexisting tables have all columns.
            if preexisting:
                conn.executescript(SCHEMA_INDEXES_SQL)
            # One-shot startup repairs gated by schema_migrations (versions 5 & 6):
            # preexisting DBs run each pass once; fresh DBs record the markers and skip scanning.
            self._reconcile_partial_skill_failures(conn, preexisting=preexisting)
            self._reconcile_ghost_observing_mistakes(conn, preexisting=preexisting)
            # The builtin dictionary is planted on every start, not only when the
            # migration first runs: a new builtin item reaches an existing database.
            self._seed_builtin_dicts(conn)

    @staticmethod
    def _to_shanghai_date(iso_str: str | None) -> str:
        return to_shanghai_date(iso_str)

    @staticmethod
    def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
        return {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}

    def _ensure_column(self, conn: sqlite3.Connection, table: str, col: str, ddl: str) -> None:
        if col not in self._table_columns(conn, table):
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")

    def _migrate_to_v2(self, conn: sqlite3.Connection, *, preexisting: bool) -> None:
        applied = conn.execute(
            "SELECT version FROM schema_migrations WHERE version = 2"
        ).fetchone()
        if applied:
            return

        # Auto-backup existing v1 database before running schema upgrades
        if preexisting and self.db_path.exists():
            backup = self.db_path.with_name(f"{self.db_path.name}.bak-v1")
            if not backup.exists():
                try:
                    shutil.copy2(self.db_path, backup)
                except OSError:
                    pass

        now = self._now_iso()
        # Universal created_at & updated_at audit columns + batch/optimistic-lock columns
        self._ensure_column(conn, "workflow_runs", "batch_date", "TEXT NOT NULL DEFAULT ''")
        self._ensure_column(conn, "workflow_runs", "batch_seq", "INTEGER NOT NULL DEFAULT 1")
        self._ensure_column(conn, "workflow_runs", "approval_mode", "TEXT NOT NULL DEFAULT 'always'")
        self._ensure_column(conn, "workflow_runs", "version", "INTEGER NOT NULL DEFAULT 1")
        self._ensure_column(conn, "workflow_runs", "created_at", f"TEXT NOT NULL DEFAULT '{now}'")
        self._ensure_column(conn, "workflow_runs", "updated_at", f"TEXT NOT NULL DEFAULT '{now}'")
        self._ensure_column(conn, "workflow_lock", "expires_at", "TEXT")
        self._ensure_column(conn, "workflow_lock", "created_at", f"TEXT NOT NULL DEFAULT '{now}'")
        self._ensure_column(conn, "workflow_lock", "updated_at", f"TEXT NOT NULL DEFAULT '{now}'")
        self._ensure_column(conn, "preflight_receipts", "updated_at", f"TEXT NOT NULL DEFAULT '{now}'")
        self._ensure_column(conn, "outcomes", "updated_at", f"TEXT NOT NULL DEFAULT '{now}'")
        self._ensure_column(conn, "retro_queue", "linked_run_id", "TEXT")
        self._ensure_column(conn, "knowledge_card_metrics", "created_at", f"TEXT NOT NULL DEFAULT '{now}'")
        self._ensure_column(conn, "knowledge_card_metrics", "updated_at", f"TEXT NOT NULL DEFAULT '{now}'")

        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_workflow_runs_batch ON workflow_runs(batch_date DESC, batch_seq DESC)"
        )

        # Backfill existing workflow_runs rows and `run_sessions` links
        rows = conn.execute("SELECT * FROM workflow_runs ORDER BY started_at ASC").fetchall()
        date_counts: dict[str, int] = {}
        for row in rows:
            run_id = row["run_id"]
            bdate = row["batch_date"] or self._to_shanghai_date(row["started_at"])
            seq = date_counts.get(bdate, 0) + 1
            date_counts[bdate] = seq
            created = row["started_at"] or now
            updated = row["finished_at"] or row["started_at"] or now
            conn.execute(
                """
                UPDATE workflow_runs
                SET batch_date = ?, batch_seq = ?, created_at = ?, updated_at = ?
                WHERE run_id = ?
                """,
                (bdate, seq, created, updated, run_id),
            )
            try:
                for sk in json.loads(row["admitted_sessions_json"] or "[]"):
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO run_sessions (
                            run_id, session_key, admitted_chars, disposition, created_at, updated_at
                        ) VALUES (?, ?, 0, 'admitted', ?, ?)
                        """,
                        (run_id, str(sk), created, updated),
                    )
            except Exception:
                pass

        conn.execute(
            "INSERT OR REPLACE INTO schema_migrations (version, name, applied_at) VALUES (2, 'v2_normalized_audit_and_decisions', ?)",
            (now,),
        )

    def _migrate_to_v3(self, conn: sqlite3.Connection, *, preexisting: bool) -> None:
        applied = conn.execute(
            "SELECT version FROM schema_migrations WHERE version = 3"
        ).fetchone()
        if applied:
            return

        # Auto-backup existing v2 database before running v3 schema upgrades
        if preexisting and self.db_path.exists():
            backup = self.db_path.with_name(f"{self.db_path.name}.bak-v2")
            if not backup.exists():
                try:
                    shutil.copy2(self.db_path, backup)
                except OSError:
                    pass

        now = self._now_iso()
        # Rules lifecycle & dormancy metadata
        self._ensure_column(conn, "rules", "last_hit_at", "TEXT")
        self._ensure_column(conn, "rules", "dormant_at", "TEXT")
        self._ensure_column(conn, "rules", "root_cause_key", "TEXT")
        # Skill usage & health tracking (anti-Skill-theater)
        self._ensure_column(conn, "skill_assets", "invoke_count", "INTEGER NOT NULL DEFAULT 0")
        self._ensure_column(conn, "skill_assets", "verified_pass_count", "INTEGER NOT NULL DEFAULT 0")
        self._ensure_column(conn, "skill_assets", "fail_count", "INTEGER NOT NULL DEFAULT 0")
        self._ensure_column(conn, "skill_assets", "last_used_at", "TEXT")
        self._ensure_column(conn, "skill_assets", "health_state", "TEXT NOT NULL DEFAULT 'active'")
        # Knowledge card freshness governance
        self._ensure_column(conn, "knowledge_card_metrics", "freshness_tier", "TEXT NOT NULL DEFAULT 'evolving'")
        self._ensure_column(conn, "knowledge_card_metrics", "last_verified_at", "TEXT")
        self._ensure_column(conn, "knowledge_card_metrics", "valid_until", "TEXT")
        self._ensure_column(conn, "knowledge_card_metrics", "freshness_state", "TEXT NOT NULL DEFAULT 'fresh'")
        # Outcome skill attribution
        self._ensure_column(conn, "outcomes", "used_skills_json", "TEXT NOT NULL DEFAULT '[]'")

        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_rules_root_cause ON rules(root_cause_key)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_knowledge_freshness ON knowledge_card_metrics(freshness_state, valid_until)"
        )
        conn.execute(
            "INSERT OR REPLACE INTO schema_migrations (version, name, applied_at) VALUES (3, 'v3_true_flywheel_evolution', ?)",
            (now,),
        )

    def _migrate_to_v4(self, conn: sqlite3.Connection, *, preexisting: bool) -> None:
        """The data foundation: dictionary table, distill queue and trail columns.

        Idempotent by construction: the tables and indexes come from
        ``SCHEMA_SQL`` with ``IF NOT EXISTS``, and every added column goes
        through ``_ensure_column``. A pre-existing (v3) database is first copied
        to ``<db>.bak-v3``; existing rows are never rewritten.
        """
        applied = conn.execute(
            "SELECT version FROM schema_migrations WHERE version = 4"
        ).fetchone()
        if applied:
            return

        # Auto-backup the existing v3 database before the v4 upgrade.
        if preexisting and self.db_path.exists():
            backup = self.db_path.with_name(f"{self.db_path.name}.bak-v3")
            if not backup.exists():
                try:
                    shutil.copy2(self.db_path, backup)
                except OSError:
                    pass

        now = self._now_iso()
        # The session profile: opt-out plus the content fingerprint / consumption watermark.
        self._ensure_column(conn, "sessions", "opt_out", "INTEGER NOT NULL DEFAULT 0")
        self._ensure_column(conn, "sessions", "opt_out_reason", "TEXT NOT NULL DEFAULT ''")
        self._ensure_column(conn, "sessions", "latest_content_hash", "TEXT NOT NULL DEFAULT ''")
        self._ensure_column(conn, "sessions", "latest_turn_count", "INTEGER NOT NULL DEFAULT 0")
        self._ensure_column(conn, "sessions", "last_consumed_turn", "INTEGER NOT NULL DEFAULT 0")
        self._ensure_column(conn, "sessions", "last_consumed_hash", "TEXT NOT NULL DEFAULT ''")
        # The one generic trail table gains structured state transitions.
        self._ensure_column(conn, "audit_events", "from_status", "TEXT NOT NULL DEFAULT ''")
        self._ensure_column(conn, "audit_events", "to_status", "TEXT NOT NULL DEFAULT ''")
        self._ensure_column(conn, "audit_events", "reason_code", "TEXT NOT NULL DEFAULT ''")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_audit_events_event_type ON audit_events(event_type, seq DESC)"
        )
        # The v4 tables and their indexes, re-asserted for a database that was
        # created by an older build but somehow lacks them.
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_sys_dict_type_enabled ON sys_dict_items(dict_type, enabled, sort_order ASC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_distill_queue_status_priority ON distill_queue(status, priority, enqueued_at ASC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_distill_queue_client_status ON distill_queue(client, status, updated_at DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_distill_queue_session_rev ON distill_queue(session_key, revision DESC, chunk_index ASC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_distill_queue_run ON distill_queue(run_id)"
        )
        conn.execute(
            "INSERT OR REPLACE INTO schema_migrations (version, name, applied_at) VALUES (4, 'v4_data_foundation_dicts_and_queue', ?)",
            (now,),
        )

    def _ensure_queue_hierarchy_columns(self, conn: sqlite3.Connection) -> None:
        """Idempotently add parent-child queue columns and index to existing v4 DBs."""
        self._ensure_column(conn, "distill_queue", "parent_session_key", "TEXT NOT NULL DEFAULT ''")
        self._ensure_column(conn, "distill_queue", "is_subagent", "INTEGER NOT NULL DEFAULT 0")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_distill_queue_parent ON distill_queue(parent_session_key, status)"
        )

    def _ensure_outcome_columns(self, conn: sqlite3.Connection) -> None:
        """Idempotently add additive outcome attribution columns to existing DBs."""
        self._ensure_column(
            conn, "outcomes", "used_knowledge_paths_json", "TEXT NOT NULL DEFAULT '[]'"
        )

    def _reconcile_partial_skill_failures(
        self, conn: sqlite3.Connection, *, preexisting: bool = True
    ) -> None:
        """One-shot repair (v5) for legacy skill_assets rows inflated by partial/unverified outcomes.

        Gated by ``schema_migrations`` version 5 so preexisting databases scan ``outcomes``
        at most once and fresh databases simply record the marker without scanning.
        """
        applied = conn.execute(
            "SELECT version FROM schema_migrations WHERE version = 5"
        ).fetchone()
        if applied:
            return
        now = self._now_iso()
        if preexisting:
            self._run_reconcile_partial_skill_failures(conn, now)
        conn.execute(
            "INSERT OR REPLACE INTO schema_migrations (version, name, applied_at) "
            "VALUES (5, 'v5_reconcile_partial_skill_failures', ?)",
            (now,),
        )

    def _run_reconcile_partial_skill_failures(self, conn: sqlite3.Connection, now: str) -> None:
        """Repair legacy skill_assets rows whose fail_count was inflated by partial outcomes.

        Recognises legacy rows purely by shape against immutable ``outcomes``:
        ``invoke_count`` and ``verified_pass_count`` match ``outcomes`` exactly, while
        ``fail_count`` equals total non-success outcomes and strictly exceeds explicit
        ``failed`` outcomes. Rows without backing ``outcomes`` (e.g. direct test fixtures)
        are left untouched.
        """
        agg = aggregate_skill_usage_from_outcomes(conn)
        if not agg:
            return
        rows = conn.execute(
            """
            SELECT skill_name, invoke_count, verified_pass_count, fail_count,
                   health_state, origin, source_dir
            FROM skill_assets
            """
        ).fetchall()
        for row in rows:
            name = row["skill_name"]
            stats = agg.get(name)
            if not stats:
                continue
            if (
                int(row["invoke_count"] or 0) == stats["invoke_count"]
                and int(row["verified_pass_count"] or 0) == stats["verified_pass_count"]
                and int(row["fail_count"] or 0) == stats["non_success_count"]
                and stats["non_success_count"] > stats["fail_count"]
            ):
                # Same four-state derivation as the usage writers: an observed Skill
                # with no local source stays `external`, not `active`.
                new_health = classify_skill_health(
                    origin=str(row["origin"] or "manual"),
                    source_dir=str(row["source_dir"] or ""),
                    invoke_count=stats["invoke_count"],
                    fail_count=stats["fail_count"],
                    health_state=str(row["health_state"] or "active"),
                    created_at="",
                    cutoff_iso="",
                )
                conn.execute(
                    """
                    UPDATE skill_assets
                    SET fail_count = ?, health_state = ?, updated_at = ?
                    WHERE skill_name = ?
                    """,
                    (stats["fail_count"], new_health, now, name),
                )

    def _migrate_knowledge_fts(self, conn: sqlite3.Connection) -> None:
        """Rebuild the FTS table when its column contract changed (pre-2026-11-23 layouts)."""
        columns = tuple(row["name"] for row in conn.execute("PRAGMA table_info(knowledge_fts)").fetchall())
        if columns != KNOWLEDGE_FTS_COLUMNS:
            conn.execute("DROP TABLE IF EXISTS knowledge_fts")
            conn.execute(_KNOWLEDGE_FTS_SQL)

    def _migrate_approval_recovery(self, conn: sqlite3.Connection) -> None:
        """Columns and cleanup for fix-approval-claim-and-recovery (idempotent)."""
        self._ensure_column(conn, "workflow_lock", "expires_at", "TEXT")
        self._ensure_column(conn, "workflow_lock", "heartbeat_at", "TEXT")
        self._ensure_column(conn, "decision_cards", "result_summary", "TEXT")
        self._ensure_column(conn, "decision_cards", "failed_node", "TEXT")
        # A lock row without expiry can never be taken over nor expired; treat as debris.
        conn.execute("DELETE FROM workflow_lock WHERE expires_at IS NULL")

    def _migrate_rule_lineage(self, conn: sqlite3.Connection) -> None:
        """The bi-temporal rule lineage columns (idempotent, additive).

        ``supersedes_rule_id`` records which rule a new one replaces;
        ``effective_from`` / ``effective_to`` bracket the window in which the
        rule is in force. Existing rows keep every value they had; their lineage
        stays NULL until a lifecycle transition fills it in.
        """
        self._ensure_column(conn, "rules", "supersedes_rule_id", "TEXT")
        self._ensure_column(conn, "rules", "effective_from", "TEXT")
        self._ensure_column(conn, "rules", "effective_to", "TEXT")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_rules_supersedes ON rules(supersedes_rule_id)"
        )

    def _migrate_rule_governance(self, conn: sqlite3.Connection) -> None:
        """High-order rule governance: additive columns and one preflight index.

        Idempotent: every column goes through ``_ensure_column`` and the index through
        ``CREATE INDEX IF NOT EXISTS``, so a database written before this step existed
        converges on every start and an up-to-date one is left as it was.
        """
        self._ensure_column(conn, "rules", "why", "TEXT NOT NULL DEFAULT ''")
        self._ensure_column(conn, "rules", "sunset_condition", "TEXT NOT NULL DEFAULT ''")
        self._ensure_column(conn, "rules", "apply_when", "TEXT NOT NULL DEFAULT ''")
        self._ensure_column(conn, "rules", "parked_at", "TEXT")
        self._ensure_column(conn, "outcomes", "rule_attributions_json", "TEXT NOT NULL DEFAULT '[]'")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_preflight_client_session "
            "ON preflight_receipts(client, session_id, created_at DESC)"
        )

    def _ensure_outbox_columns(self, conn: sqlite3.Connection) -> None:
        """The managed-delivery columns of ``card_deliveries`` (idempotent).

        Lives here, not in the Feishu layer: the delivery ledger's shape must not
        depend on whether the Feishu channel happens to be enabled at startup.
        """
        self._ensure_column(conn, "card_deliveries", "synced_version", "INTEGER NOT NULL DEFAULT 0")
        self._ensure_column(conn, "card_deliveries", "synced_avail", "TEXT NOT NULL DEFAULT ''")
        self._ensure_column(conn, "card_deliveries", "first_try_at", "TEXT")
        self._ensure_column(conn, "card_deliveries", "next_attempt_at", "TEXT")
        # 1 = abandoned: by the send retries (status 'given_up') or by the state sync.
        # Falling back to text is recorded by status 'degraded' alone, so that a later
        # answer on an already-delivered card can still have its outcome written back.
        self._ensure_column(conn, "card_deliveries", "given_up", "INTEGER NOT NULL DEFAULT 0")
        self._ensure_column(conn, "card_deliveries", "reason", "TEXT NOT NULL DEFAULT ''")
        # When the current deferral by a transient listener state began (ISO), NULL when not deferred.
        self._ensure_column(conn, "card_deliveries", "deferred_at", "TEXT")
        # The ask card exactly as delivered; used to restore its buttons after an outage.
        self._ensure_column(conn, "card_deliveries", "ask_card_json", "TEXT")
        # The send counters, one per outcome kind: explicit failures and unknown
        # outcomes are counted separately, not parsed back out of the free-text
        # reason column.
        self._ensure_column(conn, "card_deliveries", "interactive_fails", "INTEGER NOT NULL DEFAULT 0")
        self._ensure_column(conn, "card_deliveries", "unknown_sends", "INTEGER NOT NULL DEFAULT 0")
        # The legacy rows are recognised by their shape, not by a one-time flag:
        # a row the managed path never claimed (no first_try_at) and that already
        # carries a send result was written by the old one-shot path, which only
        # ever sent plain text. Rows the managed path owns always carry a claim.
        conn.execute(
            """
            UPDATE card_deliveries SET channel = 'feishu_text', synced_version = 1
            WHERE channel = 'feishu_cli'
              AND first_try_at IS NULL
              AND synced_version = 0
              AND status IN ('failed', 'sent')
              AND NOT EXISTS (
                  SELECT 1 FROM card_deliveries t
                  WHERE t.card_id = card_deliveries.card_id AND t.channel = 'feishu_text'
              )
            """
        )
        # A legacy 'failed' row: resend as text when the ask card still awaits a decision,
        # otherwise there is nothing left to notify about.
        conn.execute(
            """
            UPDATE card_deliveries SET
                status = CASE WHEN EXISTS (
                              SELECT 1 FROM decision_cards c
                              WHERE c.card_id = card_deliveries.card_id AND c.state = 'open'
                          ) THEN 'pending' ELSE 'skipped' END,
                reason = 'legacy failed delivery'
            WHERE channel = 'feishu_text' AND status = 'failed' AND first_try_at IS NULL
            """
        )

    def _reconcile_ghost_observing_mistakes(
        self, conn: sqlite3.Connection, *, preexisting: bool = True
    ) -> None:
        """One-shot repair (v6) marking observing mistakes already covered by an active rule as promoted.

        Gated by ``schema_migrations`` version 6 so preexisting databases scan
        ``mistake_observations`` at most once and fresh databases simply record the marker.
        """
        applied = conn.execute(
            "SELECT version FROM schema_migrations WHERE version = 6"
        ).fetchone()
        if applied:
            return
        now = self._now_iso()
        if preexisting:
            self._run_reconcile_ghost_observing_mistakes(conn, now)
        conn.execute(
            "INSERT OR REPLACE INTO schema_migrations (version, name, applied_at) "
            "VALUES (6, 'v6_reconcile_ghost_observing_mistakes', ?)",
            (now,),
        )

    def _run_reconcile_ghost_observing_mistakes(self, conn: sqlite3.Connection, now: str) -> None:
        """Mark observing mistakes whose root_cause_key already matches an active rule as promoted.

        Repairs historical rows where a rule was registered with the same
        ``root_cause_key`` without linking back to the originating ``mistake_observations``
        row, so they stop occupying observing slots and re-entering ``eligible_promotions``.
        """
        if "root_cause_key" not in self._table_columns(conn, "rules"):
            return
        if "root_cause_key" not in self._table_columns(conn, "mistake_observations"):
            return
        rows = conn.execute(
            """
            SELECT mo.obs_id, r.rule_id
            FROM mistake_observations mo
            JOIN rules r
              ON r.root_cause_key = mo.root_cause_key
            WHERE mo.status = 'observing'
              AND mo.root_cause_key IS NOT NULL
              AND mo.root_cause_key != ''
              AND r.status != 'retired'
            ORDER BY r.updated_at DESC
            """
        ).fetchall()
        if not rows:
            return
        seen: set[str] = set()
        for row in rows:
            obs_id = str(row["obs_id"])
            if obs_id in seen:
                continue
            seen.add(obs_id)
            conn.execute(
                """
                UPDATE mistake_observations
                SET status = 'promoted',
                    promoted_rule_id = COALESCE(NULLIF(promoted_rule_id, ''), ?),
                    updated_at = ?
                WHERE obs_id = ? AND status = 'observing'
                """,
                (str(row["rule_id"]), now, obs_id),
            )
