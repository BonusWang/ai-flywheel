from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from mcp.server.mcpserver import MCPServer

from ai_flywheel import __version__
from ai_flywheel.core.receipts import OutcomeGateError
from ai_flywheel.models import (
    CheckResult,
    IngressChannel,
    OutcomeCheck,
    OutcomeOrigin,
    OutcomeStatus,
    PreflightRequest,
    RecordOutcomeRequest,
    RegisterSessionRequest,
    ReportSignalRequest,
    SignalKind,
    SubEvidenceItem,
    UserConfirmationStatus,
)

if TYPE_CHECKING:
    from ai_flywheel.runtime import FlywheelRuntime


def build_mcp_server(runtime: FlywheelRuntime) -> MCPServer:
    """Create the official MCP Server exposing 7 core tools + 4 read-only resources."""
    mcp = MCPServer(
        name="ai-flywheel",
        title="AI Collaboration Flywheel",
        version=__version__,
        instructions=(
            "Evidence-driven AI collaboration flywheel. "
            "Call flywheel_preflight_activate before non-trivial tasks to receive anti-laziness "
            "policies, collaboration preferences, and matched precedent rules; "
            "call flywheel_register_session to register or refresh session metadata in sessions; "
            "call flywheel_ingest_session or flywheel_session_intent(action='enqueue') to enqueue "
            "sessions into distill_queue for background P00-P07 review; call flywheel_session_intent "
            "to declare enqueue / hand_distilled / opt_out / withdraw for the current session; "
            "call flywheel_record_outcome with real evidence on major deliveries."
        ),
    )

    @mcp.tool()
    def flywheel_register_session(
        client: str,
        session_id: str,
        title: str = "",
        project: str = "generic",
        workspace: str = "",
        transcript_path: str | None = None,
        summary: str | None = None,
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        """Register or refresh session metadata in ``sessions`` (with optional local transcript path or summary).

        This updates the session profile only; it does not enqueue directly into
        ``distill_queue`` (except manual portal submissions). Call ``flywheel_ingest_session``
        or ``flywheel_session_intent(action="enqueue")`` to enqueue into ``distill_queue`` immediately.
        """
        rec = runtime.register_session(
            RegisterSessionRequest(
                client=client,
                session_id=session_id,
                title=title,
                project=project,
                workspace=workspace,
                transcript_path=transcript_path,
                summary=summary,
                tags=tags or [],
            )
        )
        return {
            "status": "registered",
            "session_key": rec.session_key,
            "priority": rec.priority,
            "queue_status": rec.status.value,
        }

    @mcp.tool()
    def flywheel_ingest_session(
        client: str,
        session_id: str,
        title: str,
        summary: str,
        content: str = "",
        project: str = "generic",
        tags: list[str] | None = None,
        structured_brief: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Push session summary or conversation digest directly (ideal for MCP-only clients like Claude Desktop).

        ``structured_brief`` (optional) is the client's own structured evidence for the
        review, e.g. ``{"facts": [...], "decisions": [...], "domain_entities": [...],
        "incidents": [...]}``. It is kept with the queued item and shown to the review
        after the dialogue, so the verified conclusions survive a long transcript. Every
        string is redacted before it is stored.
        """
        rec = runtime.register_session(
            RegisterSessionRequest(
                client=client,
                session_id=session_id,
                title=title,
                project=project,
                summary=summary,
                content=content or summary,
                tags=tags or [],
            )
        )
        items = runtime.queue.on_explicit_enqueue(
            rec,
            channel=IngressChannel.MCP_EXPLICIT,
            actor="mcp",
            focus_note=title,
            structured_brief=structured_brief,
        )
        return {
            "status": "ingested",
            "session_key": rec.session_key,
            "priority": rec.priority,
            "queue_status": rec.status.value,
            "queue_ids": [item.queue_id for item in items],
            "queue_items": len(items),
            "has_structured_brief": bool(structured_brief) and bool(items),
        }

    @mcp.tool()
    def flywheel_session_intent(
        action: str,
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
        wiki_paths: list[str] | None = None,
        governance_only: bool = True,
    ) -> dict[str, Any]:
        """Declare an explicit queue intent for the current session.

        Actions:
        - ``enqueue``: queue this session now at high priority (bypasses the noise filter).
        - ``hand_distilled``: you have just written this session's knowledge into the Wiki
          by hand. Pass the written documents as ``wiki_paths``. With ``governance_only``
          (the default) the session is queued for governance only — rules, mistakes and
          dissents, never a second knowledge document; with ``governance_only=false`` it is
          taken out of distillation entirely. Either declaration also covers later
          revisions of the session, until an explicit ``enqueue`` resets it.
        - ``opt_out``: this session is never distilled (persistent; clears the queue).
        - ``withdraw``: pull back still-queued items (the conversation continues).

        Pass the ``session=<client>:<session_id>`` value injected by the
        UserPromptSubmit hook as ``session_key`` so the declaration lands on the
        same session the hooks are tracking. To enqueue with structured client
        evidence (``structured_brief``), use ``flywheel_ingest_session`` instead;
        to register or refresh metadata in ``sessions`` without enqueueing, use
        ``flywheel_register_session``.
        """
        return runtime.queue.handle_session_intent(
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
            actor="mcp",
            wiki_paths=wiki_paths,
            governance_only=governance_only,
        )

    @mcp.tool()
    def flywheel_preflight_activate(
        task: str,
        project: str = "generic",
        client: str = "generic",
        session_id: str = "",
        turn_id: str = "",
        mode: str | None = None,
    ) -> dict[str, Any]:
        """Activate flywheel methodology policies (anti-laziness + preferences), matched rules, and immutable receipt ID."""
        resp = runtime.activation.preflight_activate(
            PreflightRequest(
                task=task,
                project=project,
                client=client,
                session_id=session_id,
                turn_id=turn_id,
                mode=mode,
            )
        )
        return resp.model_dump(mode="json")

    @mcp.tool()
    def flywheel_report_signal(
        kind: str,
        summary: str,
        client: str = "generic",
        session_id: str = "",
        session_key: str = "",
        turn_id: str = "",
        severity: str = "warning",
        tool_name: str | None = None,
        rule_id: str | None = None,
    ) -> dict[str, Any]:
        """Report an execution anomaly (retry_loop, high_risk_tool, missing_evidence, rule_recurrence, blocker, custom)."""
        try:
            signal_kind = SignalKind(kind)
        except ValueError:
            signal_kind = SignalKind.CUSTOM
        item, created = runtime.receipts.report_signal(
            ReportSignalRequest(
                session_key=session_key,
                client=client,
                session_id=session_id,
                turn_id=turn_id,
                kind=signal_kind,
                severity=severity,
                summary=summary,
                tool_name=tool_name,
                rule_id=rule_id,
            )
        )
        return {
            "status": "enqueued" if created else "deduplicated",
            "retro_id": item.retro_id,
            "kind": item.kind.value,
            "rule_id": item.rule_id,
        }

    @mcp.tool()
    def flywheel_record_outcome(
        status: OutcomeStatus,
        summary: str,
        checks: list[OutcomeCheck],
        applied_rule_ids: list[str] | None = None,
        client: str = "generic",
        session_id: str = "",
        session_key: str = "",
        turn_id: str = "",
        preflight_receipt_id: str | None = None,
        origin: OutcomeOrigin = OutcomeOrigin.NATURAL,
        artifacts: list[str] | None = None,
        used_knowledge_paths: list[str] | None = None,
        used_skills: list[str] | None = None,
        rule_attributions: list[dict[str, str]] | None = None,
        delivery_id: str = "",
        delivery_version: str = "",
        preflight_receipt_ids: list[str] | None = None,
        sub_evidence: list[SubEvidenceItem] | None = None,
        open_items: list[str] | None = None,
        user_confirmation_status: UserConfirmationStatus = UserConfirmationStatus.UNKNOWN,
    ) -> dict[str, Any]:
        """Submit structured task verification outcome with submission-time hard gate checks.

        Rules:
        - status must be one of: success | partial | failed | unverified.
        - Every item in checks requires: name, result (pass|fail|unknown|skipped), kind (real|test|static|unknown),
          and non-empty evidence list whenever kind=='real' and result=='pass'.
        - status=='success' requires all required checks to have result=='pass'.
        - Every rule_id in applied_rule_ids must match one check with the same rule_id, result in {pass, fail}, and non-empty evidence. Pass [] if no rule was exercised.
        - used_knowledge_paths lists adopted Wiki cards. Link each to the verifying check via
          checks[].knowledge_paths. Only evidenced natural real passes renew the linked cards.
        - For deliveries attach checks[].experience with root_cause_key, scope, history_ref,
          path and observed stages only. Cite direct evidence in that check. Use real fail for
          an observed recurrence, real pass for a verified action, omit unknown stages.
        - used_skills lists local Skills actually invoked during this task; stored with the outcome for traceability only.
        - rule_attributions optionally records how matched rules changed concrete task decisions.
        - Optional delivery evidence (opt-in; pass delivery_id together with delivery_version):
          delivery_version is the idempotency boundary for that delivery_id; replaying the same
          version returns the original outcome without counting again, while a conflicting
          payload is rejected. preflight_receipt_ids are bound to the normalized main-task
          session; sub_evidence carries child-task checks; open_items block overall success;
          user_confirmation_status records whether the user confirmed the delivery.
          overall_accepted is overall acceptance, while each check keeps its own pass/fail.
        """
        try:
            rec = runtime.receipts.record_outcome(
                RecordOutcomeRequest(
                    session_key=session_key,
                    client=client,
                    session_id=session_id,
                    turn_id=turn_id,
                    preflight_receipt_id=preflight_receipt_id,
                    origin=origin,
                    status=status,
                    summary=summary,
                    checks=checks,
                    applied_rule_ids=applied_rule_ids or [],
                    used_skills=used_skills or [],
                    artifacts=artifacts or [],
                    used_knowledge_paths=used_knowledge_paths or [],
                    rule_attributions=rule_attributions or [],
                    delivery_id=delivery_id,
                    delivery_version=delivery_version,
                    preflight_receipt_ids=preflight_receipt_ids or [],
                    sub_evidence=sub_evidence or [],
                    open_items=open_items or [],
                    user_confirmation_status=user_confirmation_status,
                )
            )
            return {
                "status": "duplicate" if rec.duplicate else "recorded",
                "outcome_id": rec.outcome_id,
                "receipt_hash": rec.receipt_hash,
                "revalidation_effects": rec.revalidation_effects,
                "delivery_id": rec.delivery_id,
                "delivery_version": rec.delivery_version,
                "overall_accepted": rec.overall_accepted,
                "first_acceptance": rec.first_acceptance,
                "duplicate": rec.duplicate,
                "passed_checks": [c.name for c in rec.checks if c.result == CheckResult.PASS],
                "open_items": rec.open_items,
                "user_confirmation_status": rec.user_confirmation_status.value,
            }
        except (OutcomeGateError, ValueError) as exc:
            return {
                "status": "rejected",
                "error": str(exc),
                "message": "Invalid outcome, source, or evidence; no completion was recorded.",
            }

    @mcp.tool()
    def flywheel_status() -> dict[str, Any]:
        """Inspect current flywheel metrics, active rule distribution, open retro count, and latest P00-P07 run."""
        return runtime.publication.get_overview()

    @mcp.resource("flywheel://policies/active")
    def resource_active_policies() -> str:
        """Configuration view of the loaded policies, each with the runtime modules that read it.

        `_runtime_consumers` names what actually reads a policy; an empty list means the file
        is loaded as configuration but drives no runtime behaviour.
        """
        policies = {
            pid: {**doc, "_runtime_consumers": runtime.policies.runtime_consumers(pid)}
            for pid, doc in runtime.policies.list_policies().items()
        }
        return json.dumps(policies, ensure_ascii=False, indent=2)

    @mcp.resource("flywheel://rules/active")
    def resource_active_rules() -> str:
        """Currently active precedent rules (unverified_active and verified_active)."""
        rules = [
            r.model_dump(mode="json")
            for r in runtime.db.list_rules()
            if r.status.value in {"unverified_active", "verified_active"}
        ]
        return json.dumps(rules, ensure_ascii=False, indent=2)

    @mcp.resource("flywheel://runs/latest")
    def resource_latest_run() -> str:
        """Latest P00-P07 autonomous workflow run report."""
        runs = runtime.db.list_workflow_runs(limit=1)
        data = runs[0].model_dump(mode="json") if runs else None
        return json.dumps(data, ensure_ascii=False, indent=2)

    @mcp.resource("flywheel://core-card")
    def resource_core_card() -> str:
        """Derived <=200-line FLYWHEEL-CORE.md cross-agent index card (rules, mistake pool, skills, freshness warnings)."""
        # A read, not a rebuild: every mutation path refreshes the card, and a
        # plain read must not write to the data directory.
        info = runtime.read_core_card()
        return str(info["content"])

    return mcp
