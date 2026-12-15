"""Queue lifecycle actions: withdraw, opt-out, manual actions, and MCP intents.

Composed into :class:`~ai_flywheel.core.queue_service.DistillQueueService` as
:class:`QueueLifecycleHandler` so the maintainer-facing transitions and read
helpers stay separate from the ingress gates and explicitly typed.
"""
from __future__ import annotations

import re
from typing import Any

from ai_flywheel.core.queue_compaction import (
    DISTILL_MODE_GOVERNANCE_ONLY,
    DISTILL_MODE_SKIPPED,
    HAND_DISTILLED_SKIP,
    QueueContext,
    redact_hand_distilled_paths,
    render_structured_brief,
)
from ai_flywheel.core.queue_explicit import ExplicitIngressHandler
from ai_flywheel.core.queue_hand_distilled import HandDistilledPolicy
from ai_flywheel.models import DistillQueueItem, IngressChannel, QueueStatus
from ai_flywheel.storage.fs_store import redact_text


class QueueLifecycleHandler:
    """Withdraw / opt-out / actions / intents collaborator, composed into ``DistillQueueService``."""

    def __init__(
        self,
        ctx: QueueContext,
        explicit: ExplicitIngressHandler,
        hand_distilled: HandDistilledPolicy,
    ) -> None:
        self.ctx = ctx
        self.explicit = explicit
        self.hand_distilled = hand_distilled

    # ---------------- ingress 3: withdraw ----------------

    def on_withdraw(
        self,
        session_key: str,
        *,
        reason_code: str = "USER_WITHDRAW",
        detail: str = "",
        actor: str = "system",
    ) -> list[DistillQueueItem]:
        """Withdraw every still-queued item of a session (``processing`` is left alone)."""
        key = (session_key or "").strip()
        if not key:
            return []
        with self.ctx.session_lock(key):
            withdrawn: list[DistillQueueItem] = []
            for item in self.ctx.db.list_session_queue_items(key, statuses=[QueueStatus.QUEUED]):
                updated = self.ctx.transition(
                    item,
                    QueueStatus.WITHDRAWN,
                    reason_code=reason_code,
                    actor=actor,
                    summary=detail or "queue item withdrawn",
                )
                if updated is not None:
                    withdrawn.append(updated)
            return withdrawn

    # ---------------- ingress 4: opt-out ----------------

    def on_opt_out(
        self,
        session_key: str,
        *,
        reason: str = "",
        actor: str = "mcp",
    ) -> dict[str, Any]:
        """Freeze a session out of the queue for good (until explicitly cleared)."""
        key = (session_key or "").strip()
        if not key:
            raise ValueError("session_key is required to opt out")
        with self.ctx.session_lock(key):
            session = self.ctx.ensure_session(key)
            detail = reason or "user opted out of distillation"
            self.ctx.db.set_session_opt_out(key, True, detail)
            items: list[DistillQueueItem] = []
            for item in self.ctx.db.list_session_queue_items(
                key, statuses=[QueueStatus.QUEUED, QueueStatus.WITHDRAWN]
            ):
                updated = self.ctx.transition(
                    item,
                    QueueStatus.EXCLUDED,
                    reason_code="USER_OPT_OUT",
                    detail=detail,
                    actor=actor,
                    summary="user opt-out",
                )
                if updated is not None:
                    items.append(updated)
            visible = [
                item
                for item in self.ctx.db.list_session_queue_items(key)
                if item.exclude_reason_code == "USER_OPT_OUT"
            ]
            if not visible:
                revision = self.ctx.db.get_latest_queue_revision(key) + 1
                item = self.ctx.build_item(
                    session,
                    revision=revision,
                    chunk={"chunk_text": "", "turn_start": 0, "turn_end": 0},
                    chunk_index=1,
                    chunk_total=1,
                    channel=IngressChannel.MCP_EXPLICIT,
                    status=QueueStatus.EXCLUDED,
                    priority=session.priority,
                    content_hash="",
                    total_chars=0,
                    compacted_chars=0,
                    from_turn=0,
                    to_turn=0,
                    reason_code="USER_OPT_OUT",
                    reason_detail=detail,
                )
                items.extend(
                    self.ctx.insert_items(
                        [item], actor=actor, reason_code="USER_OPT_OUT", summary="user opt-out"
                    )
                )
            return {
                "action": "excluded",
                "session_key": key,
                "reason_code": "USER_OPT_OUT",
                "items": items,
            }

    # ---------------- actions ----------------

    def apply_item_action(
        self,
        queue_id: str,
        action: str,
        *,
        reason: str = "",
        actor: str = "portal",
    ) -> DistillQueueItem | None:
        """Apply one maintainer action to one queue item."""
        item = self.ctx.db.get_queue_item(queue_id)
        if item is None:
            return None
        normalized = str(action or "").strip().lower().replace("-", "_")
        if normalized in {"requeue", "retry"}:
            session = self.ctx.db.get_session(item.session_key)
            if session is not None and session.opt_out:
                raise ValueError("session is opted out; clear the opt-out before requeueing")
            return self.ctx.transition(
                item,
                QueueStatus.QUEUED,
                reason_code=reason or "MANUAL_REQUEUE",
                actor=actor,
                summary="manual requeue",
                reset_retry=True,
            )
        if normalized == "exclude":
            code = str(reason or "").strip()
            detail = ""
            if not code or not re.fullmatch(r"[A-Z][A-Z0-9_]+", code):
                detail = code
                code = "MANUAL_EXCLUDE"
            return self.ctx.transition(
                item,
                QueueStatus.EXCLUDED,
                reason_code=code,
                detail=detail or reason,
                actor=actor,
                summary="manual exclude",
            )
        if normalized == "withdraw":
            return self.ctx.transition(
                item,
                QueueStatus.WITHDRAWN,
                reason_code=reason or "USER_WITHDRAW",
                actor=actor,
                summary="manual withdraw",
            )
        if normalized == "opt_out":
            self.on_opt_out(item.session_key, reason=reason, actor=actor)
            return self.ctx.db.get_queue_item(queue_id)
        if normalized == "clear_opt_out":
            self.ctx.db.set_session_opt_out(item.session_key, False, "")
            self.ctx.db.append_audit_event(
                entity_type="session",
                entity_id=item.session_key,
                event_type="opt_out_cleared",
                actor=actor,
                summary="opt-out cleared",
                reason_code="USER_OPT_OUT_CLEARED",
            )
            return self.ctx.db.get_queue_item(queue_id)
        raise ValueError(f"unsupported queue action: {action}")

    # ---------------- read & intent helpers ----------------

    def load_queue_item_text(self, item: DistillQueueItem) -> str:
        """The text of one queue item: its pre-compacted chunk, else the session text.

        The first chunk of an item carries the client's structured brief after the
        dialogue, so the review reads the evidence with the conversation it belongs to.
        """
        payload = item.payload if isinstance(item.payload, dict) else {}
        chunk_text = payload.get("chunk_text")
        if isinstance(chunk_text, str) and chunk_text.strip():
            text = redact_text(chunk_text)
        else:
            session = self.ctx.db.get_session(item.session_key)
            if session is None:
                return ""
            text = self.ctx.session_text(session)
        brief = render_structured_brief(payload.get("structured_brief")) if item.chunk_index <= 1 else ""
        return f"{text}\n\n{brief}" if brief else text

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
        """The MCP declaration surface: ``enqueue`` / ``opt_out`` / ``withdraw`` / ``hand_distilled``."""
        normalized = str(action or "").strip().lower().replace("-", "_")
        key = (session_key or "").strip()
        client_name = (client or "generic").strip() or "generic"
        sid = (session_id or "").strip()
        if key and not sid and ":" in key:
            head, _, tail = key.partition(":")
            client_name, sid = head or client_name, tail
        elif key and not sid:
            sid = key
        resolved_key = key or (f"{client_name}:{sid}" if sid else "")

        if normalized == "hand_distilled":
            if not resolved_key:
                raise ValueError("session_key is required to hand_distilled")
            if governance_only:
                items = self.explicit.on_explicit_enqueue(
                    client=client_name,
                    session_id=sid,
                    title=title,
                    project=project,
                    workspace=workspace,
                    transcript_path=transcript_path,
                    summary=summary,
                    content=content,
                    focus_note=focus_note,
                    channel=IngressChannel.MCP_EXPLICIT,
                    actor=actor,
                    force=True,
                    priority="P0_CORE",
                    distill_mode=DISTILL_MODE_GOVERNANCE_ONLY,
                    hand_distilled_paths=wiki_paths,
                )
                reported = (
                    self.hand_distilled.item_paths(items[0])
                    if items
                    else redact_hand_distilled_paths(wiki_paths)
                )
                return {
                    "status": "queued" if items else "unchanged",
                    "action": "hand_distilled",
                    "session_key": items[0].session_key if items else f"{client_name}:{sid}",
                    "distill_mode": DISTILL_MODE_GOVERNANCE_ONLY,
                    "hand_distilled_paths": reported,
                    "queue_ids": [item.queue_id for item in items],
                    "items": [self.ctx.item_brief(item) for item in items],
                }
            result = self.hand_distilled.on_hand_distilled_skip(
                resolved_key, wiki_paths=wiki_paths, actor=actor
            )
            return {
                "status": "excluded",
                "action": "hand_distilled",
                "session_key": resolved_key,
                "distill_mode": DISTILL_MODE_SKIPPED,
                "reason_code": HAND_DISTILLED_SKIP,
                "hand_distilled_paths": result["hand_distilled_paths"],
                "queue_ids": [item.queue_id for item in result["items"]],
                "items": [self.ctx.item_brief(item) for item in result["items"]],
            }

        if normalized in {"enqueue", "queue", "ingest"}:
            if not sid:
                raise ValueError("session_id or session_key is required to enqueue")
            items = self.explicit.on_explicit_enqueue(
                client=client_name,
                session_id=sid,
                title=title,
                project=project,
                workspace=workspace,
                transcript_path=transcript_path,
                summary=summary,
                content=content,
                focus_note=focus_note,
                channel=IngressChannel.MCP_EXPLICIT,
                actor=actor,
                force=True,
            )
            return {
                "status": "queued" if items else "unchanged",
                "action": "enqueue",
                "session_key": f"{client_name}:{sid}",
                "queue_ids": [item.queue_id for item in items],
                "items": [self.ctx.item_brief(item) for item in items],
            }
        if normalized in {"opt_out", "exclude"}:
            if not resolved_key:
                raise ValueError("session_key is required to opt out")
            result = self.on_opt_out(resolved_key, reason=reason, actor=actor)
            return {
                "status": "excluded",
                "action": "opt_out",
                "session_key": resolved_key,
                "reason_code": "USER_OPT_OUT",
                "queue_ids": [item.queue_id for item in result["items"]],
                "items": [self.ctx.item_brief(item) for item in result["items"]],
            }
        if normalized in {"withdraw", "cancel"}:
            if not resolved_key:
                raise ValueError("session_key is required to withdraw")
            items = self.on_withdraw(
                resolved_key,
                reason_code="USER_WITHDRAW",
                detail=reason,
                actor=actor,
            )
            return {
                "status": "withdrawn",
                "action": "withdraw",
                "session_key": resolved_key,
                "queue_ids": [item.queue_id for item in items],
                "items": [self.ctx.item_brief(item) for item in items],
            }
        raise ValueError(f"unsupported session intent action: {action}")
