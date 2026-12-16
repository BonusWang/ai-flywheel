"""Explicit (user / MCP) ingress for the distill queue.

Composed into :class:`~ai_flywheel.core.queue_service.DistillQueueService` as
:class:`ExplicitIngressHandler` so the declaration path — opt-out lifting,
hand-distilled merging, and idempotent re-submission — stays readable and
explicitly typed.
"""
from __future__ import annotations

from typing import Any

from ai_flywheel.adapters.transcripts import resolve_project_from_workspace
from ai_flywheel.core.privacy import redact_structured_brief
from ai_flywheel.core.queue_compaction import (
    DISTILL_MODE_FULL,
    DISTILL_MODE_GOVERNANCE_ONLY,
    DISTILL_MODE_SKIPPED,
    HAND_DISTILLED_META_KEYS,
    QueueContext,
    compute_content_hash,
    prepare_queue_chunks,
    redact_hand_distilled_paths,
    split_dialogue_turns,
)
from ai_flywheel.core.queue_hand_distilled import HandDistilledPolicy, _declaration_meta
from ai_flywheel.models import (
    DistillQueueItem,
    IngressChannel,
    QueueStatus,
    SessionRecord,
    SessionStatus,
)


class ExplicitIngressHandler:
    """Explicit enqueue collaborator (ingress 1), composed into ``DistillQueueService``."""

    def __init__(self, ctx: QueueContext, hand_distilled: HandDistilledPolicy) -> None:
        self.ctx = ctx
        self.hand_distilled = hand_distilled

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
        """A user/MCP declaration: bypass the noise filter and queue at P0.

        ``force`` (the default) clears an earlier ``opt_out`` because the user is
        now explicitly asking for this session to be distilled. Without it, an
        opted-out session is left untouched and nothing is enqueued. It lifts a
        hand-distilled declaration the same way — an explicit request distills the
        session in full again — while a caller without ``force`` inherits whatever
        the session was declared, and never re-opens a session taken out by hand.

        ``structured_brief`` is the client's structured evidence for the review:
        redacted, kept on the item and counted into the content fingerprint, so the
        same transcript with a new brief is a new revision and the same brief twice
        is the same submission.

        ``distill_mode="governance_only"`` with ``hand_distilled_paths`` is the
        ``hand_distilled`` declaration: the client already wrote the knowledge up,
        so the session is queued for its rules, mistakes and dissents only.
        """
        if session is not None:
            lock_key = session.session_key
        else:
            client_name = (client or "generic").strip() or "generic"
            sid = (session_id or "").strip()
            if not sid:
                return []
            lock_key = f"{client_name}:{sid}"
        with self.ctx.session_lock(lock_key):
            return self._on_explicit_enqueue_locked(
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

    def _on_explicit_enqueue_locked(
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
        if session is not None:
            record = session.model_copy(deep=True)
            existing = self.ctx.db.get_session(record.session_key)
            if existing is not None and existing.opt_out and not record.opt_out:
                record.opt_out = True
                if not record.opt_out_reason:
                    record.opt_out_reason = existing.opt_out_reason
        else:
            client_name = (client or "generic").strip() or "generic"
            sid = (session_id or "").strip()
            if not sid:
                return []
            existing = self.ctx.db.get_session(f"{client_name}:{sid}")
            base = existing.model_dump() if existing is not None else {}
            record = SessionRecord(
                session_key=f"{client_name}:{sid}",
                client=client_name,
                session_id=sid,
                title=title or base.get("title") or f"{client_name} · {sid[:16]}",
                project=(
                    project
                    if project and project.strip().lower() not in {"", "generic"}
                    else (base.get("project") or "generic")
                ),
                workspace=workspace or base.get("workspace") or "",
                transcript_path=transcript_path or base.get("transcript_path"),
                summary=summary if summary is not None else base.get("summary"),
                content=content if content is not None else base.get("content"),
                tags=list(dict.fromkeys([*(tags or []), *(base.get("tags") or [])])),
                metadata=dict(base.get("metadata") or {}),
                priority=priority,
                status=SessionStatus.PENDING,
                opt_out=bool(base.get("opt_out", False)),
                opt_out_reason=str(base.get("opt_out_reason") or ""),
            )
        # A workspace whose project was never declared is named by the configured
        # workspace→project mapping, so a sub-repository does not stay `generic`.
        if str(record.project or "").strip().lower() in {"", "generic"}:
            record.project = resolve_project_from_workspace(
                record.workspace,
                self.ctx.cfg.sessions.triage.workspace_project_rules,
                fallback=record.project or "generic",
            )
        meta = dict(record.metadata) if isinstance(record.metadata, dict) else {}
        declared = self.hand_distilled.declaration_of(record.session_key, record)
        declared_mode = declared["distill_mode"] if declared is not None else DISTILL_MODE_FULL
        declared_paths = declared["hand_distilled_paths"] if declared is not None else []
        if record.opt_out and not force:
            return []
        # A session the client took out by hand is never re-opened by a passive caller.
        if not force and declared_mode == DISTILL_MODE_SKIPPED:
            return []
        mode = str(distill_mode or "").strip().lower()
        if mode and mode != DISTILL_MODE_GOVERNANCE_ONLY:
            raise ValueError(f"unsupported distill_mode: {distill_mode}")
        if not mode:
            mode = DISTILL_MODE_FULL if force else declared_mode
        paths = redact_hand_distilled_paths(hand_distilled_paths)
        if mode == DISTILL_MODE_GOVERNANCE_ONLY:
            # Every document reported for this session stays reported: a second
            # write-up adds a path, it never un-reports the first one. Only an
            # explicit enqueue, which lifts the declaration, starts the list over.
            paths = list(dict.fromkeys([*paths, *declared_paths]))
        brief = redact_structured_brief(structured_brief)

        # The session metadata mirrors the declaration; an explicit full request clears it.
        if mode == DISTILL_MODE_GOVERNANCE_ONLY:
            meta.update(
                {
                    **_declaration_meta(mode, paths, declared_at=str(meta.get("hand_distilled_at") or "")),
                    "explicit_ingest": True,
                }
            )
        elif force:
            for key in HAND_DISTILLED_META_KEYS:
                meta.pop(key, None)
        record.metadata = meta
        record.opt_out = False
        record.opt_out_reason = ""
        record.status = SessionStatus.PENDING
        stored = self.ctx.db.upsert_session(record)

        text = self.ctx.session_text(stored)
        content_hash = compute_content_hash(text, structured_brief=brief or None)
        total_turns = len(split_dialogue_turns(text))
        # Same content, same brief and same mode already queued: an explicit re-submission
        # is idempotent. A declaration that changes the mode replaces the queued revision.
        active = self.ctx.db.list_session_queue_items(stored.session_key, statuses=[QueueStatus.QUEUED])
        if (
            active
            and len(active) == active[0].chunk_total
            and all(
                item.content_hash == content_hash
                and self.hand_distilled.item_distill_mode(item) == mode
                for item in active
            )
        ):
            active = sorted(active, key=lambda item: item.chunk_index)
            if mode == DISTILL_MODE_GOVERNANCE_ONLY:
                return self.hand_distilled.merge_declared_paths(
                    active, paths, mode=DISTILL_MODE_GOVERNANCE_ONLY, actor=actor
                )
            return active

        revision = self.ctx.db.get_latest_queue_revision(stored.session_key) + 1
        superseded = self.ctx.supersede_queued_items(
            stored.session_key, actor=actor, before_revision=revision
        )
        prepared = prepare_queue_chunks(text, from_turn=0, max_item_chars=self.ctx.max_item_chars)
        governance = mode == DISTILL_MODE_GOVERNANCE_ONLY
        items = self.ctx.build_chunk_items(
            stored,
            prepared,
            revision=revision,
            channel=channel,
            status=QueueStatus.QUEUED,
            priority=priority,
            content_hash=content_hash,
            focus_note=focus_note,
            payload_extra=self.hand_distilled.declaration_payload(mode, paths, brief, text),
        )
        saved = self.ctx.insert_items(
            items,
            actor=actor,
            summary=(
                f"hand_distilled: governance-only enqueue via {channel.value}"
                if governance
                else f"explicit enqueue via {channel.value}"
            ),
        )
        self.ctx.db.update_session_watermark(
            stored.session_key,
            latest_content_hash=content_hash,
            latest_turn_count=total_turns,
        )
        if governance:
            self.hand_distilled.audit_declaration(
                [*saved, *superseded],
                mode=mode,
                paths=paths,
                actor=actor,
                declaration="governance_only",
                summary="hand_distilled: session queued for governance only",
            )
        return saved
