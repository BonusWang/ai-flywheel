"""Sessions, the retro queue, outcomes and preflight receipts."""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from dataclasses import dataclass, field
from typing import Any

from ai_flywheel.models import (
    OutcomeCheck,
    OutcomeOrigin,
    OutcomeRecord,
    OutcomeStatus,
    RetroItem,
    RetroStatus,
    SessionRecord,
    SessionStatus,
    SignalKind,
    SubEvidenceItem,
    UserConfirmationStatus,
)
from ai_flywheel.storage.db.schema import _load_json_list, _load_json_map

#: Delivery outcomes are keyed on (delivery_id, delivery_version) inside the generic
#: audit trail, so no table layout change is needed and concurrent replays serialize
#: on the same SQLite write transaction as every other ledger write.
DELIVERY_ENTITY_TYPE = "outcome_delivery"
DELIVERY_RECORDED_EVENT = "delivery_recorded"


def review_evidence(db_path: Path, session_keys: set[str]) -> dict[str, list[dict[str, Any]]]:
    """Use a read-only connection even when called from a standalone model runner."""
    if not session_keys or not db_path.is_file():
        return {}
    result: dict[str, list[dict[str, Any]]] = {}
    seen = set()
    with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        rows = conn.execute(
            """
            SELECT a.entity_id, a.payload_json, o.checks_json
            FROM audit_events a
            JOIN outcomes o ON o.outcome_id = json_extract(a.payload_json, '$.outcome_id')
            WHERE a.entity_type = ? AND a.event_type = ? AND o.origin = ?
            ORDER BY a.seq DESC
            """,
            (DELIVERY_ENTITY_TYPE, DELIVERY_RECORDED_EVENT, OutcomeOrigin.NATURAL.value),
        )
        for parent, raw, checks in rows:
            if parent in seen:
                continue
            seen.add(parent)
            meta = json.loads(raw)
            related = {meta["session_key"], *(s.get("session_key") for s in meta.get("sub_evidence", []))}
            keys = related.intersection(session_keys)
            if not keys:
                continue
            verified = [
                c["name"] for c in json.loads(checks)
                if c.get("required", True) and c.get("kind") == "real" and c.get("result") == "pass"
                and any(str(e).strip() for e in c.get("evidence", []))
            ]
            for key in keys:
                result.setdefault(key, []).append({
                    "outcome": meta["outcome_id"], "parent": meta["session_key"],
                    "first": meta["first_acceptance"], "confirmation": meta["user_confirmation_status"],
                    "verified": verified if meta["overall_accepted"] and key == meta["session_key"] else [],
                })
    return result


def settled_experiences(db_path: Path) -> set[str]:
    if not db_path.is_file():
        return set()
    with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        rows = conn.execute(
            """
            SELECT planned_writes_json FROM workflow_runs
            WHERE status = 'PASS' AND planned_writes_json LIKE '%exp-%'
            """
        )
        return {w["experience_id"] for (raw,) in rows for w in json.loads(raw)
                if w.get("experience_id") and w.get("approved")}


@dataclass(frozen=True)
class SessionPreflightState:
    """The preflight history of one session, as `get_session_preflight_state` reads it.

    `prior_modes` and `prior_rule_ids` come from the oldest receipts only (the history page),
    `last_prefs_hash` from the newest receipt that carries one, and `already_surfaced` is
    every knowledge pointer the session was actually injected. Since a budget-trimmed
    pointer or rule is not recorded as injected, `prior_rule_ids` is read from the receipt's
    `injected_rules` when it carries one and falls back to the matched rule ids for older
    receipts. `last_policy_block_hash` is the `policy_block_hash` of the session's newest
    receipt (with `policy_block_hash_known` false when that receipt carries none, e.g. an
    older receipt), and `policy_card_hashes` maps each mode to the `policy_card_hash` of the
    newest receipt in that mode (empty string when that receipt carries none).
    """

    has_history: bool = False
    prior_modes: set[str] = field(default_factory=set)
    prior_rule_ids: set[str] = field(default_factory=set)
    last_prefs_hash: str = ""
    already_surfaced: set[str] = field(default_factory=set)
    last_policy_block_hash: str = ""
    policy_block_hash_known: bool = False
    policy_card_hashes: dict[str, str] = field(default_factory=dict)


class SessionRepoMixin:
    """Sessions, the retro queue, outcomes and preflight receipts."""


    # ---------------- Sessions ----------------
    # A session in one of these states is owned by the flywheel: a late lifecycle hook
    # must not re-open it or wipe the triage metadata that decided its fate.
    LIFECYCLE_PROTECTED_STATUSES = frozenset(
        {
            SessionStatus.IN_PROGRESS.value,
            SessionStatus.PROCESSED.value,
            SessionStatus.ARCHIVED.value,
        }
    )

    def upsert_session(
        self, record: SessionRecord, *, preserve_existing_lifecycle: bool = False
    ) -> SessionRecord:
        """Insert or update a session.

        With ``preserve_existing_lifecycle`` the write never changes the lifecycle of a
        session the flywheel already owns (``in_progress`` / ``processed`` / ``archived``):
        the status is kept, the tags are unioned and the metadata is merged (existing keys
        win, new ones are added). It is how a late ``Stop`` / ``SessionEnd`` /
        ``SessionStart`` hook updates a session without re-opening it.
        """
        now = self._now_iso()
        with self.connect() as conn:
            existing = conn.execute(
                """
                SELECT created_at, status, tags_json, metadata_json,
                       opt_out, opt_out_reason, latest_content_hash,
                       latest_turn_count, last_consumed_turn, last_consumed_hash
                FROM sessions WHERE session_key = ?
                """,
                (record.session_key,),
            ).fetchone()
            created_at = existing["created_at"] if existing else record.created_at
            status = record.status.value
            tags = list(record.tags)
            metadata = dict(record.metadata)
            if (
                preserve_existing_lifecycle
                and existing
                and existing["status"] in self.LIFECYCLE_PROTECTED_STATUSES
            ):
                status = existing["status"]
                tags = list(dict.fromkeys([*_load_json_list(existing["tags_json"]), *tags]))
                merged = _load_json_map(existing["metadata_json"])
                merged.update(metadata)
                metadata = merged
            elif existing and existing["status"] == SessionStatus.PROCESSED.value and record.content:
                # Re-open if substantial new content was pushed
                status = SessionStatus.PENDING.value
            # The opt-out is a user decision: a late lifecycle hook never undoes it.
            opt_out = bool(record.opt_out)
            opt_out_reason = record.opt_out_reason
            if preserve_existing_lifecycle and existing and existing["opt_out"]:
                opt_out = True
                opt_out_reason = existing["opt_out_reason"] or opt_out_reason
            # The fingerprint / watermark columns only move forward, so an
            # update that carries no content never erases them.
            latest_content_hash = record.latest_content_hash or (
                existing["latest_content_hash"] if existing else ""
            )
            latest_turn_count = max(
                int(record.latest_turn_count),
                int(existing["latest_turn_count"]) if existing else 0,
            )
            last_consumed_turn = max(
                int(record.last_consumed_turn),
                int(existing["last_consumed_turn"]) if existing else 0,
            )
            last_consumed_hash = record.last_consumed_hash or (
                existing["last_consumed_hash"] if existing else ""
            )
            conn.execute(
                """
                INSERT INTO sessions (
                    session_key, client, session_id, title, project, workspace,
                    transcript_path, summary, content, tags_json, priority, status,
                    metadata_json, opt_out, opt_out_reason, latest_content_hash,
                    latest_turn_count, last_consumed_turn, last_consumed_hash,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_key) DO UPDATE SET
                    title = CASE WHEN excluded.title != '' THEN excluded.title ELSE sessions.title END,
                    project = CASE WHEN excluded.project != 'generic' THEN excluded.project ELSE sessions.project END,
                    workspace = CASE WHEN excluded.workspace != '' THEN excluded.workspace ELSE sessions.workspace END,
                    transcript_path = COALESCE(excluded.transcript_path, sessions.transcript_path),
                    summary = COALESCE(excluded.summary, sessions.summary),
                    content = COALESCE(excluded.content, sessions.content),
                    tags_json = excluded.tags_json,
                    priority = excluded.priority,
                    status = excluded.status,
                    metadata_json = excluded.metadata_json,
                    opt_out = excluded.opt_out,
                    opt_out_reason = excluded.opt_out_reason,
                    latest_content_hash = excluded.latest_content_hash,
                    latest_turn_count = excluded.latest_turn_count,
                    last_consumed_turn = excluded.last_consumed_turn,
                    last_consumed_hash = excluded.last_consumed_hash,
                    updated_at = excluded.updated_at
                """,
                (
                    record.session_key,
                    record.client,
                    record.session_id,
                    record.title,
                    record.project,
                    record.workspace,
                    record.transcript_path,
                    record.summary,
                    record.content,
                    json.dumps(tags, ensure_ascii=False),
                    record.priority,
                    status,
                    json.dumps(metadata, ensure_ascii=False),
                    1 if opt_out else 0,
                    opt_out_reason,
                    latest_content_hash,
                    latest_turn_count,
                    last_consumed_turn,
                    last_consumed_hash,
                    created_at,
                    now,
                ),
            )
        return self.get_session(record.session_key)  # type: ignore[return-value]

    def _row_to_session(self, row: sqlite3.Row) -> SessionRecord:
        keys = set(row.keys())
        return SessionRecord(
            session_key=row["session_key"],
            client=row["client"],
            session_id=row["session_id"],
            title=row["title"],
            project=row["project"],
            workspace=row["workspace"],
            transcript_path=row["transcript_path"],
            summary=row["summary"],
            content=row["content"],
            tags=json.loads(row["tags_json"]),
            priority=row["priority"],
            status=SessionStatus(row["status"]),
            metadata=json.loads(row["metadata_json"]),
            opt_out=bool(row["opt_out"]) if "opt_out" in keys else False,
            opt_out_reason=row["opt_out_reason"] if "opt_out_reason" in keys else "",
            latest_content_hash=(
                row["latest_content_hash"] if "latest_content_hash" in keys else ""
            ),
            latest_turn_count=(
                int(row["latest_turn_count"]) if "latest_turn_count" in keys else 0
            ),
            last_consumed_turn=(
                int(row["last_consumed_turn"]) if "last_consumed_turn" in keys else 0
            ),
            last_consumed_hash=(
                row["last_consumed_hash"] if "last_consumed_hash" in keys else ""
            ),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def get_session(self, session_key: str) -> SessionRecord | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM sessions WHERE session_key = ?", (session_key,)).fetchone()
            return self._row_to_session(row) if row else None

    def list_sessions(self, status: str | None = None, limit: int = 100) -> list[SessionRecord]:
        with self.connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM sessions WHERE status = ? ORDER BY updated_at DESC LIMIT ?",
                    (status, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM sessions ORDER BY updated_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            return [self._row_to_session(r) for r in rows]

    # The triage priority order P00 admits sessions by.
    PRIORITY_ORDER_SQL = (
        "CASE priority "
        "WHEN 'P0_CORE' THEN 0 "
        "WHEN 'P1_SIGNAL' THEN 1 "
        "WHEN 'P1_GENERAL' THEN 2 "
        "WHEN 'P2_META' THEN 3 "
        "ELSE 9 END"
    )

    def list_pending_sessions_prioritized(self, limit: int = 50) -> list[SessionRecord]:
        """Pending sessions ordered by triage priority (P0_CORE → P1_SIGNAL → P1_GENERAL → P2_META).

        The ordering lives in SQL, not in Python: sorting a recency-limited page in memory
        starves the high-priority sessions that fall outside it, so a P0_CORE session
        beyond the first rows would never be admitted.
        """
        with self.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT * FROM sessions
                WHERE status = ?
                ORDER BY {self.PRIORITY_ORDER_SQL} ASC, updated_at DESC
                LIMIT ?
                """,
                (SessionStatus.PENDING.value, limit),
            ).fetchall()
            return [self._row_to_session(r) for r in rows]

    def update_session_status(self, session_key: str, status: SessionStatus) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE sessions SET status = ?, updated_at = ? WHERE session_key = ?",
                (status.value, self._now_iso(), session_key),
            )

    def set_session_opt_out(
        self, session_key: str, opt_out: bool, reason: str = ""
    ) -> SessionRecord | None:
        """Record (or clear) a user's opt-out on the session profile."""
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE sessions
                SET opt_out = ?, opt_out_reason = ?, updated_at = ?
                WHERE session_key = ?
                """,
                (1 if opt_out else 0, reason if opt_out else "", self._now_iso(), session_key),
            )
        return self.get_session(session_key)

    def update_session_watermark(
        self,
        session_key: str,
        *,
        latest_content_hash: str | None = None,
        latest_turn_count: int | None = None,
        last_consumed_turn: int | None = None,
        last_consumed_hash: str | None = None,
    ) -> None:
        """Move the content fingerprint / consumption watermark of a session.

        Only the arguments that are not ``None`` are written, so a caller can
        update the consumed pointer without restating the latest fingerprint.
        """
        assignments: list[str] = []
        params: list[Any] = []
        if latest_content_hash is not None:
            assignments.append("latest_content_hash = ?")
            params.append(latest_content_hash)
        if latest_turn_count is not None:
            assignments.append("latest_turn_count = ?")
            params.append(int(latest_turn_count))
        if last_consumed_turn is not None:
            assignments.append("last_consumed_turn = ?")
            params.append(int(last_consumed_turn))
        if last_consumed_hash is not None:
            assignments.append("last_consumed_hash = ?")
            params.append(last_consumed_hash)
        if not assignments:
            return
        assignments.append("updated_at = ?")
        params.append(self._now_iso())
        params.append(session_key)
        with self.connect() as conn:
            conn.execute(
                f"UPDATE sessions SET {', '.join(assignments)} WHERE session_key = ?",
                params,
            )

    # ---------------- Preflight & Outcomes ----------------
    def save_preflight_receipt(
        self,
        receipt_id: str,
        receipt_hash: str,
        client: str,
        session_id: str,
        turn_id: str,
        project: str,
        task_fingerprint: str,
        anti_laziness_mode: str,
        matched_rule_ids: list[str],
        payload: dict[str, Any],
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO preflight_receipts (
                    receipt_id, receipt_hash, client, session_id, turn_id, project,
                    task_fingerprint, anti_laziness_mode, matched_rule_ids_json, payload_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    receipt_id,
                    receipt_hash,
                    client,
                    session_id,
                    turn_id,
                    project,
                    task_fingerprint,
                    anti_laziness_mode,
                    json.dumps(matched_rule_ids, ensure_ascii=False),
                    json.dumps(payload, ensure_ascii=False),
                    self._now_iso(),
                ),
            )

    def count_preflights(self) -> int:
        with self.connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM preflight_receipts").fetchone()
            return int(row["cnt"]) if row else 0

    def get_preflight_receipt_binding(self, receipt_id: str) -> dict[str, str] | None:
        """The session a preflight receipt belongs to, for outcome binding checks (read-only)."""
        rid = str(receipt_id or "").strip()
        if not rid:
            return None
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT receipt_id, client, session_id, turn_id, project, anti_laziness_mode, created_at
                FROM preflight_receipts WHERE receipt_id = ?
                """,
                (rid,),
            ).fetchone()
        if not row:
            return None
        return {
            "receipt_id": str(row["receipt_id"] or ""),
            "client": str(row["client"] or ""),
            "session_id": str(row["session_id"] or ""),
            "turn_id": str(row["turn_id"] or ""),
            "project": str(row["project"] or ""),
            "anti_laziness_mode": str(row["anti_laziness_mode"] or ""),
            "created_at": str(row["created_at"] or ""),
        }

    def list_session_preflight_history(self, session_key: str, limit: int = 200) -> list[dict[str, Any]]:
        """Earlier preflight receipts of one session, oldest first (read-only).

        A receipt stores its client and session id in their own columns; the
        session key is ``client:session_id``. The history answers "what has this
        session already been told?" — the injection mode and the rules that were
        expanded in an earlier turn — so a continuation turn can inject only the
        delta. An empty key, a key without a client part or an unknown session
        yields an empty list.
        """
        key = str(session_key or "")
        client, separator, session_id = key.partition(":")
        if not separator or not client or not session_id:
            return []
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT receipt_id, anti_laziness_mode, matched_rule_ids_json, payload_json, created_at
                FROM preflight_receipts
                WHERE client = ? AND session_id = ?
                ORDER BY created_at ASC, receipt_id ASC
                LIMIT ?
                """,
                (client, session_id, max(1, int(limit))),
            ).fetchall()
        history: list[dict[str, Any]] = []
        for row in rows:
            try:
                matched = json.loads(row["matched_rule_ids_json"] or "[]")
            except (TypeError, ValueError):
                matched = []
            try:
                payload = json.loads(row["payload_json"] or "{}")
            except (TypeError, ValueError):
                payload = {}
            history.append(
                {
                    "receipt_id": str(row["receipt_id"]),
                    "anti_laziness_mode": str(row["anti_laziness_mode"] or ""),
                    "matched_rule_ids": [str(rid) for rid in matched if str(rid).strip()]
                    if isinstance(matched, list)
                    else [],
                    # What the preferences card said when this turn was injected, so a
                    # continuation turn can tell whether the card has changed since.
                    "user_preferences_hash": str(payload.get("user_preferences_hash") or "")
                    if isinstance(payload, dict)
                    else "",
                    "created_at": str(row["created_at"] or ""),
                }
            )
        return history

    def list_preflight_matched_rule_ids(self, session_keys: list[str]) -> dict[str, list[str]]:
        """Rule ids each session's preflight receipts matched, per session key (read-only).

        The receipts are the evidence of which precedent rules a session was actually
        shown before it ran, so P02 can ask the reviewer to judge those rules against
        the dialogue. A session without a receipt is absent from the result, and every
        key that is present keeps its rule ids in first-seen order without duplicates.
        """
        result: dict[str, list[str]] = {}
        for raw_key in dict.fromkeys(str(key or "") for key in session_keys):
            client, separator, session_id = raw_key.partition(":")
            if not separator or not client or not session_id:
                continue
            with self.connect() as conn:
                rows = conn.execute(
                    """
                    SELECT matched_rule_ids_json FROM preflight_receipts
                    WHERE client = ? AND session_id = ?
                    ORDER BY created_at ASC, receipt_id ASC
                    """,
                    (client, session_id),
                ).fetchall()
            rule_ids: list[str] = []
            for row in rows:
                try:
                    matched = json.loads(row["matched_rule_ids_json"] or "[]")
                except (TypeError, ValueError):
                    continue
                for rid in matched if isinstance(matched, list) else []:
                    value = str(rid or "").strip()
                    if value and value not in rule_ids:
                        rule_ids.append(value)
            if rule_ids:
                result[raw_key] = rule_ids
        return result

    def get_latest_preflight_preferences(self, session_key: str) -> dict[str, Any] | None:
        """The newest preflight receipt of one session that carries a preferences-card hash (read-only).

        A continuation turn compares the card it would inject now with the card the
        session was told *last*, which is the one in the newest receipt before it — not
        one of the earlier ones. So this reads the single newest such receipt straight
        from the store, with no row limit: an old receipt is never "the last one" merely
        because a page cut the newer ones off. A key without a client part, or a session
        without such a receipt, yields ``None``.
        """
        key = str(session_key or "")
        client, separator, session_id = key.partition(":")
        if not separator or not client or not session_id:
            return None
        with self.connect() as conn:
            # `rowid` breaks a tie between two receipts of the same second: the one
            # stored later is the newer.
            row = conn.execute(
                """
                SELECT receipt_id, created_at,
                       CASE WHEN json_valid(payload_json)
                            THEN json_extract(payload_json, '$.user_preferences_hash') END AS prefs_hash
                FROM preflight_receipts
                WHERE client = ? AND session_id = ?
                  AND COALESCE(CASE WHEN json_valid(payload_json)
                                    THEN json_extract(payload_json, '$.user_preferences_hash') END, '') != ''
                ORDER BY created_at DESC, rowid DESC
                LIMIT 1
                """,
                (client, session_id),
            ).fetchone()
        if not row:
            return None
        return {
            "receipt_id": str(row["receipt_id"]),
            "user_preferences_hash": str(row["prefs_hash"] or ""),
            "created_at": str(row["created_at"] or ""),
        }

    def get_session_preflight_state(self, session_key: str, limit: int = 200) -> SessionPreflightState:
        """What a session's earlier preflight receipts say, read in one pass (read-only).

        `preflight_activate` asks three questions of the same rows — what the session was
        already told (the modes and rules of its oldest ``limit`` receipts), the preferences
        card it was told *last* (the newest receipt carrying a hash, with no row limit), and
        every knowledge pointer it was pushed — and used to read them one by one. This walks
        the session's receipts once and answers all three by the rules of
        `list_session_preflight_history`, `get_latest_preflight_preferences` and
        `list_session_preflight_knowledge_pointers`, which other callers keep using. It also
        reads the policy block and per-mode policy card hashes of the session's newest
        receipts, so a changed policy block is re-sent on the next turn. A key without a
        client part or a session id yields the empty state.
        """
        client, separator, session_id = str(session_key or "").partition(":")
        if not separator or not client or not session_id:
            return SessionPreflightState()
        with self.connect() as conn:
            # `rowid` is what `get_latest_preflight_preferences` breaks a tie with: of two
            # receipts of the same second, the one stored later is the newer.
            rows = conn.execute(
                """
                SELECT rowid, receipt_id, anti_laziness_mode, matched_rule_ids_json, payload_json, created_at
                FROM preflight_receipts
                WHERE client = ? AND session_id = ?
                ORDER BY created_at ASC, receipt_id ASC
                """,
                (client, session_id),
            ).fetchall()
        if not rows:
            return SessionPreflightState()

        max_history = max(1, int(limit))
        prior_modes: set[str] = set()
        prior_rule_ids: set[str] = set()
        already_surfaced: set[str] = set()
        # `(created_at, rowid)` of the newest receipt carrying a preferences hash, and that hash.
        newest: tuple[str, int] | None = None
        last_prefs_hash = ""
        # `(created_at, rowid)` of the newest receipt overall, and its policy block hash
        # ("" when that receipt carries none: the hash is then unknown to this session).
        newest_block: tuple[str, int] | None = None
        last_policy_block_hash = ""
        # mode -> ((created_at, rowid) of the newest receipt in that mode, its policy card hash).
        newest_card: dict[str, tuple[tuple[str, int], str]] = {}
        for index, row in enumerate(rows):
            try:
                payload = json.loads(row["payload_json"] or "{}")
            except (TypeError, ValueError):
                payload = {}
            if not isinstance(payload, dict):
                payload = {}
            mode_name = str(row["anti_laziness_mode"] or "")
            stamp = (str(row["created_at"] or ""), int(row["rowid"]))
            if index < max_history:
                prior_modes.add(mode_name)
                injected = payload.get("injected_rules")
                if isinstance(injected, dict):
                    # Only the rules this receipt actually injected count as shown.
                    prior_rule_ids.update(
                        str(rid).strip() for rid in injected if str(rid or "").strip()
                    )
                else:
                    try:
                        matched = json.loads(row["matched_rule_ids_json"] or "[]")
                    except (TypeError, ValueError):
                        matched = []
                    if isinstance(matched, list):
                        prior_rule_ids.update(str(rid) for rid in matched if str(rid).strip())
            value = payload.get("user_preferences_hash")
            if value is not None and str(value) != "":
                if newest is None or stamp > newest:
                    newest, last_prefs_hash = stamp, str(value)
            pointers = payload.get("knowledge_pointers")
            for pointer in pointers if isinstance(pointers, list) else []:
                text = str(pointer or "").strip()
                if text:
                    already_surfaced.add(text)
            if newest_block is None or stamp >= newest_block:
                newest_block = stamp
                last_policy_block_hash = str(payload.get("policy_block_hash") or "")
            card_hash = str(payload.get("policy_card_hash") or "")
            existing = newest_card.get(mode_name)
            if existing is None or stamp >= existing[0]:
                newest_card[mode_name] = (stamp, card_hash)
        return SessionPreflightState(
            has_history=True,
            prior_modes=prior_modes,
            prior_rule_ids=prior_rule_ids,
            last_prefs_hash=last_prefs_hash,
            already_surfaced=already_surfaced,
            last_policy_block_hash=last_policy_block_hash,
            policy_block_hash_known=bool(last_policy_block_hash),
            policy_card_hashes={name: card for name, (_stamp, card) in newest_card.items()},
        )

    def list_session_shown_rules(
        self, session_keys: list[str]
    ) -> dict[str, dict[str, dict[str, Any]]]:
        """What each session was actually shown of each precedent rule, per session key (read-only).

        Every preflight receipt records under ``injected_rules`` the rules the compact
        context expanded in that turn: for each, a fingerprint of the rule's content
        (``rule_version``) and the must-checks and forbidden routes the session was given
        (``shown_checks``, ``shown_forbidden_routes``). A reviewer judging a session
        against a rule needs exactly that — the checks the session saw, at the version it
        saw — rather than the rule's text as it reads today.

        For a rule a session was shown more than once the newest record wins, and no row
        limit applies: a session with a long history keeps the record of every rule it was
        ever shown. A record without a version is not returned, because it cannot say
        what the session saw. A session without such a record is absent from the result.
        """
        shown: dict[str, dict[str, dict[str, Any]]] = {}
        for raw_key in dict.fromkeys(str(key or "") for key in session_keys):
            client, separator, session_id = raw_key.partition(":")
            if not separator or not client or not session_id:
                continue
            with self.connect() as conn:
                rows = conn.execute(
                    """
                    SELECT receipt_id, payload_json, created_at FROM preflight_receipts
                    WHERE client = ? AND session_id = ?
                    ORDER BY created_at DESC, rowid DESC
                    """,
                    (client, session_id),
                ).fetchall()
            records: dict[str, dict[str, Any]] = {}
            for row in rows:
                try:
                    payload = json.loads(row["payload_json"] or "{}")
                except (TypeError, ValueError):
                    continue
                injected = payload.get("injected_rules") if isinstance(payload, dict) else None
                if not isinstance(injected, dict):
                    continue
                for raw_rule_id, entry in injected.items():
                    rule_id = str(raw_rule_id or "").strip()
                    version = str(entry.get("rule_version") or "").strip() if isinstance(entry, dict) else ""
                    if not rule_id or not version or rule_id in records:
                        continue
                    records[rule_id] = {
                        "rule_version": version,
                        "shown_checks": [
                            str(item) for item in (entry.get("shown_checks") or []) if str(item or "").strip()
                        ]
                        if isinstance(entry.get("shown_checks"), list)
                        else [],
                        "shown_forbidden_routes": [
                            str(item)
                            for item in (entry.get("shown_forbidden_routes") or [])
                            if str(item or "").strip()
                        ]
                        if isinstance(entry.get("shown_forbidden_routes"), list)
                        else [],
                        "receipt_id": str(row["receipt_id"]),
                        "created_at": str(row["created_at"] or ""),
                    }
            if records:
                shown[raw_key] = records
        return shown

    # ---------------- Exact counts ----------------
    # The publication layer reports how many things there are. Counting a page
    # of rows caps the number at the page size, so the counts live in SQL: a
    # portal that says "20 sessions" when there are 200 is lying.

    def count_sessions(self, status: str | None = None) -> int:
        with self.connect() as conn:
            if status:
                row = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM sessions WHERE status = ?", (status,)
                ).fetchone()
            else:
                row = conn.execute("SELECT COUNT(*) AS cnt FROM sessions").fetchone()
            return int(row["cnt"]) if row else 0

    def count_outcomes(self, origin: str | None = None) -> int:
        with self.connect() as conn:
            if origin:
                row = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM outcomes WHERE origin = ?", (origin,)
                ).fetchone()
            else:
                row = conn.execute("SELECT COUNT(*) AS cnt FROM outcomes").fetchone()
            return int(row["cnt"]) if row else 0

    def count_real_verified_natural_outcomes(self) -> int:
        """Natural outcomes carrying at least one `real` check that passed.

        The check list lives in a JSON column, so the aggregate is computed by
        SQLite's JSON functions: reading the rows and counting them in Python
        would cap the number at the page size.
        """
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT COUNT(*) AS cnt FROM outcomes o
                WHERE o.origin = ?
                  AND EXISTS (
                    SELECT 1 FROM json_each(o.checks_json) c
                    WHERE json_extract(c.value, '$.kind') = 'real'
                      AND json_extract(c.value, '$.result') = 'pass'
                  )
                """,
                (OutcomeOrigin.NATURAL.value,),
            ).fetchone()
            return int(row["cnt"]) if row else 0

    def save_outcome(self, record: OutcomeRecord) -> OutcomeRecord:
        now = self._now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO outcomes (
                    outcome_id, receipt_hash, session_key, client, preflight_receipt_id,
                    origin, status, summary, checks_json, applied_rule_ids_json,
                    artifacts_json, revalidation_effects_json, used_knowledge_paths_json,
                    used_skills_json, rule_attributions_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.outcome_id,
                    record.receipt_hash,
                    record.session_key,
                    record.client,
                    record.preflight_receipt_id,
                    record.origin.value,
                    record.status.value,
                    record.summary,
                    json.dumps([c.model_dump(mode="json") for c in record.checks], ensure_ascii=False),
                    json.dumps(record.applied_rule_ids, ensure_ascii=False),
                    json.dumps(record.artifacts, ensure_ascii=False),
                    json.dumps(record.revalidation_effects, ensure_ascii=False),
                    json.dumps(record.used_knowledge_paths, ensure_ascii=False),
                    json.dumps(record.used_skills, ensure_ascii=False),
                    json.dumps(record.rule_attributions, ensure_ascii=False),
                    record.created_at,
                    now,
                ),
            )
        return record

    def delivery_history(self, delivery_id: str) -> list[dict[str, Any]]:
        """Ordered versions for replay, owner and first-attempt checks."""
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT payload_json FROM audit_events
                WHERE entity_type = ? AND entity_id = ? AND event_type = ?
                ORDER BY seq
                """,
                (DELIVERY_ENTITY_TYPE, delivery_id, DELIVERY_RECORDED_EVENT),
            ).fetchall()
        return [json.loads(row["payload_json"]) for row in rows]

    def record_delivery_version(self, delivery_id: str, payload: dict[str, Any]) -> None:
        with self.connect() as conn:
            self.insert_audit_event(
                conn,
                entity_type=DELIVERY_ENTITY_TYPE,
                entity_id=delivery_id,
                event_type=DELIVERY_RECORDED_EVENT,
                actor="receipts",
                payload=payload,
                reason_code="DELIVERY_RECORDED",
            )

    def experience_deliveries(self, limit: int = 200) -> list[dict[str, Any]]:
        """Bounded recent evidence for shadow ranking and the workbench, latest version wins."""
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT a.entity_id, a.payload_json
                FROM audit_events a
                JOIN outcomes o ON o.outcome_id = json_extract(a.payload_json, '$.outcome_id')
                WHERE a.entity_type = ? AND a.event_type = ? AND o.origin = ?
                ORDER BY a.seq DESC LIMIT ?
                """,
                (DELIVERY_ENTITY_TYPE, DELIVERY_RECORDED_EVENT, OutcomeOrigin.NATURAL.value, limit),
            ).fetchall()
        latest = {}
        for row in rows:
            if row["entity_id"] not in latest:
                latest[row["entity_id"]] = json.loads(row["payload_json"])
        return list(latest.values())

    def delivery_metrics(self) -> dict[str, Any]:
        """Count only natural deliveries, once per id, in recorded order."""
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT a.entity_id, o.status,
                       json_extract(a.payload_json, '$.user_confirmation_status') AS confirmation,
                       json_extract(a.payload_json, '$.first_acceptance') AS first_pass
                FROM audit_events a
                JOIN outcomes o ON o.outcome_id = json_extract(a.payload_json, '$.outcome_id')
                WHERE a.entity_type = ? AND a.event_type = ? AND o.origin = ?
                ORDER BY a.seq
                """,
                (DELIVERY_ENTITY_TYPE, DELIVERY_RECORDED_EVENT, OutcomeOrigin.NATURAL.value),
            ).fetchall()
        first_decisions: dict[str, bool] = {}
        latest: dict[str, str] = {}
        for row in rows:
            key = row["entity_id"]
            latest[key] = row["confirmation"]
            if row["status"] != "unverified" and row["confirmation"] != "pending":
                first_decisions.setdefault(key, bool(row["first_pass"]))
        passed = sum(first_decisions.values())
        decided = len(first_decisions)
        return {
            "total": len(latest),
            "first_decisions": decided,
            "first_passed": passed,
            "first_pass_rate": round(100 * passed / decided, 1) if decided else None,
            "pending_confirmation": sum(value == "pending" for value in latest.values()),
        }

    @staticmethod
    def _delivery_meta_for_outcomes(
        conn: sqlite3.Connection, outcome_ids: list[str]
    ) -> dict[str, dict[str, Any]]:
        if not outcome_ids:
            return {}
        placeholders = ",".join("?" for _ in outcome_ids)
        rows = conn.execute(
            f"""
            SELECT payload_json FROM audit_events
            WHERE entity_type = ? AND event_type = ?
              AND json_extract(payload_json, '$.outcome_id') IN ({placeholders})
            """,
            (DELIVERY_ENTITY_TYPE, DELIVERY_RECORDED_EVENT, *outcome_ids),
        ).fetchall()
        out: dict[str, dict[str, Any]] = {}
        for row in rows:
            try:
                payload = json.loads(row["payload_json"] or "{}")
            except (TypeError, ValueError):
                continue
            if isinstance(payload, dict) and payload.get("outcome_id"):
                out[str(payload["outcome_id"])] = payload
        return out

    @staticmethod
    def _row_to_outcome(row: sqlite3.Row, delivery: dict[str, Any] | None = None) -> OutcomeRecord:
        keys = set(row.keys())
        used_knowledge_paths = (
            [str(p) for p in _load_json_list(row["used_knowledge_paths_json"]) if str(p or "").strip()]
            if "used_knowledge_paths_json" in keys and row["used_knowledge_paths_json"]
            else []
        )
        used_skills = (
            json.loads(row["used_skills_json"])
            if "used_skills_json" in keys and row["used_skills_json"]
            else []
        )
        rule_attributions = (
            json.loads(row["rule_attributions_json"])
            if "rule_attributions_json" in keys and row["rule_attributions_json"]
            else []
        )
        status = OutcomeStatus(row["status"])
        meta = delivery if isinstance(delivery, dict) else {}
        try:
            confirmation = UserConfirmationStatus(
                str(meta.get("user_confirmation_status") or UserConfirmationStatus.UNKNOWN.value)
            )
        except ValueError:
            confirmation = UserConfirmationStatus.UNKNOWN
        sub_evidence: list[SubEvidenceItem] = []
        for entry in meta.get("sub_evidence") or []:
            if isinstance(entry, dict):
                try:
                    sub_evidence.append(SubEvidenceItem.model_validate(entry))
                except Exception:
                    continue
        if meta:
            overall_accepted = bool(meta.get("overall_accepted", status == OutcomeStatus.SUCCESS))
            first_acceptance = bool(meta.get("first_acceptance", False))
        else:
            # Old rows carry no delivery metadata: keep their original reading.
            overall_accepted = status == OutcomeStatus.SUCCESS
            first_acceptance = overall_accepted
        return OutcomeRecord(
            outcome_id=row["outcome_id"],
            receipt_hash=row["receipt_hash"],
            session_key=row["session_key"],
            client=row["client"],
            preflight_receipt_id=row["preflight_receipt_id"],
            origin=OutcomeOrigin(row["origin"]),
            status=status,
            summary=row["summary"],
            checks=[OutcomeCheck.model_validate(c) for c in json.loads(row["checks_json"])],
            applied_rule_ids=json.loads(row["applied_rule_ids_json"]),
            used_knowledge_paths=used_knowledge_paths,
            used_skills=used_skills,
            artifacts=json.loads(row["artifacts_json"]),
            rule_attributions=rule_attributions,
            revalidation_effects=json.loads(row["revalidation_effects_json"]),
            delivery_id=str(meta.get("delivery_id") or ""),
            delivery_version=str(meta.get("delivery_version") or ""),
            preflight_receipt_ids=(
                [str(p) for p in (meta.get("preflight_receipt_ids") or []) if str(p or "").strip()]
                or (
                    [str(row["preflight_receipt_id"])]
                    if row["preflight_receipt_id"]
                    else []
                )
            ),
            sub_evidence=sub_evidence,
            open_items=[str(p) for p in (meta.get("open_items") or []) if str(p or "").strip()],
            user_confirmation_status=confirmation,
            overall_accepted=overall_accepted,
            first_acceptance=first_acceptance,
            duplicate=False,
            created_at=row["created_at"],
        )

    def get_outcome(self, outcome_id: str) -> OutcomeRecord | None:
        oid = str(outcome_id or "").strip()
        if not oid:
            return None
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM outcomes WHERE outcome_id = ?", (oid,)).fetchone()
            if not row:
                return None
            delivery = self._delivery_meta_for_outcomes(conn, [oid]).get(oid)
        return self._row_to_outcome(row, delivery)

    def list_outcomes(self, limit: int = 100) -> list[OutcomeRecord]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM outcomes ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
            delivery_map = self._delivery_meta_for_outcomes(
                conn, [str(r["outcome_id"]) for r in rows]
            )
            return [
                self._row_to_outcome(r, delivery_map.get(str(r["outcome_id"])))
                for r in rows
            ]

    # ---------------- Retro Queue ----------------
    def enqueue_retro(self, item: RetroItem, dedupe_key: str | None = None) -> tuple[RetroItem, bool]:
        with self.connect() as conn:
            if dedupe_key:
                existing = conn.execute(
                    "SELECT * FROM retro_queue WHERE dedupe_key = ?", (dedupe_key,)
                ).fetchone()
                if existing:
                    return self._row_to_retro(existing), False
            conn.execute(
                """
                INSERT INTO retro_queue (
                    retro_id, dedupe_key, session_key, client, kind, severity, summary,
                    tool_name, rule_id, detail_json, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item.retro_id,
                    dedupe_key,
                    item.session_key,
                    item.client,
                    item.kind.value,
                    item.severity,
                    item.summary,
                    item.tool_name,
                    item.rule_id,
                    json.dumps(item.detail, ensure_ascii=False),
                    item.status.value,
                    item.created_at,
                    item.updated_at,
                ),
            )
            return item, True

    def _row_to_retro(self, row: sqlite3.Row) -> RetroItem:
        return RetroItem(
            retro_id=row["retro_id"],
            session_key=row["session_key"],
            client=row["client"],
            kind=SignalKind(row["kind"]),
            severity=row["severity"],
            summary=row["summary"],
            tool_name=row["tool_name"],
            rule_id=row["rule_id"],
            detail=json.loads(row["detail_json"]),
            status=RetroStatus(row["status"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def list_retro_items(self, status: str | None = None, limit: int = 100) -> list[RetroItem]:
        with self.connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM retro_queue WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                    (status, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM retro_queue ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            return [self._row_to_retro(r) for r in rows]

    def count_retro_items(self, status: str | None = None) -> int:
        with self.connect() as conn:
            if status:
                row = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM retro_queue WHERE status = ?",
                    (status,),
                ).fetchone()
            else:
                row = conn.execute("SELECT COUNT(*) AS cnt FROM retro_queue").fetchone()
            return int(row["cnt"]) if row else 0

    def get_retro_items_by_ids(self, retro_ids: list[str]) -> list[RetroItem]:
        ids = [rid for rid in dict.fromkeys(retro_ids) if rid]
        if not ids:
            return []
        placeholders = ",".join("?" for _ in ids)
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM retro_queue WHERE retro_id IN ({placeholders}) ORDER BY created_at DESC",
                ids,
            ).fetchall()
            return [self._row_to_retro(r) for r in rows]

    def update_retro_status(self, retro_id: str, status: RetroStatus) -> RetroItem | None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE retro_queue SET status = ?, updated_at = ? WHERE retro_id = ?",
                (status.value, self._now_iso(), retro_id),
            )
            row = conn.execute("SELECT * FROM retro_queue WHERE retro_id = ?", (retro_id,)).fetchone()
            return self._row_to_retro(row) if row else None

    def bulk_update_retro_status(self, retro_ids: list[str], status: RetroStatus) -> int:
        ids = [rid for rid in dict.fromkeys(retro_ids) if rid]
        if not ids:
            return 0
        now = self._now_iso()
        placeholders = ",".join("?" for _ in ids)
        with self.connect() as conn:
            cur = conn.execute(
                f"""
                UPDATE retro_queue
                SET status = ?, updated_at = ?
                WHERE retro_id IN ({placeholders})
                """,
                (status.value, now, *ids),
            )
            return int(cur.rowcount)

    def resolve_retros_for_sessions(self, session_keys: list[str], run_id: str) -> int:
        """Close the OPEN retro items of the given sessions and link them to the settling run.

        Returns how many items were closed. The retro items of sessions that were not
        settled stay open: they are still waiting for the next batch.
        """
        keys = [key for key in dict.fromkeys(session_keys) if key]
        if not keys:
            return 0
        placeholders = ",".join("?" for _ in keys)
        now = self._now_iso()
        with self.connect() as conn:
            cur = conn.execute(
                f"""
                UPDATE retro_queue
                SET status = ?, linked_run_id = ?, updated_at = ?
                WHERE status = ? AND session_key IN ({placeholders})
                """,
                (RetroStatus.RESOLVED.value, run_id, now, RetroStatus.OPEN.value, *keys),
            )
            return int(cur.rowcount)

    def get_preflight_knowledge_pointers(self, receipt_id: str) -> list[str]:
        if not receipt_id:
            return []
        with self.connect() as conn:
            row = conn.execute(
                "SELECT payload_json FROM preflight_receipts WHERE receipt_id = ?",
                (receipt_id,),
            ).fetchone()
        if not row:
            return []
        try:
            payload = json.loads(row["payload_json"])
        except (TypeError, json.JSONDecodeError):
            return []
        pointers = payload.get("knowledge_pointers") or []
        return [str(p) for p in pointers]
