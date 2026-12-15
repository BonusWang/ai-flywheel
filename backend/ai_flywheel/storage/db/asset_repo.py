"""Skill assets and system settings.

These are the maintainer's own registrations and runtime settings: which local Skills
the flywheel knows about and which settings are in force. They are not part of the
rule lifecycle, so they live apart from it.
"""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

#: `health_state` values the ledger uses. `active` / `failing` describe a Skill with a
#: usable local source (or one that keeps failing); `stale` and `external` are derived
#: by the weekly `sync_skill_health_states` pass; `retired` marks a locally managed Skill
#: whose source directory was removed or parked.
SKILL_HEALTH_STATES: tuple[str, ...] = ("active", "failing", "stale", "external", "retired")


def _norm_dir_key(path_str: str) -> str:
    raw = str(path_str or "").strip()
    if not raw:
        return ""
    try:
        resolved = str(Path(raw).resolve())
    except OSError:
        resolved = raw
    return os.path.normcase(os.path.normpath(resolved))


def classify_skill_health(
    *,
    origin: str,
    source_dir: str,
    invoke_count: int,
    fail_count: int,
    health_state: str,
    created_at: str,
    cutoff_iso: str,
) -> str:
    """The ``health_state`` a ledger row should hold.

    - ``failing``: three or more failed receipts. Owned by the usage writers, so the
      weekly sync never changes a failing row.
    - ``retired``: removed/parked from its managed local source directory; kept retired
      until ``upsert_skill_asset`` sees it reappear on disk.
    - ``stale``: flywheel-created / flywheel-updated, never invoked, and older than
      ``cutoff_iso``.
    - ``external``: observed from outcomes only, with no local source directory to
      inspect or maintain.
    - ``active``: everything else, including a previously stale/external row that has
      since been invoked or gained a local source directory.
    """
    if health_state == "retired":
        return "retired"
    if fail_count >= 3:
        return "failing"
    origin_l = (origin or "").strip().lower()
    source = (source_dir or "").strip()
    if origin_l.startswith("flywheel") and invoke_count == 0 and created_at and created_at < cutoff_iso:
        return "stale"
    if origin_l == "observed" and not source:
        return "external"
    if health_state in {"stale", "external"} and (invoke_count > 0 or source):
        return "active"
    return "active" if health_state not in SKILL_HEALTH_STATES else health_state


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
    """Skill assets and system settings."""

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
                    health_state = CASE
                        WHEN skill_assets.health_state IN ('external', 'retired') AND excluded.source_dir != '' AND skill_assets.fail_count < 3 THEN 'active'
                        ELSE skill_assets.health_state
                    END,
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
                    """
                    SELECT skill_name, invoke_count, fail_count, origin, source_dir,
                           health_state, created_at
                    FROM skill_assets WHERE skill_name = ?
                    """,
                    (name,),
                ).fetchone()
                if existing:
                    new_fails = int(existing["fail_count"] or 0) + fail_delta
                    health = classify_skill_health(
                        origin=str(existing["origin"] or "manual"),
                        source_dir=str(existing["source_dir"] or ""),
                        invoke_count=int(existing["invoke_count"] or 0) + 1,
                        fail_count=new_fails,
                        health_state=str(existing["health_state"] or "active"),
                        created_at=str(existing["created_at"] or ""),
                        cutoff_iso="",
                    )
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
                    # A Skill first seen through an outcome is observed, with no local
                    # source directory: it enters the ledger as `external`.
                    health = classify_skill_health(
                        origin="observed",
                        source_dir="",
                        invoke_count=1,
                        fail_count=fail_delta,
                        health_state="external",
                        created_at="",
                        cutoff_iso="",
                    )
                    conn.execute(
                        """
                        INSERT INTO skill_assets (
                            skill_name, source_dir, description, origin, sha256, version,
                            invoke_count, verified_pass_count, fail_count, last_used_at,
                            health_state, created_at, updated_at
                        ) VALUES (?, '', '', 'observed', '', 1, 1, ?, ?, ?, ?, ?, ?)
                        """,
                        (name, pass_delta, fail_delta, now, health, now, now),
                    )

    def reconcile_skill_usage_from_outcomes(self) -> dict[str, Any]:
        """Recompute usage counters for Skills referenced in `outcomes`."""
        now = self._now_iso()
        updated_skills: list[str] = []
        with self.connect() as conn:
            agg = aggregate_skill_usage_from_outcomes(conn)
            for name, stats in agg.items():
                existing = conn.execute(
                    """
                    SELECT invoke_count, verified_pass_count, fail_count, last_used_at,
                           health_state, origin, source_dir
                    FROM skill_assets WHERE skill_name = ?
                    """,
                    (name,),
                ).fetchone()
                health = classify_skill_health(
                    origin=str(existing["origin"] or "manual") if existing else "observed",
                    source_dir=str(existing["source_dir"] or "") if existing else "",
                    invoke_count=stats["invoke_count"],
                    fail_count=stats["fail_count"],
                    health_state=str(existing["health_state"] or "active") if existing else "external",
                    created_at="",
                    cutoff_iso="",
                )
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

    def reconcile_missing_local_skills(
        self,
        present_names: set[str],
        managed_dirs: list[str],
    ) -> list[str]:
        """Mark locally managed Skills whose directory disappeared as ``retired``.

        Guarded against empty/unreadable scans: if no managed directory is present or
        ``present_names`` is empty, no rows are modified so a temporarily unmounted
        directory can never retire the whole ledger.
        """
        if not present_names or not managed_dirs:
            return []
        managed_keys = {_norm_dir_key(d) for d in managed_dirs if str(d or "").strip()}
        managed_keys.discard("")
        if not managed_keys:
            return []
        now = self._now_iso()
        retired: list[str] = []
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT skill_name, origin, source_dir, health_state
                FROM skill_assets
                WHERE health_state != 'retired'
                """
            ).fetchall()
            for row in rows:
                name = str(row["skill_name"] or "")
                if not name or name in present_names:
                    continue
                origin_l = str(row["origin"] or "").strip().lower()
                if origin_l == "observed":
                    continue
                src_key = _norm_dir_key(str(row["source_dir"] or ""))
                if not src_key:
                    continue
                if src_key in managed_keys or any(
                    src_key.startswith(mk + os.sep) for mk in managed_keys
                ):
                    conn.execute(
                        "UPDATE skill_assets SET health_state = 'retired', updated_at = ? WHERE skill_name = ?",
                        (now, name),
                    )
                    retired.append(name)
        return sorted(retired)

    def sync_skill_health_states(
        self, *, stale_days: int = 21, now_utc: datetime | None = None
    ) -> dict[str, list[str]]:
        """Re-derive ``stale`` / ``external`` / ``active`` for every Skill row.

        - a flywheel-created / flywheel-updated Skill never invoked and older than
          ``stale_days`` becomes ``stale``;
        - an observed Skill with no local source directory becomes ``external``;
        - a ``stale`` row that has since been invoked (or gained a local source
          directory) goes back to ``active``.

        ``failing`` (``fail_count >= 3``) is owned by the usage writers and is never
        changed here. One transaction; the names that moved are returned by target.
        """
        now_dt = now_utc or self.now_datetime()
        cutoff = (now_dt - timedelta(days=stale_days)).isoformat()
        now = now_dt.isoformat()
        moved: dict[str, list[str]] = {
            "marked_stale": [],
            "marked_external": [],
            "restored_active": [],
        }
        list_key = {
            "stale": "marked_stale",
            "external": "marked_external",
            "active": "restored_active",
        }
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT skill_name, origin, source_dir, invoke_count, fail_count,
                       health_state, created_at
                FROM skill_assets
                """
            ).fetchall()
            for row in rows:
                name = str(row["skill_name"] or "")
                if not name:
                    continue
                current = str(row["health_state"] or "active")
                target = classify_skill_health(
                    origin=str(row["origin"] or "manual"),
                    source_dir=str(row["source_dir"] or ""),
                    invoke_count=int(row["invoke_count"] or 0),
                    fail_count=int(row["fail_count"] or 0),
                    health_state=current,
                    created_at=str(row["created_at"] or ""),
                    cutoff_iso=cutoff,
                )
                if target == current or target not in list_key:
                    continue
                conn.execute(
                    "UPDATE skill_assets SET health_state = ?, updated_at = ? WHERE skill_name = ?",
                    (target, now, name),
                )
                moved[list_key[target]].append(name)
        return {key: sorted(names) for key, names in moved.items()}

    # ---------------- System Settings ----------------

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

    def get_system_setting(self, key: str) -> dict[str, Any] | None:
        """Fetch one ``system_settings`` row by primary key with decoded JSON ``value``."""
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM system_settings WHERE key = ?",
                (key,),
            ).fetchone()
            if row is None:
                return None
            d = dict(row)
            d["value"] = json.loads(d.pop("value_json", "null"))
            return d

    def list_system_settings(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM system_settings ORDER BY category, key").fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                d["value"] = json.loads(d.pop("value_json", "null"))
                out.append(d)
            return out
