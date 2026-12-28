from __future__ import annotations

import copy
import hashlib
from pathlib import Path
from typing import Any

from ai_flywheel.adapters.delivery import DeliveryAdapter
from ai_flywheel.adapters.knowledge import KnowledgeSinkAdapter
from ai_flywheel.adapters.sessions import SessionAdapter
from ai_flywheel.adapters.skills import SkillWriterAdapter
from ai_flywheel.config import FlywheelConfig, deep_merge, load_config, save_config
from ai_flywheel.core.activation import ActivationEngine
from ai_flywheel.core.approval_channel import ApprovalChannel
from ai_flywheel.core.automation import AutomationManager, validate_cron
from ai_flywheel.core.core_card import read_core_card, rebuild_core_card
from ai_flywheel.core.governance import GovernanceService
from ai_flywheel.core.hooks import ThinHookProcessor
from ai_flywheel.core.orchestrator import EventBroker, WorkflowOrchestrator
from ai_flywheel.core.policies import PolicyEngine
from ai_flywheel.core.publication import PublicationLayer
from ai_flywheel.core.queue_service import DistillQueueService
from ai_flywheel.core.receipts import ReceiptService
from ai_flywheel.core.triage import triage_session
from ai_flywheel.models import (
    IngressChannel,
    RegisterSessionRequest,
    RetroStatus,
    SessionRecord,
    SessionStatus,
)
from ai_flywheel.storage.clock import SystemClock
from ai_flywheel.storage.db import FlywheelDB
from ai_flywheel.storage.fs_store import ImmutableFileStore
from ai_flywheel.storage.seed import seed_demo_data


class FlywheelRuntime:
    """Single dependency container wiring all decoupled engines, adapters, and domain services."""

    def __init__(self, cfg: FlywheelConfig, *, skip_fts_sync: bool = False, clock: SystemClock | None = None, process_role: str = "cli") -> None:
        self.cfg = cfg
        self.clock = clock or SystemClock()
        self.process_role = process_role
        self.db = FlywheelDB(cfg.db_path, clock=self.clock)
        self.fs_store = ImmutableFileStore(cfg.receipts_dir)
        self.policies = PolicyEngine(cfg, self.db)
        self.activation = ActivationEngine(cfg, self.db, self.fs_store, self.policies)
        self.receipts = ReceiptService(
            self.db, self.fs_store, self.policies, self.activation, cfg=cfg
        )
        self.sessions = SessionAdapter(cfg, self.db, triage_fn=triage_session)
        self.knowledge = KnowledgeSinkAdapter(cfg, self.db)
        self.governance = GovernanceService(
            cfg,
            self.db,
            self.policies,
            self.activation,
            self.knowledge,
            on_state_change=lambda: self.refresh_core_card(),
        )
        self.delivery = DeliveryAdapter(cfg)
        self.skill_writer = SkillWriterAdapter(cfg)
        self.broker = EventBroker()
        # The one state machine every queue ingress (archive sync, hooks, MCP,
        # manual portal) goes through. It publishes `queue_updated` on the same
        # broker the portal's SSE stream subscribes to.
        self.queue = DistillQueueService(cfg, self.db, self.sessions, broker=self.broker)
        self.orchestrator = WorkflowOrchestrator(
            cfg=cfg,
            db=self.db,
            fs_store=self.fs_store,
            policies=self.policies,
            activation=self.activation,
            sessions=self.sessions,
            knowledge=self.knowledge,
            delivery=self.delivery,
            broker=self.broker,
            skill_writer=self.skill_writer,
            queue=self.queue,
        )
        self.hooks = ThinHookProcessor(self)
        self.publication = PublicationLayer(cfg, self.db, self.policies, self.activation)
        self.outbox = None
        self.lark_runner = None
        self.feishu_listener = None
        self.feishu_check = None
        self.feishu_channel: ApprovalChannel | None = None
        self._build_feishu()
        self.automation = AutomationManager(
            cfg=cfg,
            db=self.db,
            orchestrator=self.orchestrator,
            broker=self.broker,
            process_role=self.process_role,
            feishu_provider=self._feishu_daemon_status,
            # The scheduler reads the same clock as the store: a test that injects
            # one sees one "today" on both sides (production uses the system clock).
            clock=self.clock.now,
        )
        # An outcome or a signal changes rules, dissents and freshness: the
        # derived core card is a projection of those, so it is refreshed with them.
        self.receipts.set_state_change_hook(self.refresh_core_card)

        if not skip_fts_sync:
            self.knowledge.sync_fts_index()
            probed_skills = self.activation.probe_local_skills()
            for sk in probed_skills:
                self.db.upsert_skill_asset(
                    skill_name=sk["name"],
                    source_dir=str(Path(sk["path"]).parent.parent),
                    description=sk.get("description", ""),
                    origin="manual",
                )
            readable_dirs = [
                str(self.cfg.resolve_path(raw_dir))
                for raw_dir in self.cfg.capabilities.skills_dirs
                if self.cfg.resolve_path(raw_dir).is_dir()
            ]
            if probed_skills and readable_dirs:
                self.db.reconcile_missing_local_skills(
                    {sk["name"] for sk in probed_skills},
                    readable_dirs,
                )
            self.refresh_core_card()

    def _build_feishu(self) -> None:
        fcfg = self.cfg.delivery.feishu_cli
        if not (fcfg.enabled and fcfg.identity == "bot" and fcfg.user_id):
            return
        from ai_flywheel.plugins.feishu.channel import FeishuChannel
        from ai_flywheel.plugins.feishu.check import FeishuCheckService
        from ai_flywheel.plugins.feishu.lark_cli import LarkCliRunner
        from ai_flywheel.plugins.feishu.listen import FeishuClickListener
        from ai_flywheel.storage.outbox import OutboxDB

        runner = LarkCliRunner(fcfg.command, fcfg.command_args, identity=fcfg.identity)
        # One resolved invocation for the whole process: the delivery adapter and
        # the Feishu channel must not each freeze their own copy of the exe.
        self.lark_runner = runner
        self.delivery.set_lark_runner(runner)
        self.outbox = OutboxDB(self.db)
        # The click consumer only runs while interactive mode is on: the app's
        # card.action.trigger subscription is single-consumer, so an idle listener
        # in a non-interactive serve would block whoever needs it.
        listener = FeishuClickListener(
            runner,
            on_click=lambda ev: self._route_feishu_click(ev),
            should_run=lambda: bool(self.cfg.delivery.feishu_cli.enabled and self.cfg.delivery.feishu_cli.interactive),
            audit=self._listener_audit,
        )
        check = FeishuCheckService(self.cfg, runner, lambda: listener.state, db=self.db)
        channel = FeishuChannel(
            self.cfg, self.db, self.outbox, runner,
            listener=listener, check=check,
            approve_fn=self.orchestrator.approve_and_resume,
            reject_fn=self.orchestrator.reject_run,
            process_role=self.process_role,
        )
        self.feishu_listener, self.feishu_check, self.feishu_channel = listener, check, channel
        self.orchestrator.feishu_channel = channel

    def _route_feishu_click(self, event) -> None:
        if self.feishu_channel is not None:
            self.feishu_channel.handle_click(event)

    def start_feishu(self) -> None:
        if self.feishu_channel is None:
            return
        if self.feishu_check is not None:
            try:
                self.feishu_check.startup_cleanup()
            except Exception:
                import logging

                logging.getLogger("ai_flywheel.feishu_check").exception("startup cleanup failed")
        if self.feishu_listener is not None:
            # Startup audit: which lark-cli was resolved (path, version, file hash).
            # The channel contract is transport-neutral, so the audit reads the
            # runtime's own runner instead of a Feishu-specific channel attribute.
            lark = self.lark_runner
            if lark is not None:
                try:
                    version = lark.version()
                except Exception:
                    version = "unknown"
                digest = ""
                try:
                    digest = hashlib.sha256(Path(lark.target_path).read_bytes()).hexdigest()
                except OSError:
                    pass
                self._listener_audit(
                    "listener_started",
                    f"点击监听器启动：exe={lark.target_path} version={version} sha256={digest}",
                    {"exe": lark.target_path, "version": version, "sha256": digest, "kind": lark.kind},
                )
            self.feishu_listener.start()
        self.feishu_channel.start()

    def _listener_audit(self, kind: str, detail: str, payload: dict | None = None) -> None:
        try:
            self.db.append_audit_event(
                entity_type="decision_card",
                entity_id="feishu_listener",
                event_type=kind,
                actor="feishu_listener",
                summary=detail[:300],
                payload=payload or {"detail": detail[:300]},
            )
        except Exception:
            pass

    def stop_feishu(self) -> None:
        if self.feishu_channel is not None:
            self.feishu_channel.stop()
        if self.feishu_listener is not None:
            self.feishu_listener.stop()

    def _sync_feishu_from_config(self) -> None:
        """Hot-initialize or wake the Feishu interactive layer after a config save."""
        fcfg = self.cfg.delivery.feishu_cli
        if self.feishu_channel is None:
            if fcfg.enabled and fcfg.identity == "bot" and fcfg.user_id:
                try:
                    self._build_feishu()
                    if self.feishu_channel is not None and self.process_role == "serve":
                        self.start_feishu()
                except Exception:
                    import logging

                    logging.getLogger("ai_flywheel.runtime").warning(
                        "Failed to hot-initialize Feishu interactive layer after config update",
                        exc_info=True,
                    )
            return
        if self.feishu_listener is not None:
            self.feishu_listener.wake()

    def _feishu_daemon_status(self) -> dict[str, Any]:
        fcfg = self.cfg.delivery.feishu_cli
        if not fcfg.enabled:
            return {
                "enabled": False,
                "interactive": False,
                "availability": "disabled",
                "listener_state": "stopped",
                "check_valid": False,
            }
        listener_state = (
            self.feishu_listener.state.get("state", "stopped")
            if self.feishu_listener is not None
            else "stopped"
        )
        availability = (
            self.feishu_channel.availability()
            if self.feishu_channel is not None
            else "down:unconfigured"
        )
        check_valid = bool(
            self.feishu_check is not None and self.feishu_check.status().get("valid")
        )
        return {
            "enabled": True,
            "interactive": bool(fcfg.interactive),
            "availability": availability,
            "listener_state": listener_state,
            "check_valid": check_valid,
        }

    def refresh_core_card(self) -> dict[str, Any]:
        return rebuild_core_card(self.cfg, self.db)

    def read_core_card(self) -> dict[str, Any]:
        """The derived core card as it stands, without rewriting it on disk."""
        return read_core_card(self.cfg, self.db)

    @classmethod
    def create(
        cls,
        config_path: str | Path | None = None,
        base_dir: str | Path | None = None,
        auto_seed: bool = False,
        skip_fts_sync: bool = False,
        process_role: str = "cli",
    ) -> FlywheelRuntime:
        cfg = load_config(config_path=config_path, base_dir=base_dir)
        rt = cls(cfg, skip_fts_sync=skip_fts_sync, process_role=process_role)
        if auto_seed:
            seed_demo_data(rt.cfg, rt.db, rt.activation, rt.receipts)
            # The seed writes rules and observations: the derived core card has
            # to follow, or a plain read of it would hand out a stale card.
            rt.refresh_core_card()
        return rt

    def register_session(
        self, req: RegisterSessionRequest, *, preserve_existing_lifecycle: bool = False
    ) -> SessionRecord:
        """Register or refresh a session.

        ``preserve_existing_lifecycle`` is what a lifecycle hook (Stop / SessionEnd /
        SessionStart) uses: it must never re-open a session the flywheel already owns.
        An explicit ingestion (MCP / manual) leaves it off, so new content still re-queues
        a processed session.

        A manual portal submission (tag ``manual`` or ``metadata.explicit_ingest``)
        also lands in the distill queue right away: the portal's manual entry must
        be a real queued item, not only a session profile row.
        """
        skey = f"{req.client}:{req.session_id}"
        open_retros = [
            r for r in self.db.list_retro_items(status=RetroStatus.OPEN.value) if r.session_key == skey
        ]
        priority = self.sessions.classify_priority(req, has_open_retro=bool(open_retros))
        rec = SessionRecord(
            session_key=skey,
            client=req.client,
            session_id=req.session_id,
            title=req.title or f"{req.client} · {req.session_id[:16]}",
            project=req.project or "generic",
            workspace=req.workspace,
            transcript_path=req.transcript_path,
            summary=req.summary,
            content=req.content,
            tags=req.tags,
            priority=priority,
            status=SessionStatus.PENDING,
            metadata=req.metadata,
        )
        saved = self.db.upsert_session(rec, preserve_existing_lifecycle=preserve_existing_lifecycle)
        if self._is_explicit_manual_submission(req):
            self.queue.on_explicit_enqueue(
                saved,
                channel=IngressChannel.MANUAL_PORTAL,
                actor="portal",
                focus_note=req.title or "",
            )
            return self.db.get_session(skey) or saved
        return saved

    @staticmethod
    def _is_explicit_manual_submission(req: RegisterSessionRequest) -> bool:
        """Whether this registration is a manual portal submission (not a hook refresh)."""
        if "manual" in {str(tag).strip().lower() for tag in (req.tags or [])}:
            return True
        metadata = req.metadata if isinstance(req.metadata, dict) else {}
        return metadata.get("explicit_ingest") is True

    # The settings that are read once, at startup: changing them only takes
    # effect after the process is restarted.
    STARTUP_ONLY_PATHS: tuple[tuple[str, ...], ...] = (
        ("server", "host"),
        ("server", "port"),
        ("server", "data_dir"),
        ("server", "allowed_hosts"),
        ("server", "allowed_origins"),
        ("delivery", "feishu_cli", "command"),
        ("delivery", "feishu_cli", "command_args"),
        ("delivery", "feishu_cli", "identity"),
    )

    @staticmethod
    def _without_redacted_secrets(patch: dict[str, Any]) -> dict[str, Any]:
        """Drop empty or ``[REDACTED]`` secrets so configured values survive form saves.

        The settings form sends the API key and the webhook signing secret back
        as an empty string or ``[REDACTED]`` (the config dump never contains the
        real values); writing either over the real secret would lock the user out
        of their own endpoint or break the webhook signature.
        """
        cleaned = copy.deepcopy(patch)

        runner = cleaned.get("runner")
        if isinstance(runner, dict):
            api = runner.get("api")
            if isinstance(api, dict):
                value = api.get("api_key")
                if not value or value == "[REDACTED]":
                    api.pop("api_key", None)

        delivery = cleaned.get("delivery")
        if isinstance(delivery, dict):
            webhook = delivery.get("webhook")
            if isinstance(webhook, dict):
                secret = webhook.get("secret")
                if not secret or secret == "[REDACTED]":
                    webhook.pop("secret", None)

        return cleaned

    @staticmethod
    def _dig(data: dict[str, Any], path: tuple[str, ...]) -> Any:
        node: Any = data
        for key in path:
            if not isinstance(node, dict):
                return None
            node = node.get(key)
        return node

    @classmethod
    def _restart_reasons(cls, before: dict[str, Any], after: dict[str, Any]) -> list[str]:
        """The startup-only settings this patch changed."""
        return [
            ".".join(path)
            for path in cls.STARTUP_ONLY_PATHS
            if cls._dig(before, path) != cls._dig(after, path)
        ]

    def update_runtime_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        """Merge a patch into the live configuration.

        The merge is a deep merge, so a nested patch (``sessions.triage``) keeps
        the sibling keys of its section instead of replacing the whole section.

        Returns the new configuration together with whether a restart is needed
        for the settings that are only read at startup.
        """
        current = self.cfg.model_dump(mode="json")
        unknown = sorted(section for section in patch if section not in current)
        if unknown:
            raise ValueError(f"Unknown config section(s): {', '.join(unknown)}")
        not_sections = sorted(section for section in patch if not isinstance(current.get(section), dict))
        if not_sections:
            raise ValueError(f"Config section(s) cannot be patched as a mapping: {', '.join(not_sections)}")
        non_mapping = sorted(section for section, values in patch.items() if not isinstance(values, dict))
        if non_mapping:
            raise ValueError(f"Config section patch must be a mapping: {', '.join(non_mapping)}")
        scoped = {section: values for section, values in patch.items() if values}
        merged = deep_merge(current, self._without_redacted_secrets(scoped))
        updated = FlywheelConfig.model_validate(merged)
        if "workflow" in scoped and "daily_cron" in scoped["workflow"]:
            cleaned_cron, _ = validate_cron(updated.workflow.daily_cron)
            updated.workflow.daily_cron = cleaned_cron
            merged["workflow"]["daily_cron"] = cleaned_cron
        updated.base_dir = self.cfg.base_dir
        updated.config_path = self.cfg.config_path
        updated._external_workspace_project_rules = list(
            getattr(self.cfg, "_external_workspace_project_rules", [])
        )
        updated._external_exclude_content_prefixes = list(
            getattr(self.cfg, "_external_exclude_content_prefixes", [])
        )
        save_config(updated)
        # Apply in-place to all holders sharing self.cfg reference
        for field_name in FlywheelConfig.model_fields:
            if field_name in {"base_dir", "config_path"}:
                continue
            setattr(self.cfg, field_name, getattr(updated, field_name))
        self._sync_feishu_from_config()
        self.automation.sync_from_config()
        self.db.append_audit_event(
            entity_type="system_settings",
            entity_id="flywheel.yaml",
            event_type="config_updated",
            actor="user",
            summary=f"更新系统配置分组：{', '.join(patch.keys())}",
        )
        self.knowledge.sync_fts_index()
        if any(k in scoped for k in ("workflow", "safety_valves", "delivery")):
            self.broker.publish("automation_updated", {"reason": "config_updated"})
        restart_reasons = self._restart_reasons(current, merged)
        return {
            "config": self.cfg,
            "restart_required": bool(restart_reasons),
            "restart_reasons": restart_reasons,
        }
