"""Deterministic grouping and evidence-graded advisory for live retro clues.

Normalizes dynamic attempt counts so repeated retry-loop alerts for the same tool
collapse into a single group, and derives a concise 1-line action recommendation from the
signal's own kind and evidence fields plus the ``hard_gates`` configuration — at zero token
cost.

Two things this module deliberately does not do: it never grades a clue "high value" because
its summary contains a broad word such as 证据 / 根因 / 验证 (a keyword is a prompt to look,
not a finding), and it never links a clue to a personal red line by matching words in
``user_preferences.non_negotiables`` — a retro item carries no field that could confirm which
preference applies, so ``matched_preference`` stays empty.
"""
from __future__ import annotations

import re
from typing import Any

from ai_flywheel.models import RetroItem, SignalKind

#: Built-in read-only / inspection tools that never mutate state. Browser
#: observation, polling and inspection tools belong here: a page snapshot or a
#: "wait for text" call repeated in a turn is normal polling, not a retry loop.
READONLY_TOOLS_LOWER: frozenset[str] = frozenset(
    {
        "read_file",
        "read",
        "glob",
        "grep",
        "ls",
        "view_image",
        "list_dir",
        "find_by_name",
        "grep_search",
        "list_resources",
        "read_resource",
        "browser_snapshot",
        "browser_evaluate",
        "browser_wait_for",
        "browser_take_screenshot",
        "navigate_page",
        "list_pages",
        "take_snapshot",
        "take_screenshot",
        "wait_for",
        "get_page",
        "list_console_messages",
        "list_network_requests",
    }
)

#: Text/file editing tools whose content often legitimately contains SQL/shell text
#: (e.g. ``DELETE FROM`` or ``rm -rf`` inside tests, migrations, or docs).
TEXT_EDIT_TOOLS_LOWER: frozenset[str] = frozenset(
    {
        "edit",
        "write",
        "multiedit",
        "edit_file",
        "write_file",
        "replace_file_content",
        "multi_replace_file_content",
        "notebookedit",
    }
)

#: Plain-text tools: they carry text payloads and never execute a command.
PLAIN_TEXT_TOOLS_LOWER: frozenset[str] = frozenset({"structuredoutput"})

#: Tools that never execute a command, whatever text passes through them.
NON_EXECUTION_TOOLS_LOWER: frozenset[str] = TEXT_EDIT_TOOLS_LOWER | PLAIN_TEXT_TOOLS_LOWER

#: Default command-execution tool patterns (case-insensitive substrings). Only a
#: tool matching one of these can raise a ``high_risk_tool`` signal, so a
#: structured-output payload or a document edit mentioning ``rm -rf`` stays quiet.
DEFAULT_COMMAND_TOOL_PATTERNS: tuple[str, ...] = (
    "bash",
    "exec_command",
    "run_command",
    "exec",
    "command",
    "powershell",
    "pwsh",
    "cmd",
    "shell",
    "terminal",
    "kubectl",
    "dbx",
    "sql",
)

#: Benign tool name fragments (plan/todo tracking, read-only MCP query tools and
#: browser observation) that naturally fire repeatedly in a turn and should not
#: trip retry-loop alerts.
BENIGN_TOOL_PATTERNS: tuple[str, ...] = (
    "update_plan",
    "update_goal",
    "todo_write",
    "todowrite",
    "task_boundary",
    "wait_agent",
    "listagents",
    "toolsearch",
    "list_sessions",
    "list_resources",
    "get_status",
    "browser_snapshot",
    "browser_evaluate",
    "browser_wait_for",
    "browser_take_screenshot",
    "navigate_page",
    "list_pages",
    "take_snapshot",
    "take_screenshot",
    "wait_for",
    "get_page",
    "list_console_messages",
    "list_network_requests",
    "structuredoutput",
    "__list_",
    "__get_",
    "__read_",
    "__search_",
    "__find_",
)

_RETRY_COUNT_ZH_RE = re.compile(r"已(?:连续|累计)尝试\s*(\d+)\s*次")
_RETRY_COUNT_EN_RE = re.compile(r"\battempt[s]?\s*[:=#]?\s*(\d+)\b", re.IGNORECASE)
_HIGH_RISK_PATTERN_RE = re.compile(r"高危命令模式\s*[`'\"]?([^`'\"（(]+)[`'\"]?")


def is_benign_tool(tool_name: str | None, extra_ignore: list[str] | None = None) -> bool:
    """Return True for read-only / status / plan tools exempt from retry-loop noise."""
    raw = (tool_name or "").strip().lower()
    if not raw:
        return False
    if raw in READONLY_TOOLS_LOWER:
        return True
    if extra_ignore:
        for entry in extra_ignore:
            token = str(entry or "").strip().lower()
            if not token:
                continue
            # Short single-word entries (e.g. ``read``, ``glob``) match exact or
            # segment-delimited names only, never inside unrelated words like
            # ``thread_exec_command``.
            if len(token) <= 4 and "_" not in token and "-" not in token:
                if raw == token or raw.endswith(f"__{token}") or raw.endswith(f"_{token}"):
                    return True
            elif raw == token or token in raw:
                return True
    return any(pat in raw for pat in BENIGN_TOOL_PATTERNS)


def is_text_edit_tool(tool_name: str | None) -> bool:
    """Return True when the tool edits source/text files rather than executing commands."""
    raw = (tool_name or "").strip().lower()
    return bool(raw and raw in TEXT_EDIT_TOOLS_LOWER)


def is_command_tool(tool_name: str | None, patterns: list[str] | tuple[str, ...] | None = None) -> bool:
    """Return True only for tools that execute commands.

    ``patterns`` comes from ``hard_gates.command_tool_patterns`` (matched
    case-insensitively as a whole name or a substring); the built-in defaults
    apply when it is missing or empty. Text editors and plain-text tools are
    never command tools, so SQL or shell text inside their payload is not an
    executed high-risk command.
    """
    raw = (tool_name or "").strip().lower()
    if not raw or raw in NON_EXECUTION_TOOLS_LOWER:
        return False
    tokens = patterns if isinstance(patterns, (list, tuple)) and patterns else DEFAULT_COMMAND_TOOL_PATTERNS
    for entry in tokens:
        token = str(entry or "").strip().lower()
        if token and (raw == token or token in raw):
            return True
    return False


def normalize_retro_summary(summary: str) -> str:
    """Strip variable retry counts so attempt 3/4/5 collapse into one canonical summary."""
    text = (summary or "").strip()
    text = _RETRY_COUNT_ZH_RE.sub("已连续尝试 N 次", text)
    text = _RETRY_COUNT_EN_RE.sub("attempt N", text)
    return re.sub(r"\s+", " ", text)


def extract_retry_attempt(item: RetroItem) -> int:
    """Extract numeric attempt count from detail or summary (0 when unavailable)."""
    detail = item.detail if isinstance(item.detail, dict) else {}
    raw_attempt = detail.get("attempt")
    if isinstance(raw_attempt, int) and raw_attempt > 0:
        return raw_attempt
    if isinstance(raw_attempt, str) and raw_attempt.isdigit():
        return int(raw_attempt)
    m = _RETRY_COUNT_ZH_RE.search(item.summary or "")
    if m:
        return int(m.group(1))
    m = _RETRY_COUNT_EN_RE.search(item.summary or "")
    if m:
        return int(m.group(1))
    return 0


def _extract_high_risk_pattern(item: RetroItem) -> str:
    detail = item.detail if isinstance(item.detail, dict) else {}
    pat = str(detail.get("pattern") or "").strip()
    if pat:
        return pat
    m = _HIGH_RISK_PATTERN_RE.search(item.summary or "")
    return m.group(1).strip() if m else ""


def build_retro_group_key(item: RetroItem) -> str:
    """Canonical grouping key independent of dynamic retry attempt numbers."""
    kind = item.kind.value if isinstance(item.kind, SignalKind) else str(item.kind)
    tool = (item.tool_name or "").strip().lower()
    norm = normalize_retro_summary(item.summary)
    if kind == SignalKind.RETRY_LOOP.value and tool:
        return f"retry_loop::{tool}"
    if kind == SignalKind.HIGH_RISK_TOOL.value and tool:
        pattern = _extract_high_risk_pattern(item).lower()
        return f"high_risk_tool::{tool}::{pattern or norm}"
    return f"{kind}::{norm}"


def _has_evidence_fields(item: RetroItem) -> bool:
    """True when the clue carries something that can be checked: a rule id or evidence detail."""
    if str(item.rule_id or "").strip():
        return True
    detail = item.detail if isinstance(item.detail, dict) else {}
    for key in ("evidence", "outcome_id", "check", "check_name", "pattern", "attempt"):
        value = detail.get(key)
        if isinstance(value, str) and value.strip():
            return True
        if isinstance(value, (list, tuple)) and any(str(entry or "").strip() for entry in value):
            return True
        if isinstance(value, int) and not isinstance(value, bool):
            return True
    return False


#: Broad words that suggest a clue is about evidence or root causes. They never make a clue
#: high-value on their own: an ordinary summary can contain any of them.
EVIDENCE_KEYWORDS: tuple[str, ...] = (
    "未经验证",
    "更正",
    "推翻",
    "实测",
    "断言",
    "证据",
    "权威",
    "根因",
    "复发",
)


def advise_retro_item(
    item: RetroItem,
    hard_gates: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Generate a concise, evidence-based action recommendation for a retro clue.

    The recommendation comes from the signal's own kind and evidence fields and from the
    ``hard_gates`` configuration. It takes no user preferences on purpose: a retro item
    carries no field that could confirm which preference applies, so ``matched_preference``
    is always empty.
    """
    gates = hard_gates if isinstance(hard_gates, dict) else {}
    breaker_cfg = gates.get("retry_breaker") if isinstance(gates.get("retry_breaker"), dict) else {}
    extra_ignore = breaker_cfg.get("ignore_tools") if isinstance(breaker_cfg.get("ignore_tools"), list) else []

    kind = item.kind.value if isinstance(item.kind, SignalKind) else str(item.kind)
    tool = (item.tool_name or "").strip()
    summary = (item.summary or "").strip()
    summary_low = summary.lower()
    attempt = extract_retry_attempt(item)
    group_key = build_retro_group_key(item)
    norm_summary = normalize_retro_summary(summary)

    # 1. Benign read-only / plan-update tool false positive on retry_loop
    if kind == SignalKind.RETRY_LOOP.value and is_benign_tool(tool, extra_ignore):
        return {
            "group_key": group_key,
            "normalized_summary": norm_summary,
            "attempt": attempt,
            "verdict": "ignore",
            "verdict_label": "建议忽略（工具噪音）",
            "recommended_action": "dismissed",
            "reason": "属计划/只读类工具正常高频调用，非死循环，建议整组忽略。",
            "matched_preference": "",
        }

    # 2. A tool that does not execute commands (text editor, plain-text output,
    #    anything outside the command-tool patterns) tripping a high-risk
    #    SQL/shell text pattern
    if kind == SignalKind.HIGH_RISK_TOOL.value and not is_command_tool(
        tool, gates.get("command_tool_patterns")
    ):
        is_editor = is_text_edit_tool(tool)
        return {
            "group_key": group_key,
            "normalized_summary": norm_summary,
            "attempt": attempt,
            "verdict": "ignore",
            "verdict_label": "建议忽略（编辑误报）" if is_editor else "建议忽略（非执行工具误报）",
            "recommended_action": "dismissed",
            "reason": (
                "仅为编辑源码/文本命中关键词，未实际执行命令，建议整组忽略。"
                if is_editor
                else "工具不属于命令执行类，命中关键词不代表执行了高危命令，建议整组忽略。"
            ),
            "matched_preference": "",
        }

    # 3. Genuine execution-tool high-risk alert
    if kind == SignalKind.HIGH_RISK_TOOL.value:
        return {
            "group_key": group_key,
            "normalized_summary": norm_summary,
            "attempt": attempt,
            "verdict": "review",
            "verdict_label": "建议核对边界",
            "recommended_action": "resolved",
            "reason": "执行工具命中高危模式，确认授权范围与备份后标已处理。",
            "matched_preference": "",
        }

    # 4. Genuine execution-tool retry loop
    if kind == SignalKind.RETRY_LOOP.value:
        return {
            "group_key": group_key,
            "normalized_summary": norm_summary,
            "attempt": attempt,
            "verdict": "review",
            "verdict_label": "建议查根因",
            "recommended_action": "resolved",
            "reason": "执行工具同输入反复重试，确认是否为环境/脚本坑后决定留存或忽略。",
            "matched_preference": "",
        }

    # 5. Blocker: a specific kind, graded by the kind itself.
    if kind == SignalKind.BLOCKER.value:
        return {
            "group_key": group_key,
            "normalized_summary": norm_summary,
            "attempt": attempt,
            "verdict": "review",
            "verdict_label": "建议核对阻塞",
            "recommended_action": "resolved",
            "reason": "执行受阻记录，若已形成解法可保留沉淀，否则直接忽略。",
            "matched_preference": "",
        }

    # 6. An explicit missing-evidence or recurrence signal: the kind is the finding.
    is_missing_evidence = kind == SignalKind.MISSING_EVIDENCE.value
    is_evidenced_recurrence = kind == SignalKind.RULE_RECURRENCE.value and _has_evidence_fields(item)
    if is_missing_evidence or is_evidenced_recurrence:
        what = "缺证" if is_missing_evidence else "规则复发"
        return {
            "group_key": group_key,
            "normalized_summary": norm_summary,
            "attempt": attempt,
            "verdict": "keep",
            "verdict_label": "高价值 · 建议留存",
            "recommended_action": "promote",
            "reason": (
                f"收到明确的{what}信号（{kind}），建议留存：可点击「转入错题观察池」直接沉淀，"
                "或保持待处理随下次批次自动带入。"
            ),
            "matched_preference": "",
        }

    # 7. A recurrence signal with no rule and no evidence field cannot be checked yet.
    if kind == SignalKind.RULE_RECURRENCE.value:
        return {
            "group_key": group_key,
            "normalized_summary": norm_summary,
            "attempt": attempt,
            "verdict": "review",
            "verdict_label": "建议核对证据",
            "recommended_action": "resolved",
            "reason": "信号类型为规则复发，但未携带规则或证据字段：先核对是哪条规则、证据在哪里，再决定留存或忽略。",
            "matched_preference": "",
        }

    # 8. Any other clue whose summary merely contains an evidence word: look, do not conclude.
    if any(kw in summary_low for kw in EVIDENCE_KEYWORDS):
        return {
            "group_key": group_key,
            "normalized_summary": norm_summary,
            "attempt": attempt,
            "verdict": "review",
            "verdict_label": "关键词命中 · 建议人工核对",
            "recommended_action": "resolved",
            "reason": "摘要出现实证类关键词，但信号类型不是缺证或复发：先人工核对是否值得留存，无复用价值可直接忽略。",
            "matched_preference": "",
        }

    return {
        "group_key": group_key,
        "normalized_summary": norm_summary,
        "attempt": attempt,
        "verdict": "review",
        "verdict_label": "建议快速确认",
        "recommended_action": "resolved",
        "reason": "核对是否包含可复用经验；无复用价值可直接忽略。",
        "matched_preference": "",
    }
