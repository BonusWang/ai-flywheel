from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ai_flywheel.adapters.channels.webhook import WebhookChannel
from ai_flywheel.config import FlywheelConfig
from ai_flywheel.models import PlannedWrite, WorkflowRunRecord

if TYPE_CHECKING:
    from ai_flywheel.plugins.feishu.lark_cli import LarkCliRunner


def resolve_feishu_cli(command: str) -> tuple[list[str], str]:
    """The invocation the Feishu plugin would run for ``command``: ``(argv prefix, kind)``.

    Raises ``plugins.contracts.PluginCliUnavailableError``. It lives here because the
    delivery layer is where the kernel assembles the plugin: a kernel module that only
    needs to ask whether the CLI resolves (``core.doctor``) calls this and never imports
    the plugin.
    """
    from ai_flywheel.plugins.feishu.lark_cli import LarkCliRunner

    return LarkCliRunner.resolve(command)


class DeliveryAdapter:
    """P07 Delivery & notification adapters: local portal, Webhook, and Feishu CLI.

    Feishu notifications (alert / optional fyi) go through the shared LarkCliRunner so
    they never pass through a cmd.exe shim; status distinguishes sent / failed /
    unknown (timeout or killed process — the message may still have been delivered).
    Webhook notifications go through the generic channel, which sanitizes every
    outbound string and never raises on a transport error.
    """

    def __init__(
        self,
        cfg: FlywheelConfig,
        lark_runner: LarkCliRunner | None = None,
        webhook_channel: WebhookChannel | None = None,
    ) -> None:
        self.cfg = cfg
        self._lark = lark_runner
        self._webhook = webhook_channel

    def set_lark_runner(self, runner: LarkCliRunner | None) -> None:
        """Share one resolved lark-cli invocation with the rest of the process.

        The Feishu channel and the delivery adapter would otherwise freeze two
        copies of the same executable — and only one of them would carry the
        configured identity.
        """
        self._lark = runner

    @property
    def lark(self) -> LarkCliRunner:
        if self._lark is None:
            from ai_flywheel.plugins.feishu.lark_cli import LarkCliRunner

            fcfg = self.cfg.delivery.feishu_cli
            self._lark = LarkCliRunner(fcfg.command, fcfg.command_args, identity=fcfg.identity)
        return self._lark

    def _webhook_channel(self) -> WebhookChannel:
        """The webhook bound to the *current* configuration.

        A saved settings patch replaces ``cfg.delivery`` wholesale, so the
        channel is built per notification unless a test injected one.
        """
        if self._webhook is not None:
            return self._webhook
        return WebhookChannel(self.cfg.delivery.webhook)

    # ---------------- Webhook notifications ----------------

    def notify_approval_needed(
        self,
        *,
        run: WorkflowRunRecord,
        reasons: list[str],
        planned_writes: list[PlannedWrite | dict[str, Any]],
        portal_url: str,
        title: str = "",
    ) -> dict[str, Any]:
        """Tell the webhook that a batch is waiting for a human decision."""
        return self._webhook_channel().notify(
            event_type="awaiting_approval",
            run=run,
            title=title or f"AI 飞轮待审批（{run.batch_date or run.run_id}）",
            summary=f"批次 {run.batch_date or run.run_id} 等待人工确认，共 {len(planned_writes)} 项写入计划。",
            portal_url=portal_url,
            reasons=list(reasons),
            planned_writes=list(planned_writes),
        )

    def notify_run_completed(self, run: WorkflowRunRecord) -> dict[str, Any]:
        """Tell the webhook that a batch reached its terminal PASS state."""
        return self._webhook_channel().notify(
            event_type="run_completed",
            run=run,
            title=f"AI 飞轮批次完成（{run.batch_date or run.run_id}）",
            summary=run.digest_markdown or f"批次 {run.run_id} 已完成。",
        )

    def notify_failure(
        self,
        *,
        run: WorkflowRunRecord,
        failed_node: str,
        reason: str,
    ) -> dict[str, Any]:
        """Tell the webhook that a batch failed at one node."""
        return self._webhook_channel().notify(
            event_type="run_failed",
            run=run,
            title=f"AI 飞轮运行异常（{run.batch_date or run.run_id}）",
            summary=f"失败环节：{failed_node}；原因：{reason}",
            reasons=[reason],
        )

    def notify_fyi(self, *, title: str, summary: str, run: WorkflowRunRecord | None = None) -> dict[str, Any]:
        """A routine notice. Sent only when ``delivery.webhook.notify_on_fyi`` is on."""
        return self._webhook_channel().notify(
            event_type="fyi",
            run=run,
            title=title,
            summary=summary,
        )

    def deliver(self, run: WorkflowRunRecord, written_paths: list[str]) -> dict[str, Any]:
        results: dict[str, Any] = {
            "local_portal": "PASS" if self.cfg.delivery.local_portal else "SKIPPED",
            "webhook": "SKIPPED",
            "feishu_cli": "SKIPPED",
        }

        if self.cfg.delivery.webhook.enabled and self.cfg.delivery.webhook.url:
            webhook_res = self.notify_run_completed(run)
            results["webhook"] = (
                f"PASS ({webhook_res['status_code']})"
                if webhook_res["sent"]
                else f"FAILED ({webhook_res['reason']})"
            )

        if self.cfg.delivery.feishu_cli.enabled and self.cfg.delivery.feishu_cli.notify_on_fyi:
            fres = self.send_feishu_text_notice(
                title=f"每日沉淀已完成（{run.batch_date or run.run_id}）",
                markdown=run.digest_markdown or f"批次 `{run.run_id}` 已自动完成。",
                kind="fyi",
                idempotency_key=f"flywheel-fyi-{run.run_id}",
            )
            results["feishu_cli"] = fres["status"]

        return results

    def send_feishu_text_notice(
        self,
        *,
        title: str,
        markdown: str,
        kind: str = "ask",
        idempotency_key: str = "",
    ) -> dict[str, Any]:
        """Send an important decision ('ask'), alert, or optional 'fyi' message via local lark-cli.

        The name says what it does: it sends a plain-text notice. Interactive
        cards go through the Feishu channel, not through here.
        """
        fcfg = self.cfg.delivery.feishu_cli
        if not fcfg.enabled:
            return {"status": "SKIPPED", "reason": "feishu_cli disabled", "external_ref": None, "error": None}
        if kind == "fyi" and not fcfg.notify_on_fyi:
            return {"status": "SKIPPED", "reason": "notify_on_fyi disabled", "external_ref": None, "error": None}
        if not fcfg.user_id and not fcfg.chat_id:
            return {"status": "SKIPPED", "reason": "no user_id or chat_id configured", "external_ref": None, "error": None}

        plain_text = f"【{title}】\n\n{markdown}".replace("**", "")[:3500]
        res = self.lark.send_text(
            user_id=fcfg.user_id,
            chat_id=fcfg.chat_id if not fcfg.user_id else "",
            text=plain_text,
            idempotency_key=idempotency_key,
        )
        return {"status": res.status, "reason": None, "external_ref": res.message_id, "error": res.error}

    def send_feishu_card(self, **kwargs: Any) -> dict[str, Any]:
        """Backward-compatible alias for :meth:`send_feishu_text_notice`.

        The old name promised a card and delivered plain text. It stays as an
        alias so existing callers keep working; new code should say what it
        actually sends.
        """
        return self.send_feishu_text_notice(**kwargs)
