from __future__ import annotations

import threading
import time
from typing import TYPE_CHECKING, Any

from ai_flywheel.core.retro_advisory import is_benign_tool, is_command_tool
from ai_flywheel.core.triage import resolve_workspace_project
from ai_flywheel.models import (
    IngressChannel,
    PreflightRequest,
    QueueStatus,
    RegisterSessionRequest,
    ReportSignalRequest,
    SignalKind,
)
from ai_flywheel.storage.fs_store import canonical_hash

if TYPE_CHECKING:
    from ai_flywheel.runtime import FlywheelRuntime


READONLY_TOOLS = {
    "read_file",
    "Read",
    "Glob",
    "Grep",
    "LS",
    "view_image",
    "list_dir",
}

READONLY_CMD_PREFIXES = (
    "get-content",
    "select-string",
    "rg ",
    "git status",
    "git log",
    "git diff",
    "ls",
    "dir",
    "cat ",
    "head ",
    "tail ",
)


RETRY_COUNTER_TTL_SECONDS = 3600.0
RETRY_COUNTER_MAX_ENTRIES = 4096

#: The retry alert threshold when the policy names none.
DEFAULT_RETRY_ALERT_AT = 3


def retry_alert_threshold(breaker: dict[str, Any]) -> int:
    """The attempt at which the retry-loop breaker speaks up.

    ``alert_at_attempt`` is the single authority. ``max_same_cause_retries`` is kept only
    for readers of older configurations: when it is the only threshold given, the alert
    fires on the attempt after the last allowed retry (``max + 1``). A threshold that
    cannot be read falls back to the default, so a bad value never silences the breaker.
    """
    try:
        raw = breaker.get("alert_at_attempt")
        if raw is None:
            legacy = breaker.get("max_same_cause_retries")
            raw = DEFAULT_RETRY_ALERT_AT if legacy is None else int(legacy) + 1
        return max(1, int(raw))
    except (TypeError, ValueError):
        return DEFAULT_RETRY_ALERT_AT


class ThinHookProcessor:
    """Fail-open hook receiver for Codex and Claude Code thin forwarders.

    All methodology, retry-breaker, and registration logic stays inside ai-flywheel;
    client hooks remain minimal HTTP forwarders with zero business rules.
    PreToolUse retry counters are kept in a bounded process-local TTL cache to avoid
    SQLite write-lock contention on the hot path.
    """

    def __init__(self, runtime: FlywheelRuntime) -> None:
        self.runtime = runtime
        self._retry_lock = threading.Lock()
        self._retry_counters: dict[str, tuple[int, float]] = {}

    def _prune_retry_counters_locked(self, now: float) -> None:
        cutoff = now - RETRY_COUNTER_TTL_SECONDS
        expired = [k for k, (_, ts) in self._retry_counters.items() if ts < cutoff]
        for k in expired:
            self._retry_counters.pop(k, None)
        while len(self._retry_counters) >= RETRY_COUNTER_MAX_ENTRIES:
            oldest_key = min(self._retry_counters, key=lambda k: self._retry_counters[k][1])
            self._retry_counters.pop(oldest_key, None)

    def _bump_retry_counter(self, counter_key: str) -> int:
        now = time.monotonic()
        with self._retry_lock:
            existing = self._retry_counters.get(counter_key)
            if existing is not None and (now - existing[1]) <= RETRY_COUNTER_TTL_SECONDS:
                count = existing[0] + 1
            else:
                if len(self._retry_counters) >= RETRY_COUNTER_MAX_ENTRIES:
                    self._prune_retry_counters_locked(now)
                count = 1
            self._retry_counters[counter_key] = (count, now)
            return count

    def retry_counter_size(self) -> int:
        now = time.monotonic()
        cutoff = now - RETRY_COUNTER_TTL_SECONDS
        with self._retry_lock:
            return sum(1 for _, ts in self._retry_counters.values() if ts >= cutoff)

    def handle(self, client: str, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            event = str(
                payload.get("hook_event_name")
                or payload.get("event")
                or payload.get("type")
                or ""
            )
            session_id = str(payload.get("session_id") or payload.get("thread_id") or "")
            turn_id = str(payload.get("turn_id") or "")

            if event == "UserPromptSubmit":
                return self._handle_prompt(client, session_id, turn_id, payload)
            if event == "PreToolUse":
                return self._handle_pre_tool(client, session_id, turn_id, payload)
            if event in {"Stop", "SessionEnd", "SessionStart"}:
                return self._handle_session_lifecycle(client, event, session_id, payload)
            return {"continue": True}
        except Exception as exc:
            # Always fail-open: never block the user's AI client
            return {
                "continue": True,
                "flywheel_warning": f"hook fail-open: {exc}",
            }

    def _resolve_project(self, payload: dict[str, Any]) -> str:
        """The project a hook payload belongs to.

        A declared project wins. Otherwise the configured workspace→project mapping
        (``sessions.triage.workspace_project_rules``) names it, so a sub-repository
        workspace no longer falls into the last-path-segment guess; only when no rule
        matches does the last path segment stand in.
        """
        project = str(payload.get("project") or "").strip()
        if project and project != "generic":
            return project
        raw_cwd = str(payload.get("cwd") or payload.get("workspace") or "").strip()
        mapped = resolve_workspace_project(
            raw_cwd, self.runtime.cfg.sessions.triage.workspace_project_rules
        )
        if mapped:
            return mapped
        if raw_cwd:
            segments = [seg for seg in raw_cwd.replace("\\", "/").split("/") if seg and not seg.endswith(":")]
            return segments[-1] if segments else "generic"
        return "generic"

    def _handle_prompt(
        self, client: str, session_id: str, turn_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        prompt = str(payload.get("prompt") or payload.get("user_prompt") or "").strip()
        if not prompt:
            return {"continue": True}
        project = self._resolve_project(payload)
        session_key = f"{client}:{session_id}" if session_id else ""
        # Claude Code queues on SessionEnd: typing again means the conversation is
        # still alive, so any not-yet-consumed item is withdrawn here.
        if client == "claude-code" and session_key:
            queued = self.runtime.db.list_session_queue_items(
                session_key, statuses=[QueueStatus.QUEUED]
            )
            if queued:
                self.runtime.queue.on_withdraw(
                    session_key, reason_code="SESSION_RESUMED", actor="hook"
                )
        resp = self.runtime.activation.preflight_activate(
            PreflightRequest(
                task=prompt,
                project=project,
                client=client,
                session_id=session_id,
                turn_id=turn_id,
            )
        )
        header = f"[ai-flywheel · receipt={resp.receipt_id} · mode={resp.anti_laziness_mode}]"
        if session_key:
            # The model passes this back to MCP `flywheel_session_intent`, so the
            # declaration hits exactly the session the hook is tracking.
            header = (
                f"[ai-flywheel · session={session_key} · "
                f"receipt={resp.receipt_id} · mode={resp.anti_laziness_mode}]"
            )
        context_text = f"{header}\n{resp.compact_context}"
        return {
            "continue": True,
            "hookSpecificOutput": {
                "hookEventName": "UserPromptSubmit",
                "additionalContext": context_text,
            },
        }

    def _handle_pre_tool(
        self, client: str, session_id: str, turn_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        tool_name = str(payload.get("tool_name") or payload.get("tool") or "")
        tool_input = payload.get("tool_input") or payload.get("input") or {}
        if not tool_name or tool_name in READONLY_TOOLS:
            return {"continue": True}

        hard_gates = self.runtime.policies.get_hard_gates()
        # The top-level switch is the master switch of the observational gates: off means
        # no high-risk observation and no retry observation (the hook stays fail-open).
        if not hard_gates.get("enabled", True):
            return {"continue": True}

        # A shell tool carries its command in the tool input; a dict input must be
        # unwrapped before the read-only command prefixes can be matched.
        if isinstance(tool_input, dict):
            command = str(tool_input.get("command") or tool_input.get("cmd") or "")
        else:
            command = str(tool_input)
        lower_command = command.strip().lower()
        is_readonly_cmd = any(lower_command.startswith(prefix) for prefix in READONLY_CMD_PREFIXES)

        input_str = str(tool_input)
        lower_input = input_str.strip().lower()

        breaker = hard_gates.get("retry_breaker", {})
        if not isinstance(breaker, dict):
            breaker = {}
        extra_ignore = breaker.get("ignore_tools") if isinstance(breaker, dict) else None
        benign = is_benign_tool(tool_name, extra_ignore if isinstance(extra_ignore, list) else None)

        warnings: list[str] = []

        # 1. High-risk pattern warning: evaluated before read-only prefix and
        #    retry-breaker exemptions so a compound command like
        #    ``git status && rm -rf /`` or a permissive ``ignore_tools`` entry can
        #    never silence a risky command. Only command-execution tools match.
        if is_command_tool(tool_name, hard_gates.get("command_tool_patterns")):
            patterns = hard_gates.get("high_risk_patterns")
            for pattern in patterns if isinstance(patterns, list) else []:
                pat = str(pattern).strip().lower()
                if pat and pat in lower_input:
                    msg = f"检测到高危命令模式 `{pattern}`（工具: {tool_name}），请先核对范围、备份与授权边界。"
                    warnings.append(f"[ai-flywheel·高危观察] {msg}")
                    self.runtime.receipts.report_signal(
                        ReportSignalRequest(
                            client=client,
                            session_id=session_id,
                            turn_id=turn_id,
                            kind=SignalKind.HIGH_RISK_TOOL,
                            severity="high",
                            summary=msg,
                            tool_name=tool_name,
                            detail={"pattern": pattern},
                        )
                    )
                    break

        # 2. Retry-loop breaker (default alert at >= 3 identical attempts in same turn).
        #    Read-only commands (with no high-risk hit) and benign observation tools are exempt.
        if not benign and not (is_readonly_cmd and not warnings) and breaker.get("enabled", True):
            alert_at = retry_alert_threshold(breaker)
            fp = canonical_hash({"tool": tool_name, "input": input_str[:500]})[:16]
            counter_key = f"{client}:{session_id}:{turn_id}:{tool_name}:{fp}"
            count = self._bump_retry_counter(counter_key)
            if count >= alert_at:
                # The hook sees the same tool and the same input again; it cannot see why the
                # last call failed, so it says exactly that instead of claiming a known cause.
                msg = (
                    f"同一工具 `{tool_name}` 相同输入在本轮已连续尝试 {count} 次（提醒阈值 {alert_at}），"
                    "触发反偷懒死循环保护：相同输入不会带来新信息，请先核对上一次的结果与根因，"
                    "或换用不同输入 / 专用方案。"
                )
                warnings.append(f"[ai-flywheel·死循环保护] {msg}")
                self.runtime.receipts.report_signal(
                    ReportSignalRequest(
                        client=client,
                        session_id=session_id,
                        turn_id=turn_id,
                        kind=SignalKind.RETRY_LOOP,
                        severity="warning",
                        summary=msg,
                        tool_name=tool_name,
                        detail={"attempt": count},
                    )
                )

        if warnings:
            return {
                "continue": True,
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "additionalContext": "\n".join(warnings),
                },
            }
        return {"continue": True}

    def _handle_session_lifecycle(
        self, client: str, event: str, session_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        if not session_id:
            return {"continue": True}
        transcript_path = payload.get("transcript_path") or payload.get("rollout_path")
        workspace = str(payload.get("cwd") or payload.get("workspace") or "")
        title = str(payload.get("title") or "")
        summary = payload.get("summary")
        project = self._resolve_project(payload)
        session_key = f"{client}:{session_id}"
        # A lifecycle hook arrives late: it must not re-open a session the flywheel already
        # settled, nor wipe the triage metadata that decided its fate.
        self.runtime.register_session(
            RegisterSessionRequest(
                client=client,
                session_id=session_id,
                title=title,
                project=project,
                workspace=workspace,
                transcript_path=str(transcript_path) if transcript_path else None,
                summary=str(summary) if summary else None,
                metadata={"last_hook_event": event},
            ),
            preserve_existing_lifecycle=True,
        )
        # Claude Code queues on exit; Stop (every reply) never enqueues, and a
        # resumed conversation withdraws whatever was queued earlier.
        if event == "SessionEnd" and client == "claude-code":
            self.runtime.queue.on_archive(
                client,
                session_id,
                title=title,
                project=project,
                workspace=workspace,
                transcript_path=str(transcript_path) if transcript_path else None,
                summary=str(summary) if summary else None,
                channel=IngressChannel.CLAUDE_EXIT,
                actor="hook",
                source_path=str(transcript_path) if transcript_path else None,
            )
        elif event == "SessionStart":
            is_resume = (
                str(payload.get("source") or "").strip().lower() == "resume"
                or bool(payload.get("is_resume"))
            )
            if is_resume:
                self.runtime.queue.on_withdraw(
                    session_key, reason_code="SESSION_RESUMED", actor="hook"
                )
        # Codex is strict-archive only: SessionEnd refreshes the profile metadata
        # above and never enqueues; the archive sync owns Codex ingestion.
        return {"continue": True}
