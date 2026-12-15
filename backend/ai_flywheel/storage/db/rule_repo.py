"""Rules, the mistake observation pool, dissents, skills and system settings."""
from __future__ import annotations

import difflib
import json
import re
import sqlite3
import unicodedata
import uuid
from datetime import datetime, timedelta
from typing import Any

from ai_flywheel.models import RuleRecord, RuleStatus
from ai_flywheel.storage.db.schema import SEVERITY_RANK, normalize_root_cause_key

_RECURRENCE_HISTORY_EVENTS = frozenset(
    {
        "recurrence_failed",
        "signal_recurrence",
        "p02_review_violation",
        "restored_from_parked",
    }
)
_RECENT_ACTIVITY_HISTORY_EVENTS = _RECURRENCE_HISTORY_EVENTS | frozenset(
    {"natural_pass", "p02_review_pass"}
)


def is_rule_park_candidate(rule: RuleRecord, cutoff_iso: str) -> bool:
    """Whether a ``verified_active`` rule has gone stale with no recurrence and no recent hit."""
    if rule.status != RuleStatus.VERIFIED_ACTIVE:
        return False
    if not rule.created_at or rule.created_at >= cutoff_iso:
        return False
    if rule.last_hit_at and rule.last_hit_at >= cutoff_iso:
        return False
    history = rule.revalidation_history or []
    dated_recurrences = [
        str(h.get("at") or "")
        for h in history
        if isinstance(h, dict) and str(h.get("event") or "") in _RECURRENCE_HISTORY_EVENTS and h.get("at")
    ]
    if rule.recurrence_count > 0 and not dated_recurrences:
        return False
    for h in history:
        if not isinstance(h, dict):
            continue
        event = str(h.get("event") or "")
        at = str(h.get("at") or "")
        if event in _RECENT_ACTIVITY_HISTORY_EVENTS and at and at >= cutoff_iso:
            return False
    return True


def is_parked_rule_retire_candidate(rule: RuleRecord, cutoff_iso: str) -> bool:
    """Whether a ``parked`` rule has completed blind-test observation without recurrence."""
    if rule.status != RuleStatus.PARKED:
        return False
    parked_since = rule.parked_at or rule.updated_at or rule.created_at
    if not parked_since or parked_since >= cutoff_iso:
        return False
    for h in rule.revalidation_history or []:
        if not isinstance(h, dict):
            continue
        event = str(h.get("event") or "")
        at = str(h.get("at") or "")
        if event in _RECURRENCE_HISTORY_EVENTS and at and at >= parked_since:
            return False
    return True

#: Punctuation that has no ASCII twin under NFKC, folded to the one shape claims are compared in.
_DISSENT_CLAIM_PUNCTUATION = str.maketrans(
    {
        "。": ".",
        "、": ",",
        "「": '"',
        "」": '"',
        "『": '"',
        "』": '"',
        "【": "[",
        "】": "]",
        "《": "<",
        "》": ">",
        "—": "-",
        "…": ".",
    }
)
#: Two normalized claims of at least this length count as the same claim from this ratio on.
DISSENT_CLAIM_FUZZY_MIN_CHARS = 10
DISSENT_CLAIM_FUZZY_RATIO = 0.9


def _normalize_counter_claim(text: str) -> str:
    """The comparison form of a counter-claim: no whitespace, lower case, one punctuation shape,
    with trailing punctuation stripped so identical claims differing only in spacing, casing,
    or final punctuation collapse cleanly without risking polarity/number conflation."""
    folded = unicodedata.normalize("NFKC", str(text or "")).translate(_DISSENT_CLAIM_PUNCTUATION).lower()
    compact = re.sub(r"\s+", "", folded)
    return compact.rstrip(".,;:!?")


def _same_counter_claim(left: str, right: str) -> bool:
    """Strict normalized equality: never fuzzy-merge distinct wording that could flip polarity,
    conditions, or numeric thresholds."""
    return bool(left) and left == right


class RuleRepoMixin:
    """Rules, the mistake observation pool, dissents, skills and settings."""


    # ---------------- Rules ----------------
    def upsert_rule(self, rule: RuleRecord) -> RuleRecord:
        now = self._now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO rules (
                    rule_id, title, domain, projects_json, triggers_json, checklist_json,
                    forbidden_routes_json, applicable_skills_json, source_pointers_json,
                    status, version, origin_session_key, hit_count, natural_pass_count,
                    recurrence_count, revalidation_history_json, last_hit_at, dormant_at,
                    root_cause_key, supersedes_rule_id, effective_from, effective_to,
                    why, sunset_condition, apply_when, parked_at,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(rule_id) DO UPDATE SET
                    title = excluded.title,
                    domain = excluded.domain,
                    projects_json = excluded.projects_json,
                    triggers_json = excluded.triggers_json,
                    checklist_json = excluded.checklist_json,
                    forbidden_routes_json = excluded.forbidden_routes_json,
                    applicable_skills_json = excluded.applicable_skills_json,
                    source_pointers_json = excluded.source_pointers_json,
                    status = excluded.status,
                    version = excluded.version,
                    hit_count = excluded.hit_count,
                    natural_pass_count = excluded.natural_pass_count,
                    recurrence_count = excluded.recurrence_count,
                    revalidation_history_json = excluded.revalidation_history_json,
                    last_hit_at = COALESCE(excluded.last_hit_at, rules.last_hit_at),
                    dormant_at = excluded.dormant_at,
                    root_cause_key = COALESCE(excluded.root_cause_key, rules.root_cause_key),
                    supersedes_rule_id = COALESCE(excluded.supersedes_rule_id, rules.supersedes_rule_id),
                    effective_from = COALESCE(excluded.effective_from, rules.effective_from),
                    effective_to = excluded.effective_to,
                    why = excluded.why,
                    sunset_condition = excluded.sunset_condition,
                    apply_when = excluded.apply_when,
                    parked_at = excluded.parked_at,
                    updated_at = excluded.updated_at
                """,
                (
                    rule.rule_id,
                    rule.title,
                    rule.domain,
                    json.dumps(rule.projects, ensure_ascii=False),
                    json.dumps(rule.triggers, ensure_ascii=False),
                    json.dumps(rule.checklist, ensure_ascii=False),
                    json.dumps(rule.forbidden_routes, ensure_ascii=False),
                    json.dumps(rule.applicable_skills, ensure_ascii=False),
                    json.dumps(rule.source_pointers, ensure_ascii=False),
                    rule.status.value,
                    rule.version,
                    rule.origin_session_key,
                    rule.hit_count,
                    rule.natural_pass_count,
                    rule.recurrence_count,
                    json.dumps(rule.revalidation_history, ensure_ascii=False),
                    rule.last_hit_at,
                    rule.dormant_at,
                    rule.root_cause_key,
                    rule.supersedes_rule_id,
                    rule.effective_from,
                    rule.effective_to,
                    rule.why,
                    rule.sunset_condition,
                    rule.apply_when,
                    rule.parked_at,
                    rule.created_at,
                    now,
                ),
            )
        self._touch_rules()
        return self.get_rule(rule.rule_id)  # type: ignore[return-value]

    def _row_to_rule(self, row: sqlite3.Row) -> RuleRecord:
        keys = set(row.keys())
        return RuleRecord(
            rule_id=row["rule_id"],
            title=row["title"],
            domain=row["domain"],
            projects=json.loads(row["projects_json"]),
            triggers=json.loads(row["triggers_json"]),
            checklist=json.loads(row["checklist_json"]),
            forbidden_routes=json.loads(row["forbidden_routes_json"]),
            applicable_skills=json.loads(row["applicable_skills_json"]),
            source_pointers=json.loads(row["source_pointers_json"]),
            status=RuleStatus(row["status"]),
            version=row["version"],
            origin_session_key=row["origin_session_key"],
            hit_count=row["hit_count"],
            natural_pass_count=row["natural_pass_count"],
            recurrence_count=row["recurrence_count"],
            revalidation_history=json.loads(row["revalidation_history_json"]),
            last_hit_at=row["last_hit_at"] if "last_hit_at" in keys else None,
            dormant_at=row["dormant_at"] if "dormant_at" in keys else None,
            root_cause_key=row["root_cause_key"] if "root_cause_key" in keys else None,
            supersedes_rule_id=row["supersedes_rule_id"] if "supersedes_rule_id" in keys else None,
            effective_from=row["effective_from"] if "effective_from" in keys else None,
            effective_to=row["effective_to"] if "effective_to" in keys else None,
            why=str(row["why"] or "") if "why" in keys else "",
            sunset_condition=str(row["sunset_condition"] or "") if "sunset_condition" in keys else "",
            apply_when=str(row["apply_when"] or "") if "apply_when" in keys else "",
            parked_at=row["parked_at"] if "parked_at" in keys else None,
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def get_rule(self, rule_id: str) -> RuleRecord | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM rules WHERE rule_id = ?", (rule_id,)).fetchone()
            return self._row_to_rule(row) if row else None

    def list_rules(self, status: str | None = None) -> list[RuleRecord]:
        with self.connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM rules WHERE status = ? ORDER BY updated_at DESC",
                    (status,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM rules ORDER BY updated_at DESC").fetchall()
            return [self._row_to_rule(r) for r in rows]

    def list_active_rules(self) -> list[RuleRecord]:
        """The rules in force (`verified_active`, `unverified_active`), newest first.

        Only the active rows leave SQLite: the retired and dormant part of a long-lived rule
        table is neither read nor deserialized here.
        """
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM rules WHERE status IN (?, ?) ORDER BY updated_at DESC",
                (RuleStatus.VERIFIED_ACTIVE.value, RuleStatus.UNVERIFIED_ACTIVE.value),
            ).fetchall()
        return [self._row_to_rule(r) for r in rows]

    def increment_rule_hit(self, rule_id: str) -> None:
        self.increment_rule_hits([rule_id])

    def increment_rule_hits(self, rule_ids: list[str]) -> str:
        """Count one hit for each of ``rule_ids`` in a single write transaction.

        Returns the timestamp written to ``last_hit_at`` / ``updated_at``, or ``""`` when
        nothing was counted (an empty list). An unknown id updates no row, exactly as one
        ``increment_rule_hit`` never did; a repeated id still counts once.
        """
        unique_ids = list(dict.fromkeys(rid for rid in rule_ids if rid))
        if not unique_ids:
            return ""
        now = self._now_iso()
        with self.connect() as conn:
            conn.executemany(
                "UPDATE rules SET hit_count = hit_count + 1, last_hit_at = ?, updated_at = ? WHERE rule_id = ?",
                [(now, now, rid) for rid in unique_ids],
            )
        self._touch_rules()
        return now

    # ---------------- v3 Mistake Observation Pool ----------------
    def upsert_mistake_observation(
        self,
        *,
        root_cause_key: str,
        title: str,
        severity_grade: str = "yellow_caught",
        phenomenon: str = "",
        truth: str = "",
        thinking_root_cause: str = "",
        caught_by: str = "self",
        session_key: str = "",
    ) -> tuple[dict[str, Any], bool]:
        key = normalize_root_cause_key(root_cause_key) or f"obs-{uuid.uuid4().hex[:8]}"
        grade = severity_grade if severity_grade in {"red_silent", "yellow_caught", "green_minor"} else "yellow_caught"
        catcher = caught_by if caught_by in {"user", "tool", "self"} else "self"
        now = self._now_iso()
        with self.connect() as conn:
            existing = conn.execute(
                "SELECT * FROM mistake_observations WHERE root_cause_key = ?",
                (key,),
            ).fetchone()
            if existing:
                sessions = json.loads(existing["session_keys_json"] or "[]")
                new_count = int(existing["occurrence_count"])
                if session_key and session_key not in sessions:
                    sessions.append(session_key)
                    new_count += 1
                elif not session_key:
                    new_count += 1
                # Upgrade severity if a red_silent occurrence arrives
                merged_grade = existing["severity_grade"]
                rank = SEVERITY_RANK
                if rank.get(grade, 1) > rank.get(merged_grade, 1):
                    merged_grade = grade
                conn.execute(
                    """
                    UPDATE mistake_observations
                    SET severity_grade = ?,
                        title = CASE WHEN ? != '' THEN ? ELSE title END,
                        phenomenon = CASE WHEN ? != '' THEN ? ELSE phenomenon END,
                        truth = CASE WHEN ? != '' THEN ? ELSE truth END,
                        thinking_root_cause = CASE WHEN ? != '' THEN ? ELSE thinking_root_cause END,
                        caught_by = ?,
                        occurrence_count = ?,
                        session_keys_json = ?,
                        version = version + 1,
                        updated_at = ?
                    WHERE obs_id = ?
                    """,
                    (
                        merged_grade,
                        title.strip(),
                        title.strip(),
                        phenomenon.strip(),
                        phenomenon.strip(),
                        truth.strip(),
                        truth.strip(),
                        thinking_root_cause.strip(),
                        thinking_root_cause.strip(),
                        catcher,
                        new_count,
                        json.dumps(sessions, ensure_ascii=False),
                        now,
                        existing["obs_id"],
                    ),
                )
                row = conn.execute(
                    "SELECT * FROM mistake_observations WHERE obs_id = ?",
                    (existing["obs_id"],),
                ).fetchone()
                return self._row_to_observation(row), False

            obs_id = f"obs-{uuid.uuid4().hex[:10]}"
            sessions = [session_key] if session_key else []
            conn.execute(
                """
                INSERT INTO mistake_observations (
                    obs_id, root_cause_key, severity_grade, title, phenomenon, truth,
                    thinking_root_cause, caught_by, occurrence_count, session_keys_json,
                    status, version, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, 'observing', 1, ?, ?)
                """,
                (
                    obs_id,
                    key,
                    grade,
                    title.strip() or key,
                    phenomenon.strip(),
                    truth.strip(),
                    thinking_root_cause.strip(),
                    catcher,
                    json.dumps(sessions, ensure_ascii=False),
                    now,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM mistake_observations WHERE obs_id = ?",
                (obs_id,),
            ).fetchone()
            return self._row_to_observation(row), True

    @staticmethod
    def _row_to_observation(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["session_keys"] = json.loads(d.pop("session_keys_json", "[]") or "[]")
        return d

    def get_mistake_observation(self, obs_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM mistake_observations WHERE obs_id = ?", (obs_id,)).fetchone()
            return self._row_to_observation(row) if row else None

    def get_mistake_observation_by_root_cause_key(
        self, root_cause_key: str
    ) -> dict[str, Any] | None:
        """The observation of one root cause, looked up by its normalized key."""
        key = normalize_root_cause_key(root_cause_key)
        if not key:
            return None
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM mistake_observations WHERE root_cause_key = ?", (key,)
            ).fetchone()
            return self._row_to_observation(row) if row else None

    def list_mistake_observations(
        self,
        *,
        status: str | None = None,
        severity_grade: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if status:
            clauses.append("status = ?")
            params.append(status)
        if severity_grade:
            clauses.append("severity_grade = ?")
            params.append(severity_grade)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT * FROM mistake_observations
                {where}
                ORDER BY
                    CASE severity_grade WHEN 'red_silent' THEN 0 WHEN 'yellow_caught' THEN 1 ELSE 2 END ASC,
                    occurrence_count DESC,
                    updated_at DESC
                LIMIT ?
                """,
                (*params, limit),
            ).fetchall()
            return [self._row_to_observation(r) for r in rows]

    def update_mistake_observation_status(
        self,
        obs_id: str,
        status: str,
        *,
        promoted_rule_id: str | None = None,
    ) -> dict[str, Any] | None:
        now = self._now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE mistake_observations
                SET status = ?,
                    promoted_rule_id = COALESCE(?, promoted_rule_id),
                    version = version + 1,
                    updated_at = ?
                WHERE obs_id = ?
                """,
                (status, promoted_rule_id, now, obs_id),
            )
            row = conn.execute("SELECT * FROM mistake_observations WHERE obs_id = ?", (obs_id,)).fetchone()
            return self._row_to_observation(row) if row else None

    def bulk_update_mistake_observation_status(self, obs_ids: list[str], status: str) -> int:
        if status not in {"observing", "promoted", "archived"}:
            return 0
        ids = [oid for oid in dict.fromkeys(obs_ids) if oid]
        if not ids:
            return 0
        now = self._now_iso()
        placeholders = ",".join("?" for _ in ids)
        with self.connect() as conn:
            cur = conn.execute(
                f"""
                UPDATE mistake_observations
                SET status = ?, version = version + 1, updated_at = ?
                WHERE obs_id IN ({placeholders})
                """,
                (status, now, *ids),
            )
            return int(cur.rowcount)

    def archive_stale_low_severity_observations(self, *, days: int = 14) -> list[dict[str, Any]]:
        """Auto-archive low-severity single-occurrence observing mistakes older than `days`.

        High-risk `red_silent` observations and recurring mistakes (`occurrence_count >= 2`)
        are never auto-archived.
        """
        cutoff = (self.now_datetime() - timedelta(days=days)).isoformat()
        now = self._now_iso()
        archived: list[dict[str, Any]] = []
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT obs_id, root_cause_key, title, severity_grade, updated_at
                FROM mistake_observations
                WHERE status = 'observing'
                  AND severity_grade IN ('yellow_caught', 'green_minor')
                  AND occurrence_count <= 1
                  AND updated_at < ?
                """,
                (cutoff,),
            ).fetchall()
            for r in rows:
                conn.execute(
                    """
                    UPDATE mistake_observations
                    SET status = 'archived', version = version + 1, updated_at = ?
                    WHERE obs_id = ?
                    """,
                    (now, r["obs_id"]),
                )
                conn.execute(
                    """
                    INSERT INTO audit_events (entity_type, entity_id, event_type, actor, summary, payload_json, created_at)
                    VALUES ('mistake_observation', ?, 'auto_archived', 'dream', ?, ?, ?)
                    """,
                    (
                        r["obs_id"],
                        f"低危单次错题超过 {days} 天未复现，自动归档：{r['title']}",
                        json.dumps(
                            {
                                "days_threshold": days,
                                "severity_grade": r["severity_grade"],
                                "root_cause_key": r["root_cause_key"],
                                "updated_at": r["updated_at"],
                            },
                            ensure_ascii=False,
                        ),
                        now,
                    ),
                )
                archived.append(
                    {
                        "obs_id": r["obs_id"],
                        "root_cause_key": r["root_cause_key"],
                        "title": r["title"],
                        "severity_grade": r["severity_grade"],
                        "updated_at": r["updated_at"],
                    }
                )
        return archived

    # ---------------- v3 Dissent & Counter-Evidence Records ----------------
    def add_dissent_record(
        self,
        *,
        target_type: str = "rule",
        target_id: str,
        counter_claim: str,
        condition_scope: str = "",
        evidence_pointer: str = "",
        session_key: str = "",
    ) -> dict[str, Any]:
        """Record one dissent, or return the open record that already says the same thing.

        Reuse is scoped to ``status == "open"`` rows of the same ``(target_type, target_id)``:
        an exact claim wins, then a claim that is the same once normalized (no whitespace,
        lower case, one punctuation shape) or highly similar. The stored claim is never
        rewritten; a non-empty ``condition_scope`` / ``evidence_pointer`` refreshes the record.

        This method does not check that a ``rule`` target exists. The pipeline (P04) checks
        that before it calls, so a model-invented rule id never becomes an orphan row here.
        """
        ttype = target_type if target_type in {"rule", "knowledge_doc", "skill"} else "rule"
        claim = counter_claim.strip()
        scope_clean = condition_scope.strip()
        norm_scope = _normalize_counter_claim(scope_clean)
        now = self._now_iso()
        with self.connect() as conn:
            open_rows = conn.execute(
                """
                SELECT * FROM dissent_records
                WHERE target_type = ? AND target_id = ? AND status = 'open'
                ORDER BY created_at ASC, dissent_id ASC
                """,
                (ttype, target_id),
            ).fetchall()
            normalized = _normalize_counter_claim(claim)

            def _scope_compatible(row: Any) -> bool:
                existing_scope = _normalize_counter_claim(str(row["condition_scope"] or ""))
                if not norm_scope:
                    return True
                return norm_scope == existing_scope or not existing_scope

            existing = next(
                (row for row in open_rows if row["counter_claim"] == claim and _scope_compatible(row)),
                None,
            )
            if existing is None and open_rows:
                existing = next(
                    (
                        row
                        for row in open_rows
                        if _same_counter_claim(normalized, _normalize_counter_claim(row["counter_claim"]))
                        and _scope_compatible(row)
                    ),
                    None,
                )
            if existing:
                conn.execute(
                    """
                    UPDATE dissent_records
                    SET condition_scope = CASE WHEN ? != '' AND condition_scope = '' THEN ? ELSE condition_scope END,
                        evidence_pointer = CASE WHEN ? != '' THEN ? ELSE evidence_pointer END,
                        updated_at = ?
                    WHERE dissent_id = ?
                    """,
                    (
                        scope_clean,
                        scope_clean,
                        evidence_pointer.strip(),
                        evidence_pointer.strip(),
                        now,
                        existing["dissent_id"],
                    ),
                )
                row = conn.execute(
                    "SELECT * FROM dissent_records WHERE dissent_id = ?",
                    (existing["dissent_id"],),
                ).fetchone()
                return dict(row)

            dissent_id = f"dis-{uuid.uuid4().hex[:10]}"
            conn.execute(
                """
                INSERT INTO dissent_records (
                    dissent_id, target_type, target_id, counter_claim, condition_scope,
                    evidence_pointer, session_key, status, version, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'open', 1, ?, ?)
                """,
                (
                    dissent_id,
                    ttype,
                    target_id,
                    claim,
                    condition_scope.strip(),
                    evidence_pointer.strip(),
                    session_key.strip(),
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM dissent_records WHERE dissent_id = ?", (dissent_id,)).fetchone()
            return dict(row)

    def list_dissent_records(
        self,
        *,
        target_id: str | None = None,
        status: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if target_id:
            clauses.append("target_id = ?")
            params.append(target_id)
        if status:
            clauses.append("status = ?")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM dissent_records {where} ORDER BY created_at DESC LIMIT ?",
                (*params, limit),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_open_dissents_by_targets(self, target_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
        ids = [t for t in dict.fromkeys(target_ids) if t]
        if not ids:
            return {}
        placeholders = ",".join("?" for _ in ids)
        with self.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT * FROM dissent_records
                WHERE status = 'open' AND target_id IN ({placeholders})
                ORDER BY created_at DESC
                """,
                tuple(ids),
            ).fetchall()
        grouped: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            d = dict(r)
            grouped.setdefault(d["target_id"], []).append(d)
        return grouped

    def update_dissent_status(self, dissent_id: str, status: str) -> dict[str, Any] | None:
        if status not in {"open", "merged", "dismissed"}:
            return None
        now = self._now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE dissent_records
                SET status = ?, version = version + 1, updated_at = ?
                WHERE dissent_id = ?
                """,
                (status, now, dissent_id),
            )
            row = conn.execute("SELECT * FROM dissent_records WHERE dissent_id = ?", (dissent_id,)).fetchone()
            return dict(row) if row else None

    def bulk_update_dissent_status(self, dissent_ids: list[str], status: str) -> int:
        if status not in {"open", "merged", "dismissed"}:
            return 0
        ids = [did for did in dict.fromkeys(dissent_ids) if did]
        if not ids:
            return 0
        now = self._now_iso()
        placeholders = ",".join("?" for _ in ids)
        with self.connect() as conn:
            cur = conn.execute(
                f"""
                UPDATE dissent_records
                SET status = ?, version = version + 1, updated_at = ?
                WHERE dissent_id IN ({placeholders})
                """,
                (status, now, *ids),
            )
            return int(cur.rowcount)

    def close_dissents_for_retired_rules(
        self, *, actor: str = "dream", rule_id: str | None = None
    ) -> list[dict[str, Any]]:
        """Dismiss the open dissents attached to retired rules.

        A retired rule is out of service: an open counter-claim against it can no
        longer converge into that rule, so it is closed as ``dismissed`` and the
        closure is audited. ``rule_id`` narrows the pass to one rule (the manual
        transition path); without it every retired rule's open dissents are closed
        (the weekly dream). Returns the rows that were closed.
        """
        clauses = ["d.target_type = 'rule'", "d.status = 'open'", "r.status = ?"]
        params: list[Any] = [RuleStatus.RETIRED.value]
        if rule_id:
            clauses.append("d.target_id = ?")
            params.append(rule_id)
        now = self._now_iso()
        closed: list[dict[str, Any]] = []
        with self.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT d.* FROM dissent_records d
                JOIN rules r ON r.rule_id = d.target_id
                WHERE {' AND '.join(clauses)}
                ORDER BY d.created_at ASC, d.dissent_id ASC
                """,
                tuple(params),
            ).fetchall()
            for row in rows:
                conn.execute(
                    """
                    UPDATE dissent_records
                    SET status = 'dismissed', version = version + 1, updated_at = ?
                    WHERE dissent_id = ?
                    """,
                    (now, row["dissent_id"]),
                )
                conn.execute(
                    """
                    INSERT INTO audit_events (entity_type, entity_id, event_type, actor, summary, payload_json, created_at)
                    VALUES ('dissent_record', ?, 'dissent_auto_dismissed_rule_retired', ?, ?, ?, ?)
                    """,
                    (
                        row["dissent_id"],
                        actor,
                        f"关联规则 {row['target_id']} 已停用，分歧自动结案",
                        json.dumps(
                            {
                                "rule_id": row["target_id"],
                                "counter_claim": row["counter_claim"],
                                "condition_scope": row["condition_scope"],
                            },
                            ensure_ascii=False,
                        ),
                        now,
                    ),
                )
                item = dict(row)
                item["status"] = "dismissed"
                item["updated_at"] = now
                closed.append(item)
        return closed

    # ---------------- v3 Rule Auto-Dormancy, Parked Blind-Test Pruning & Growth Metrics ----------------
    def mark_dormant_stale_rules(
        self, *, days: int = 14, now_utc: datetime | None = None
    ) -> list[dict[str, Any]]:
        """Auto-demote unverified_active rules older than `days` with hit_count == 0 to dormant."""
        now_dt = now_utc or self.now_datetime()
        cutoff = (now_dt - timedelta(days=days)).isoformat()
        now = now_dt.isoformat()
        demoted: list[dict[str, Any]] = []
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT rule_id, title, created_at FROM rules
                WHERE status = ? AND hit_count = 0 AND created_at < ?
                """,
                (RuleStatus.UNVERIFIED_ACTIVE.value, cutoff),
            ).fetchall()
            for r in rows:
                conn.execute(
                    """
                    UPDATE rules
                    SET status = ?, dormant_at = ?, effective_to = ?, updated_at = ?
                    WHERE rule_id = ?
                    """,
                    (RuleStatus.DORMANT.value, now, now, now, r["rule_id"]),
                )
                conn.execute(
                    """
                    INSERT INTO audit_events (entity_type, entity_id, event_type, actor, summary, payload_json, created_at)
                    VALUES ('rule', ?, 'auto_dormant', 'dream', ?, ?, ?)
                    """,
                    (
                        r["rule_id"],
                        f"试运行规则超过 {days} 天零命中，自动转入休眠：{r['title']}",
                        json.dumps({"days_threshold": days, "created_at": r["created_at"]}, ensure_ascii=False),
                        now,
                    ),
                )
                demoted.append({"rule_id": r["rule_id"], "title": r["title"], "created_at": r["created_at"]})
        if demoted:
            self._touch_rules()
        return demoted

    def park_stale_verified_rules(
        self, *, days: int = 60, now_utc: datetime | None = None
    ) -> list[dict[str, Any]]:
        """Auto-park verified_active rules older than `days` with no recurrence and no recent hit."""
        now_dt = now_utc or self.now_datetime()
        cutoff = (now_dt - timedelta(days=days)).isoformat()
        now = now_dt.isoformat()
        parked: list[dict[str, Any]] = []
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM rules WHERE status = ?",
                (RuleStatus.VERIFIED_ACTIVE.value,),
            ).fetchall()
            for row in rows:
                rule = self._row_to_rule(row)
                if not is_rule_park_candidate(rule, cutoff):
                    continue
                history = list(rule.revalidation_history or [])
                history.append(
                    {
                        "at": now,
                        "event": "auto_parked",
                        "from": RuleStatus.VERIFIED_ACTIVE.value,
                        "to": RuleStatus.PARKED.value,
                        "days_threshold": days,
                    }
                )
                conn.execute(
                    """
                    UPDATE rules
                    SET status = ?, parked_at = ?, revalidation_history_json = ?, updated_at = ?
                    WHERE rule_id = ?
                    """,
                    (
                        RuleStatus.PARKED.value,
                        now,
                        json.dumps(history, ensure_ascii=False),
                        now,
                        rule.rule_id,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO audit_events (
                        entity_type, entity_id, event_type, actor, summary,
                        payload_json, from_status, to_status, reason_code, created_at
                    ) VALUES ('rule', ?, 'auto_parked', 'dream', ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        rule.rule_id,
                        f"已生效规则超过 {days} 天无复发且无近期命中，自动转入停放观察：{rule.title}",
                        json.dumps(
                            {
                                "days_threshold": days,
                                "last_hit_at": rule.last_hit_at,
                                "created_at": rule.created_at,
                            },
                            ensure_ascii=False,
                        ),
                        RuleStatus.VERIFIED_ACTIVE.value,
                        RuleStatus.PARKED.value,
                        "STALE_NO_RECURRENCE",
                        now,
                    ),
                )
                parked.append(
                    {
                        "rule_id": rule.rule_id,
                        "title": rule.title,
                        "last_hit_at": rule.last_hit_at,
                        "created_at": rule.created_at,
                        "parked_at": now,
                    }
                )
        if parked:
            self._touch_rules()
        return parked

    def retire_stale_parked_rules(
        self, *, days: int = 14, now_utc: datetime | None = None
    ) -> list[dict[str, Any]]:
        """Auto-retire parked rules that went `days` in blind-test isolation without recurrence."""
        now_dt = now_utc or self.now_datetime()
        cutoff = (now_dt - timedelta(days=days)).isoformat()
        now = now_dt.isoformat()
        retired: list[dict[str, Any]] = []
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM rules WHERE status = ?",
                (RuleStatus.PARKED.value,),
            ).fetchall()
            for row in rows:
                rule = self._row_to_rule(row)
                if not is_parked_rule_retire_candidate(rule, cutoff):
                    continue
                history = list(rule.revalidation_history or [])
                history.append(
                    {
                        "at": now,
                        "event": "auto_retired_from_parked",
                        "from": RuleStatus.PARKED.value,
                        "to": RuleStatus.RETIRED.value,
                        "days_threshold": days,
                    }
                )
                conn.execute(
                    """
                    UPDATE rules
                    SET status = ?, effective_to = ?, revalidation_history_json = ?, updated_at = ?
                    WHERE rule_id = ?
                    """,
                    (
                        RuleStatus.RETIRED.value,
                        now,
                        json.dumps(history, ensure_ascii=False),
                        now,
                        rule.rule_id,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO audit_events (
                        entity_type, entity_id, event_type, actor, summary,
                        payload_json, from_status, to_status, reason_code, created_at
                    ) VALUES ('rule', ?, 'auto_retired_from_parked', 'dream', ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        rule.rule_id,
                        f"停放观察规则超过 {days} 天无复发，盲测通过并自动停用：{rule.title}",
                        json.dumps(
                            {
                                "days_threshold": days,
                                "parked_at": rule.parked_at,
                            },
                            ensure_ascii=False,
                        ),
                        RuleStatus.PARKED.value,
                        RuleStatus.RETIRED.value,
                        "PARKED_BLIND_TEST_PASSED",
                        now,
                    ),
                )
                retired.append(
                    {
                        "rule_id": rule.rule_id,
                        "title": rule.title,
                        "parked_at": rule.parked_at,
                        "effective_to": now,
                    }
                )
        if retired:
            self._touch_rules()
        return retired
