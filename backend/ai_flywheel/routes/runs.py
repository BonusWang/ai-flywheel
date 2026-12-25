"""Sessions, distill queue control plane, and thin HTTP transport for P00–P07 runs."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict

from ai_flywheel.core.orchestrator import (
    ApprovalLockBusy,
    BackgroundRunStartError,
    WorkflowLockError,
)
from ai_flywheel.models import DistillQueueItem, RegisterSessionRequest
from ai_flywheel.routes.query_guard import reject_unknown_query_params
from ai_flywheel.runtime import FlywheelRuntime


class _PortalBody(BaseModel):
    """A portal-only request body: an unknown key is a 422, never silently dropped."""

    model_config = ConfigDict(extra="forbid")


class RunTriggerBody(_PortalBody):
    phase: str = "daily"
    session_keys: list[str] | None = None
    queue_ids: list[str] | None = None
    auto_approve: bool | None = None


class ApprovalBody(_PortalBody):
    approved_indices: list[int] | None = None


class RejectBody(_PortalBody):
    reason: str = "用户在可视化画布中取消放行"


class QueueActionBody(_PortalBody):
    action: str
    reason: str = ""


class QueueBulkActionBody(_PortalBody):
    queue_ids: list[str]
    action: str
    reason: str = ""


class QueueReTriageBody(_PortalBody):
    dry_run: bool = True


#: The maintainer interventions the queue control plane accepts.
QUEUE_ITEM_ACTIONS = ("requeue", "exclude", "withdraw", "opt_out", "clear_opt_out")

#: The free-text fields a queue keyword search looks at.
QUEUE_SEARCH_FIELDS = (
    "title",
    "session_key",
    "project",
    "workspace",
    "exclude_reason_detail",
    "focus_note",
    "run_id",
)


def _normalize_queue_action(action: str) -> str:
    return str(action or "").strip().lower().replace("-", "_")


def _queue_item_matches(item: DistillQueueItem, needle: str) -> bool:
    haystack = " ".join(
        str(getattr(item, field) or "") for field in QUEUE_SEARCH_FIELDS
    ).lower()
    return needle in haystack


def build_runs_router(rt: FlywheelRuntime) -> APIRouter:
    router = APIRouter(dependencies=[Depends(reject_unknown_query_params)])

    def _queue_summary() -> dict[str, Any]:
        return rt.db.summarize_queue(
            max_sessions_per_run=rt.cfg.workflow.max_sessions_per_run
        )

    # ---- Sessions ----
    @router.get("/api/site/sessions")
    def site_list_sessions(status: str | None = None) -> dict[str, Any]:
        return {"sessions": [s.model_dump(mode="json") for s in rt.db.list_sessions(status=status, limit=100)]}

    @router.post("/api/site/sessions")
    def site_register_session(req: RegisterSessionRequest) -> dict[str, Any]:
        rec = rt.register_session(req)
        return {"session": rec.model_dump(mode="json")}

    # ---- Distill queue inventory & control plane ----
    @router.get("/api/site/queue")
    def site_list_queue(
        status: str | None = None,
        client: str | None = None,
        ingress_channel: str | None = None,
        project: str | None = None,
        q: str | None = None,
        limit: int = 200,
        offset: int = 0,
    ) -> dict[str, Any]:
        safe_limit = max(1, min(int(limit), 500))
        safe_offset = max(0, int(offset))
        needle = (q or "").strip().lower()
        if needle:
            # The keyword filter spans several free-text columns: filtering a page
            # in SQL would count only that page, so the full candidate set is read
            # here and the count is exact.
            candidates = rt.db.list_queue_items(
                status=status,
                client=client,
                ingress_channel=ingress_channel,
                project=project,
                limit=5000,
            )
            matched = [item for item in candidates if _queue_item_matches(item, needle)]
            total = len(matched)
            page = matched[safe_offset : safe_offset + safe_limit]
        else:
            total = rt.db.count_queue_items(
                status=status,
                client=client,
                ingress_channel=ingress_channel,
                project=project,
            )
            page = rt.db.list_queue_items(
                status=status,
                client=client,
                ingress_channel=ingress_channel,
                project=project,
                limit=safe_limit,
                offset=safe_offset,
            )
        return {
            "summary": _queue_summary(),
            "items": [item.model_dump(mode="json") for item in page],
            "total": total,
        }

    @router.get("/api/site/queue/{queue_id}/events")
    def site_queue_events(queue_id: str) -> dict[str, Any]:
        return {
            "events": rt.db.list_audit_events(
                entity_type="queue_item", entity_id=queue_id, limit=50
            )
        }

    @router.post("/api/site/queue/sync")
    def site_queue_sync(include_legacy: bool = False) -> dict[str, Any]:
        report = rt.queue.reconcile_codex_archives()
        bridged = (
            rt.queue.bridge_pending_sessions_to_queue()
            if include_legacy
            else 0
        )
        return {"sync": report, "bridged": bridged, "summary": _queue_summary()}

    @router.post("/api/site/queue/re-triage")
    def site_queue_re_triage(body: QueueReTriageBody) -> dict[str, Any]:
        result = rt.queue.re_triage_queue(dry_run=body.dry_run, actor="portal")
        return {**result, "summary": _queue_summary()}

    @router.post("/api/site/queue/bulk-action")
    def site_queue_bulk_action(body: QueueBulkActionBody) -> dict[str, Any]:
        action = _normalize_queue_action(body.action)
        if action not in QUEUE_ITEM_ACTIONS:
            raise HTTPException(
                status_code=400, detail=f"Unsupported queue action: {body.action}"
            )
        updated = 0
        for queue_id in dict.fromkeys(str(q) for q in body.queue_ids if str(q).strip()):
            try:
                item = rt.queue.apply_item_action(
                    queue_id, action, reason=body.reason, actor="portal"
                )
            except ValueError:
                # An opted-out session cannot be requeued: it is skipped, the
                # remaining ids still apply.
                continue
            if item is not None:
                updated += 1
        return {"updated": updated, "summary": _queue_summary()}

    @router.post("/api/site/queue/{queue_id}/action")
    def site_queue_action(queue_id: str, body: QueueActionBody) -> dict[str, Any]:
        action = _normalize_queue_action(body.action)
        if action not in QUEUE_ITEM_ACTIONS:
            raise HTTPException(
                status_code=400, detail=f"Unsupported queue action: {body.action}"
            )
        try:
            item = rt.queue.apply_item_action(
                queue_id, action, reason=body.reason, actor="portal"
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if item is None:
            raise HTTPException(status_code=404, detail="Queue item not found")
        return {"item": item.model_dump(mode="json"), "summary": _queue_summary()}

    # ---- P00-P07 Workflow Runs ----
    @router.get("/api/site/runs")
    def site_list_runs(limit: int = 200) -> dict[str, Any]:
        safe_limit = max(1, min(int(limit), 500))
        runs = rt.db.list_workflow_runs(limit=safe_limit)
        return {
            "runs": [r.model_dump(mode="json") for r in runs],
            "total": rt.db.count_workflow_runs(),
            "lock": rt.db.get_workflow_lock(),
        }

    @router.get("/api/site/runs/{run_id}")
    def site_get_run(run_id: str) -> dict[str, Any]:
        run = rt.db.get_workflow_run(run_id)
        if not run:
            raise HTTPException(status_code=404, detail="Run not found")
        return {
            "run": run.model_dump(mode="json"),
            "events": rt.db.list_audit_events(entity_type="workflow_run", entity_id=run_id, limit=50),
        }

    @router.get("/api/site/runs/{run_id}/events")
    def site_run_events(run_id: str) -> dict[str, Any]:
        return {"events": rt.db.list_audit_events(entity_type="workflow_run", entity_id=run_id, limit=50)}

    @router.post("/api/site/runs")
    def site_start_run(body: RunTriggerBody, background: bool = False) -> dict[str, Any]:
        try:
            if background:
                run_id = rt.orchestrator.start_run_async(
                    trigger="api",
                    phase=body.phase,
                    session_keys=body.session_keys,
                    queue_ids=body.queue_ids,
                    auto_approve_override=body.auto_approve,
                )
                return {"run": None, "run_id": run_id, "background": True, "status": "RUNNING"}
            run = rt.orchestrator.start_run(
                trigger="api",
                phase=body.phase,
                session_keys=body.session_keys,
                queue_ids=body.queue_ids,
                auto_approve_override=body.auto_approve,
            )
            return {"run": run.model_dump(mode="json")}
        except WorkflowLockError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except BackgroundRunStartError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/site/runs/{run_id}/approve")
    def site_approve_run(run_id: str, body: ApprovalBody, background: bool = False) -> dict[str, Any]:
        try:
            if background:
                run = rt.orchestrator.approve_and_resume_async(
                    run_id, approved_indices=body.approved_indices
                )
                return {"run": run.model_dump(mode="json"), "background": True}
            run = rt.orchestrator.approve_and_resume(run_id, approved_indices=body.approved_indices)
            return {"run": run.model_dump(mode="json")}
        except ApprovalLockBusy as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except BackgroundRunStartError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @router.post("/api/site/runs/{run_id}/reject")
    def site_reject_run(run_id: str, body: RejectBody) -> dict[str, Any]:
        try:
            run = rt.orchestrator.reject_run(run_id, reason=body.reason)
            return {"run": run.model_dump(mode="json")}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    return router
