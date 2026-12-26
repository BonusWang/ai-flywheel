"""Lean preflight knowledge scope: project filter, legacy-unscoped exclusion, zero-help ban.

Covers the retrieval layer (``storage/db/knowledge_repo.py``), the ``preflight_activate``
call site and its ``knowledge_scope`` receipt field (``core/activation.py``), the read-only
``legacy-unscoped`` inventory and the replay script (``scripts/replay_knowledge_scope.py``).

Fixtures use placeholder project names (``proj-a`` / ``proj-b`` / ``generic``) and invented
vocabulary (``zorbic`` / ``kvex``) so no benchmark word colour the relevance gates.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import shutil
import sqlite3
import sys
from pathlib import Path
from typing import Any

import pytest

from ai_flywheel.config import FlywheelConfig
from ai_flywheel.models import PreflightRequest
from ai_flywheel.runtime import FlywheelRuntime
from ai_flywheel.storage.db.knowledge_repo import (
    KNOWLEDGE_SCOPE_EXCLUDED_KEYS,
    knowledge_scope_class,
    knowledge_scope_exclusion,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"

SCOPED_QUERY = "zorbic 缓存迁移"
KVEX_QUERY = "zorbic kvex 缓存迁移"
TASK = "排查 zorbic 缓存迁移问题"
KVEX_TASK = "排查 zorbic kvex 缓存迁移问题"

DOC_A = "projects/proj-a/zorbic.md"
DOC_B = "projects/proj-b/zorbic.md"
DOC_U = "topics/zorbic-unscoped.md"
DOC_G = "topics/zorbic-generic.md"
DOC_Z = "topics/zorbic-zero-help.md"


def _doc(
    rel: str,
    project_id: str | None = None,
    *,
    title: str = "Zorbic 缓存迁移手册",
    description: str = "Zorbic 缓存迁移的回滚与校验步骤。",
    body: str = "Zorbic 缓存迁移前必须备份，迁移后校验键数量与过期时间。",
    page_type: str | None = None,
) -> dict[str, Any]:
    return {
        "rel": rel,
        "project_id": project_id,
        "title": title,
        "description": description,
        "body": body,
        "page_type": page_type,
    }


def _default_docs() -> list[dict[str, Any]]:
    return [
        _doc(DOC_A, "proj-a"),
        _doc(DOC_B, "proj-b"),
        _doc(DOC_U, None, page_type="practice-note"),
        _doc(DOC_G, "generic"),
        _doc(
            DOC_Z,
            "generic",
            title="Zorbic Kvex 缓存迁移手册",
            description="Zorbic Kvex 缓存迁移的回滚与校验步骤。",
            body="Zorbic Kvex 缓存迁移前必须备份，迁移后校验键数量与过期时间。",
        ),
    ]


def _write_doc(root: Path, spec: dict[str, Any]) -> None:
    lines = ["---", f"title: {spec['title']}", f"description: {spec['description']}"]
    if spec.get("page_type"):
        lines.append(f"type: {spec['page_type']}")
    if spec.get("project_id") is not None:
        lines.append(f"project_id: {spec['project_id']}")
    lines += ["---", "", f"# {spec['title']}", "", spec["body"], ""]
    target = root / spec["rel"]
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(lines), encoding="utf-8", newline="\n")


def _runtime(
    base_dir: Path,
    docs: list[dict[str, Any]] | None = None,
    *,
    background: int = 20,
) -> FlywheelRuntime:
    """A runtime over a synthetic knowledge base; ``background`` filler docs carry no project."""
    base_dir.mkdir(parents=True, exist_ok=True)
    if not (base_dir / "profile").exists():
        shutil.copytree(REPO_ROOT / "profile", base_dir / "profile")
    kb = base_dir / "kb"
    for spec in docs if docs is not None else _default_docs():
        _write_doc(kb, spec)
    for idx in range(background):
        _write_doc(
            kb,
            {
                "rel": f"topics/background-{idx:02d}.md",
                "project_id": None,
                "title": f"通用工程背景笔记 {idx:02d}",
                "description": f"这是一篇关于日常工程流程检查、确认与结果整理的通用参考文档 {idx:02d}。",
                "body": (
                    f"本文整理了第 {idx:02d} 组常规处理步骤：先确认需求，再检查结果，处理常见问题，"
                    "表达清晰，避免遗漏步骤，并在完成后整理中英文对照说明。"
                ),
            },
        )
    cfg = FlywheelConfig(base_dir=base_dir)
    cfg.capabilities.skills_dirs = []
    cfg.knowledge_sink.root = str(kb)
    cfg.knowledge_sink.wiki_gate_enabled = False
    rt = FlywheelRuntime(cfg)
    rt.knowledge.sync_fts_index()
    return rt


def _receipt_payload(rt: FlywheelRuntime, receipt_id: str) -> dict[str, Any]:
    with rt.db.connect() as conn:
        row = conn.execute(
            "SELECT payload_json FROM preflight_receipts WHERE receipt_id = ?", (receipt_id,)
        ).fetchone()
    assert row is not None
    payload = json.loads(row["payload_json"])
    assert isinstance(payload, dict)
    return payload


def _surface_times(rt: FlywheelRuntime, doc_path: str, times: int) -> None:
    for _ in range(times):
        rt.db.record_knowledge_surfaces([doc_path], "2026-12-01T00:00:00+00:00")


def _ledger_snapshot(rt: FlywheelRuntime) -> tuple[list[tuple[Any, ...]], list[tuple[Any, ...]]]:
    with rt.db.connect() as conn:
        fts = [
            tuple(row)
            for row in conn.execute(
                "SELECT doc_path, project_id, title_raw, body FROM knowledge_fts ORDER BY doc_path"
            ).fetchall()
        ]
        metrics = [
            tuple(row)
            for row in conn.execute(
                "SELECT doc_path, surface_count, helped_count, cited_count, freshness_state, "
                "freshness_tier, last_verified_at, valid_until "
                "FROM knowledge_card_metrics ORDER BY doc_path"
            ).fetchall()
        ]
    return fts, metrics


def _load_replay_module() -> Any:
    name = "flywheel_replay_knowledge_scope"
    existing = sys.modules.get(name)
    if existing is not None:
        return existing
    spec = importlib.util.spec_from_file_location(name, SCRIPTS_DIR / "replay_knowledge_scope.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


replay_module = _load_replay_module()


# ---------------------------------------------------------------- the pure rule


@pytest.mark.parametrize(
    ("doc_project", "request_project", "expected"),
    [
        ("proj-a", "proj-a", "same_project"),
        (" Proj-A ", "proj-a", "same_project"),
        ("proj-a", "PROJ-A", "same_project"),
        ("proj-b", "proj-a", "cross_project"),
        ("mslife", "life", "cross_project"),
        ("generic", "proj-a", "generic"),
        ("generic", "generic", "generic"),
        ("proj-a", "generic", "cross_project"),
        ("proj-a", "", "cross_project"),
        ("proj-a", "   ", "cross_project"),
        ("", "proj-a", "unscoped"),
        ("   ", "generic", "unscoped"),
        ("", "", "unscoped"),
    ],
)
def test_knowledge_scope_class_matches_the_preflight_rule(
    doc_project: str, request_project: str, expected: str
) -> None:
    assert knowledge_scope_class(doc_project, request_project) == expected


def test_scope_exclusion_judges_scope_first_and_zero_help_only_with_a_positive_threshold() -> None:
    # Scope is judged first: one document gets one reason.
    assert (
        knowledge_scope_exclusion(
            "proj-b", "proj-a", scope_filter=True, surface_count=99, zero_help_surface_threshold=15
        )
        == "cross_project_excluded"
    )
    assert knowledge_scope_exclusion(
        "", "generic", scope_filter=True, surface_count=99, zero_help_surface_threshold=15
    ) == "unscoped_excluded"
    # Then the zero-help rule, only at or above the threshold and only with no help and no citation.
    assert (
        knowledge_scope_exclusion(
            "generic", "proj-a", scope_filter=True, surface_count=15,
            helped_count=0, cited_count=0, zero_help_surface_threshold=15,
        )
        == "zero_help_excluded"
    )
    assert (
        knowledge_scope_exclusion(
            "generic", "proj-a", scope_filter=True, surface_count=14,
            helped_count=0, cited_count=0, zero_help_surface_threshold=15,
        )
        == ""
    )
    assert (
        knowledge_scope_exclusion(
            "generic", "proj-a", scope_filter=True, surface_count=15,
            helped_count=1, cited_count=0, zero_help_surface_threshold=15,
        )
        == ""
    )
    assert (
        knowledge_scope_exclusion(
            "generic", "proj-a", scope_filter=True, surface_count=15,
            helped_count=0, cited_count=1, zero_help_surface_threshold=15,
        )
        == ""
    )
    assert (
        knowledge_scope_exclusion(
            "generic", "proj-a", scope_filter=True, surface_count=15, zero_help_surface_threshold=0
        )
        == ""
    )
    # With the filter off only the zero-help rule can answer, and it needs a positive threshold.
    assert (
        knowledge_scope_exclusion("proj-b", "proj-a", scope_filter=False, zero_help_surface_threshold=15)
        == ""
    )
    assert knowledge_scope_exclusion("proj-b", "proj-a", scope_filter=False, zero_help_surface_threshold=0) == ""


# ---------------------------------------------------------------- the retrieval layer


@pytest.mark.parametrize("background", [20, 0])
def test_scoped_preflight_keeps_project_and_generic_and_counts_exclusions(
    tmp_path: Path, background: int
) -> None:
    """proj-a documents and generic ones stay, proj-b and unscoped ones go, each counted once.

    ``background=20`` puts the corpus at or over 20 documents (the BM25-scaled gates apply);
    ``background=0`` keeps it below (the gates that need a corpus size are off).
    """
    rt = _runtime(tmp_path, background=background)

    legacy = rt.db.search_knowledge_fts(SCOPED_QUERY, limit=4, preflight_mode=True, project="proj-a")
    assert {h["doc_path"] for h in legacy} == {DOC_A, DOC_B, DOC_G, DOC_U}

    stats: dict[str, int] = {}
    scoped = rt.db.search_knowledge_fts(
        SCOPED_QUERY,
        limit=4,
        preflight_mode=True,
        project="proj-a",
        scope_filter=True,
        zero_help_surface_threshold=15,
        scope_stats=stats,
    )
    assert [h["doc_path"] for h in scoped] == [DOC_A, DOC_G, DOC_Z]
    assert stats == {"cross_project_excluded": 1, "unscoped_excluded": 1}
    assert all(str(h.get("project_id") or "") in {"proj-a", "generic"} for h in scoped)

    # The request project is compared without case or end whitespace.
    stats = {}
    cased = rt.db.search_knowledge_fts(
        SCOPED_QUERY,
        limit=4,
        preflight_mode=True,
        project="  Proj-A ",
        scope_filter=True,
        zero_help_surface_threshold=15,
        scope_stats=stats,
    )
    assert [h["doc_path"] for h in cased] == [DOC_A, DOC_G, DOC_Z]
    assert stats == {"cross_project_excluded": 1, "unscoped_excluded": 1}

    # A generic (or absent) request project has no project of its own: only generic documents stay.
    for request_project in ("generic", ""):
        stats = {}
        generic_hits = rt.db.search_knowledge_fts(
            SCOPED_QUERY,
            limit=4,
            preflight_mode=True,
            project=request_project,
            scope_filter=True,
            zero_help_surface_threshold=15,
            scope_stats=stats,
        )
        assert {h["doc_path"] for h in generic_hits} == {DOC_G, DOC_Z}
        assert stats == {"cross_project_excluded": 2, "unscoped_excluded": 1}


def test_switching_the_rules_off_restores_legacy_results_and_reports_zero_counts(tmp_path: Path) -> None:
    rt = _runtime(tmp_path)
    legacy = rt.db.search_knowledge_fts(SCOPED_QUERY, limit=4, preflight_mode=True, project="proj-a")
    zeros = {key: 0 for key in KNOWLEDGE_SCOPE_EXCLUDED_KEYS}
    stats = dict(zeros)
    off = rt.db.search_knowledge_fts(
        SCOPED_QUERY,
        limit=4,
        preflight_mode=True,
        project="proj-a",
        scope_filter=False,
        zero_help_surface_threshold=0,
        scope_stats=stats,
    )
    assert [h["doc_path"] for h in off] == [h["doc_path"] for h in legacy]
    assert stats == zeros


@pytest.mark.parametrize("background", [20, 0])
def test_high_exposure_zero_help_card_is_banned_when_rule_on_and_admitted_by_legacy_bar_when_off(
    tmp_path: Path, background: int
) -> None:
    rt = _runtime(tmp_path / "base", background=background)
    _surface_times(rt, DOC_Z, 20)

    # Switch off: the legacy relaxed bar (2 distinctive metadata hits) still admits the card.
    legacy = rt.db.search_knowledge_fts(KVEX_QUERY, limit=4, preflight_mode=True, project="proj-a")
    assert DOC_Z in [h["doc_path"] for h in legacy]

    # Switch on: the card is kept out outright and counted.
    stats: dict[str, int] = {}
    scoped = rt.db.search_knowledge_fts(
        KVEX_QUERY,
        limit=4,
        preflight_mode=True,
        project="proj-a",
        scope_filter=True,
        zero_help_surface_threshold=15,
        scope_stats=stats,
    )
    assert [h["doc_path"] for h in scoped] == [DOC_A, DOC_G]
    assert stats == {"zero_help_excluded": 1, "cross_project_excluded": 1, "unscoped_excluded": 1}

    # A threshold of 0 leaves the zero-help rule off; the scope filter alone keeps the card.
    stats = {}
    scope_only = rt.db.search_knowledge_fts(
        KVEX_QUERY,
        limit=4,
        preflight_mode=True,
        project="proj-a",
        scope_filter=True,
        zero_help_surface_threshold=0,
        scope_stats=stats,
    )
    assert [h["doc_path"] for h in scope_only] == [DOC_A, DOC_Z, DOC_G]
    assert stats == {"cross_project_excluded": 1, "unscoped_excluded": 1}

    # A threshold above the card's exposure bans nothing: the legacy bar decides.
    stats = {}
    above = rt.db.search_knowledge_fts(
        KVEX_QUERY,
        limit=4,
        preflight_mode=True,
        project="proj-a",
        scope_filter=True,
        zero_help_surface_threshold=25,
        scope_stats=stats,
    )
    assert DOC_Z in [h["doc_path"] for h in above]
    assert stats == {"cross_project_excluded": 1, "unscoped_excluded": 1}

    # One help lifts the ban.
    rt.db.record_knowledge_usage([DOC_Z], "2026-12-02T00:00:00+00:00")
    stats = {}
    helped = rt.db.search_knowledge_fts(
        KVEX_QUERY,
        limit=4,
        preflight_mode=True,
        project="proj-a",
        scope_filter=True,
        zero_help_surface_threshold=15,
        scope_stats=stats,
    )
    assert DOC_Z in [h["doc_path"] for h in helped]
    assert stats == {"cross_project_excluded": 1, "unscoped_excluded": 1}

    # So does a citation on its own.
    cited_rt = _runtime(tmp_path / "cited", background=background)
    _surface_times(cited_rt, DOC_Z, 20)
    with cited_rt.db.connect() as conn:
        conn.execute(
            "UPDATE knowledge_card_metrics SET helped_count = 0, cited_count = 1 WHERE doc_path = ?",
            (DOC_Z,),
        )
    cited = cited_rt.db.search_knowledge_fts(
        KVEX_QUERY,
        limit=4,
        preflight_mode=True,
        project="proj-a",
        scope_filter=True,
        zero_help_surface_threshold=15,
    )
    assert DOC_Z in [h["doc_path"] for h in cited]


def test_candidates_that_fail_the_relevance_gates_are_neither_counted_nor_returned(tmp_path: Path) -> None:
    weak = {
        "title": "日常备忘",
        "description": "缓存清理的日常记录。",
        "body": "这里只提到缓存，没有别的有效内容。",
    }
    docs = [
        *_default_docs(),
        _doc("projects/proj-b/weak.md", "proj-b", **weak),
        _doc("topics/weak-unscoped.md", None, **weak),
        _doc("projects/proj-a/weak-in-scope.md", "proj-a", **weak),
    ]
    rt = _runtime(tmp_path, docs=docs)

    legacy_paths = {
        h["doc_path"]
        for h in rt.db.search_knowledge_fts(SCOPED_QUERY, limit=10, preflight_mode=True, project="proj-a")
    }
    assert not legacy_paths & {
        "projects/proj-b/weak.md",
        "topics/weak-unscoped.md",
        "projects/proj-a/weak-in-scope.md",
    }

    stats: dict[str, int] = {}
    scoped = rt.db.search_knowledge_fts(
        SCOPED_QUERY,
        limit=10,
        preflight_mode=True,
        project="proj-a",
        scope_filter=True,
        zero_help_surface_threshold=15,
        scope_stats=stats,
    )
    # The weak out-of-scope decoys matched a word but failed the gates: they are not counted.
    assert stats == {"cross_project_excluded": 1, "unscoped_excluded": 1}
    assert {h["doc_path"] for h in scoped} == {DOC_A, DOC_G, DOC_Z}


def test_limit_is_an_upper_bound_and_never_relaxes_the_gates(tmp_path: Path) -> None:
    rt = _runtime(tmp_path)

    stats: dict[str, int] = {}
    one = rt.db.search_knowledge_fts(
        SCOPED_QUERY,
        limit=1,
        preflight_mode=True,
        project="proj-a",
        scope_filter=True,
        zero_help_surface_threshold=15,
        scope_stats=stats,
    )
    assert [h["doc_path"] for h in one] == [DOC_A]
    assert stats == {"cross_project_excluded": 1, "unscoped_excluded": 1}

    # A wide limit returns only what qualifies: the three in-scope cards, nothing filled in.
    wide = rt.db.search_knowledge_fts(
        SCOPED_QUERY,
        limit=8,
        preflight_mode=True,
        project="proj-a",
        scope_filter=True,
        zero_help_surface_threshold=15,
    )
    assert [h["doc_path"] for h in wide] == [DOC_A, DOC_G, DOC_Z]

    # limit 0 asks for nothing.
    stats = {}
    none = rt.db.search_knowledge_fts(
        SCOPED_QUERY,
        limit=0,
        preflight_mode=True,
        project="proj-a",
        scope_filter=True,
        zero_help_surface_threshold=15,
        scope_stats=stats,
    )
    assert none == []
    assert stats == {}


def test_direct_search_never_applies_scope_or_zero_help_and_refuses_them(tmp_path: Path) -> None:
    rt = _runtime(tmp_path)
    _surface_times(rt, DOC_Z, 20)

    direct = rt.db.search_knowledge_fts(SCOPED_QUERY, limit=10, project="proj-a")
    paths = [h["doc_path"] for h in direct]
    assert {DOC_A, DOC_B, DOC_U, DOC_G, DOC_Z} <= set(paths)

    with pytest.raises(ValueError, match="preflight_mode=True"):
        rt.db.search_knowledge_fts(SCOPED_QUERY, limit=4, scope_filter=True)
    with pytest.raises(ValueError, match="preflight_mode=True"):
        rt.db.search_knowledge_fts(SCOPED_QUERY, limit=4, zero_help_surface_threshold=15)


def test_session_dedupe_exclusions_are_not_counted_as_scope_exclusions(tmp_path: Path) -> None:
    rt = _runtime(tmp_path)
    stats: dict[str, int] = {}
    hits = rt.db.search_knowledge_fts(
        SCOPED_QUERY,
        limit=4,
        preflight_mode=True,
        project="proj-a",
        exclude_paths={DOC_A, DOC_B},
        scope_filter=True,
        zero_help_surface_threshold=15,
        scope_stats=stats,
    )
    # DOC_A was already shown and DOC_B is filtered by the session dedupe before the gates,
    # so only DOC_U (unscoped) is counted.
    assert [h["doc_path"] for h in hits] == [DOC_G, DOC_Z]
    assert stats == {"unscoped_excluded": 1}


# ---------------------------------------------------------------- the legacy-unscoped inventory


def test_legacy_unscoped_inventory_lists_unscoped_documents_read_only(tmp_path: Path) -> None:
    rt = _runtime(tmp_path, background=3)
    rt.db.upsert_knowledge_freshness(
        DOC_U,
        freshness_tier="volatile",
        last_verified_at="2026-12-01",
        valid_until="2026-12-08",
        freshness_state="needs_recheck",
    )
    rt.db.record_knowledge_surfaces([DOC_U], "2026-12-01T00:00:00+00:00")
    before = _ledger_snapshot(rt)

    items = rt.db.list_legacy_unscoped_knowledge()
    paths = [item["doc_path"] for item in items]
    assert DOC_U in paths
    assert not {DOC_A, DOC_B, DOC_G, DOC_Z} & set(paths)
    assert len(paths) == 4  # DOC_U and the three background notes: all without a project_id
    assert len(items) == len(paths)

    entry = next(item for item in items if item["doc_path"] == DOC_U)
    assert entry["title"] == "Zorbic 缓存迁移手册"
    assert entry["page_type"] == "practice-note"
    assert entry["freshness_tier"] == "volatile"
    assert entry["freshness_state"] == "needs_recheck"
    assert entry["last_verified_at"] == "2026-12-01"
    assert entry["valid_until"] == "2026-12-08"
    assert entry["surface_count"] == 1
    assert entry["helped_count"] == 0
    assert entry["cited_count"] == 0

    background = next(item for item in items if item["doc_path"].startswith("topics/background-"))
    assert background["freshness_tier"] == "evolving"
    assert background["freshness_state"] == "fresh"
    assert background["surface_count"] == 0

    assert _ledger_snapshot(rt) == before  # nothing written back, no project assigned


# ---------------------------------------------------------------- preflight_activate and the receipt


def test_preflight_receipt_records_knowledge_scope_with_the_rules_on_and_off(tmp_path: Path) -> None:
    rt_on = _runtime(tmp_path / "on")
    resp = rt_on.activation.preflight_activate(
        PreflightRequest(task=TASK, project="proj-a", client="codex", session_id="s-on", mode="baseline")
    )
    assert [h["doc_path"] for h in resp.knowledge_hits] == [DOC_A, DOC_G, DOC_Z]
    payload = _receipt_payload(rt_on, resp.receipt_id)
    assert payload["knowledge_pointers"] == [DOC_A, DOC_G, DOC_Z]
    assert payload["knowledge_scope"] == {
        "enabled": True,
        "project": "proj-a",
        "cross_project_excluded": 1,
        "unscoped_excluded": 1,
        "zero_help_excluded": 0,
        "retrieved": 3,
        "returned": 3,
    }

    rt_off = _runtime(tmp_path / "off")
    rt_off.cfg.lean_context.enabled = False
    resp_off = rt_off.activation.preflight_activate(
        PreflightRequest(task=TASK, project="proj-a", client="codex", session_id="s-off", mode="baseline")
    )
    paths_off = [h["doc_path"] for h in resp_off.knowledge_hits]
    assert {DOC_B, DOC_U} <= set(paths_off)
    assert "[关联知识指针]" in resp_off.compact_context
    payload_off = _receipt_payload(rt_off, resp_off.receipt_id)
    assert payload_off["knowledge_pointers"] == paths_off
    assert payload_off["knowledge_scope"] == {
        "enabled": False,
        "project": "proj-a",
        "cross_project_excluded": 0,
        "unscoped_excluded": 0,
        "zero_help_excluded": 0,
        "retrieved": len(paths_off),
        "returned": len(paths_off),
    }


def test_preflight_passes_knowledge_max_pointers_as_the_limit(tmp_path: Path) -> None:
    rt = _runtime(tmp_path / "one")
    rt.cfg.lean_context.knowledge_max_pointers = 1
    resp = rt.activation.preflight_activate(
        PreflightRequest(task=TASK, project="proj-a", client="codex", session_id="s1", mode="baseline")
    )
    assert [h["doc_path"] for h in resp.knowledge_hits] == [DOC_A]
    payload = _receipt_payload(rt, resp.receipt_id)
    assert payload["knowledge_scope"] == {
        "enabled": True,
        "project": "proj-a",
        "cross_project_excluded": 1,
        "unscoped_excluded": 1,
        "zero_help_excluded": 0,
        "retrieved": 1,
        "returned": 1,
    }

    rt_zero = _runtime(tmp_path / "zero")
    rt_zero.cfg.lean_context.knowledge_max_pointers = 0
    resp_zero = rt_zero.activation.preflight_activate(
        PreflightRequest(task=TASK, project="proj-a", client="codex", session_id="s2", mode="baseline")
    )
    assert resp_zero.knowledge_hits == []
    payload_zero = _receipt_payload(rt_zero, resp_zero.receipt_id)
    assert payload_zero["knowledge_pointers"] == []
    assert payload_zero["knowledge_scope"]["returned"] == 0


def test_silenced_preflight_still_records_knowledge_scope_with_zero_counts(tmp_path: Path) -> None:
    rt = _runtime(tmp_path)
    resp = rt.activation.preflight_activate(
        PreflightRequest(task="好的 谢谢", project="proj-a", client="codex", session_id="s-chat", mode="baseline")
    )
    assert resp.knowledge_hits == []
    payload = _receipt_payload(rt, resp.receipt_id)
    assert payload["knowledge_retrieval_silenced"] is True
    assert payload["knowledge_scope"] == {
        "enabled": True,
        "project": "proj-a",
        "cross_project_excluded": 0,
        "unscoped_excluded": 0,
        "zero_help_excluded": 0,
        "retrieved": 0,
        "returned": 0,
    }


def test_preflight_drops_high_exposure_zero_help_card_and_counts_it(tmp_path: Path) -> None:
    rt_on = _runtime(tmp_path / "on")
    _surface_times(rt_on, DOC_Z, 20)
    resp = rt_on.activation.preflight_activate(
        PreflightRequest(
            task=KVEX_TASK, project="proj-a", client="codex", session_id="s-z-on", mode="baseline"
        )
    )
    assert [h["doc_path"] for h in resp.knowledge_hits] == [DOC_A, DOC_G]
    assert DOC_Z not in resp.compact_context
    payload = _receipt_payload(rt_on, resp.receipt_id)
    assert payload["knowledge_scope"] == {
        "enabled": True,
        "project": "proj-a",
        "cross_project_excluded": 1,
        "unscoped_excluded": 1,
        "zero_help_excluded": 1,
        "retrieved": 2,
        "returned": 2,
    }

    # Switch off: the legacy relaxed bar still admits the card.
    rt_off = _runtime(tmp_path / "off")
    _surface_times(rt_off, DOC_Z, 20)
    rt_off.cfg.lean_context.enabled = False
    resp_off = rt_off.activation.preflight_activate(
        PreflightRequest(
            task=KVEX_TASK, project="proj-a", client="codex", session_id="s-z-off", mode="baseline"
        )
    )
    assert DOC_Z in [h["doc_path"] for h in resp_off.knowledge_hits]
    assert _receipt_payload(rt_off, resp_off.receipt_id)["knowledge_scope"]["zero_help_excluded"] == 0


# ---------------------------------------------------------------- the read-only replay script


def _seed_replay_receipts(base_dir: Path) -> FlywheelRuntime:
    """A runtime with one historical receipt (rules off) plus one cross-project-only receipt."""
    rt = _runtime(base_dir, background=3)
    rt.cfg.lean_context.enabled = False
    first = rt.activation.preflight_activate(
        PreflightRequest(task=TASK, project="proj-a", client="codex", session_id="s1", mode="baseline")
    )
    assert {DOC_A, DOC_B, DOC_U} <= {h["doc_path"] for h in first.knowledge_hits}
    rt.db.save_preflight_receipt(
        receipt_id="pf-test-cross-only",
        receipt_hash="test-hash",
        client="codex",
        session_id="s2",
        turn_id="",
        project="proj-a",
        task_fingerprint="test-fp",
        anti_laziness_mode="baseline",
        matched_rule_ids=[],
        payload={"project": "proj-a", "knowledge_pointers": [DOC_B]},
    )
    return rt


def test_replay_classifies_historical_pointers_and_reports_zeroed_receipts(tmp_path: Path) -> None:
    rt = _seed_replay_receipts(tmp_path / "db")
    with rt.db.connect() as conn:
        first_payload = json.loads(
            conn.execute(
                "SELECT payload_json FROM preflight_receipts WHERE session_id = 's1'"
            ).fetchone()["payload_json"]
        )
    first_pointers = list(first_payload["knowledge_pointers"])
    assert {DOC_B, DOC_U} <= set(first_pointers)
    assert len(first_pointers) <= 4

    conn = replay_module.connect_readonly(rt.db.db_path)
    try:
        result = replay_module.replay_knowledge_scope(conn, limit=50, zero_help_surface_threshold=15)
    finally:
        conn.close()

    pointer_class = {
        DOC_A: "same_project",
        DOC_G: "generic",
        DOC_Z: "generic",
        DOC_B: "cross_project_excluded",
        DOC_U: "unscoped_excluded",
    }
    pointers = [*first_pointers, DOC_B]
    expected: dict[str, int] = {}
    for path in pointers:
        key = pointer_class[path]
        expected[key] = expected.get(key, 0) + 1

    assert result["receipts_read"] == 2
    assert result["receipts_with_pointers"] == 2
    assert result["pointers"] == len(pointers)
    for key in (
        "same_project",
        "generic",
        "cross_project_excluded",
        "unscoped_excluded",
        "zero_help_excluded",
        "not_in_index",
    ):
        assert result.get(key, 0) == expected.get(key, 0), key
    kept = expected.get("same_project", 0) + expected.get("generic", 0)
    assert result["kept"] == kept
    assert result["receipts_zeroed"] == 1  # the cross-project-only receipt
    assert result["named_request"]["receipts_with_pointers"] == 2
    assert result["generic_request"].get("receipts_with_pointers", 0) == 0


def test_replay_connection_is_read_only_and_no_surface_is_recorded(tmp_path: Path) -> None:
    rt = _seed_replay_receipts(tmp_path / "db")
    db_path = rt.db.db_path
    before_hash = hashlib.sha256(db_path.read_bytes()).hexdigest()
    with rt.db.connect() as conn:
        before_metrics = [
            tuple(row)
            for row in conn.execute(
                "SELECT doc_path, surface_count, helped_count, cited_count "
                "FROM knowledge_card_metrics ORDER BY doc_path"
            ).fetchall()
        ]

    conn = replay_module.connect_readonly(db_path)
    try:
        assert conn.execute("PRAGMA query_only").fetchone()[0] == 1
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("CREATE TABLE should_not_exist (x)")
        result = replay_module.replay_knowledge_scope(conn, limit=10, zero_help_surface_threshold=15)
        assert result["pointers"] > 0
        table = "\n".join(
            replay_module.format_report(
                result,
                db_label="flywheel.db (source: --db)",
                threshold=15,
                threshold_source="test",
            )
        )
    finally:
        conn.close()

    assert hashlib.sha256(db_path.read_bytes()).hexdigest() == before_hash
    with rt.db.connect() as conn:
        after_metrics = [
            tuple(row)
            for row in conn.execute(
                "SELECT doc_path, surface_count, helped_count, cited_count "
                "FROM knowledge_card_metrics ORDER BY doc_path"
            ).fetchall()
        ]
    assert after_metrics == before_metrics
    assert "excluded: cross-project" in table
    assert "receipts zeroed" in table
    # Aggregate counts only: the report never prints a document path or a project name.
    assert "proj-a" not in table
    assert "projects/" not in table
    assert "topics/" not in table


def test_replay_cli_reports_a_missing_database_and_resolves_data_dir_from_config(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    missing = tmp_path / "missing.db"
    assert replay_module.main(["--db", str(missing)]) == 2
    captured = capsys.readouterr()
    assert "database not found" in captured.err
    assert "missing.db" in captured.err

    base = tmp_path / "checkout"
    (base / "mydata").mkdir(parents=True)
    (base / "flywheel.yaml").write_text(
        "server:\n  data_dir: ./mydata\nlean_context:\n  zero_help_surface_threshold: 12\n",
        encoding="utf-8",
    )
    assert replay_module.default_db_path(base_dir=base, env={}) == (base / "mydata" / "flywheel.db").resolve()
    assert replay_module.configured_zero_help_threshold(base_dir=base, env={}) == (12, "flywheel.yaml")
    assert replay_module.default_db_path(config_path=base / "flywheel.yaml", env={}) == (
        base / "mydata" / "flywheel.db"
    ).resolve()
    via_env = replay_module.default_db_path(env={"FLYWHEEL_CONFIG": str(base / "flywheel.yaml")})
    assert via_env == (base / "mydata" / "flywheel.db").resolve()

    empty = tmp_path / "empty"
    empty.mkdir()
    assert replay_module.default_db_path(base_dir=empty, env={}) == (empty / "data" / "flywheel.db").resolve()
    assert replay_module.configured_zero_help_threshold(base_dir=empty, env={}) == (15, "LeanContextConfig default")


def test_replay_cli_prints_the_aggregate_table_and_the_unscoped_inventory(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rt = _seed_replay_receipts(tmp_path / "db")
    assert replay_module.main(["--db", str(rt.db.db_path), "--limit", "10"]) == 0
    out = capsys.readouterr().out
    assert "knowledge scope replay (read-only)" in out
    assert "receipts read: 2 (with knowledge pointers: 2)" in out
    assert "excluded: cross-project" in out
    assert "remaining with the rules on:" in out

    assert replay_module.main(["--db", str(rt.db.db_path), "--list-unscoped"]) == 0
    inventory = capsys.readouterr().out
    lines = inventory.strip().splitlines()
    assert lines[0] == "legacy-unscoped documents: 4"
    assert lines[1].startswith("doc_path\tpage_type\tfreshness_state")
    assert any(DOC_U in line for line in lines[2:])
    assert not any(DOC_A in line for line in lines[2:])
