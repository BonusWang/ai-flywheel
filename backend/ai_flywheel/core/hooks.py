from __future__ import annotations

import re
import threading
import time
from typing import TYPE_CHECKING, Any

from ai_flywheel.adapters.transcripts import is_antigravity_client, strip_antigravity_wrappers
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
    "find_by_name",
    "grep_search",
    "list_resources",
    "read_resource",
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
PROMPT_DEDUP_TTL_SECONDS = 3600.0
PROMPT_DEDUP_MAX_ENTRIES = 2048
PENDING_WARNING_TTL_SECONDS = 1800.0
PENDING_WARNING_MAX_ENTRIES = 1024
SUBAGENT_CACHE_TTL_SECONDS = 7200.0
SUBAGENT_CACHE_MAX_ENTRIES = 2048

#: Workspace path markers belonging to ephemeral scratch or tool-internal folders;
#: skipped when picking a project workspace out of Antigravity ``workspacePaths``.
_SCRATCH_WORKSPACE_MARKERS = ("chat-scratch", "/.gemini/", "/.antigravity/")

#: Tool-internal background workspaces (scheduled automation bots, desktop helper threads,
#: internal memory workers) that should bypass hook injection, registration, and gates.
DEFAULT_BYPASS_WORKSPACE_PATTERNS: tuple[str, ...] = (
    ".orca/bots",
    ".codex/memories",
    "windowsapps/openai.codex",
)

_ORCA_DISPATCH_TASK_RE = re.compile(r"\btask[\s_-]*id\s*[:=#]", re.IGNORECASE)
_ORCA_DISPATCH_ID_RE = re.compile(r"\bdispatch[\s_-]*id\s*[:=#]", re.IGNORECASE)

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
    """Fail-open hook receiver for Codex, Claude Code, and Antigravity thin forwarders.

    All methodology, retry-breaker, and registration logic stays inside ai-flywheel;
    client hooks remain minimal HTTP forwarders with zero business rules.
    PreToolUse retry counters, Antigravity PreInvocation prompt dedup, and deferred
    observational warnings are kept in bounded process-local TTL caches to avoid
    SQLite write-lock contention on the hot path.
    """

    def __init__(self, runtime: FlywheelRuntime) -> None:
        self.runtime = runtime
        self._retry_lock = threading.Lock()
        self._retry_counters: dict[str, tuple[int, float]] = {}
        self._prompt_dedup: dict[str, tuple[str, float]] = {}
        self._pending_warnings: dict[str, tuple[list[str], float]] = {}
        self._subagent_sessions: dict[str, float] = {}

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

    def _is_duplicate_prompt(self, session_key: str, prompt_hash: str) -> bool:
        """Return True when ``session_key`` already injected preflight for ``prompt_hash``.

        Antigravity fires ``PreInvocation`` before every model call within the same user
        turn (e.g. after every tool step). Deduplicating by ``lastUserInput`` ensures
        preflight activation and context injection run once per user turn rather than
        flooding the trajectory on every tool loop.
        """
        if not session_key or not prompt_hash:
            return False
        now = time.monotonic()
        cutoff = now - PROMPT_DEDUP_TTL_SECONDS
        with self._retry_lock:
            existing = self._prompt_dedup.get(session_key)
            if existing is not None and existing[1] >= cutoff and existing[0] == prompt_hash:
                self._prompt_dedup[session_key] = (prompt_hash, now)
                return True
            if len(self._prompt_dedup) >= PROMPT_DEDUP_MAX_ENTRIES:
                expired = [k for k, (_, ts) in self._prompt_dedup.items() if ts < cutoff]
                for k in expired:
                    self._prompt_dedup.pop(k, None)
                while len(self._prompt_dedup) >= PROMPT_DEDUP_MAX_ENTRIES:
                    oldest = min(self._prompt_dedup, key=lambda k: self._prompt_dedup[k][1])
                    self._prompt_dedup.pop(oldest, None)
            self._prompt_dedup[session_key] = (prompt_hash, now)
            return False

    def _queue_pending_warnings(self, session_key: str, warnings: list[str]) -> None:
        if not session_key or not warnings:
            return
        now = time.monotonic()
        cutoff = now - PENDING_WARNING_TTL_SECONDS
        with self._retry_lock:
            if len(self._pending_warnings) >= PENDING_WARNING_MAX_ENTRIES:
                expired = [k for k, (_, ts) in self._pending_warnings.items() if ts < cutoff]
                for k in expired:
                    self._pending_warnings.pop(k, None)
                while len(self._pending_warnings) >= PENDING_WARNING_MAX_ENTRIES:
                    oldest = min(self._pending_warnings, key=lambda k: self._pending_warnings[k][1])
                    self._pending_warnings.pop(oldest, None)
            existing = self._pending_warnings.get(session_key)
            if existing is not None and existing[1] >= cutoff:
                merged = list(dict.fromkeys([*existing[0], *warnings]))
            else:
                merged = list(dict.fromkeys(warnings))
            self._pending_warnings[session_key] = (merged, now)

    def _pop_pending_warnings(self, session_key: str) -> list[str]:
        if not session_key:
            return []
        now = time.monotonic()
        cutoff = now - PENDING_WARNING_TTL_SECONDS
        with self._retry_lock:
            entry = self._pending_warnings.pop(session_key, None)
        if entry is None or entry[1] < cutoff:
            return []
        return entry[0]

    @staticmethod
    def _fail_open_response(client: str, event: str) -> dict[str, Any]:
        if is_antigravity_client(client):
            return {"decision": ""} if event == "Stop" else {}
        return {"continue": True}

    @staticmethod
    def _antigravity_inject(text: str) -> dict[str, Any]:
        return {
            "injectSteps": [
                {
                    "systemMessage": {
                        "systemMessage": text,
                    }
                }
            ]
        }

    def _mark_subagent_session(self, session_key: str) -> None:
        if not session_key:
            return
        now = time.monotonic()
        cutoff = now - SUBAGENT_CACHE_TTL_SECONDS
        with self._retry_lock:
            if len(self._subagent_sessions) >= SUBAGENT_CACHE_MAX_ENTRIES:
                expired = [k for k, ts in self._subagent_sessions.items() if ts < cutoff]
                for k in expired:
                    self._subagent_sessions.pop(k, None)
                while len(self._subagent_sessions) >= SUBAGENT_CACHE_MAX_ENTRIES:
                    oldest = min(self._subagent_sessions, key=lambda k: self._subagent_sessions[k])
                    self._subagent_sessions.pop(oldest, None)
            self._subagent_sessions[session_key] = now

    def _is_cached_subagent(self, session_key: str) -> bool:
        if not session_key:
            return False
        now = time.monotonic()
        cutoff = now - SUBAGENT_CACHE_TTL_SECONDS
        with self._retry_lock:
            ts = self._subagent_sessions.get(session_key)
            if ts is not None and ts >= cutoff:
                self._subagent_sessions[session_key] = now
                return True
        return False

    def _is_bypass_workspace(self, payload: dict[str, Any]) -> bool:
        workspace = self._resolve_workspace(payload)
        if not workspace:
            return False
        norm = workspace.replace("\\", "/").lower()
        triage_patterns = tuple(
            str(p).strip().replace("\\", "/").lower()
            for p in getattr(self.runtime.cfg.sessions.triage, "exclude_workspace_patterns", ()) or ()
            if str(p).strip()
        )
        for pattern in (*DEFAULT_BYPASS_WORKSPACE_PATTERNS, *triage_patterns):
            if pattern in norm:
                return True
        return False

    def _matches_exclude_prefix(self, prompt: str) -> bool:
        text = (prompt or "").lstrip("\ufeff").strip()
        if not text:
            return False
        prefixes = getattr(self.runtime.cfg.sessions.triage, "exclude_content_prefixes", ()) or ()
        for entry in prefixes:
            rule = str(entry or "").strip()
            if not rule:
                continue
            if rule.startswith("regex:"):
                pat = rule[len("regex:") :].strip()
                if not pat:
                    continue
                try:
                    if re.match(pat, text):
                        return True
                except re.error:
                    continue
            elif text.startswith(rule):
                return True
        head = text[:600]
        if _ORCA_DISPATCH_TASK_RE.search(head) and _ORCA_DISPATCH_ID_RE.search(head):
            return True
        return False

    def _is_subagent_request(
        self, session_key: str, payload: dict[str, Any], prompt: str = ""
    ) -> bool:
        if self._is_cached_subagent(session_key):
            return True
        detected = False
        if (
            payload.get("is_subagent") is True
            or payload.get("isSubagent") is True
            or payload.get("isSidechain") is True
            or str(payload.get("thread_source") or "").strip().lower() == "subagent"
        ):
            detected = True
        elif any(
            str(payload.get(field) or "").strip()
            for field in (
                "parent_session_id",
                "parent_thread_id",
                "parentConversationId",
                "agent_id",
                "agentId",
            )
        ):
            detected = True
        elif isinstance(payload.get("source"), dict) and "subagent" in payload["source"]:
            detected = True
        elif prompt and self._matches_exclude_prefix(prompt):
            detected = True

        if detected and session_key:
            self._mark_subagent_session(session_key)
        return detected

    def handle(self, client: str, payload: dict[str, Any]) -> dict[str, Any]:
        event = ""
        try:
            event = str(
                payload.get("hook_event_name")
                or payload.get("hookEventName")
                or payload.get("event")
                or payload.get("type")
                or ""
            )
            # Tier 1 bypass: scheduled bots & tool-internal background workspaces never
            # inject context, write receipts/sessions, or trip observational gates.
            if self._is_bypass_workspace(payload):
                return self._fail_open_response(client, event)

            session_id = str(
                payload.get("session_id")
                or payload.get("thread_id")
                or payload.get("conversationId")
                or ""
            )
            turn_id = str(payload.get("turn_id") or "")
            if not turn_id and is_antigravity_client(client):
                raw_last = str(payload.get("lastUserInput") or "")
                cleaned_last = strip_antigravity_wrappers(raw_last)
                if cleaned_last:
                    turn_id = f"agy-{canonical_hash({'prompt': cleaned_last})[:12]}"

            if event == "UserPromptSubmit":
                return self._handle_prompt(client, session_id, turn_id, payload)
            if event == "PreInvocation" and is_antigravity_client(client):
                return self._handle_antigravity_pre_invocation(client, session_id, turn_id, payload)
            if event == "PreToolUse":
                return self._handle_pre_tool(client, session_id, turn_id, payload)
            if event in {"Stop", "SessionEnd", "SessionStart"}:
                return self._handle_session_lifecycle(client, event, session_id, payload)
            return self._fail_open_response(client, event)
        except Exception as exc:
            # Always fail-open: never block the user's AI client
            if is_antigravity_client(client):
                return self._fail_open_response(client, event)
            return {
                "continue": True,
                "flywheel_warning": f"hook fail-open: {exc}",
            }

    @staticmethod
    def _resolve_workspace(payload: dict[str, Any]) -> str:
        raw_cwd = str(payload.get("cwd") or payload.get("workspace") or "").strip()
        if raw_cwd:
            return raw_cwd
        ws_paths = payload.get("workspacePaths")
        if isinstance(ws_paths, list):
            candidates = [str(p).strip() for p in ws_paths if isinstance(p, str) and p.strip()]
            for cand in candidates:
                norm = cand.replace("\\", "/").lower()
                if not any(marker in norm for marker in _SCRATCH_WORKSPACE_MARKERS):
                    return cand
            if candidates:
                return candidates[0]
        return ""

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
        raw_cwd = self._resolve_workspace(payload)
        mapped = resolve_workspace_project(
            raw_cwd, self.runtime.cfg.sessions.triage.workspace_project_rules
        )
        if mapped:
            return mapped
        if raw_cwd:
            segments = [seg for seg in raw_cwd.replace("\\", "/").split("/") if seg and not seg.endswith(":")]
            return segments[-1] if segments else "generic"
        return "generic"

    def _handle_antigravity_pre_invocation(
        self, client: str, session_id: str, turn_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        session_key = f"{client}:{session_id}" if session_id else ""
        pending_warnings = self._pop_pending_warnings(session_key)
        raw_prompt = str(
            payload.get("lastUserInput")
            or payload.get("prompt")
            or payload.get("user_prompt")
            or ""
        )
        prompt = strip_antigravity_wrappers(raw_prompt).strip()
        # Tier 2 degrade: subagents / dispatched workers skip preflight injection & receipts
        if self._is_subagent_request(session_key, payload, prompt=prompt):
            return self._antigravity_inject("\n".join(pending_warnings)) if pending_warnings else {}
        prompt_hash = canonical_hash({"prompt": prompt})[:16] if prompt else ""

        blocks: list[str] = []
        if prompt and not self._is_duplicate_prompt(session_key, prompt_hash):
            project = self._resolve_project(payload)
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
                header = (
                    f"[ai-flywheel · session={session_key} · "
                    f"receipt={resp.receipt_id} · mode={resp.anti_laziness_mode}]"
                )
            blocks.append(f"{header}\n{resp.compact_context}")

        if pending_warnings:
            blocks.append("\n".join(pending_warnings))

        if blocks:
            return self._antigravity_inject("\n\n".join(blocks))
        return {}

    def _handle_prompt(
        self, client: str, session_id: str, turn_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        prompt = str(payload.get("prompt") or payload.get("user_prompt") or "").strip()
        if not prompt:
            return {"continue": True}
        session_key = f"{client}:{session_id}" if session_id else ""
        # Tier 2 degrade: subagents / dispatched workers skip preflight injection & receipts
        if self._is_subagent_request(session_key, payload, prompt=prompt):
            return {"continue": True}
        project = self._resolve_project(payload)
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
        is_agy = is_antigravity_client(client)
        tool_call = payload.get("toolCall") if isinstance(payload.get("toolCall"), dict) else {}
        tool_name = str(
            payload.get("tool_name")
            or payload.get("tool")
            or tool_call.get("name")
            or ""
        )
        tool_input = (
            payload.get("tool_input")
            or payload.get("input")
            or tool_call.get("args")
            or {}
        )
        if not tool_name or tool_name in READONLY_TOOLS:
            return self._fail_open_response(client, "PreToolUse")

        hard_gates = self.runtime.policies.get_hard_gates()
        # The top-level switch is the master switch of the observational gates: off means
        # no high-risk observation and no retry observation (the hook stays fail-open).
        if not hard_gates.get("enabled", True):
            return self._fail_open_response(client, "PreToolUse")

        # A shell tool carries its command in the tool input; a dict input must be
        # unwrapped before the read-only command prefixes can be matched.
        if isinstance(tool_input, dict):
            command = str(
                tool_input.get("command")
                or tool_input.get("cmd")
                or tool_input.get("CommandLine")
                or tool_input.get("command_line")
                or ""
            )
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
            if is_agy:
                # Never overwrite Antigravity's permission decision on observational gates:
                # returning ``decision: "allow"`` could bypass a user prompt while ``"ask"``
                # could stall headless ACP sessions. Persist the signal immediately (above)
                # and surface the warning via ``injectSteps`` on the very next PreInvocation.
                session_key = f"{client}:{session_id}" if session_id else ""
                self._queue_pending_warnings(session_key, warnings)
                return {}
            return {
                "continue": True,
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "additionalContext": "\n".join(warnings),
                },
            }
        return self._fail_open_response(client, "PreToolUse")

    def _handle_session_lifecycle(
        self, client: str, event: str, session_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        if not session_id:
            return self._fail_open_response(client, event)
        session_key = f"{client}:{session_id}"
        # Tier 2 degrade: subagents / dispatched workers never register standalone sessions
        if self._is_subagent_request(session_key, payload):
            return self._fail_open_response(client, event)
        transcript_path = (
            payload.get("transcript_path")
            or payload.get("rollout_path")
            or payload.get("transcriptPath")
        )
        workspace = self._resolve_workspace(payload)
        title = str(payload.get("title") or "")
        summary = payload.get("summary")
        project = self._resolve_project(payload)
        # Merge existing metadata even while the session is still ``pending`` so a
        # late lifecycle hook never wipes scan marks (``scanned_mtime`` / ``scanned_size``)
        # or triage stamps already written by P00.
        existing = self.runtime.db.get_session(session_key)
        merged_meta = (
            dict(existing.metadata)
            if existing is not None and isinstance(existing.metadata, dict)
            else {}
        )
        merged_meta["last_hook_event"] = event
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
                metadata=merged_meta,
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
        # Codex is strict-archive only; Antigravity relies on the quiet-window scan /
        # regrown-transcript pass rather than enqueueing on every Stop reply.
        return self._fail_open_response(client, event)
