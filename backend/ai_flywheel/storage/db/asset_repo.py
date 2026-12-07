"""Skill assets, policy overrides and system settings.

These are the maintainer's own registrations and overrides: which local Skills
the flywheel knows about, which policies are overridden and which settings are
in force. They are not part of the rule lifecycle, so they live apart from it.
"""
from __future__ import annotations

import json
import sqlite3
from typing import Any


def aggregate_skill_usage_from_outcomes(conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    """Aggregate Skill invocation/pass/fail ground truth from immutable `outcomes` rows.

    Only explicit ``status == 'failed'`` outcomes count toward ``fail_count``;
    ``partial`` and ``unverified`` outcomes increment ``invoke_count`` (and are
    tracked in ``non_success_count`` solely so startup migration can recognise
    legacy rows inflated under the pre-fix boolean rule).
    """
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(outcomes)").fetchall()}
    if "used_skills_json" not in cols:
        return {}
    rows = conn.execute(
        "SELECT status, used_skills_json, created_at FROM outcomes ORDER BY created_at ASC"
    ).fetchall()
    agg: dict[str, dict[str, Any]] = {}
    for row in rows:
        raw_skills = row["used_skills_json"]
        if not raw_skills:
            continue
        try:
            parsed = json.loads(raw_skills)
        except (TypeError, ValueError):
            continue
        if not isinstance(parsed, list):
            continue
        names = [s.strip() for s in dict.fromkeys(parsed) if isinstance(s, str) and s.strip()]
        if not names:
            continue
        status = str(row["status"] or "").strip().lower()
        created_at = str(row["created_at"] or "")
        for name in names:
            entry = agg.setdefault(
                name,
                {
                    "invoke_count": 0,
                    "verified_pass_count": 0,
                    "fail_count": 0,
                    "non_success_count": 0,
                    "last_used_at": None,
                },
            )
            entry["invoke_count"] += 1
            if status == "success":
                entry["verified_pass_count"] += 1
            else:
                entry["non_success_count"] += 1
                if status == "failed":
                    entry["fail_count"] += 1
            if created_at and (entry["last_used_at"] is None or created_at > entry["last_used_at"]):
                entry["last_used_at"] = created_at
    return agg


class AssetRepoMixin:
    """Skill assets, policy overrides and system settings."""

    def upsert_skill_asset(
        self,
        *,
        skill_name: str,
        source_dir: str,
        description: str,
        origin: str = "manual",
        sha256: str = "",
        last_run_id: str | None = None,
        backup_path: str | None = None,
    ) -> None:
        now = self._now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO skill_assets (
                    skill_name, source_dir, description, origin, sha256, version,
                    last_run_id, backup_path, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?, ?)
                ON CONFLICT(skill_name) DO UPDATE SET
                    source_dir = excluded.source_dir,
                    description = excluded.description,
                    origin = CASE WHEN excluded.origin != 'manual' THEN excluded.origin ELSE skill_assets.origin END,
                    sha256 = CASE WHEN excluded.sha256 != '' THEN excluded.sha256 ELSE skill_assets.sha256 END,
                    version = CASE WHEN excluded.sha256 != '' AND excluded.sha256 != skill_assets.sha256 THEN skill_assets.version + 1 ELSE skill_assets.version END,
                    last_run_id = COALESCE(excluded.last_run_id, skill_assets.last_run_id),
                    backup_path = COALESCE(excluded.backup_path, skill_assets.backup_path),
                    updated_at = excluded.updated_at
                """,
                (skill_name, source_dir, description, origin, sha256, last_run_id, backup_path, now, now),
            )

    def list_skill_assets(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM skill_assets ORDER BY updated_at DESC, skill_name ASC").fetchall()
            return [dict(r) for r in rows]

    # ---------------- v3 Skill Usage & Health ----------------
    def record_skill_usage(
        self,
        skill_names: list[str],
        *,
        passed: bool | None = None,
        status: str | None = None,
        at: str | None = None,
    ) -> None:
        if status is not None:
            norm_status = str(status).strip().lower()
            is_pass = norm_status == "success"
            is_fail = norm_status == "failed"
        elif passed is not None:
            is_pass = bool(passed)
            is_fail = not bool(passed)
        else:
            raise ValueError("Either 'status' or 'passed' must be provided to record_skill_usage.")

        names = [s.strip() for s in dict.fromkeys(skill_names) if s and s.strip()]
        if not names:
            return
        now = at or self._now_iso()
        pass_delta = 1 if is_pass else 0
        fail_delta = 1 if is_fail else 0
        with self.connect() as conn:
            for name in names:
                existing = conn.execute(
                    "SELECT skill_name, fail_count FROM skill_assets WHERE skill_name = ?",
                    (name,),
                ).fetchone()
                if existing:
                    new_fails = int(existing["fail_count"] or 0) + fail_delta
                    health = "failing" if new_fails >= 3 else "active"
                    conn.execute(
                        """
                        UPDATE skill_assets
                        SET invoke_count = invoke_count + 1,
                            verified_pass_count = verified_pass_count + ?,
                            fail_count = ?,
                            last_used_at = ?,
                            health_state = ?,
                            updated_at = ?
                        WHERE skill_name = ?
                        """,
                        (pass_delta, new_fails, now, health, now, name),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO skill_assets (
                            skill_name, source_dir, description, origin, sha256, version,
                            invoke_count, verified_pass_count, fail_count, last_used_at,
                            health_state, created_at, updated_at
                        ) VALUES (?, '', '', 'observed', '', 1, 1, ?, ?, ?, 'active', ?, ?)
                        """,
                        (name, pass_delta, fail_delta, now, now, now),
                    )

    def reconcile_skill_usage_from_outcomes(self) -> dict[str, Any]:
        """Recompute usage counters for Skills referenced in `outcomes`."""
        now = self._now_iso()
        updated_skills: list[str] = []
        with self.connect() as conn:
            agg = aggregate_skill_usage_from_outcomes(conn)
            for name, stats in agg.items():
                health = "failing" if stats["fail_count"] >= 3 else "active"
                existing = conn.execute(
                    """
                    SELECT invoke_count, verified_pass_count, fail_count, last_used_at, health_state
                    FROM skill_assets WHERE skill_name = ?
                    """,
                    (name,),
                ).fetchone()
                if existing:
                    changed = (
                        int(existing["invoke_count"] or 0) != stats["invoke_count"]
                        or int(existing["verified_pass_count"] or 0) != stats["verified_pass_count"]
                        or int(existing["fail_count"] or 0) != stats["fail_count"]
                        or (existing["last_used_at"] or None) != stats["last_used_at"]
                        or str(existing["health_state"] or "") != health
                    )
                    if changed:
                        conn.execute(
                            """
                            UPDATE skill_assets
                            SET invoke_count = ?,
                                verified_pass_count = ?,
                                fail_count = ?,
                                last_used_at = ?,
                                health_state = ?,
                                updated_at = ?
                            WHERE skill_name = ?
                            """,
                            (
                                stats["invoke_count"],
                                stats["verified_pass_count"],
                                stats["fail_count"],
                                stats["last_used_at"],
                                health,
                                now,
                                name,
                            ),
                        )
                        updated_skills.append(name)
                else:
                    conn.execute(
                        """
                        INSERT INTO skill_assets (
                            skill_name, source_dir, description, origin, sha256, version,
                            invoke_count, verified_pass_count, fail_count, last_used_at,
                            health_state, created_at, updated_at
                        ) VALUES (?, '', '', 'observed', '', 1, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            name,
                            stats["invoke_count"],
                            stats["verified_pass_count"],
                            stats["fail_count"],
                            stats["last_used_at"],
                            health,
                            now,
                            now,
                        ),
                    )
                    updated_skills.append(name)
        return {
            "skills_checked": len(agg),
            "updated_skills": sorted(updated_skills),
        }

    # ---------------- Policy Overrides ----------------
    # Every read and write also exists in a form that takes the connection, so the policy
    # engine can read, merge, write and audit on one transaction (see `FlywheelDB.write_tx`).

    def read_policy_overrides(self, conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
        rows = conn.execute("SELECT policy_id, content_json FROM policy_overrides").fetchall()
        return {r["policy_id"]: json.loads(r["content_json"]) for r in rows}

    def write_policy_override(self, conn: sqlite3.Connection, policy_id: str, content: dict[str, Any]) -> None:
        now = self._now_iso()
        conn.execute(
            """
            INSERT INTO policy_overrides (policy_id, content_json, created_at, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(policy_id) DO UPDATE SET
                content_json = excluded.content_json,
                updated_at = excluded.updated_at
            """,
            (policy_id, json.dumps(content, ensure_ascii=False), now, now),
        )

    def delete_policy_override_row(self, conn: sqlite3.Connection, policy_id: str) -> None:
        conn.execute("DELETE FROM policy_overrides WHERE policy_id = ?", (policy_id,))

    def get_policy_overrides(self) -> dict[str, dict[str, Any]]:
        with self.connect() as conn:
            return self.read_policy_overrides(conn)

    def save_policy_override(self, policy_id: str, content: dict[str, Any]) -> None:
        """Store one override row on a connection of its own (no audit trail)."""
        with self.connect() as conn:
            self.write_policy_override(conn, policy_id, content)

    def set_system_setting(
        self,
        key: str,
        category: str,
        value: Any,
        *,
        updated_by: str = "user",
    ) -> None:
        now = self._now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO system_settings (key, category, value_json, updated_by, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    category = excluded.category,
                    value_json = excluded.value_json,
                    updated_by = excluded.updated_by,
                    updated_at = excluded.updated_at
                """,
                (key, category, json.dumps(value, ensure_ascii=False), updated_by, now, now),
            )

    def list_system_settings(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM system_settings ORDER BY category, key").fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                d["value"] = json.loads(d.pop("value_json", "null"))
                out.append(d)
            return out

    def delete_policy_override(self, policy_id: str) -> None:
        with self.connect() as conn:
            self.delete_policy_override_row(conn, policy_id)
