"""The distill-queue state machine: four ingress events, three gates, one trail.

Every way a session can enter the queue converges here — Codex archive
reconciliation, the Claude Code ``SessionEnd`` hook, an MCP declaration, and a
manual portal submission — so the queue behaves identically whatever the entry
point. Each transition writes the structured ``audit_events`` trail
(``entity_type="queue_item"`` with ``from_status`` / ``to_status`` /
``reason_code``) and publishes ``queue_updated`` on the event broker.

``DistillQueueService`` is a thin, non-mixin facade explicitly composing five
typed collaborators around a shared :class:`QueueContext`:

- :class:`~ai_flywheel.core.queue_hand_distilled.HandDistilledPolicy`
- :class:`~ai_flywheel.core.queue_explicit.ExplicitIngressHandler`
- :class:`~ai_flywheel.core.queue_archive_ingress.ArchiveIngressHandler`
- :class:`~ai_flywheel.core.queue_lifecycle.QueueLifecycleHandler`
- :class:`~ai_flywheel.core.queue_reconcile.QueueReconciler`

Deterministic transcript compaction and chunking live in
:mod:`ai_flywheel.core.queue_compaction`. This module re-exports every helper
and constant the rest of the codebase and tests import from here.
"""
from __future__ import annotations

import contextlib
import logging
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
from ai_flywheel.core.queue_archive_ingress import ArchiveIngressHandler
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
    QUIET_WINDOW_ACTIVE,
    USER_COMPACT_HEAD_CHARS,
    USER_COMPACT_TAIL_CHARS,
    QueueContext,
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
from ai_flywheel.core.queue_explicit import ExplicitIngressHandler
from ai_flywheel.core.queue_hand_distilled import (
    HandDistilledPolicy,
    _declaration_meta,
)
from ai_flywheel.core.queue_lifecycle import QueueLifecycleHandler
from ai_flywheel.core.queue_reconcile import (
    MAX_ARCHIVE_FILES_PER_SOURCE,
    MAX_OPENING_CHARS,
    RE_TRIAGE_SKIP_REASON_CODES,
    QueueReconciler,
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


class DistillQueueService:
    """One composed behaviour facade for every ``distill_queue`` transition."""

    def __init__(
        self,
        cfg: FlywheelConfig,
        db: FlywheelDB,
        sessions: SessionAdapter,
        broker: EventBroker | None = None,
    ) -> None:
        self._ctx = QueueContext(
            cfg,
            db,
            sessions,
            broker,
            session_lock_provider=lambda key: self._session_lock(key),
            session_text_provider=lambda record: self._session_text(record),
        )
        self._hand_distilled = HandDistilledPolicy(self._ctx)
        self._explicit = ExplicitIngressHandler(self._ctx, self._hand_distilled)
        self._archive = ArchiveIngressHandler(self._ctx, self._hand_distilled)
        self._lifecycle = QueueLifecycleHandler(
            self._ctx, self._explicit, self._hand_distilled
        )
        self._reconciler = QueueReconciler(
            self._ctx,
            self._explicit,
            self._archive,
            self._lifecycle,
            self._hand_distilled,
        )

    # ---------------- shared context attributes ----------------

    @property
    def cfg(self) -> FlywheelConfig:
        return self._ctx.cfg

    @cfg.setter
    def cfg(self, value: FlywheelConfig) -> None:
        self._ctx.cfg = value

    @property
    def db(self) -> FlywheelDB:
        return self._ctx.db

    @db.setter
    def db(self, value: FlywheelDB) -> None:
        self._ctx.db = value

    @property
    def sessions(self) -> SessionAdapter:
        return self._ctx.sessions

    @sessions.setter
    def sessions(self, value: SessionAdapter) -> None:
        self._ctx.sessions = value

    @property
    def broker(self) -> EventBroker | None:
        return self._ctx.broker

    @broker.setter
    def broker(self, value: EventBroker | None) -> None:
        self._ctx.broker = value

    @property
    def max_item_chars(self) -> int:
        return self._ctx.max_item_chars

    @property
    def max_retries(self) -> int:
        return self._ctx.max_retries

    # ---------------- context helper seams ----------------

    def _session_lock(self, session_key: str) -> contextlib.AbstractContextManager[None]:
        """Serialize queue mutations for the same session_key across worker threads."""
        return self._ctx.default_session_lock(session_key)

    def _session_text(self, record: SessionRecord) -> str:
        """The full session text (up to 500k), never the 24k review excerpt."""
        return self._ctx.default_session_text(record)

    def _notify(
        self,
        item: DistillQueueItem,
        *,
        from_status: str,
        to_status: str,
        reason_code: str,
        actor: str,
    ) -> None:
        self._ctx.notify(
            item,
            from_status=from_status,
            to_status=to_status,
            reason_code=reason_code,
            actor=actor,
        )

    def _record_created(
        self,
        item: DistillQueueItem,
        *,
        actor: str,
        reason_code: str = "",
        summary: str = "",
    ) -> None:
        self._ctx.record_created(
            item, actor=actor, reason_code=reason_code, summary=summary
        )

    @staticmethod
    def _declared_fields(item: DistillQueueItem) -> dict[str, Any]:
        return QueueContext.declared_fields(item)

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
        return self._ctx.transition(
            item,
            status,
            reason_code=reason_code,
            actor=actor,
            summary=summary,
            detail=detail,
            reset_retry=reset_retry,
        )

    def _insert_items(
        self,
        items: list[DistillQueueItem],
        *,
        actor: str,
        reason_code: str = "",
        summary: str = "",
    ) -> list[DistillQueueItem]:
        return self._ctx.insert_items(
            items, actor=actor, reason_code=reason_code, summary=summary
        )

    def _supersede_queued_items(
        self,
        session_key: str,
        *,
        actor: str,
        before_revision: int | None = None,
    ) -> list[DistillQueueItem]:
        return self._ctx.supersede_queued_items(
            session_key, actor=actor, before_revision=before_revision
        )

    def _build_item(self, *args: Any, **kwargs: Any) -> DistillQueueItem:
        return self._ctx.build_item(*args, **kwargs)

    def _build_chunk_items(self, *args: Any, **kwargs: Any) -> list[DistillQueueItem]:
        return self._ctx.build_chunk_items(*args, **kwargs)

    def _ensure_session(self, session_key: str) -> SessionRecord:
        return self._ctx.ensure_session(session_key)

    @staticmethod
    def _item_brief(item: DistillQueueItem) -> dict[str, Any]:
        return QueueContext.item_brief(item)

    # ---------------- public facade: hand-distilled ----------------

    def distill_mode_of(self, session: SessionRecord) -> str:
        return self._hand_distilled.distill_mode_of(session)

    def on_hand_distilled_skip(
        self,
        session_key: str,
        *,
        wiki_paths: list[str] | None = None,
        actor: str = "mcp",
    ) -> dict[str, Any]:
        return self._hand_distilled.on_hand_distilled_skip(
            session_key, wiki_paths=wiki_paths, actor=actor
        )

    # ---------------- public facade: explicit ingress ----------------

    def on_explicit_enqueue(
        self,
        session: SessionRecord | None = None,
        *,
        client: str = "",
        session_id: str = "",
        title: str = "",
        project: str = "generic",
        workspace: str = "",
        transcript_path: str | None = None,
        summary: str | None = None,
        content: str | None = None,
        tags: list[str] | None = None,
        focus_note: str = "",
        channel: IngressChannel = IngressChannel.MCP_EXPLICIT,
        actor: str = "mcp",
        force: bool = True,
        priority: str = "P0_CORE",
        structured_brief: dict[str, Any] | None = None,
        distill_mode: str = "",
        hand_distilled_paths: list[str] | None = None,
    ) -> list[DistillQueueItem]:
        return self._explicit.on_explicit_enqueue(
            session,
            client=client,
            session_id=session_id,
            title=title,
            project=project,
            workspace=workspace,
            transcript_path=transcript_path,
            summary=summary,
            content=content,
            tags=tags,
            focus_note=focus_note,
            channel=channel,
            actor=actor,
            force=force,
            priority=priority,
            structured_brief=structured_brief,
            distill_mode=distill_mode,
            hand_distilled_paths=hand_distilled_paths,
        )

    # ---------------- public facade: archive ingress ----------------

    def on_archive(
        self,
        client: str,
        session_id: str,
        *,
        title: str = "",
        project: str = "generic",
        workspace: str = "",
        transcript_path: str | None = None,
        summary: str | None = None,
        content: str | None = None,
        tags: list[str] | None = None,
        channel: IngressChannel = IngressChannel.CODEX_ARCHIVE,
        actor: str = "hook",
        source_path: str | None = None,
        parent_session_key: str = "",
        is_subagent: bool = False,
        now_ts: float | None = None,
        pre_parsed_meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return self._archive.on_archive(
            client,
            session_id,
            title=title,
            project=project,
            workspace=workspace,
            transcript_path=transcript_path,
            summary=summary,
            content=content,
            tags=tags,
            channel=channel,
            actor=actor,
            source_path=source_path,
            parent_session_key=parent_session_key,
            is_subagent=is_subagent,
            now_ts=now_ts,
            pre_parsed_meta=pre_parsed_meta,
        )

    # ---------------- public facade: lifecycle & intents ----------------

    def on_withdraw(
        self,
        session_key: str,
        *,
        reason_code: str = "USER_WITHDRAW",
        detail: str = "",
        actor: str = "system",
    ) -> list[DistillQueueItem]:
        return self._lifecycle.on_withdraw(
            session_key, reason_code=reason_code, detail=detail, actor=actor
        )

    def on_opt_out(
        self,
        session_key: str,
        *,
        reason: str = "",
        actor: str = "mcp",
    ) -> dict[str, Any]:
        return self._lifecycle.on_opt_out(session_key, reason=reason, actor=actor)

    def apply_item_action(
        self,
        queue_id: str,
        action: str,
        *,
        reason: str = "",
        actor: str = "portal",
    ) -> DistillQueueItem | None:
        return self._lifecycle.apply_item_action(
            queue_id, action, reason=reason, actor=actor
        )

    def load_queue_item_text(self, item: DistillQueueItem) -> str:
        return self._lifecycle.load_queue_item_text(item)

    def handle_session_intent(
        self,
        action: str,
        *,
        session_key: str = "",
        client: str = "generic",
        session_id: str = "",
        title: str = "",
        project: str = "generic",
        workspace: str = "",
        transcript_path: str | None = None,
        summary: str | None = None,
        content: str | None = None,
        focus_note: str = "",
        reason: str = "",
        actor: str = "mcp",
        wiki_paths: list[str] | None = None,
        governance_only: bool = True,
    ) -> dict[str, Any]:
        return self._lifecycle.handle_session_intent(
            action,
            session_key=session_key,
            client=client,
            session_id=session_id,
            title=title,
            project=project,
            workspace=workspace,
            transcript_path=transcript_path,
            summary=summary,
            content=content,
            focus_note=focus_note,
            reason=reason,
            actor=actor,
            wiki_paths=wiki_paths,
            governance_only=governance_only,
        )

    # ---------------- public facade: reconciliation & bridging ----------------

    def re_triage_queue(
        self, *, dry_run: bool = True, actor: str = "portal"
    ) -> dict[str, Any]:
        return self._reconciler.re_triage_queue(dry_run=dry_run, actor=actor)

    def reconcile_codex_archives(self) -> dict[str, Any]:
        return self._reconciler.reconcile_codex_archives()

    def bridge_pending_sessions_to_queue(
        self, *, limit: int = 500, actor: str = "p00_bridge"
    ) -> int:
        return self._reconciler.bridge_pending_sessions_to_queue(
            limit=limit, actor=actor
        )
