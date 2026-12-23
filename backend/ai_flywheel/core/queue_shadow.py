"""Read-only shadow ordering of the distill queue against risk / correction signals.

The real claim order (``QueueRepoMixin.list_queued_items_prioritized``) is NOT changed
here. This module only produces a side-by-side comparison so operators can see what a
signal-aware order would do before any claim behaviour is switched:

* high-risk tool signals rank first (risk priority is protected),
* user corrections rank above pure operation retries,
* signals are aggregated by parent session (a child session's signal counts for its
  parent task),
* every entry keeps its original rank, shadow rank and the reason for both.

It is executable as a CLI and opens SQLite strictly read-only (``mode=ro``)::

    python -m ai_flywheel.core.queue_shadow --db <path/to/flywheel.db> [--limit 200] [--client CLIENT]
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from ai_flywheel.core.queue_compaction import split_dialogue_turns
from ai_flywheel.models import SignalKind
from ai_flywheel.storage.db.queue_repo import QueueRepoMixin

SIGNAL_HIGH_RISK = "high_risk"
SIGNAL_CORRECTION = "correction"
SIGNAL_RETRY = "retry"

# Conservative shadow hints. Only inspect user turns, never tool output or generated prose.
_CORRECTION = re.compile(
    r"纠偏|纠正|更正|不对[，。！, !]|你(?:理解错|搞错|误解)|我(?:说的|要的)是|"
    r"不是(?:让你|这个|要)|精简过头|太多噪音|停止继续|我只需要|别再|不要再|"
    r"\b(?:user correction|you misunderstood|that.s not what I asked)\b",
    re.IGNORECASE,
)


def correction_turns(text: str) -> int:
    count = 0
    for turn in split_dialogue_turns(text):
        role, _, message = turn.partition("]")
        if role.lower() not in ("[user", "[human"):
            continue
        message = message.strip()
        if message.startswith(("<", "# AGENTS.md")):
            continue
        if _CORRECTION.search(message):
            count += 1
    return count


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(key, default)
    return getattr(obj, key, default)


def classify_signal(kind: Any, summary: str = "", detail: Mapping[str, Any] | None = None) -> str:
    """Keep risk and retry evidence distinct from explicit user corrections."""
    raw_kind = kind.value if hasattr(kind, "value") else str(kind or "")
    if raw_kind == SignalKind.HIGH_RISK_TOOL.value:
        return SIGNAL_HIGH_RISK
    if raw_kind == SignalKind.RETRY_LOOP.value:
        return SIGNAL_RETRY
    data = detail if isinstance(detail, Mapping) else {}
    if (
        data.get("signal_class") in ("correction", "user_correction")
        or data.get("correction") is True
        or data.get("user_correction") is True
        or _CORRECTION.search(summary)
    ):
        return SIGNAL_CORRECTION
    return "other"


def build_parent_map(
    items: Iterable[Any],
    *,
    session_parents: Mapping[str, str] | None = None,
    extra_parents: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Map every known ``session_key`` to its declared parent session key."""
    parents: dict[str, str] = {}
    for session_key, parent in (session_parents or {}).items():
        key = str(session_key or "").strip()
        parent_key = str(parent or "").strip()
        if key and parent_key and key != parent_key:
            parents[key] = parent_key
    for item in items or []:
        key = str(_get(item, "session_key", "") or "").strip()
        parent_key = str(_get(item, "parent_session_key", "") or "").strip()
        if key and parent_key and key != parent_key:
            parents[key] = parent_key
    for key, parent in (extra_parents or {}).items():
        key_s = str(key or "").strip()
        parent_s = str(parent or "").strip()
        if key_s and parent_s and key_s != parent_s:
            parents[key_s] = parent_s
    return parents


def resolve_root(session_key: str, parent_map: Mapping[str, str]) -> str:
    """Follow ``parent_map`` to the root session key, guarding against cycles."""
    current = str(session_key or "").strip()
    seen: set[str] = {current}
    while True:
        parent = str(parent_map.get(current) or "").strip()
        if not parent or parent == current or parent in seen:
            return current
        seen.add(parent)
        current = parent


def aggregate_signals_by_root(
    signals: Iterable[Any],
    parent_map: Mapping[str, str],
) -> dict[str, dict[str, Any]]:
    """Aggregate signal counts per root session key (parent task)."""
    aggregated: dict[str, dict[str, Any]] = {}
    for signal in signals or []:
        status = str(_get(signal, "status", "") or "").strip().lower()
        if status and status not in {"open", "in_review"}:
            continue
        session_key = str(_get(signal, "session_key", "") or "").strip()
        if not session_key:
            continue
        root = resolve_root(session_key, parent_map)
        bucket = aggregated.setdefault(
            root,
            {"high_risk": 0, "correction": 0, "retry": 0, "retro_ids": []},
        )
        detail = _get(signal, "detail", {}) or {}
        if not isinstance(detail, Mapping):
            detail = {}
        kind = _get(signal, "kind", "")
        summary = str(_get(signal, "summary", "") or "")
        signal_class = classify_signal(kind, summary, detail)
        if signal_class == "other":
            continue
        bucket[signal_class] += 1
        retro_id = str(_get(signal, "retro_id", "") or "").strip()
        if retro_id:
            bucket["retro_ids"].append(retro_id)
    return aggregated


def _tier_and_reason(stats: Mapping[str, Any], root: str) -> tuple[int, str]:
    if int(stats.get("high_risk", 0)) > 0:
        return 0, f"high_risk_signal(parent={root}, count={int(stats['high_risk'])})"
    if int(stats.get("correction", 0)) > 0:
        return 1, f"correction_signal(parent={root}, count={int(stats['correction'])})"
    if int(stats.get("retry", 0)) > 0:
        # Pure operation retry is not a promotion reason: keep its original position.
        return 2, f"retry_only_no_promotion(parent={root}, count={int(stats['retry'])})"
    return 2, "no_signal_original_order"


def build_shadow_comparison(
    items: Sequence[Any],
    signals: Sequence[Any],
    *,
    parent_map: Mapping[str, str] | None = None,
    session_parents: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Build a read-only shadow ranking for the queue items in their original order.

    ``items`` must already be in the real claim order (highest priority first). The
    result carries both orders and per-item original/shadow rank plus reasons.
    """
    parents = build_parent_map(items, session_parents=session_parents, extra_parents=parent_map)
    aggregated = aggregate_signals_by_root(signals, parents)
    empty_stats = {"high_risk": 0, "correction": 0, "retry": 0, "retro_ids": []}

    records: list[dict[str, Any]] = []
    for index, item in enumerate(items, start=1):
        session_key = str(_get(item, "session_key", "") or "").strip()
        parent_key = str(_get(item, "parent_session_key", "") or "").strip()
        root = resolve_root(session_key or parent_key, parents)
        stats = aggregated.get(root, empty_stats)
        tier, shadow_reason = _tier_and_reason(stats, root)
        priority = str(_get(item, "priority", "") or "")
        if priority == "P0_CORE" and tier > 0:
            tier, shadow_reason = 0, "protected_core_priority"
        enqueued_at = str(_get(item, "enqueued_at", "") or "")
        records.append(
            {
                "queue_id": str(_get(item, "queue_id", "") or ""),
                "session_key": session_key,
                "parent_session_key": parent_key,
                "root_session_key": root,
                "priority": priority,
                "status": str(
                    _get(item, "status", "") or ""
                ),
                "original_rank": index,
                "original_reason": f"priority={priority};enqueued_at={enqueued_at}",
                "shadow_reason": shadow_reason,
                "signal_tier": tier,
                "signals": {
                    "high_risk": int(stats.get("high_risk", 0)),
                    "correction": int(stats.get("correction", 0)),
                    "retry": int(stats.get("retry", 0)),
                    "retro_ids": list(stats.get("retro_ids") or []),
                },
            }
        )

    def rank_key(entry: dict[str, Any]) -> tuple[int, int, int]:
        # Repeated explicit corrections outrank a lone hint, never a protected item.
        tier = entry["signal_tier"]
        corrections = entry["signals"]["correction"] if tier == 1 else 0
        return tier, -corrections, entry["original_rank"]

    ordered = sorted(records, key=rank_key)
    for shadow_rank, entry in enumerate(ordered, start=1):
        entry["shadow_rank"] = shadow_rank
        entry["rank_delta"] = entry["original_rank"] - shadow_rank
        entry["moved"] = entry["shadow_rank"] != entry["original_rank"]

    changed = sum(1 for entry in ordered if entry["moved"])
    return {
        "read_only": True,
        "original_order": [entry["queue_id"] for entry in records],
        "shadow_order": [entry["queue_id"] for entry in ordered],
        "changed_count": changed,
        "items": ordered,
    }


def _connect_readonly(db_path: str | Path) -> sqlite3.Connection:
    path = Path(db_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"database not found: {path}")
    conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def load_from_db(
    db_path: str | Path,
    *,
    limit: int = 200,
    include_subagents: bool = False,
    client: str = "",
) -> dict[str, Any]:
    """Read queued items, retro signals and parent links from SQLite read-only."""
    subagent_filter = "" if include_subagents else " AND is_subagent = 0"
    client_filter = " AND client = ?" if client else ""
    item_sql = f"""
        SELECT queue_id, session_key, parent_session_key, status, priority, enqueued_at
        FROM distill_queue
        WHERE status = ?{subagent_filter}{client_filter}
        ORDER BY {QueueRepoMixin.QUEUE_PRIORITY_ORDER_SQL} ASC, enqueued_at ASC
        LIMIT ?
    """
    conn = _connect_readonly(db_path)
    try:
        conn.execute("BEGIN")
        params = ["queued", *([client] if client else []), max(1, int(limit))]
        items = [dict(row) for row in conn.execute(item_sql, params)]
        signals = []
        # The display limit and subagent flag restrict candidates, not their evidence.
        for row in conn.execute(
            """
            SELECT session_key, json_extract(payload_json, '$.chunk_text') AS dialogue
            FROM distill_queue WHERE status = 'queued' AND json_valid(payload_json)
            """
        ):
            for _ in range(correction_turns(str(row["dialogue"] or ""))):
                signals.append({"session_key": row["session_key"], "detail": {"user_correction": True}})
        for row in conn.execute(
            """
            SELECT retro_id, session_key, kind, summary, detail_json, status
            FROM retro_queue WHERE status IN ('open', 'in_review')
            """
        ):
            entry = dict(row)
            try:
                entry["detail"] = json.loads(entry.pop("detail_json") or "{}")
            except ValueError:
                entry["detail"] = {}
            signals.append(entry)
        parents = dict(conn.execute(
            """
            SELECT session_key, json_extract(metadata_json, '$.parent_session_key')
            FROM sessions WHERE json_valid(metadata_json)
            AND json_extract(metadata_json, '$.parent_session_key') IS NOT NULL
            """
        ))
        parents.update(conn.execute(
            "SELECT session_key, parent_session_key FROM distill_queue "
            "WHERE parent_session_key <> '' ORDER BY updated_at ASC"
        ))
    finally:
        conn.close()
    return build_shadow_comparison(items, signals, session_parents=parents)


def _format_text(result: Mapping[str, Any]) -> str:
    lines = [
        f"read_only={result['read_only']} changed={result['changed_count']}",
        "shadow order:",
    ]
    for entry in result["items"]:
        marker = "*" if entry["moved"] else " "
        lines.append(
            f"{marker} #{entry['shadow_rank']:>2} (was #{entry['original_rank']:>2}) "
            f"{entry['queue_id']} priority={entry['priority']} {entry['shadow_reason']}"
        )
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m ai_flywheel.core.queue_shadow",
        description="Read-only shadow ranking of the distill queue against risk/correction signals.",
    )
    parser.add_argument("--client", default="", help="Compare only this client.")
    parser.add_argument("--db", required=True, help="Path to the SQLite database (opened read-only).")
    parser.add_argument("--limit", type=int, default=200, help="Maximum queued items to compare.")
    parser.add_argument(
        "--include-subagents",
        action="store_true",
        help="Include subagent queue items (excluded by default, like the real claim).",
    )
    parser.add_argument("--text", action="store_true", help="Human-readable summary instead of JSON.")
    args = parser.parse_args(list(argv) if argv is not None else None)
    result = load_from_db(
        args.db, limit=args.limit, include_subagents=args.include_subagents, client=args.client
    )
    if args.text:
        print(_format_text(result))
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI entry
    sys.exit(main())
