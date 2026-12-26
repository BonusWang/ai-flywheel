#!/usr/bin/env python
"""Read-only replay: what the lean knowledge scope rules would keep out of past preflights.

Every persisted preflight receipt records the project it ran for and the knowledge
pointers it injected (``preflight_receipts.payload_json``; the task text itself is
never stored, only its fingerprint). This script reads the most recent receipts of a
local run database and classifies each historical pointer against the index
(``knowledge_fts.project_id``) and the card ledger (``knowledge_card_metrics``), so a
maintainer can see, before flipping the switch, how many past pointers the lean rules
would have excluded and how many receipts would have been left with no pointer at all.
It is an "if the rules had been on then" replay, nothing more:

- the database is opened read-only (``mode=ro`` URI plus ``PRAGMA query_only=ON``); the
  script writes no row, records no surface, and touches no knowledge base;
- each pointer falls in exactly one class, decided in this order: ``unscoped`` (no
  ``project_id``) -> ``cross_project`` (another project, or any project when the
  request named none) -> ``zero_help`` (high-exposure card never helped or cited) ->
  ``same_project`` / ``generic`` (kept);
- zero-help is judged on the ledger as it reads now; a receipt does not store the
  counters of its own moment, so a card that crossed the threshold later counts here
  too;
- side files: SQLite's WAL read path may create the empty ``-wal`` / ``-shm``
  companions next to a WAL-mode database; the database file itself is not modified.

Usage::

    python scripts/replay_knowledge_scope.py                     # flywheel.yaml data_dir, 500 receipts
    python scripts/replay_knowledge_scope.py --db path/to/flywheel.db --limit 1000
    python scripts/replay_knowledge_scope.py --list-unscoped      # print the legacy-unscoped inventory
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Mapping

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from ai_flywheel.config import LeanContextConfig  # noqa: E402
from ai_flywheel.storage.db.knowledge_repo import (  # noqa: E402
    KNOWLEDGE_SCOPE_GENERIC,
    KNOWLEDGE_SCOPE_SAME_PROJECT,
    knowledge_scope_class,
    knowledge_scope_exclusion,
    list_legacy_unscoped_documents,
)

#: Freshness states the base preflight query already keeps out, whatever the lean rules say.
_ARCHIVED_STATES = frozenset({"archived", "superseded"})

DEFAULT_RECEIPT_LIMIT = 500


def _read_config_yaml(
    config_path: str | Path | None = None,
    *,
    base_dir: str | Path | None = None,
    env: Mapping[str, str] | None = None,
) -> tuple[dict[str, Any], Path]:
    """The YAML the engine would load and the base directory relative paths resolve against.

    Found the way ``ai_flywheel.config.load_config`` finds it (explicit path, then
    ``FLYWHEEL_CONFIG``, then ``<base_dir>/flywheel.yaml``). The file is read as plain
    YAML, so nothing is validated, initialised or created. A missing file yields ``{}``.
    """
    environment = os.environ if env is None else env
    base = Path(base_dir).resolve() if base_dir is not None else Path.cwd().resolve()
    if config_path is not None:
        target: Path | None = Path(config_path).resolve()
        if base_dir is None:
            base = target.parent
    elif environment.get("FLYWHEEL_CONFIG"):
        target = Path(environment["FLYWHEEL_CONFIG"]).resolve()
        if base_dir is None:
            base = target.parent
    else:
        target = base / "flywheel.yaml"
    raw: dict[str, Any] = {}
    if target.is_file():
        loaded = yaml.safe_load(target.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            raw = loaded
    return raw, base


def default_db_path(
    config_path: str | Path | None = None,
    *,
    base_dir: str | Path | None = None,
    env: Mapping[str, str] | None = None,
) -> Path:
    """``<server.data_dir>/flywheel.db`` of the flywheel.yaml the engine would load."""
    raw, base = _read_config_yaml(config_path, base_dir=base_dir, env=env)
    server = raw.get("server") if isinstance(raw.get("server"), dict) else {}
    data_dir = str(server.get("data_dir") or "./data")
    expanded = Path(os.path.expanduser(data_dir))
    resolved = expanded if expanded.is_absolute() else (base / expanded).resolve()
    return resolved / "flywheel.db"


def configured_zero_help_threshold(
    config_path: str | Path | None = None,
    *,
    base_dir: str | Path | None = None,
    env: Mapping[str, str] | None = None,
) -> tuple[int, str]:
    """The zero-help threshold in force and where it came from (``flywheel.yaml`` or the default)."""
    raw, _base = _read_config_yaml(config_path, base_dir=base_dir, env=env)
    lean = raw.get("lean_context") if isinstance(raw.get("lean_context"), dict) else {}
    value = lean.get("zero_help_surface_threshold")
    if value is not None:
        try:
            threshold = int(value)
        except (TypeError, ValueError):
            threshold = 0
        if threshold > 0:
            return threshold, "flywheel.yaml"
    return LeanContextConfig().zero_help_surface_threshold, "LeanContextConfig default"


def connect_readonly(db_path: Path) -> sqlite3.Connection:
    """A connection that cannot write the database: ``mode=ro`` URI plus ``query_only``."""
    uri = db_path.resolve().as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only=ON")
    return conn


def _payload_of(raw: Any) -> dict[str, Any]:
    try:
        payload = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def replay_knowledge_scope(
    conn: sqlite3.Connection,
    *,
    limit: int = DEFAULT_RECEIPT_LIMIT,
    zero_help_surface_threshold: int = 15,
) -> dict[str, Any]:
    """Classify the pointers of the ``limit`` most recent receipts; read-only on ``conn``.

    Returns one counter per class (``same_project``, ``generic``, ``cross_project_excluded``,
    ``unscoped_excluded``, ``zero_help_excluded``, ``not_in_index``), the ``pointers`` total,
    the ``kept`` pointers left with the rules on, how many receipts had pointers and how many
    of those would be left without any (``receipts_zeroed``), plus the same tallies split by
    whether the receipt named a project (``named_request``) or not (``generic_request``).
    """
    receipts = conn.execute(
        "SELECT project, payload_json FROM preflight_receipts ORDER BY rowid DESC LIMIT ?",
        (limit,),
    ).fetchall()
    project_by_path = {
        str(row["doc_path"]): str(row["project_id"] or "")
        for row in conn.execute("SELECT doc_path, project_id FROM knowledge_fts")
    }
    metrics_by_path = {
        str(row["doc_path"]): row
        for row in conn.execute(
            "SELECT doc_path, surface_count, helped_count, cited_count, freshness_state "
            "FROM knowledge_card_metrics"
        )
    }

    counts: Counter[str] = Counter()
    by_request: dict[str, Counter[str]] = {"named_request": Counter(), "generic_request": Counter()}
    for row in receipts:
        counts["receipts_read"] += 1
        payload = _payload_of(row["payload_json"])
        request_project = str(
            payload.get("project") if payload.get("project") is not None else (row["project"] or "")
        )
        raw_pointers = payload.get("knowledge_pointers")
        pointers = [
            str(pointer or "").strip()
            for pointer in (raw_pointers if isinstance(raw_pointers, list) else [])
            if str(pointer or "").strip()
        ]
        if not pointers:
            continue
        counts["receipts_with_pointers"] += 1
        request_class = (
            "generic_request"
            if request_project.strip().lower() in {"", "generic"}
            else "named_request"
        )
        bucket = by_request[request_class]
        bucket["receipts_with_pointers"] += 1
        kept_in_receipt = 0
        for path in pointers:
            counts["pointers"] += 1
            bucket["pointers"] += 1
            doc_project = project_by_path.get(path)
            if doc_project is None:
                # No longer in the index: neither kept nor excluded by the lean rules.
                counts["not_in_index"] += 1
                bucket["not_in_index"] += 1
                continue
            metrics = metrics_by_path.get(path)
            stats = {
                "surface_count": int(metrics["surface_count"] or 0) if metrics is not None else 0,
                "helped_count": int(metrics["helped_count"] or 0) if metrics is not None else 0,
                "cited_count": int(metrics["cited_count"] or 0) if metrics is not None else 0,
            }
            excluded = knowledge_scope_exclusion(
                doc_project,
                request_project,
                scope_filter=True,
                zero_help_surface_threshold=zero_help_surface_threshold,
                **stats,
            )
            if excluded:
                counts[excluded] += 1
                bucket[excluded] += 1
                continue
            kept_in_receipt += 1
            counts["kept"] += 1
            bucket["kept"] += 1
            scope = knowledge_scope_class(doc_project, request_project)
            if scope == KNOWLEDGE_SCOPE_GENERIC:
                counts["generic"] += 1
                bucket["generic"] += 1
            elif scope == KNOWLEDGE_SCOPE_SAME_PROJECT:
                counts["same_project"] += 1
                bucket["same_project"] += 1
            if metrics is not None and str(metrics["freshness_state"] or "") in _ARCHIVED_STATES:
                counts["kept_on_archived_card"] += 1
                bucket["kept_on_archived_card"] += 1
        if kept_in_receipt == 0:
            counts["receipts_zeroed"] += 1
            bucket["receipts_zeroed"] += 1

    result: dict[str, Any] = dict(counts)
    result["limit"] = limit
    result["zero_help_surface_threshold"] = zero_help_surface_threshold
    for name, bucket in by_request.items():
        result[name] = dict(bucket)
    return result


def format_report(
    result: Mapping[str, Any],
    *,
    db_label: str,
    threshold: int,
    threshold_source: str,
) -> list[str]:
    """The replay as printable lines: aggregate counts only, never a path or a project name."""
    kept_on_archived = int(result.get("kept_on_archived_card", 0))
    lines = [
        "knowledge scope replay (read-only)",
        f"  database: {db_label}",
        "  connection: sqlite mode=ro, query_only=ON",
        f"  receipts read: {int(result.get('receipts_read', 0))} (with knowledge pointers: "
        f"{int(result.get('receipts_with_pointers', 0))})",
        f"  rules replayed: project scope filter on; zero-help threshold {threshold} ({threshold_source})",
        "",
        f"  {'class':<34}{'pointers':>10}",
        f"  {'total':<34}{int(result.get('pointers', 0)):>10}",
        f"  {'kept: same project':<34}{int(result.get('same_project', 0)):>10}",
        f"  {'kept: generic':<34}{int(result.get('generic', 0)):>10}",
        f"  {'excluded: cross-project':<34}{int(result.get('cross_project_excluded', 0)):>10}",
        f"  {'excluded: unscoped':<34}{int(result.get('unscoped_excluded', 0)):>10}",
        f"  {'excluded: zero-help':<34}{int(result.get('zero_help_excluded', 0)):>10}",
        f"  {'undetermined: not in index':<34}{int(result.get('not_in_index', 0)):>10}",
        "",
        f"  remaining with the rules on: {int(result.get('kept', 0))}",
        f"  receipts zeroed: {int(result.get('receipts_zeroed', 0))} / "
        f"{int(result.get('receipts_with_pointers', 0))} with pointers",
        "",
        "  by request project:",
    ]
    for key, label in (("named_request", "named project"), ("generic_request", "generic / empty")):
        bucket = result.get(key) or {}
        lines.append(
            f"    {label:<16} receipts={int(bucket.get('receipts_with_pointers', 0))} "
            f"pointers={int(bucket.get('pointers', 0))} kept={int(bucket.get('kept', 0))} "
            f"cross={int(bucket.get('cross_project_excluded', 0))} "
            f"unscoped={int(bucket.get('unscoped_excluded', 0))} "
            f"zero_help={int(bucket.get('zero_help_excluded', 0))} "
            f"zeroed={int(bucket.get('receipts_zeroed', 0))}"
        )
    lines += [
        "",
        "  notes:",
        "    - one class per pointer, decided in this order: unscoped -> cross-project -> zero-help -> kept",
        "    - zero-help is judged on the current ledger; a receipt stores no counters of its own moment",
        "    - pointers not in the index are counted as undetermined, neither kept nor excluded",
        f"    - of the kept pointers, {kept_on_archived} point at cards now archived/superseded "
        "in the freshness ledger",
    ]
    return lines


def format_unscoped_inventory(conn: sqlite3.Connection) -> list[str]:
    """The ``legacy-unscoped`` documents (path, type, freshness, counters, title), read-only."""
    documents = list_legacy_unscoped_documents(conn)
    lines = [
        f"legacy-unscoped documents: {len(documents)}",
        "\t".join(
            [
                "doc_path",
                "page_type",
                "freshness_state",
                "freshness_tier",
                "last_verified_at",
                "valid_until",
                "surface_count",
                "helped_count",
                "cited_count",
                "title",
            ]
        ),
    ]
    for doc in documents:
        lines.append(
            "\t".join(
                [
                    str(doc.get("doc_path") or ""),
                    str(doc.get("page_type") or ""),
                    str(doc.get("freshness_state") or ""),
                    str(doc.get("freshness_tier") or ""),
                    str(doc.get("last_verified_at") or ""),
                    str(doc.get("valid_until") or ""),
                    str(doc.get("surface_count", 0)),
                    str(doc.get("helped_count", 0)),
                    str(doc.get("cited_count", 0)),
                    str(doc.get("title") or ""),
                ]
            )
        )
    return lines


def _db_label(db_path: str | None) -> str:
    """The database as the report names it: its file name and where the path came from."""
    if db_path is not None:
        return f"{Path(db_path).name} (source: --db)"
    return "flywheel.db (source: flywheel.yaml data_dir / default)"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Read-only replay of the lean knowledge scope rules over past preflight receipts."
    )
    parser.add_argument("--db", default=None, help="run database (default: flywheel.yaml server.data_dir)")
    parser.add_argument("--config", default=None, help="flywheel.yaml to read data_dir from (default: cwd)")
    parser.add_argument(
        "--limit",
        type=int,
        default=DEFAULT_RECEIPT_LIMIT,
        help=f"how many of the most recent receipts to replay (default {DEFAULT_RECEIPT_LIMIT})",
    )
    parser.add_argument(
        "--zero-help-threshold",
        type=int,
        default=None,
        help="zero-help surface threshold (default: flywheel.yaml lean_context, else the model default)",
    )
    parser.add_argument(
        "--list-unscoped",
        action="store_true",
        help="print the legacy-unscoped document inventory instead of the replay table",
    )
    args = parser.parse_args(argv)
    if args.limit < 1:
        parser.error("--limit must be at least 1")

    if args.db is not None:
        db_path = Path(args.db)
    else:
        db_path = default_db_path(args.config)
    if not db_path.is_file():
        print(f"error: database not found: {db_path.name} (pass --db)", file=sys.stderr)
        return 2
    if args.zero_help_threshold is not None:
        threshold, threshold_source = args.zero_help_threshold, "--zero-help-threshold"
    else:
        threshold, threshold_source = configured_zero_help_threshold(args.config)

    conn = connect_readonly(db_path)
    try:
        if args.list_unscoped:
            for line in format_unscoped_inventory(conn):
                print(line)
            return 0
        result = replay_knowledge_scope(
            conn, limit=args.limit, zero_help_surface_threshold=threshold
        )
    finally:
        conn.close()
    for line in format_report(
        result,
        db_label=_db_label(args.db),
        threshold=threshold,
        threshold_source=threshold_source,
    ):
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
