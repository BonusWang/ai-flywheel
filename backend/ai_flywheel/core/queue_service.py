"""The distill-queue state machine: four ingress events, three gates, one trail.

Every way a session can enter the queue converges here — Codex archive
reconciliation, the Claude Code ``SessionEnd`` hook, an MCP declaration, and a
manual portal submission — so the queue behaves identically whatever the entry
point. Each transition writes the structured ``audit_events`` trail
(``entity_type="queue_item"`` with ``from_status`` / ``to_status`` /
``reason_code``) and publishes ``queue_updated`` on the event broker.

The service is composed from cohesive mixins: explicit enqueue lives in
:mod:`ai_flywheel.core.queue_explicit`, archive ingress in
:mod:`ai_flywheel.core.queue_archive_ingress`, withdraw / opt-out / actions in
:mod:`ai_flywheel.core.queue_lifecycle`, batch reconciliation in
:mod:`ai_flywheel.core.queue_reconcile`, and ``hand_distilled`` declarations in
:mod:`ai_flywheel.core.queue_hand_distilled`. Deterministic transcript
compaction and chunking live in :mod:`ai_flywheel.core.queue_compaction`.
This module keeps the shared helpers and re-exports every helper the rest of
the codebase and the tests import from here.
"""
from __future__ import annotations

import contextlib
import logging
import re
import threading
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ai_flywheel.core.privacy import (
    BRIEF_REDACTED,
    BRIEF_TRUNCATED,
    MAX_BRIEF_DEPTH,
    MAX_BRIEF_ITEMS,
    MAX_BRIEF_VALUE_CHARS,
    key_names_credential as _key_names_credential,
    mask_credential_shapes,
    redact_structured_brief,
)
from ai_flywheel.core.queue_archive_ingress import QueueArchiveIngressMixin
from ai_flywheel.core.queue_compaction import (
    COMPACT_HEAD_CHARS,
    COMPACT_TAIL_CHARS,
    DISTILL_MODES,
    DISTILL_MODE_FULL,
    DISTILL_MODE_GOVERNANCE_ONLY,
    DISTILL_MODE_SKIPPED,
    HAND_DISTILLED_EVENT,
    HAND_DISTILLED_META_KEYS,
    HAND_DISTILLED_SKIP,
    MAX_CHUNKS_PER_SESSION,
    MAX_COMPACT_TURN_CHARS,
    MAX_FULL_TRANSCRIPT_CHARS,
    MAX_USER_TURN_CHARS,
    USER_COMPACT_HEAD_CHARS,
    USER_COMPACT_TAIL_CHARS,
    _cap_chunks_preserving_head_and_tail,
    _path_is_within,
    _safe_mtime,
    _scan_source_fields,
    compact_turn_text,
    compute_content_hash,
    prepare_queue_chunks,
    read_full_transcript,
    redact_hand_distilled_paths,
    render_structured_brief,
    split_dialogue_turns,
)
from ai_flywheel.core.queue_explicit import QueueExplicitIngressMixin
from ai_flywheel.core.queue_hand_distilled import (
    QueueHandDistilledMixin,
    _declaration_meta,
)
from ai_flywheel.core.queue_lifecycle import QueueLifecycleMixin
from ai_flywheel.core.queue_reconcile import (
    MAX_ARCHIVE_FILES_PER_SOURCE,
    MAX_OPENING_CHARS,
    QUIET_WINDOW_ACTIVE,
    RE_TRIAGE_SKIP_REASON_CODES,
    QueueReconcileMixin,
)
from ai_flywheel.core.time_utils import SHANGHAI_TZ, shanghai_now_iso
from ai_flywheel.core.triage import (
    _UUID_RE,
    derive_readable_title,
    extract_jsonl_metadata,
    has_explicit_opt_out,
    is_antigravity_client,
    map_triage_reason_code,
    scan_quiet_window_seconds,
    transcript_is_active,
    triage_session,
)
from ai_flywheel.models import (
    DistillQueueItem,
    IngressChannel,
    QueueStatus,
    RetroStatus,
    SessionRecord,
    SessionStatus,
)
from ai_flywheel.storage.fs_store import redact_text

if TYPE_CHECKING:
    from ai_flywheel.adapters.sessions import SessionAdapter
    from ai_flywheel.config import FlywheelConfig
    from ai_flywheel.core.pipeline.events import EventBroker
    from ai_flywheel.storage.db import FlywheelDB

logger = logging.getLogger("ai_flywheel.queue")


# ---------------------------------------------------------------- the service


class DistillQueueService(
    QueueExplicitIngressMixin,
    QueueArchiveIngressMixin,
    QueueLifecycleMixin,
    QueueReconcileMixin,
    QueueHandDistilledMixin,
):
    """One behaviour source for every ``distill_queue`` transition."""

    def __init__(
        self,
        cfg: FlywheelConfig,
        db: FlywheelDB,
        sessions: SessionAdapter,
        broker: EventBroker | None = None,
    ) -> None:
        self.cfg = cfg
        self.db = db
        self.sessions = sessions
        self.broker = broker
        self._session_locks_guard = threading.Lock()
        self._session_locks: dict[str, threading.RLock] = {}

    @contextlib.contextmanager
    def _session_lock(self, session_key: str) -> Iterator[None]:
        """Serialize queue mutations for the same session_key across worker threads."""
        with self._session_locks_guard:
            lock = self._session_locks.get(session_key)
            if lock is None:
                lock = threading.RLock()
                self._session_locks[session_key] = lock
        with lock:
            yield

    # ---------------- shared helpers ----------------

    @property
    def max_item_chars(self) -> int:
        return max(1000, int(self.cfg.sessions.queue_max_item_chars))

    @property
    def max_retries(self) -> int:
        return max(0, int(self.cfg.sessions.queue_max_retries))

    def _notify(
        self,
        item: DistillQueueItem,
        *,
        from_status: str,
        to_status: str,
        reason_code: str,
        actor: str,
    ) -> None:
        if self.broker is None:
            return
        try:
            self.broker.publish(
                "queue_updated",
                {
                    "queue_id": item.queue_id,
                    "session_key": item.session_key,
                    "client": item.client,
                    "revision": item.revision,
                    "chunk_index": item.chunk_index,
                    "chunk_total": item.chunk_total,
                    "from_status": from_status,
                    "to_status": to_status,
                    "reason_code": reason_code,
                    "actor": actor,
                },
            )
        except Exception:  # pragma: no cover - a broken subscriber never breaks the queue
            logger.debug("queue_updated publish failed", exc_info=True)

    def _record_created(
        self,
        item: DistillQueueItem,
        *,
        actor: str,
        reason_code: str = "",
        summary: str = "",
    ) -> None:
        self.db.append_audit_event(
            entity_type="queue_item",
            entity_id=item.queue_id,
            event_type="queue_item_created",
            actor=actor,
            summary=summary or f"created {item.status.value} item",
            payload={
                "session_key": item.session_key,
                "status": item.status.value,
                "revision": item.revision,
                "chunk_index": item.chunk_index,
                "chunk_total": item.chunk_total,
                "ingress_channel": item.ingress_channel.value,
                **self._declared_fields(item),
            },
            to_status=item.status.value,
            reason_code=reason_code,
        )

    @staticmethod
    def _declared_fields(item: DistillQueueItem) -> dict[str, Any]:
        """The hand-distilled declaration an item carries, for its audit trail (empty otherwise)."""
        payload = item.payload if isinstance(item.payload, dict) else {}
        fields: dict[str, Any] = {}
        mode = str(payload.get("distill_mode") or "")
        if mode in DISTILL_MODES:
            fields["distill_mode"] = mode
        if isinstance(payload.get("hand_distilled_paths"), list):
            fields["hand_distilled_paths"] = list(payload["hand_distilled_paths"])
        return fields

    def _transition(
        self,
        item: DistillQueueItem,
        status: QueueStatus,
        *,
        reason_code: str = "",
        actor: str = "system",
        summary: str = "",
        detail: str = "",
        reset_retry: bool = False,
    ) -> DistillQueueItem | None:
        from_status = item.status.value
        updated = self.db.update_queue_item_status(
            item.queue_id,
            status,
            exclude_reason_code=reason_code if status is QueueStatus.EXCLUDED else None,
            exclude_reason_detail=detail if status is QueueStatus.EXCLUDED else None,
            reset_retry=reset_retry,
            actor=actor,
            reason_code=reason_code,
            summary=summary,
        )
        if updated is not None:
            self._notify(
                updated,
                from_status=from_status,
                to_status=status.value,
                reason_code=reason_code,
                actor=actor,
            )
        return updated

    def _insert_items(
        self,
        items: list[DistillQueueItem],
        *,
        actor: str,
        reason_code: str = "",
        summary: str = "",
    ) -> list[DistillQueueItem]:
        saved: list[DistillQueueItem] = []
        for item in items:
            stored = self.db.upsert_queue_item(item)
            self._record_created(stored, actor=actor, reason_code=reason_code, summary=summary)
            self._notify(
                stored,
                from_status="",
                to_status=stored.status.value,
                reason_code=reason_code,
                actor=actor,
            )
            saved.append(stored)
        return saved

    def _supersede_queued_items(
        self,
        session_key: str,
        *,
        actor: str,
        before_revision: int | None = None,
    ) -> list[DistillQueueItem]:
        superseded: list[DistillQueueItem] = []
        for item in self.db.list_session_queue_items(session_key, statuses=[QueueStatus.QUEUED]):
            if before_revision is not None and item.revision >= before_revision:
                continue
            updated = self._transition(
                item,
                QueueStatus.EXCLUDED,
                reason_code="SUPERSEDED",
                actor=actor,
                summary="superseded by a newer revision",
            )
            if updated is not None:
                superseded.append(updated)
        return superseded

    def _session_text(self, record: SessionRecord) -> str:
        """The full session text (up to 500k), never the 24k review excerpt."""
        parts: list[str] = []
        if record.title:
            parts.append(f"Title: {record.title}")
        if record.summary:
            parts.append(f"Summary: {redact_text(record.summary)}")
        if record.content and record.content.strip():
            parts.append(redact_text(record.content))
        elif record.transcript_path:
            excerpt = read_full_transcript(Path(record.transcript_path))
            if excerpt:
                parts.append(excerpt)
        text = "\n\n".join(part for part in parts if part)
        if not text.strip() and record.transcript_path:
            text = self.sessions.load_session_text(record, max_chars=MAX_FULL_TRANSCRIPT_CHARS)
        return text[:MAX_FULL_TRANSCRIPT_CHARS]

    def _build_item(
        self,
        record: SessionRecord,
        *,
        revision: int,
        chunk: dict[str, Any],
        chunk_index: int,
        chunk_total: int,
        channel: IngressChannel,
        status: QueueStatus,
        priority: str,
        content_hash: str,
        total_chars: int,
        compacted_chars: int,
        from_turn: int,
        to_turn: int,
        focus_note: str = "",
        reason_code: str = "",
        reason_detail: str = "",
        source_path: str | None = None,
        payload_extra: dict[str, Any] | None = None,
    ) -> DistillQueueItem:
        payload: dict[str, Any] = {
            "chunk_text": chunk.get("chunk_text", ""),
            "turn_start": int(chunk.get("turn_start", 0)),
            "turn_end": int(chunk.get("turn_end", 0)),
            "total_turns": int(to_turn),
            "consumed_from_turn": int(from_turn),
            "consumed_to_turn": int(to_turn),
            "ingress_channel": channel.value,
        }
        if reason_code:
            payload["exclude_reason_code"] = reason_code
        rec_meta = record.metadata if isinstance(record.metadata, dict) else {}
        parent_session_key = str(rec_meta.get("parent_session_key") or "")
        is_subagent = bool(rec_meta.get("is_subagent", False))
        if parent_session_key:
            payload["parent_session_key"] = parent_session_key
        if is_subagent:
            payload["is_subagent"] = True
        if rec_meta.get("subagent_nickname"):
            payload["subagent_nickname"] = rec_meta["subagent_nickname"]
        if rec_meta.get("subagent_role"):
            payload["subagent_role"] = rec_meta["subagent_role"]
        payload.update(payload_extra or {})
        return DistillQueueItem(
            queue_id=uuid.uuid4().hex,
            session_key=record.session_key,
            parent_session_key=parent_session_key,
            is_subagent=is_subagent,
            client=record.client,
            project=record.project or "generic",
            workspace=record.workspace or "",
            title=record.title or "",
            revision=revision,
            chunk_index=chunk_index,
            chunk_total=chunk_total,
            ingress_channel=channel,
            status=status,
            priority=priority or "P1_GENERAL",
            exclude_reason_code=reason_code,
            exclude_reason_detail=reason_detail,
            focus_note=focus_note,
            content_hash=content_hash,
            total_chars=int(total_chars),
            compacted_chars=int(compacted_chars),
            is_oversized=chunk_total > 1,
            consumed_from_turn=int(from_turn),
            consumed_to_turn=int(to_turn),
            max_retries=self.max_retries,
            source_path=source_path if source_path is not None else record.transcript_path,
            payload=payload,
        )

    def _build_chunk_items(
        self,
        record: SessionRecord,
        prepared: dict[str, Any],
        *,
        revision: int,
        channel: IngressChannel,
        status: QueueStatus,
        priority: str,
        content_hash: str,
        focus_note: str = "",
        reason_code: str = "",
        reason_detail: str = "",
        source_path: str | None = None,
        payload_extra: dict[str, Any] | None = None,
    ) -> list[DistillQueueItem]:
        from_turn = int(prepared.get("from_turn", 0))
        to_turn = int(prepared.get("total_turns", 0))
        return [
            self._build_item(
                record,
                revision=revision,
                chunk=chunk,
                chunk_index=int(chunk["chunk_index"]),
                chunk_total=int(chunk["chunk_total"]),
                channel=channel,
                status=status,
                priority=priority,
                content_hash=content_hash,
                total_chars=int(prepared.get("total_chars", 0)),
                compacted_chars=int(prepared.get("compacted_chars", 0)),
                from_turn=from_turn,
                to_turn=to_turn,
                focus_note=focus_note,
                reason_code=reason_code,
                reason_detail=reason_detail,
                source_path=source_path,
                payload_extra=payload_extra,
            )
            for chunk in prepared["chunks"]
        ]

    def _ensure_session(self, session_key: str) -> SessionRecord:
        existing = self.db.get_session(session_key)
        if existing is not None:
            return existing
        if ":" in session_key:
            client, _, session_id = session_key.partition(":")
        else:
            client, session_id = "generic", session_key
        client = client or "generic"
        session_id = session_id or session_key
        record = SessionRecord(
            session_key=session_key,
            client=client,
            session_id=session_id,
            title=f"{client} · {session_id[:16]}",
            status=SessionStatus.PENDING,
        )
        return self.db.upsert_session(record)

    @staticmethod
    def _item_brief(item: DistillQueueItem) -> dict[str, Any]:
        return {
            "queue_id": item.queue_id,
            "session_key": item.session_key,
            "revision": item.revision,
            "chunk_index": item.chunk_index,
            "chunk_total": item.chunk_total,
            "status": item.status.value,
            "priority": item.priority,
            "ingress_channel": item.ingress_channel.value,
            "exclude_reason_code": item.exclude_reason_code,
        }
