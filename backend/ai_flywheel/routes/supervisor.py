"""The supervisor's own API surface: status, one run, start, approve, reject, recover.

Every route here is behind the supervisor credential (``core/supervisor.py`` and
the middleware in ``app.py``). The supervisor holds the maintainer's authority:
with the same token it can also call every ``/api/site/*`` route the console
uses. Its own surface is the one place that speaks its vocabulary: the batches
to review with each write's category and sensitivity, starting a batch (with
the portal's own parameters, auto-approval included), approving any subset of
its planned writes with a recorded reason and evidence, cancelling it, and
running the recovery pass.
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator

from ai_flywheel import __version__
from ai_flywheel.adapters.runners.clients import resolve_runner_mode
from ai_flywheel.core.orchestrator import (
    ApprovalLockBusy,
    BackgroundRunStartError,
    WorkflowLockError,
)
from ai_flywheel.core.supervisor import (
    MAX_REASON_CHARS,
    SUPERVISOR_APPROVE_OPTION,
    SUPERVISOR_AUTHORITY_VERSION,
    SUPERVISOR_SOURCE,
    SUPERVISOR_TRIGGER,
    ApprovalRefusal,
    approval_refusal,
    item_category,
    reason_has_substance,
    review_payload,
    scrub_reason,
)
from ai_flywheel.models import PlannedWrite, RunStatus, WorkflowRunRecord, is_sensitive_write
from ai_flywheel.routes.query_guard import reject_unknown_query_params
from ai_flywheel.runtime import FlywheelRuntime

_logger = logging.getLogger("ai_flywheel.supervisor")

#: How many recent runs the status read looks at. A deployment holds a few runs a day.
#: The answer says when the window could not hold every run (`window.truncated`).
RUN_WINDOW = 500
#: A run that reached one of these is settled: it is reported once, by the cursor.
SETTLED_STATUSES = frozenset(
    {RunStatus.PASS, RunStatus.FAILED, RunStatus.CANCELLED, RunStatus.PARTIAL}
)
#: What a run's nodes and audit events list here. A node's ``payload`` and an event's
#: ``payload`` are left out to keep the answer small: the run dump carries the planned
#: writes with their previews, and the full event rows are one portal call away.
NODE_FIELDS = (
    "node_id",
    "name",
    "actor",
    "status",
    "started_at",
    "finished_at",
    "duration_ms",
    "summary",
    "artifacts",
    "internal_checks",
    "error",
)
EVENT_FIELDS = (
    "seq",
    "event_type",
    "actor",
    "summary",
    "created_at",
    "from_status",
    "to_status",
    "reason_code",
)
#: How long the trail of one run is read, and up to where it is read whole when the
#: page is full. The decision events must not depend on how much else a run logged.
EVENT_PAGE = 50
_EVENT_TRAIL_CAP = 2000
#: The events that say who started, held, released or cancelled a batch.
DECISION_EVENTS = frozenset(
    {
        "run_started",
        "awaiting_approval",
        "auto_approved",
        "auto_approve_vetoed",
        "supervisor_review",
        "supervisor_approval_refused",
        "approved",
        "rejected",
    }
)


#: The phases a batch can be started for. ``auto`` follows the scheduler: daily, and
#: both on the weekly day.
START_PHASES = ("auto", "daily", "weekly", "both")


class SupervisorStartBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    phase: str = "auto"
    session_keys: list[str] | None = None
    queue_ids: list[str] | None = None
    # The portal's own auto-approval parameter, with the same precedence: the safety
    # valve still has the last word, so ``True`` with the valve closed runs ``smart``.
    auto_approve: bool | None = None

    @field_validator("phase")
    @classmethod
    def _known_phase(cls, value: str) -> str:
        # A plain ``str`` with a validator rather than a Literal: every OpenAPI enum
        # must be a backend model enum exported to the console, and no route model
        # declares a phase enum today.
        if value not in START_PHASES:
            raise ValueError(f"phase must be one of {', '.join(START_PHASES)}")
        return value


class SupervisorApproveBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Strict: ``[true, false]`` and ``["0", "1"]`` are not indices. Read leniently they
    # would name writes to approve.
    approved_indices: list[StrictInt] | None = None
    reason: str = Field(min_length=1, max_length=MAX_REASON_CHARS)
    evidence: dict[str, Any]


class SupervisorRejectBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=MAX_REASON_CHARS)


def _parse_timestamp(value: str | None) -> datetime | None:
    """An ISO 8601 timestamp with an offset; ``None`` for an absent or unreadable one."""
    if not value or not value.strip():
        return None
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _cursor(since: str | None) -> datetime | None:
    """The cursor a caller sent, or ``None`` when it sent none.

    Anything other than an empty value must be a timestamp: a cursor that cannot be
    read is refused, never quietly dropped, because without a cursor no ending is
    reported.
    """
    parsed = _parse_timestamp(since)
    if parsed is None and since:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "invalid_cursor",
                "message": "since must be an ISO 8601 timestamp with an offset, as returned in next_cursor.",
            },
        )
    return parsed


def _item_view(write: PlannedWrite, index: int, *, with_preview: bool) -> dict[str, Any]:
    """One planned write as the supervisor sees it.

    Every planned write is the supervisor's to decide, so every preview is handed
    over as the portal hands it over. ``category`` names the kind of write and
    ``sensitive`` is ``models.is_sensitive_write`` — the same flag the approval gate
    and the card act on.
    """
    view: dict[str, Any] = {
        "index": index,
        "target_kind": write.target_kind,
        "action": write.action,
        "relative_path": write.relative_path,
        "title": write.title,
        "summary": write.summary,
        "approval_reason": write.approval_reason,
        "requires_approval": bool(write.requires_approval),
        "sensitive": is_sensitive_write(write),
        "category": item_category(write),
    }
    if with_preview:
        view["content_preview"] = write.content_preview
    return view


def _batch_view(run: WorkflowRunRecord) -> dict[str, Any]:
    """A batch without its previews: enough to decide whether to open it."""
    return {
        "run_id": run.run_id,
        "batch_date": run.batch_date,
        "batch_seq": run.batch_seq,
        "trigger": run.trigger,
        "phase": run.phase,
        "runner_mode": run.runner_mode,
        "approval_mode": run.approval_mode,
        "status": run.status.value,
        "started_at": run.started_at,
        "updated_at": run.updated_at,
        "finished_at": run.finished_at,
        "error": run.error,
        "admitted_session_count": len(run.admitted_sessions),
        "item_count": len(run.planned_writes),
        "sensitive_item_count": sum(1 for write in run.planned_writes if is_sensitive_write(write)),
        "items": [_item_view(write, index, with_preview=False) for index, write in enumerate(run.planned_writes)],
    }


def _approval_source(rt: FlywheelRuntime, run_id: str) -> str:
    """Who released this batch: the source of its one ``approved`` event, or ``auto``."""
    released = [event for event in _decision_events(rt, run_id) if event["event_type"] == "approved"]
    return released[0]["source"] if released else "auto"


def _trail_page(rt: FlywheelRuntime, run_id: str) -> list[dict[str, Any]]:
    """One page of the run's audit trail, newest first, a row longer when there is more."""
    return rt.db.list_audit_events(entity_type="workflow_run", entity_id=run_id, limit=EVENT_PAGE + 1)


def _decision_events(rt: FlywheelRuntime, run_id: str, page: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """The run's decision events, oldest first, however long its trail is.

    One page of the trail is read first (``page`` when the caller already has it).
    Only when that page is full, so a decision may sit further back, is the trail
    read again up to ``_EVENT_TRAIL_CAP``: a batch that logged a hundred routed
    documents still says who approved it.
    """
    rows = _trail_page(rt, run_id) if page is None else page
    if len(rows) > EVENT_PAGE:
        rows = rt.db.list_audit_events(entity_type="workflow_run", entity_id=run_id, limit=_EVENT_TRAIL_CAP)
    return [_event_view(row) for row in reversed(rows) if row.get("event_type") in DECISION_EVENTS]


#: The events that record a release decision, and so name who made it.
_RELEASE_EVENTS = frozenset({"approved", "rejected", "auto_approved"})


def _event_view(row: dict[str, Any]) -> dict[str, Any]:
    """One audit event as the supervisor reads it: the fields above, never the payload."""
    view = {field: row[field] for field in EVENT_FIELDS if field in row}
    if view["event_type"] in _RELEASE_EVENTS:
        payload = row.get("payload")
        source = payload.get("source") if isinstance(payload, dict) else None
        view["source"] = str(source or view.get("actor") or "portal")
    return view


def _settled_view(rt: FlywheelRuntime, run: WorkflowRunRecord) -> dict[str, Any]:
    view = _batch_view(run)
    failed = next((node.node_id for node in run.nodes if node.status.value == "FAILED"), None)
    view.update(
        approval_source=_approval_source(rt, run.run_id),
        failed_node=failed,
        nodes=[{"node_id": node.node_id, "status": node.status.value} for node in run.nodes],
    )
    return view


def _record_refused(rt: FlywheelRuntime, run_id: str, reason_code: str, detail: str) -> None:
    """Why a recorded supervisor approval did not take effect. Never raises."""
    try:
        rt.db.append_audit_event(
            entity_type="workflow_run",
            entity_id=run_id,
            event_type="supervisor_approval_refused",
            actor=SUPERVISOR_SOURCE,
            summary=f"主管批准未生效（{reason_code}）",
            payload={"reason_code": reason_code, "detail": scrub_reason(detail)[:300]},
        )
    except Exception:  # the refusal is already being reported to the caller
        _logger.exception("cannot record the refused supervisor approval for %s", run_id)


def _not_awaiting(run_id: str) -> HTTPException:
    return HTTPException(
        status_code=409,
        detail={
            "code": "run_not_awaiting_approval",
            "message": f"Run {run_id} is no longer awaiting approval.",
        },
    )


def _refusal_detail(refusal: ApprovalRefusal, run: WorkflowRunRecord) -> dict[str, Any]:
    return {**refusal.detail(), "run_id": run.run_id}


def build_supervisor_router(rt: FlywheelRuntime) -> APIRouter:
    router = APIRouter(dependencies=[Depends(reject_unknown_query_params)])

    def _run_or_404(run_id: str) -> WorkflowRunRecord:
        run = rt.db.get_workflow_run(run_id)
        if not run:
            raise HTTPException(
                status_code=404,
                detail={"code": "run_not_found", "message": f"Workflow run not found: {run_id}"},
            )
        return run

    def _awaiting_or_409(run_id: str) -> WorkflowRunRecord:
        run = _run_or_404(run_id)
        if run.status != RunStatus.AWAITING_APPROVAL:
            raise _not_awaiting(run_id)
        return run

    @router.get("/api/supervisor/status")
    def supervisor_status(since: str | None = None) -> dict[str, Any]:
        """What there is to do, and what settled since the last call.

        ``awaiting_approval`` is always the full current list of the runs in the
        window, and ``window.truncated`` says when there were more runs than fit;
        ``settled`` holds the runs that ended after ``since``, so a caller that
        stores ``next_cursor`` sees each ending exactly once.
        """
        cursor = _cursor(since)
        # One row more than the window tells a full window from a complete list.
        listed = rt.db.list_workflow_runs(limit=RUN_WINDOW + 1)
        truncated = len(listed) > RUN_WINDOW
        runs = listed[:RUN_WINDOW]
        lock = rt.db.get_workflow_lock()
        lock_run_id = (lock or {}).get("run_id")
        active = next(
            (run for run in runs if run.run_id == lock_run_id and run.status == RunStatus.RUNNING),
            None,
        )
        awaiting = [run for run in runs if run.status == RunStatus.AWAITING_APPROVAL]
        settled: list[tuple[datetime, WorkflowRunRecord]] = []
        if cursor is not None:
            for run in runs:
                if run.status not in SETTLED_STATUSES:
                    continue
                updated = _parse_timestamp(run.updated_at)
                if updated is not None and updated > cursor:
                    settled.append((updated, run))
        queue = rt.db.summarize_queue(max_sessions_per_run=rt.cfg.workflow.max_sessions_per_run)
        # The next cursor is the newest moment this answer already accounts for, and
        # never earlier than the cursor it was given. "Now" is on the same clock as
        # the runs' timestamps, and it anchors the cursor on a quiet service too. A
        # run that ends later carries a later ``updated_at``, so it is still reported.
        reported = [*awaiting, *(run for _, run in settled)]
        if active is not None:
            reported.append(active)
        stamps = [
            updated
            for updated in (_parse_timestamp(run.updated_at) for run in reported)
            if updated is not None
        ]
        newest = max(
            [*stamps, rt.db.now_datetime(), *([cursor] if cursor is not None else [])],
        )
        # Oldest ending first, so a caller that works through the list follows the day's order.
        settled.sort(key=lambda pair: pair[0])
        return {
            "version": __version__,
            "source": SUPERVISOR_SOURCE,
            "authority_version": SUPERVISOR_AUTHORITY_VERSION,
            "workflow": {
                "enabled": bool(rt.cfg.safety_valves.workflow_enabled),
                "approval_mode": rt.cfg.effective_approval_mode,
                "runner_mode": resolve_runner_mode(rt.cfg),
            },
            "scheduler": {
                "schedule_enabled": bool(rt.cfg.workflow.schedule_enabled),
                "daily_cron": rt.cfg.workflow.daily_cron,
            },
            "lock": lock,
            "window": {"runs": len(runs), "truncated": truncated},
            "active_run": _batch_view(active) if active is not None else None,
            "awaiting_approval": [_batch_view(run) for run in awaiting],
            "settled": [_settled_view(rt, run) for _, run in settled],
            "queue": {
                "queued": int(queue.get("by_status", {}).get("queued") or 0),
                "processing": int(queue.get("by_status", {}).get("processing") or 0),
                "total": int(queue.get("total") or 0),
                "estimated_batches": int(queue.get("estimated_batches") or 0),
            },
            "work_pending": bool(awaiting) or bool(settled),
            "next_cursor": newest.isoformat(),
        }

    @router.get("/api/supervisor/runs/{run_id}")
    def supervisor_get_run(run_id: str) -> dict[str, Any]:
        """One run with every planned write and its preview, and its trail.

        ``events`` is the latest page of the trail and ``events_truncated`` says
        whether there is more; ``decision_events`` is complete whatever the trail's
        length, and names who released the batch.
        """
        run = _run_or_404(run_id)
        dump = run.model_dump(mode="json")
        nodes = [
            {**{field: node[field] for field in NODE_FIELDS if field in node}}
            for node in dump.pop("nodes")
        ]
        page = _trail_page(rt, run_id)
        events = [
            {field: row[field] for field in EVENT_FIELDS if field in row}
            for row in page[:EVENT_PAGE]  # newest first
        ]
        return {
            "run": dump,
            "nodes": nodes,
            "items": [
                _item_view(write, index, with_preview=True)
                for index, write in enumerate(run.planned_writes)
            ],
            "events": events,
            "events_truncated": len(page) > EVENT_PAGE,
            "decision_events": _decision_events(rt, run_id, page),
        }

    @router.post("/api/supervisor/runs")
    def supervisor_start_run(body: SupervisorStartBody) -> dict[str, Any]:
        """Start one batch on a worker thread, recorded with the ``supervisor`` trigger.

        The parameters are the portal's own: ``auto_approve`` is honoured exactly as
        ``POST /api/site/runs`` honours it, including the safety valve that vetoes it.
        """
        try:
            run_id = rt.orchestrator.start_run_async(
                trigger=SUPERVISOR_TRIGGER,
                phase=body.phase,
                session_keys=body.session_keys,
                queue_ids=body.queue_ids,
                auto_approve_override=body.auto_approve,
            )
        except WorkflowLockError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except BackgroundRunStartError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"run": None, "run_id": run_id, "background": True, "status": "RUNNING"}

    @router.post("/api/supervisor/runs/{run_id}/approve")
    def supervisor_approve_run(run_id: str, body: SupervisorApproveBody) -> dict[str, Any]:
        """Approve any subset of a batch's planned writes, and record why first.

        The order is the guarantee: every check, then the review record, then the
        claim, then the worker. A run the supervisor released therefore always has
        its review record ahead of its ``approved`` event, and a review record that
        was not written can never be followed by a write. The claim is the same
        atomic claim the portal and Feishu call, recorded under ``orca-supervisor``.
        """
        run = _awaiting_or_409(run_id)
        refusal = approval_refusal(run, body.approved_indices, body.reason, body.evidence)
        if refusal is not None:
            raise HTTPException(status_code=refusal.status_code, detail=_refusal_detail(refusal, run))
        payload = review_payload(run, body.approved_indices, body.reason, body.evidence)
        try:
            rt.db.append_audit_event(
                entity_type="workflow_run",
                entity_id=run_id,
                event_type="supervisor_review",
                actor=SUPERVISOR_SOURCE,
                summary=f"主管审查通过：批准 {len(payload['approved_indices'])} 项，权限版本 {SUPERVISOR_AUTHORITY_VERSION}",
                payload=payload,
            )
        except Exception as exc:
            # Nothing has been claimed: the run is exactly as it was.
            _logger.exception("cannot record the supervisor review for %s", run_id)
            raise HTTPException(
                status_code=500,
                detail={
                    "code": "supervisor_review_not_recorded",
                    "message": "The review record could not be written, so nothing was approved.",
                },
            ) from exc
        try:
            claimed = rt.orchestrator.approve_and_resume_async(
                run_id,
                approved_indices=body.approved_indices,
                source=SUPERVISOR_SOURCE,
                selected_option=SUPERVISOR_APPROVE_OPTION,
            )
        except ApprovalLockBusy as exc:
            _record_refused(rt, run_id, "lock_busy", str(exc))
            raise HTTPException(
                status_code=409,
                detail={"code": "supervisor_approval_lock_busy", "message": str(exc)},
            ) from exc
        except (KeyError, ValueError) as exc:
            _record_refused(rt, run_id, "not_awaiting", str(exc))
            raise _not_awaiting(run_id) from exc
        except BackgroundRunStartError as exc:
            # The claim went through and the orchestrator closed the run as FAILED.
            _record_refused(rt, run_id, "resume_not_started", str(exc))
            raise HTTPException(
                status_code=500,
                detail={"code": "supervisor_approval_not_started", "message": str(exc)},
            ) from exc
        return {"run": claimed.model_dump(mode="json"), "background": True}

    @router.post("/api/supervisor/runs/{run_id}/reject")
    def supervisor_reject_run(run_id: str, body: SupervisorRejectBody) -> dict[str, Any]:
        """Cancel this batch's writes; nothing is written and the sessions return to pending.

        The run is found and checked before the reason is, in the same order as an
        approval, so a missing or settled batch is reported as that and not as a bad
        request body.
        """
        run = _awaiting_or_409(run_id)
        if not reason_has_substance(body.reason):
            raise HTTPException(
                status_code=400,
                detail={"code": "reason_required", "message": "A supervisor rejection states its reason."},
            )
        try:
            run = rt.orchestrator.reject_run(
                run_id, reason=scrub_reason(body.reason), source=SUPERVISOR_SOURCE
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise _not_awaiting(run_id) from exc
        return {"run": run.model_dump(mode="json")}

    @router.post("/api/supervisor/recover")
    def supervisor_recover() -> dict[str, Any]:
        """Close out runs whose executor is gone, through the portal's own entry point."""
        res = rt.automation.run_recovery_now()
        return {
            "reaped_count": res["reaped_count"],
            "reaped_run_ids": res["reaped_run_ids"],
            "checked_at": res["checked_at"],
        }

    return router
