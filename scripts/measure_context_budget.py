#!/usr/bin/env python
"""Read-only measurement of ``compact_context`` under lean_context on / off.

任务样本为人工挑选，非历史原文：默认使用下面内置的脱敏样本（3 条短闲聊、4 条技术提问、
3 条通用协作请求），也可以用 ``--tasks-file`` 传入每行一个任务的样本文件。

The script assembles ``compact_context`` through ``ActivationEngine.preflight_activate``
using the local runtime database, once with ``lean_context.enabled = true`` and once with
``lean_context.enabled = false``. It never writes the local database: the database is
copied through a read-only SQLite connection into a temporary directory, and the receipt
sink and surface counter are stubbed so no receipt is persisted and
``record_knowledge_surfaces`` is never called. Outputs character quantiles, per-layer
characters and the trimmed items of both modes.

The output is placeholder-only: the run database is printed as ``<runtime-db>``, trimmed
knowledge pointers and rule ids as ``knowledge#1`` / ``rules#1`` (numbered by first
appearance; Skill names and policy section labels are kept), and the preflight project as
``project#1`` when it was auto-selected. By default the project is the named project (not
empty, not ``generic``) with the most documents in the index, read from the copied database;
pass ``--project NAME`` to choose one explicitly (the given name is then printed as is).

Usage::

    python scripts/measure_context_budget.py [--tasks-file TASKS.txt] [--limit N] [--project NAME]

The configuration is read through the normal ``load_config`` path (``FLYWHEEL_CONFIG``
or ``flywheel.yaml`` in the working directory).
"""
from __future__ import annotations

import argparse
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from ai_flywheel.config import FlywheelConfig, load_config  # noqa: E402
from ai_flywheel.core.activation import ActivationEngine  # noqa: E402
from ai_flywheel.core.policies import PolicyEngine  # noqa: E402
from ai_flywheel.models import PreflightRequest  # noqa: E402
from ai_flywheel.storage.db import FlywheelDB  # noqa: E402
from ai_flywheel.storage.fs_store import ImmutableFileStore  # noqa: E402

# 任务样本为人工挑选，非历史原文。分类：短闲聊 / 技术提问 / 通用协作请求。
DEFAULT_TASKS: tuple[str, ...] = (
    "好的，谢谢",
    "继续吧，没问题",
    "嗯嗯，明白了",
    "排查 SQLite 数据库写锁竞争和迁移脚本失败的原因",
    "修复接口超时问题并核对连接池上限与重试配置",
    "检查 P03 路由计划与 P04 受控写入的回滚逻辑",
    "核对知识库 FTS5 索引增量同步为什么漏掉了新卡片",
    "帮我把这份需求整理成可执行的步骤清单",
    "先给出方案对比，再说明推荐哪一条路线",
    "请复核这段代码改动的风险点和验收方式",
)

LAYERS = ("policy", "rules", "skills", "knowledge", "reminder")


def _read_tasks(tasks_file: str | None, limit: int | None) -> tuple[list[str], str]:
    if tasks_file:
        path = Path(tasks_file)
        if not path.exists():
            raise SystemExit(f"任务样本文件不存在: {path.name}")
        tasks = [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        source = path.name
    else:
        tasks = list(DEFAULT_TASKS)
        source = "内置脱敏样本"
    if limit is not None:
        if limit <= 0:
            raise SystemExit("--limit 必须为正整数")
        tasks = tasks[:limit]
    if not tasks:
        raise SystemExit("没有可度量的任务样本")
    return tasks, source


def _copy_db_readonly(source_db: Path, target_db: Path) -> None:
    """Copy the runtime database through a read-only connection; the original is never opened for writing."""
    uri = f"{source_db.resolve().as_uri()}?mode=ro"
    source = sqlite3.connect(uri, uri=True)
    target = sqlite3.connect(str(target_db))
    try:
        with target:
            source.backup(target)
    finally:
        source.close()
        target.close()


def _auto_project(copied_db: Path) -> tuple[str, str]:
    """The named project with the most documents in the copied index, and its placeholder.

    Returns ``(project_for_the_request, label_for_the_report)``. A database with no named
    project (every ``project_id`` empty or ``generic``) falls back to ``generic``; the real
    project name is never returned in the label.
    """
    conn = sqlite3.connect(f"{copied_db.resolve().as_uri()}?mode=ro", uri=True)
    try:
        row = conn.execute(
            """
            SELECT TRIM(project_id) AS project, COUNT(*) AS docs
            FROM knowledge_fts
            WHERE TRIM(COALESCE(project_id, '')) NOT IN ('', 'generic')
            GROUP BY TRIM(project_id)
            ORDER BY docs DESC, project ASC
            LIMIT 1
            """
        ).fetchone()
    finally:
        conn.close()
    if row is None or not str(row[0] or "").strip():
        return "generic", "generic (auto: no named project in the index)"
    return str(row[0]), "project#1 (auto: the named project with the most documents)"


def _placeholder_trimmed_items(items: list[str]) -> list[str]:
    """Trimmed items as printable placeholders: ``knowledge#n`` / ``rules#n`` by first appearance.

    Skill descriptions keep the Skill name (``skills:<name>:description``) and policy
    items keep their section label (``policy:[...]``); a knowledge pointer or rule id is
    replaced, so no document path, rule id or project name reaches the output.
    """
    counters: dict[str, int] = {}
    out: list[str] = []
    for item in items:
        layer, _, rest = item.partition(":")
        if layer in {"knowledge", "rules"} and rest:
            index = counters.get(layer, 0) + 1
            counters[layer] = index
            out.append(f"{layer}#{index}")
        else:
            out.append(item)
    return out


def _percentile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return float(ordered[0])
    position = (len(ordered) - 1) * q
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    fraction = position - low
    return float(ordered[low] + (ordered[high] - ordered[low]) * fraction)


def _measure_mode(
    cfg: FlywheelConfig,
    db: FlywheelDB,
    activation: ActivationEngine,
    fs_store: ImmutableFileStore,
    *,
    enabled: bool,
    tasks: list[str],
    project: str,
    captured: dict[str, Any],
) -> list[dict[str, Any]]:
    """Run every sample through ``preflight_activate`` with writes stubbed out."""
    cfg.lean_context.enabled = enabled

    # Never persist anything from a measurement run.
    def _noop(*_args: Any, **_kwargs: Any) -> Any:
        return None

    def _capture_receipt(category: str, receipt_id: str, payload: dict[str, Any]) -> tuple[Path, str]:
        captured["payload"] = payload
        return Path("measure-only"), "measure-only"

    db.increment_rule_hits = _noop  # type: ignore[method-assign]
    db.save_preflight_receipt = _noop  # type: ignore[method-assign]
    db.record_knowledge_surfaces = _noop  # type: ignore[method-assign]
    fs_store.write_receipt = _capture_receipt  # type: ignore[method-assign]

    rows: list[dict[str, Any]] = []
    flag = "on" if enabled else "off"
    for index, task in enumerate(tasks):
        captured.pop("payload", None)
        response = activation.preflight_activate(
            PreflightRequest(
                task=task,
                project=project,
                client="codex",
                session_id=f"measure-{flag}-{index}",
                turn_id="t-1",
            )
        )
        payload = captured.get("payload") or {}
        budget = payload.get("context_budget") or {}
        blocks = budget.get("blocks") or {}
        rows.append(
            {
                "chars": len(response.compact_context),
                "blocks": {layer: int(blocks.get(layer, 0) or 0) for layer in LAYERS},
                "trimmed": list(budget.get("trimmed") or []),
                "over_budget_core": bool(budget.get("over_budget_core", False)),
                "elapsed_ms": float(payload.get("elapsed_ms", 0.0) or 0.0),
            }
        )
    return rows


def _print_mode(label: str, enabled: bool, rows: list[dict[str, Any]]) -> None:
    chars = [row["chars"] for row in rows]
    elapsed = [row["elapsed_ms"] for row in rows]
    print(f"== {label} (lean_context.enabled={'true' if enabled else 'false'}) ==")
    print(
        f"tasks={len(rows)}  chars: p50={round(_percentile(chars, 0.50), 1)}  "
        f"p90={round(_percentile(chars, 0.90), 1)}  max={max(chars) if chars else 0}  "
        f"mean={round(sum(chars) / len(chars), 1) if chars else 0}"
    )
    layer_p50 = {
        layer: round(_percentile([row["blocks"][layer] for row in rows], 0.50), 1) for layer in LAYERS
    }
    print(
        "layer chars p50: "
        + "  ".join(f"{layer}={layer_p50[layer]}" for layer in LAYERS)
    )
    all_trimmed = [item for row in rows for item in row["trimmed"]]
    counts: dict[str, int] = {}
    for item in all_trimmed:
        category = item.split(":", 1)[0]
        counts[category] = counts.get(category, 0) + 1
    print(
        f"trimmed: total={len(all_trimmed)}  "
        + " ".join(f"{category}={counts.get(category, 0)}" for category in ("knowledge", "skills", "rules", "policy"))
    )
    unique_items = _placeholder_trimmed_items(list(dict.fromkeys(all_trimmed)))
    if unique_items:
        shown = unique_items[:20]
        suffix = f" ... (+{len(unique_items) - len(shown)})" if len(unique_items) > len(shown) else ""
        print("trimmed items: " + ", ".join(shown) + suffix)
    else:
        print("trimmed items: (none)")
    print(
        f"over_budget_core={sum(1 for row in rows if row['over_budget_core'])}  "
        f"elapsed_ms: p50={round(_percentile(elapsed, 0.50), 2)}  "
        f"p90={round(_percentile(elapsed, 0.90), 2)}  max={round(max(elapsed), 2) if elapsed else 0}"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only compact_context budget measurement")
    parser.add_argument("--tasks-file", help="任务样本文件，每行一个任务；默认使用内置脱敏样本")
    parser.add_argument("--limit", type=int, default=None, help="最多度量前 N 条任务")
    parser.add_argument("--config", default=None, help="可选配置文件路径（默认走 FLYWHEEL_CONFIG / flywheel.yaml）")
    parser.add_argument(
        "--project",
        default=None,
        help="预检请求使用的项目名（默认自动选取库中文档最多的命名项目，输出只显示 project#1 占位符）",
    )
    args = parser.parse_args(argv)

    tasks, source = _read_tasks(args.tasks_file, args.limit)
    cfg = load_config(args.config) if args.config else load_config()
    source_db = cfg.db_path
    if not source_db.exists():
        print(f"本地运行库不存在: {source_db.name}（请设置 FLYWHEEL_CONFIG 或 --config 指向运行配置）", file=sys.stderr)
        return 1

    print("任务样本为人工挑选，非历史原文。")
    print(f"样本来源: {source}  条数: {len(tasks)}")
    print("运行库: <runtime-db>（只读副本，回执与 surface 计数不落库）")

    with tempfile.TemporaryDirectory(prefix="measure-context-budget-") as tmp:
        temp_dir = Path(tmp)
        copied_db = temp_dir / "flywheel.db"
        _copy_db_readonly(source_db, copied_db)
        if args.project is None:
            project, project_label = _auto_project(copied_db)
        else:
            project, project_label = args.project, args.project
        print(f"项目: {project_label}")
        # Keep local data/policies overrides visible to the copied runtime data dir.
        local_policies = cfg.data_path / "policies"
        if local_policies.is_dir():
            shutil.copytree(local_policies, temp_dir / "policies", dirs_exist_ok=True)

        measure_cfg = cfg.model_copy(deep=True)
        measure_cfg.server.data_dir = str(temp_dir)
        # Keep the local data dir path for the knowledge freshness / policy readers only if needed;
        # all runtime writes go to the temporary copy.
        db = FlywheelDB(copied_db)
        fs_store = ImmutableFileStore(temp_dir / "receipts")
        policies = PolicyEngine(measure_cfg, db)
        activation = ActivationEngine(measure_cfg, db, fs_store, policies)

        captured: dict[str, Any] = {}
        off_rows = _measure_mode(
            measure_cfg,
            db,
            activation,
            fs_store,
            enabled=False,
            tasks=tasks,
            project=project,
            captured=captured,
        )
        on_rows = _measure_mode(
            measure_cfg,
            db,
            activation,
            fs_store,
            enabled=True,
            tasks=tasks,
            project=project,
            captured=captured,
        )

    print()
    _print_mode("开关关闭 off", False, off_rows)
    print()
    _print_mode("开关开启 on", True, on_rows)
    print()
    print("mode  tasks  chars_p50  chars_p90  chars_max  policy_p50  rules_p50  skills_p50  knowledge_p50  reminder_p50  trimmed_items  over_budget_core")
    for label, rows in (("off", off_rows), ("on", on_rows)):
        chars = [row["chars"] for row in rows]
        p50s = [round(_percentile([row["blocks"][layer] for row in rows], 0.50), 1) for layer in LAYERS]
        print(
            f"{label:<5} {len(rows):<6} {round(_percentile(chars, 0.50), 1):<10} "
            f"{round(_percentile(chars, 0.90), 1):<10} {max(chars):<10} "
            + "  ".join(f"{value:<10}" for value in p50s)
            + f"  {sum(len(row['trimmed']) for row in rows):<13} {sum(1 for row in rows if row['over_budget_core'])}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
