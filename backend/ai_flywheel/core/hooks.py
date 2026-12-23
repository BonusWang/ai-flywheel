from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable
import re
import threading
import time
import uuid
from typing import TYPE_CHECKING, Any, Generic, TypeVar

from ai_flywheel.adapters.transcripts import (
    is_antigravity_client,
    resolve_project_from_workspace,
    strip_antigravity_wrappers,
)
from ai_flywheel.core.retro_advisory import is_benign_tool, is_command_tool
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

#: Structured skip reasons surfaced by ``ThinHookProcessor.skip_stats()``. They are
#: counted in process memory only: the hot path must never add a SQLite write lock.
SKIP_BYPASS_WORKSPACE = "bypass_workspace"
SKIP_EMPTY_PROMPT = "empty_prompt"
SKIP_SUBAGENT = "subagent"
SKIP_MISSING_TOOL = "missing_tool"
SKIP_READONLY_TOOL = "readonly_tool"
SKIP_HARD_GATES_DISABLED = "hard_gates_disabled"
SKIP_BENIGN_TOOL = "benign_tool"
SKIP_READONLY_COMMAND = "readonly_command"
SKIP_BREAKER_DISABLED = "breaker_disabled"
SKIP_DUPLICATE_PROMPT = "duplicate_prompt"
SKIP_NO_SESSION_ID = "no_session_id"
SKIP_UNHANDLED_EVENT = "unhandled_event"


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


T = TypeVar("T")


class _TTLCache(Generic[T]):
    """Bounded, thread-safe process-local TTL cache with O(1) oldest eviction."""

    def __init__(self, ttl_seconds: float, max_entries: int) -> None:
        self._ttl = float(ttl_seconds)
        self._max_entries = max(1, int(max_entries))
        self._lock = threading.Lock()
        self._entries: OrderedDict[str, tuple[T, float]] = OrderedDict()

    def _evict_locked(self, now: float) -> None:
        cutoff = now - self._ttl
        while self._entries:
            oldest_key, (_, ts) = next(iter(self._entries.items()))
            if ts < cutoff:
                self._entries.pop(oldest_key, None)
            else:
                break
        while len(self._entries) >= self._max_entries:
            self._entries.popitem(last=False)

    def get(self, key: str, *, touch: bool = False) -> T | None:
        now = time.monotonic()
        cutoff = now - self._ttl
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            value, ts = entry
            if ts < cutoff:
                self._entries.pop(key, None)
                return None
            if touch:
                self._entries[key] = (value, now)
                self._entries.move_to_end(key)
            return value

    def set(self, key: str, value: T) -> None:
        now = time.monotonic()
        with self._lock:
            if key not in self._entries and len(self._entries) >= self._max_entries:
                self._evict_locked(now)
            self._entries[key] = (value, now)
            self._entries.move_to_end(key)

    def update(self, key: str, fn: Callable[[T | None], T]) -> T:
        now = time.monotonic()
        cutoff = now - self._ttl
        with self._lock:
            entry = self._entries.get(key)
            live = entry is not None and entry[1] >= cutoff
            if not live and len(self._entries) >= self._max_entries:
                self._evict_locked(now)
            new_val = fn(entry[0] if live else None)
            self._entries[key] = (new_val, now)
            self._entries.move_to_end(key)
            return new_val

    def pop(self, key: str) -> T | None:
        now = time.monotonic()
        cutoff = now - self._ttl
        with self._lock:
            entry = self._entries.pop(key, None)
        if entry is None or entry[1] < cutoff:
            return None
        return entry[0]

    def live_size(self) -> int:
        now = time.monotonic()
        cutoff = now - self._ttl
        with self._lock:
            return sum(1 for _, ts in self._entries.values() if ts >= cutoff)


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
        self._retry_counters: _TTLCache[int] = _TTLCache(
            RETRY_COUNTER_TTL_SECONDS, RETRY_COUNTER_MAX_ENTRIES
        )
        self._prompt_dedup: _TTLCache[str] = _TTLCache(
            PROMPT_DEDUP_TTL_SECONDS, PROMPT_DEDUP_MAX_ENTRIES
        )
        self._pending_warnings: _TTLCache[list[str]] = _TTLCache(
            PENDING_WARNING_TTL_SECONDS, PENDING_WARNING_MAX_ENTRIES
        )
        self._subagent_sessions: _TTLCache[bool] = _TTLCache(
            SUBAGENT_CACHE_TTL_SECONDS, SUBAGENT_CACHE_MAX_ENTRIES
        )
        self._prompt_turns: _TTLCache[str] = _TTLCache(
            RETRY_COUNTER_TTL_SECONDS, RETRY_COUNTER_MAX_ENTRIES
        )
        self._skip_lock = threading.Lock()
        self._skip_counts: dict[str, int] = {}
        self._retry_alerts = 0
        self._retry_alert_deduped = 0

    def _record_skip(self, reason: str) -> None:
        with self._skip_lock:
            self._skip_counts[reason] = self._skip_counts.get(reason, 0) + 1

    def _record_retry_alert(self) -> None:
        with self._skip_lock:
            self._retry_alerts += 1

    def _record_retry_alert_deduped(self) -> None:
        with self._skip_lock:
            self._retry_alert_deduped += 1

    def skip_stats(self) -> dict[str, Any]:
        """Process-local snapshot of hook skip counts by reason (no DB write)."""
        with self._skip_lock:
            return {
                "skip_reasons": dict(sorted(self._skip_counts.items())),
                "retry_alerts": self._retry_alerts,
                "retry_alert_deduped": self._retry_alert_deduped,
                "retry_counters_live": self._retry_counters.live_size(),
            }

    def _bump_retry_counter(self, counter_key: str) -> int:
        return self._retry_counters.update(
            counter_key, lambda cur: 1 if cur is None else cur + 1
        )

    def retry_counter_size(self) -> int:
        return self._retry_counters.live_size()

    def _is_duplicate_prompt(self, session_key: str, prompt_hash: str) -> bool:
        """Return True when ``session_key`` already injected preflight for ``prompt_hash``.

        Antigravity fires ``PreInvocation`` before every model call within the same user
        turn (e.g. after every tool step). Deduplicating by ``lastUserInput`` ensures
        preflight activation and context injection run once per user turn rather than
        flooding the trajectory on every tool loop.
        """
        if not session_key or not prompt_hash:
            return False
        matched = False

        def _check_and_set(cur: str | None) -> str:
            nonlocal matched
            if cur == prompt_hash:
                matched = True
            return prompt_hash

        self._prompt_dedup.update(session_key, _check_and_set)
        return matched

    def _queue_pending_warnings(self, session_key: str, warnings: list[str]) -> None:
        if not session_key or not warnings:
            return
        self._pending_warnings.update(
            session_key, lambda cur: list(dict.fromkeys([*(cur or []), *warnings]))
        )

    def _pop_pending_warnings(self, session_key: str) -> list[str]:
        if not session_key:
            return []
        return self._pending_warnings.pop(session_key) or []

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
        if session_key:
            self._subagent_sessions.set(session_key, True)

    def _is_cached_subagent(self, session_key: str) -> bool:
        return bool(session_key and self._subagent_sessions.get(session_key, touch=True))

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
                self._record_skip(SKIP_BYPASS_WORKSPACE)
                return self._fail_open_response(client, event)

            session_id = str(
                payload.get("session_id")
                or payload.get("thread_id")
                or payload.get("conversationId")
                or ""
            )
            turn_id = str(payload.get("turn_id") or "")
            if session_id:
                key = f"{client}:{session_id}"
                if event == "UserPromptSubmit":
                    self._prompt_turns.set(key, turn_id or uuid.uuid4().hex)
                elif event in {"Stop", "SessionEnd", "SessionStart"} and is_antigravity_client(client):
                    self._prompt_dedup.pop(key)
                    self._prompt_turns.pop(key)
                elif event == "PreToolUse" and not turn_id:
                    turn_id = self._prompt_turns.get(key, touch=True) or ""
            if event == "UserPromptSubmit":
                return self._handle_prompt(client, session_id, turn_id, payload)
            if event == "PreInvocation" and is_antigravity_client(client):
                return self._handle_antigravity_pre_invocation(client, session_id, turn_id, payload)
            if event == "PreToolUse":
                return self._handle_pre_tool(client, session_id, turn_id, payload)
            if event in {"Stop", "SessionEnd", "SessionStart"}:
                return self._handle_session_lifecycle(client, event, session_id, payload)
            self._record_skip(SKIP_UNHANDLED_EVENT)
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
        return resolve_project_from_workspace(
            raw_cwd,
            self.runtime.cfg.sessions.triage.workspace_project_rules,
            fallback="generic",
            use_basename_fallback=True,
        )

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
            self._record_skip(SKIP_SUBAGENT)
            return self._antigravity_inject("\n".join(pending_warnings)) if pending_warnings else {}
        prompt_hash = canonical_hash({"prompt": prompt, "turn": turn_id}) if prompt else ""

        blocks: list[str] = []
        if prompt and self._is_duplicate_prompt(session_key, prompt_hash):
            self._record_skip(SKIP_DUPLICATE_PROMPT)
        elif prompt:
            # The same prompt can recur after a different prompt or a Stop.
            # Only the first invocation in this turn creates a fallback identity.
            turn_id = turn_id or f"agy-{uuid.uuid4().hex}"
            if session_key:
                self._prompt_turns.set(session_key, turn_id)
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
            self._record_skip(SKIP_EMPTY_PROMPT)
            return {"continue": True}
        session_key = f"{client}:{session_id}" if session_id else ""
        # Tier 2 degrade: subagents / dispatched workers skip preflight injection & receipts
        if self._is_subagent_request(session_key, payload, prompt=prompt):
            self._record_skip(SKIP_SUBAGENT)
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
        tool_input = payload.get("tool_input")
        if tool_input is None:
            tool_input = payload.get("input")
        if tool_input is None:
            tool_input = tool_call.get("args", {})
        if not tool_name or tool_name in READONLY_TOOLS:
            self._record_skip(SKIP_READONLY_TOOL if tool_name else SKIP_MISSING_TOOL)
            return self._fail_open_response(client, "PreToolUse")

        hard_gates = self.runtime.policies.get_hard_gates()
        # The top-level switch is the master switch of the observational gates: off means
        # no high-risk observation and no retry observation (the hook stays fail-open).
        if not hard_gates.get("enabled", True):
            self._record_skip(SKIP_HARD_GATES_DISABLED)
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
            fp = canonical_hash({"tool": tool_name, "input": tool_input})
            counter_key = f"{client}:{session_id}:{turn_id}:{tool_name}:{fp}"
            count = self._bump_retry_counter(counter_key)
            if count == alert_at:
                # The hook sees the same tool and the same input again; it cannot see why the
                # last call failed, so it says exactly that instead of claiming a known cause.
                msg = (
                    f"同一工具 `{tool_name}` 相同输入在本轮已累计尝试 {count} 次（提醒阈值 {alert_at}），"
                    "触发反偷懒死循环保护：相同输入不会带来新信息，请先核对上一次的结果与根因，"
                    "或换用不同输入 / 专用方案。"
                )
                warnings.append(f"[ai-flywheel·死循环保护] {msg}")
                self._record_retry_alert()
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
            elif count > alert_at:
                # Same fingerprint already alerted once this turn: stay quiet until a new turn.
                self._record_retry_alert_deduped()
        else:
            if benign:
                self._record_skip(SKIP_BENIGN_TOOL)
            elif is_readonly_cmd and not warnings:
                self._record_skip(SKIP_READONLY_COMMAND)
            elif not breaker.get("enabled", True):
                self._record_skip(SKIP_BREAKER_DISABLED)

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
            self._record_skip(SKIP_NO_SESSION_ID)
            return self._fail_open_response(client, event)
        session_key = f"{client}:{session_id}"
        # Tier 2 degrade: subagents / dispatched workers never register standalone sessions
        if self._is_subagent_request(session_key, payload):
            self._record_skip(SKIP_SUBAGENT)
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
            if client == "codex" and str(payload.get("source") or "").lower() == "compact":
                return {
                    "continue": True,
                    "hookSpecificOutput": {
                        "hookEventName": "SessionStart",
                        "additionalContext": (
                            "压缩后先从原始指令和交接记录恢复交付范围、排除项、授权边界、"
                            "停止条件与未决项。以用户最新更正为准，缺失授权时暂停对应动作。"
                        ),
                    },
                }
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
