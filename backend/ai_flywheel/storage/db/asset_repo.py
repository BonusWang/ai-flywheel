"""Skill assets and system settings.

These are the maintainer's own registrations and runtime settings: which local Skills
the flywheel knows about and which settings are in force. They are not part of the
rule lifecycle, so they live apart from it.
"""
from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from typing import Any

#: `health_state` values a `skill_assets` row can hold. Skill usage monitoring is
#: retired, so no writer derives new usage states; `retired` still marks a locally
#: managed Skill whose source directory was removed or parked. The tuple and
#: ``classify_skill_health`` stay only for the historical v5 startup repair migration
#: (`storage/db/migrations.py`), which recognises legacy inflated rows.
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
    """The ``health_state`` a ledger row holds (historical v5 startup repair helper).

    Retained for ``storage/db/migrations.py``'s one-shot v5 repair, which derives the
    corrected state of a legacy inflated row from immutable ``outcomes``. The weekly
    health sync and the receipt attribution that used to call it are retired; existing
    rows freeze their counters and state, and only the local-directory lifecycle
    (``reconcile_missing_local_skills`` / ``upsert_skill_asset``) still moves rows.

    - ``failing``: three or more failed receipts.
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

    Retained for the historical v5 startup repair migration (and as a pure read-only
    offline aggregate); receipts no longer write ``skill_assets`` counters.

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
                        WHEN skill_assets.health_state IN ('external', 'retired') AND excluded.source_dir != '' THEN 'active'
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
