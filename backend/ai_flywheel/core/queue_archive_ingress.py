"""Archive ingress for the distill queue: quiet window, gates, triage, watermark.

Composed into :class:`~ai_flywheel.core.queue_service.DistillQueueService` as
:class:`ArchiveIngressHandler` so the passive archive path — the Antigravity quiet
window, the opt-out veto, the delta check, and the zero-write fastpath — stays
readable and explicitly typed.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from ai_flywheel.adapters.transcripts import resolve_project_from_workspace
from ai_flywheel.core.queue_compaction import (
    DISTILL_MODE_FULL,
    DISTILL_MODE_GOVERNANCE_ONLY,
    DISTILL_MODE_SKIPPED,
    QUIET_WINDOW_ACTIVE,
    QueueContext,
    _safe_mtime,
    compute_content_hash,
    prepare_queue_chunks,
    split_dialogue_turns,
)
from ai_flywheel.core.queue_hand_distilled import HandDistilledPolicy, _declaration_meta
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

logger = logging.getLogger("ai_flywheel.queue")


class ArchiveIngressHandler:
    """Archive enqueue collaborator (ingress 2), composed into ``DistillQueueService``."""

    def __init__(self, ctx: QueueContext, hand_distilled: HandDistilledPolicy) -> None:
        self.ctx = ctx
        self.hand_distilled = hand_distilled

    def transcript_is_being_written(
        self, path: Path | None, client: str, *, now_ts: float | None
    ) -> bool:
        """Whether ``path`` is an Antigravity transcript written too recently to archive.

        Only the Antigravity client has no archive event to wait for; for every other
        client this is always ``False``, and so it is when the quiet window is off.
        """
        if path is None or not is_antigravity_client(client):
            return False
        quiet_seconds = scan_quiet_window_seconds(self.ctx.cfg)
        return transcript_is_active(_safe_mtime(path), quiet_seconds=quiet_seconds, now_ts=now_ts)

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
        """An archived conversation: opt-out veto, delta check, triage, then queue.

        ``now_ts`` is the clock the Antigravity quiet window is measured against (epoch
        seconds; the wall clock when omitted).

        A transcript that is still being written is not an archived conversation. Antigravity
        has no archive directory — its transcript is simply a file that keeps growing — so one
        inside the quiet window (``sessions.scan_quiet_window_seconds``) answers ``skipped``
        with ``QUIET_WINDOW_ACTIVE`` before anything about the session or its queue history
        is touched; a later pass archives it once it has gone quiet. An explicit enqueue is a
        person's decision and is never held back (see ``on_explicit_enqueue``).
        """
        client_name = (client or "generic").strip() or "generic"
        sid = (session_id or "").strip()
        t_path = Path(transcript_path) if transcript_path else (Path(source_path) if source_path else None)
        meta: dict[str, Any] = {}
        if pre_parsed_meta is not None:
            meta = dict(pre_parsed_meta)
        elif t_path and t_path.exists() and t_path.suffix.lower() == ".jsonl":
            meta = extract_jsonl_metadata(t_path, client=client_name)
        if meta:
            canonical_id = meta.get("canonical_session_id")
            if canonical_id:
                sid = canonical_id
            if not workspace and meta.get("workspace"):
                workspace = meta["workspace"]
            if not parent_session_key and meta.get("parent_session_id"):
                parent_session_key = f"{client_name}:{meta['parent_session_id']}"
            if meta.get("is_subagent"):
                is_subagent = True

        if client_name == "codex" and sid:
            uuid_matches = _UUID_RE.findall(sid)
            if uuid_matches:
                sid = uuid_matches[-1]

        if not sid:
            return {"action": "skipped", "reason_code": "MISSING_SESSION_ID", "items": []}

        # Gate 0: a transcript still being written is only half a conversation.
        if self.transcript_is_being_written(t_path, client_name, now_ts=now_ts):
            logger.info(
                "queue: transcript still being written, left for a later pass: %s:%s",
                client_name,
                sid,
            )
            return {"action": "skipped", "reason_code": QUIET_WINDOW_ACTIVE, "items": []}

        skey = f"{client_name}:{sid}"
        with self.ctx.session_lock(skey):
            return self._on_archive_locked(
                skey=skey,
                client_name=client_name,
                sid=sid,
                meta=meta,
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
            )

    def _on_archive_locked(
        self,
        *,
        skey: str,
        client_name: str,
        sid: str,
        meta: dict[str, Any],
        title: str,
        project: str,
        workspace: str,
        transcript_path: str | None,
        summary: str | None,
        content: str | None,
        tags: list[str] | None,
        channel: IngressChannel,
        actor: str,
        source_path: str | None,
        parent_session_key: str,
        is_subagent: bool,
    ) -> dict[str, Any]:
        existing = self.ctx.db.get_session(skey)
        existing_meta = dict(existing.metadata) if existing is not None and isinstance(existing.metadata, dict) else {}
        file_stat: tuple[str, int, int] | None = None
        stat_path_str = transcript_path or source_path or ""
        if stat_path_str and content is None and summary is None and not tags:
            try:
                st = Path(stat_path_str).stat()
                file_stat = (str(Path(stat_path_str)), int(st.st_mtime_ns), int(st.st_size))
            except OSError:
                file_stat = None

        # Zero-write / zero-full-read fastpath: when the underlying archive file's
        # (path, mtime_ns, size) is unchanged and the recorded content snapshot is
        # already represented in the queue history, return immediately without
        # mutating SQLite or reading up to 500KB of transcript text.
        if (
            existing is not None
            and file_stat is not None
            and not existing.opt_out
            and existing.latest_content_hash
            and not has_explicit_opt_out("", tags=existing.tags, metadata=existing_meta)
            and not (
                project
                and project.strip().lower() not in {"", "generic"}
                and existing.project != project
            )
            and existing_meta.get("archive_source_path") == file_stat[0]
            and existing_meta.get("archive_mtime_ns") == file_stat[1]
            and existing_meta.get("archive_size") == file_stat[2]
            and self.is_unchanged(
                existing,
                content_hash=existing.latest_content_hash,
                total_turns=existing.latest_turn_count,
            )
        ):
            return {"action": "unchanged", "reason_code": "", "items": []}

        resolved_title = derive_readable_title(
            client_name,
            sid,
            explicit_title=title or (existing.title if existing else ""),
            custom_title=meta.get("custom_title", ""),
            text=meta.get("first_user_message", "") or (content or ""),
            workspace=workspace or (existing.workspace if existing else ""),
        )
        merged_meta = {**existing_meta}
        if "discovered_by" not in merged_meta:
            merged_meta["discovered_by"] = "on_archive"
        if parent_session_key:
            merged_meta["parent_session_key"] = parent_session_key
        if is_subagent:
            merged_meta["is_subagent"] = True
        if meta.get("subagent_nickname"):
            merged_meta["subagent_nickname"] = meta["subagent_nickname"]
        if meta.get("subagent_role"):
            merged_meta["subagent_role"] = meta["subagent_role"]
        if file_stat is not None:
            merged_meta["archive_source_path"] = file_stat[0]
            merged_meta["archive_mtime_ns"] = file_stat[1]
            merged_meta["archive_size"] = file_stat[2]
        # A hand-distilled declaration outlives the metadata it was first mirrored into:
        # a later registration replaces that metadata wholesale, the queue history does not.
        declared = self.hand_distilled.declaration_of(skey, existing)
        distill_mode = declared["distill_mode"] if declared is not None else DISTILL_MODE_FULL
        distill_paths = declared["hand_distilled_paths"] if declared is not None else []
        if declared is not None:
            merged_meta.update(
                _declaration_meta(
                    distill_mode,
                    distill_paths,
                    declared_at=str(existing_meta.get("hand_distilled_at") or ""),
                )
            )

        resolved_workspace = workspace or (existing.workspace if existing else "")
        resolved_project = (
            project
            if project and project.strip().lower() not in {"", "generic"}
            else resolve_project_from_workspace(
                resolved_workspace,
                self.ctx.cfg.sessions.triage.workspace_project_rules,
                fallback=(existing.project if existing else "generic"),
            )
        )
        record = SessionRecord(
            session_key=skey,
            client=client_name,
            session_id=sid,
            title=resolved_title,
            project=resolved_project,
            workspace=resolved_workspace,
            transcript_path=transcript_path or (existing.transcript_path if existing else None),
            summary=summary if summary is not None else (existing.summary if existing else None),
            content=content if content is not None else (existing.content if existing else None),
            tags=list(dict.fromkeys([*(tags or []), *((existing.tags if existing else []) or [])])),
            priority=(existing.priority if existing else "") or "P1_GENERAL",
            status=(existing.status if existing else SessionStatus.PENDING),
            metadata=merged_meta,
        )
        session = self.ctx.db.upsert_session(record, preserve_existing_lifecycle=True)

        text = self.ctx.session_text(session)
        content_hash = compute_content_hash(text)
        total_turns = len(split_dialogue_turns(text))

        # Gate 1: an explicit opt-out (profile flag, tag, or in-text marker) vetoes.
        if session.opt_out or has_explicit_opt_out(text, tags=session.tags, metadata=session.metadata):
            return self.exclude_for_opt_out(
                session,
                content_hash=content_hash,
                total_chars=len(text),
                total_turns=total_turns,
                channel=channel,
                actor=actor,
                source_path=source_path,
            )

        # Gate 2: no new content and no new turns -> do not manufacture inventory.
        if self.is_unchanged(session, content_hash=content_hash, total_turns=total_turns):
            if session.latest_content_hash != content_hash or session.latest_turn_count != total_turns:
                self.ctx.db.update_session_watermark(
                    skey, latest_content_hash=content_hash, latest_turn_count=total_turns
                )
            return {"action": "unchanged", "reason_code": "", "items": []}

        # Gate 2b: the client hand-distilled this session and took it out. A passive
        # archive event never re-opens it, however much the conversation grew.
        if distill_mode == DISTILL_MODE_SKIPPED:
            return self.hand_distilled.apply_skip(
                session,
                paths=distill_paths,
                channel=channel,
                actor=actor,
                source_path=source_path,
                detail="hand-distilled by the client: no further distillation",
            )

        # Gate 3: deterministic triage rules (0-token pre-filter). A governance-only
        # session is an explicit declaration, so the noise rules do not apply to it.
        if distill_mode == DISTILL_MODE_GOVERNANCE_ONLY:
            triage: dict[str, Any] = {
                "admit": True,
                "tier": "explicit",
                "reason": "hand_distilled_governance_only",
                "reason_code": "",
                "workspace": session.workspace,
            }
        else:
            open_retro = any(
                retro.session_key == skey
                for retro in self.ctx.db.list_retro_items(status=RetroStatus.OPEN.value, limit=200)
            )
            triage = triage_session(
                session,
                text,
                self.ctx.cfg.sessions.triage,
                has_open_retro=open_retro,
            )
        revision = self.ctx.db.get_latest_queue_revision(skey) + 1
        superseded = self.ctx.supersede_queued_items(skey, actor=actor, before_revision=revision)
        if not triage["admit"]:
            reason_code = triage.get("reason_code") or map_triage_reason_code(
                triage.get("reason", "")
            )
            item = self.ctx.build_item(
                session,
                revision=revision,
                chunk={"chunk_text": "", "turn_start": 0, "turn_end": 0},
                chunk_index=1,
                chunk_total=1,
                channel=channel,
                status=QueueStatus.EXCLUDED,
                priority=session.priority,
                content_hash=content_hash,
                total_chars=len(text),
                compacted_chars=0,
                from_turn=0,
                to_turn=total_turns,
                reason_code=reason_code,
                reason_detail=str(triage.get("reason") or ""),
                source_path=source_path,
            )
            saved = self.ctx.insert_items(
                [item],
                actor=actor,
                reason_code=reason_code,
                summary=f"triage excluded: {triage.get('reason', '')}",
            )
            self.ctx.db.update_session_watermark(
                skey, latest_content_hash=content_hash, latest_turn_count=total_turns
            )
            return {
                "action": "excluded",
                "reason_code": reason_code,
                "items": saved,
                "superseded": superseded,
            }

        # Admitted: only the delta after the consumption watermark is queued.
        from_turn = (
            session.last_consumed_turn
            if 0 < session.last_consumed_turn < total_turns
            else 0
        )
        prepared = prepare_queue_chunks(
            text, from_turn=from_turn, max_item_chars=self.ctx.max_item_chars
        )
        items = self.ctx.build_chunk_items(
            session,
            prepared,
            revision=revision,
            channel=channel,
            status=QueueStatus.QUEUED,
            priority=session.priority or "P1_GENERAL",
            content_hash=content_hash,
            source_path=source_path,
            # A later revision of a hand-distilled session stays governance-only until
            # an explicit enqueue resets it, so a continued conversation never writes
            # a second copy of what the client wrote by hand.
            payload_extra=(
                self.hand_distilled.declaration_payload(distill_mode, distill_paths, {}, text)
                if distill_mode != DISTILL_MODE_FULL
                else None
            ),
        )
        saved = self.ctx.insert_items(
            items, actor=actor, summary=f"archive enqueue via {channel.value}"
        )
        self.ctx.db.update_session_watermark(
            skey, latest_content_hash=content_hash, latest_turn_count=total_turns
        )
        return {
            "action": "enqueued",
            "reason_code": "",
            "items": saved,
            "superseded": superseded,
        }

    @staticmethod
    def item_represents(item: DistillQueueItem, content_hash: str) -> bool:
        """Whether a queue item was built from exactly this transcript.

        An item that carries a structured brief is fingerprinted over transcript and
        brief together. It also remembers the transcript's own fingerprint, which is
        what an archive event arrives with: the brief must not make the same
        conversation look like new content.
        """
        if item.content_hash == content_hash:
            return True
        payload = item.payload if isinstance(item.payload, dict) else {}
        return bool(payload.get("text_hash")) and payload.get("text_hash") == content_hash

    def is_unchanged(
        self, session: SessionRecord, *, content_hash: str, total_turns: int
    ) -> bool:
        """Whether this content is already represented in the queue history."""
        if content_hash == session.last_consumed_hash and total_turns <= session.last_consumed_turn:
            return True
        items = self.ctx.db.list_session_queue_items(session.session_key)
        if not items:
            return False
        has_live_active = False
        for item in items:
            if item.status in {QueueStatus.QUEUED, QueueStatus.PROCESSING}:
                if (
                    item.source_path
                    and item.ingress_channel is IngressChannel.CODEX_ARCHIVE
                    and not Path(item.source_path).exists()
                ):
                    return False
                has_live_active = True
                if self.item_represents(item, content_hash):
                    return True
        newest_revision = items[0].revision
        newest = [item for item in items if item.revision == newest_revision]
        newest_is_withdrawn = bool(newest) and all(
            item.status is QueueStatus.WITHDRAWN for item in newest
        )
        if (
            newest
            and not newest_is_withdrawn
            and all(self.item_represents(item, content_hash) for item in newest)
        ):
            if total_turns <= max(item.consumed_to_turn for item in newest):
                return True
        # Historical non-withdrawn snapshots already recorded under this session_key
        # prevent ping-pong when sibling archive files share one canonical_session_id,
        # without suppressing re-enqueue when a superseding active file disappears or
        # an unarchived session is re-archived unchanged.
        by_revision: dict[int, list[DistillQueueItem]] = {}
        for item in items:
            if item.revision == newest_revision or item.status is QueueStatus.WITHDRAWN:
                continue
            if (
                item.status is QueueStatus.EXCLUDED
                and item.exclude_reason_code == "SUPERSEDED"
                and not has_live_active
            ):
                continue
            by_revision.setdefault(item.revision, []).append(item)
        for rev_items in by_revision.values():
            if (
                len(rev_items) == rev_items[0].chunk_total
                and all(self.item_represents(item, content_hash) for item in rev_items)
                and total_turns <= max(item.consumed_to_turn for item in rev_items)
            ):
                return True
        return False

    def exclude_for_opt_out(
        self,
        session: SessionRecord,
        *,
        content_hash: str,
        total_chars: int,
        total_turns: int,
        channel: IngressChannel,
        actor: str,
        source_path: str | None,
        reason_detail: str = "user opted out of distillation",
    ) -> dict[str, Any]:
        """Gate 1: the veto keeps queued work visible as ``excluded(USER_OPT_OUT)``."""
        skey = session.session_key
        if not session.opt_out:
            self.ctx.db.set_session_opt_out(skey, True, reason_detail)
        items: list[DistillQueueItem] = []
        for item in self.ctx.db.list_session_queue_items(skey, statuses=[QueueStatus.QUEUED]):
            updated = self.ctx.transition(
                item,
                QueueStatus.EXCLUDED,
                reason_code="USER_OPT_OUT",
                detail=reason_detail,
                actor=actor,
                summary="opt-out veto",
            )
            if updated is not None:
                items.append(updated)
        visible = [
            item
            for item in self.ctx.db.list_session_queue_items(skey)
            if item.exclude_reason_code == "USER_OPT_OUT"
        ]
        if not visible and not items:
            revision = self.ctx.db.get_latest_queue_revision(skey) + 1
            item = self.ctx.build_item(
                session,
                revision=revision,
                chunk={"chunk_text": "", "turn_start": 0, "turn_end": 0},
                chunk_index=1,
                chunk_total=1,
                channel=channel,
                status=QueueStatus.EXCLUDED,
                priority=session.priority,
                content_hash=content_hash,
                total_chars=total_chars,
                compacted_chars=0,
                from_turn=0,
                to_turn=total_turns,
                reason_code="USER_OPT_OUT",
                reason_detail=reason_detail,
                source_path=source_path,
            )
            items.extend(
                self.ctx.insert_items(
                    [item], actor=actor, reason_code="USER_OPT_OUT", summary="opt-out veto"
                )
            )
        return {"action": "excluded", "reason_code": "USER_OPT_OUT", "items": items}
