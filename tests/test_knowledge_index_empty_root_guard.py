"""Empty-knowledge-root guard for the FTS index sync.

When a full rebuild of ``knowledge_fts`` finds nothing with content under the knowledge
root while the table still holds rows, the rebuild is skipped: the table and the freshness
ledger stay as they are, and a WARNING names the root, the rows kept, the candidate file
count and the switch that lets the rebuild run anyway. "Empty" is decided on ``stat``
alone: no candidate document (the root was deleted or emptied), or candidate files that
are all 0 bytes. A root with at least one candidate that holds content, an empty table, a
legitimately emptied table and the incremental sync keep their pre-guard behaviour.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

from ai_flywheel import cli
from ai_flywheel.adapters.knowledge_index import KnowledgeIndexMixin
from ai_flywheel.config import EXPLAINED_KEYS, FlywheelConfig, KnowledgeSinkConfig
from ai_flywheel.plugins.contracts import SCHEMA_FILE_NAME
from ai_flywheel.runtime import FlywheelRuntime

REPO_ROOT = Path(__file__).resolve().parents[1]
LOGGER = "ai_flywheel.adapters.knowledge_index"
SWITCH = "knowledge_sink.allow_empty_root_rebuild"

# The smallest Wiki contract the index sync loads: one formal_active partition.
SCHEMA = """---
title: Minimal index schema
partition_contract:
  partitions:
    topics:
      root: notes
content_contract:
  scope_profiles:
    formal_active:
      partition_ids: [topics]
---
"""


def _doc(title: str, token: str, *, status: str = "active", **frontmatter: str) -> str:
    extra = "".join(f"{key}: {value}\n" for key, value in frontmatter.items())
    return f"---\ntitle: {title}\nstatus: {status}\n{extra}---\n{token}\n"


def _write(kb: Path, name: str, text: str) -> Path:
    path = kb / "lessons" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def _zero_byte_files(kb: Path) -> None:
    """Truncate every candidate page under the root to 0 bytes; the files stay where they are."""
    for path in kb.rglob("*.md"):
        if path.name != SCHEMA_FILE_NAME:
            path.write_bytes(b"")


def _config(tmp_path: Path, *, allow_empty_root_rebuild: bool = False) -> FlywheelConfig:
    if not (tmp_path / "profile").is_dir():
        shutil.copytree(REPO_ROOT / "profile", tmp_path / "profile")
    cfg = FlywheelConfig(base_dir=tmp_path)
    cfg.knowledge_sink.root = str(tmp_path / "kb")
    cfg.knowledge_sink.allow_empty_root_rebuild = allow_empty_root_rebuild
    cfg.capabilities.skills_dirs = []
    return cfg


def _runtime(cfg: FlywheelConfig, *, skip_fts_sync: bool = False) -> FlywheelRuntime:
    """A runtime over ``cfg``; without ``skip_fts_sync`` its constructor runs the startup sync."""
    return FlywheelRuntime(cfg, skip_fts_sync=skip_fts_sync)


def _snapshot(rt: FlywheelRuntime) -> tuple[list[tuple[Any, ...]], list[tuple[Any, ...]]]:
    """Every ``knowledge_fts`` row and every freshness-ledger row, as stored."""
    with rt.db.connect() as conn:
        fts = [tuple(row) for row in conn.execute("SELECT * FROM knowledge_fts ORDER BY doc_path").fetchall()]
        ledger = [
            tuple(row)
            for row in conn.execute("SELECT * FROM knowledge_card_metrics ORDER BY doc_path").fetchall()
        ]
    return fts, ledger


def _hits(rt: FlywheelRuntime, token: str) -> list[str]:
    return [str(hit.get("doc_path")) for hit in rt.db.search_knowledge_fts(token)]


def _body_lengths(rt: FlywheelRuntime) -> dict[str, int]:
    with rt.db.connect() as conn:
        rows = conn.execute("SELECT doc_path, LENGTH(body) FROM knowledge_fts ORDER BY doc_path").fetchall()
    return {str(row[0]): int(row[1]) for row in rows}


def _rows_holding(rt: FlywheelRuntime, token: str) -> int:
    with rt.db.connect() as conn:
        row = conn.execute("SELECT COUNT(*) FROM knowledge_fts WHERE body LIKE ?", (f"%{token}%",)).fetchone()
    return int(row[0])


def _warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == LOGGER and record.levelno == logging.WARNING
    ]


def _remove_everything_under(kb: Path) -> None:
    for path in sorted(kb.rglob("*"), reverse=True):
        path.unlink() if path.is_file() else path.rmdir()


# ---------------- the guard ----------------


@pytest.mark.parametrize("empty", ["deleted", "emptied"])
def test_a_restart_with_an_empty_root_keeps_the_index_and_warns(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, empty: str
):
    cfg = _config(tmp_path)
    kb = tmp_path / "kb"
    _write(kb, "a.md", _doc("Alpha", "alpha-token", freshness_tier="evolving", last_verified="2026-01-01"))
    _write(kb, "b.md", _doc("Beta", "beta-token"))
    _write(kb, "c.md", _doc("Gamma", "gamma-token"))
    first = _runtime(cfg, skip_fts_sync=True)
    assert first.knowledge.sync_fts_index() == 3
    before = _snapshot(first)
    assert len(before[0]) == 3 and len(before[1]) == 1  # the index and the freshness ledger

    if empty == "deleted":
        shutil.rmtree(kb)
    else:
        _remove_everything_under(kb)
    assert not (kb.exists() and list(kb.rglob("*.md")))

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        restarted = _runtime(cfg)  # the startup sync, as `serve` runs it

    assert restarted.db.count_knowledge_fts() == 3
    assert _snapshot(restarted) == before
    assert _hits(restarted, "gamma-token") == ["lessons/c.md"]
    warnings = _warnings(caplog)
    assert len(warnings) == 1
    message = warnings[0]
    assert message.startswith("knowledge_fts rebuild skipped")
    assert str(kb) in message
    assert "3 row(s)" in message
    assert "candidate files: 0" in message
    assert SWITCH in message

    # The skipped sync returned the rows it kept, and a later sync while the root is still
    # absent is skipped again with the same warning.
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        assert restarted.knowledge.sync_fts_index() == 3
    assert restarted.db.count_knowledge_fts() == 3
    assert _snapshot(restarted) == before
    assert len(_warnings(caplog)) == 1


def test_a_restart_with_zero_byte_files_keeps_the_index_and_warns(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    """Every candidate is still there, all 0 bytes: the table is kept, not refilled with blanks."""
    cfg = _config(tmp_path)
    kb = tmp_path / "kb"
    _write(kb, "a.md", _doc("Alpha", "alpha-token", freshness_tier="evolving", last_verified="2026-01-01"))
    _write(kb, "b.md", _doc("Beta", "beta-token"))
    _write(kb, "c.md", _doc("Gamma", "gamma-token"))
    first = _runtime(cfg, skip_fts_sync=True)
    assert first.knowledge.sync_fts_index() == 3
    before = _snapshot(first)
    assert len(before[0]) == 3 and len(before[1]) == 1
    _zero_byte_files(kb)
    pages = sorted(kb.rglob("*.md"))
    assert len(pages) == 3 and all(page.stat().st_size == 0 for page in pages)

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        restarted = _runtime(cfg)  # the startup sync, as `serve` runs it

    assert restarted.db.count_knowledge_fts() == 3
    assert _snapshot(restarted) == before
    assert _hits(restarted, "alpha-token") == ["lessons/a.md"]
    assert _hits(restarted, "gamma-token") == ["lessons/c.md"]
    warnings = _warnings(caplog)
    assert len(warnings) == 1
    message = warnings[0]
    assert message.startswith("knowledge_fts rebuild skipped")
    assert str(kb) in message
    assert "3 row(s)" in message
    assert "candidate files: 3" in message
    assert "with content: 0" in message
    assert SWITCH in message

    # The skipped sync returned the rows it kept, and a later sync in the same process, whose
    # first sync was skipped, decides again and warns again.
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        assert restarted.knowledge.sync_fts_index() == 3
    assert restarted.db.count_knowledge_fts() == 3
    assert _snapshot(restarted) == before
    assert len(_warnings(caplog)) == 1


@pytest.mark.parametrize("empty", ["deleted", "zero-byte"])
def test_the_warning_reaches_the_startup_output_without_any_logging_setup(
    tmp_path: Path, empty: str
):
    cfg = _config(tmp_path)
    kb = tmp_path / "kb"
    _write(kb, "a.md", _doc("Alpha", "alpha-token"))
    _write(kb, "b.md", _doc("Beta", "beta-token"))
    _write(kb, "c.md", _doc("Gamma", "gamma-token"))
    first = _runtime(cfg, skip_fts_sync=True)
    assert first.knowledge.sync_fts_index() == 3
    if empty == "deleted":
        shutil.rmtree(kb)
    else:
        _zero_byte_files(kb)

    code = (
        "import sys\n"
        "from ai_flywheel.config import FlywheelConfig\n"
        "from ai_flywheel.runtime import FlywheelRuntime\n"
        "cfg = FlywheelConfig(base_dir=sys.argv[1])\n"
        "cfg.knowledge_sink.root = sys.argv[2]\n"
        "cfg.capabilities.skills_dirs = []\n"
        "rt = FlywheelRuntime(cfg)\n"
        "print('rows=' + str(rt.db.count_knowledge_fts()))\n"
    )
    env = {**os.environ, "PYTHONPATH": str(REPO_ROOT / "backend"), "PYTHONIOENCODING": "utf-8"}
    proc = subprocess.run(
        [sys.executable, "-c", code, str(tmp_path), str(kb)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        check=False,
    )

    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "rows=3"
    assert proc.stderr.count("knowledge_fts rebuild skipped") == 1
    assert str(kb) in proc.stderr
    assert "3 row(s)" in proc.stderr
    assert ("candidate files: 0" if empty == "deleted" else "candidate files: 3") in proc.stderr
    assert SWITCH in proc.stderr


@pytest.mark.parametrize("empty", ["deleted", "zero-byte"])
def test_the_index_rebuilds_once_the_root_is_back(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, empty: str
):
    cfg = _config(tmp_path)
    kb = tmp_path / "kb"
    _write(kb, "a.md", _doc("Alpha", "alpha-token"))
    _write(kb, "b.md", _doc("Beta", "beta-token"))
    first = _runtime(cfg, skip_fts_sync=True)
    assert first.knowledge.sync_fts_index() == 2
    if empty == "deleted":
        shutil.rmtree(kb)
    else:
        _zero_byte_files(kb)
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        restarted = _runtime(cfg)
    # The skipped sync kept the rows, so the index still answers while the root is contentless.
    assert restarted.db.count_knowledge_fts() == 2
    assert _hits(restarted, "alpha-token") == ["lessons/a.md"]
    assert _hits(restarted, "beta-token") == ["lessons/b.md"]

    # The root returns with what is on disk now: `a` has its content back, `d` is new, and `b` is
    # gone (it was deleted, or it was removed while still 0 bytes). The skipped sync left nothing
    # to trust, so the next one rebuilds from the disk.
    _write(kb, "a.md", _doc("Alpha", "alpha-token"))
    _write(kb, "d.md", _doc("Delta", "delta-token"))
    (kb / "lessons" / "b.md").unlink(missing_ok=True)
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        assert restarted.knowledge.sync_fts_index() == 2
    assert _hits(restarted, "alpha-token") == ["lessons/a.md"]
    assert _hits(restarted, "delta-token") == ["lessons/d.md"]
    assert _hits(restarted, "beta-token") == []
    assert _warnings(caplog) == []


def test_the_switch_lets_the_rebuild_empty_the_index(tmp_path: Path, caplog: pytest.LogCaptureFixture):
    cfg = _config(tmp_path)
    kb = tmp_path / "kb"
    _write(kb, "a.md", _doc("Alpha", "alpha-token"))
    _write(kb, "b.md", _doc("Beta", "beta-token"))
    first = _runtime(cfg, skip_fts_sync=True)
    assert first.knowledge.sync_fts_index() == 2
    shutil.rmtree(kb)

    allowed = _config(tmp_path, allow_empty_root_rebuild=True)
    restarted = _runtime(allowed, skip_fts_sync=True)
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        # The full rebuild itself runs with the switch on and returns 0.
        assert restarted.knowledge.sync_fts_index() == 0

    assert restarted.db.count_knowledge_fts() == 0
    assert _hits(restarted, "alpha-token") == []
    assert _warnings(caplog) == []
    # A process started with the switch on ends the same way.
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        again = _runtime(allowed)
    assert again.db.count_knowledge_fts() == 0
    assert _warnings(caplog) == []


def test_the_switch_lets_the_rebuild_run_on_zero_byte_files(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    cfg = _config(tmp_path)
    kb = tmp_path / "kb"
    _write(kb, "a.md", _doc("Alpha", "alpha-token"))
    _write(kb, "b.md", _doc("Beta", "beta-token"))
    first = _runtime(cfg, skip_fts_sync=True)
    assert first.knowledge.sync_fts_index() == 2
    _zero_byte_files(kb)

    allowed = _config(tmp_path, allow_empty_root_rebuild=True)
    restarted = _runtime(allowed, skip_fts_sync=True)
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        # The full rebuild runs with the switch on: without a schema every 0-byte file is still
        # a candidate and lands in the table as an empty-body row.
        assert restarted.knowledge.sync_fts_index() == 2

    assert restarted.db.count_knowledge_fts() == 2
    assert set(_body_lengths(restarted).values()) == {0}
    assert _hits(restarted, "alpha-token") == []
    assert _hits(restarted, "beta-token") == []
    assert _warnings(caplog) == []
    # A process started with the switch on ends the same way.
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        again = _runtime(allowed)
    assert again.db.count_knowledge_fts() == 2
    assert set(_body_lengths(again).values()) == {0}
    assert _warnings(caplog) == []


def test_first_run_with_an_empty_table_and_an_empty_root_is_unchanged(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
):
    cfg = _config(tmp_path)
    kb = tmp_path / "kb"
    kb.mkdir(parents=True, exist_ok=True)
    rt = _runtime(cfg, skip_fts_sync=True)
    rebuilt: list[int] = []
    real_rebuild = rt.db.rebuild_knowledge_fts

    def spy_rebuild(docs: Any) -> int:
        rebuilt.append(len(docs))
        return real_rebuild(docs)

    monkeypatch.setattr(rt.db, "rebuild_knowledge_fts", spy_rebuild)
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        assert rt.knowledge.sync_fts_index() == 0

    # The old path: an empty table is rebuilt from the (empty) root without a warning.
    assert rebuilt == [0]
    assert rt.db.count_knowledge_fts() == 0
    assert _warnings(caplog) == []

    # Positive control: once a document is there, the same runtime indexes it.
    _write(kb, "a.md", _doc("Alpha", "alpha-token"))
    assert rt.knowledge.sync_fts_index() == 1
    assert _hits(rt, "alpha-token") == ["lessons/a.md"]


def test_first_run_with_an_empty_table_and_zero_byte_files_is_unchanged(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
):
    cfg = _config(tmp_path)
    kb = tmp_path / "kb"
    for name in ("a.md", "b.md"):
        _write(kb, name, "")
    pages = sorted(kb.rglob("*.md"))
    assert len(pages) == 2 and all(page.stat().st_size == 0 for page in pages)
    rt = _runtime(cfg, skip_fts_sync=True)
    rebuilt: list[int] = []
    real_rebuild = rt.db.rebuild_knowledge_fts

    def spy_rebuild(docs: Any) -> int:
        rebuilt.append(len(docs))
        return real_rebuild(docs)

    monkeypatch.setattr(rt.db, "rebuild_knowledge_fts", spy_rebuild)
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        assert rt.knowledge.sync_fts_index() == 2

    # There is nothing to lose: the empty table is rebuilt from the 0-byte files without a warning.
    assert rebuilt == [2]
    assert rt.db.count_knowledge_fts() == 2
    assert _warnings(caplog) == []

    # Positive control: once one file holds content, the same runtime indexes it.
    _write(kb, "a.md", _doc("Alpha", "alpha-token"))
    assert rt.knowledge.sync_fts_index() == 2
    assert _hits(rt, "alpha-token") == ["lessons/a.md"]


def test_a_root_with_candidates_is_rebuilt_as_before(tmp_path: Path, caplog: pytest.LogCaptureFixture):
    cfg = _config(tmp_path)
    kb = tmp_path / "kb"
    _write(kb, "a.md", _doc("Alpha", "alpha-token"))
    _write(kb, "b.md", _doc("Beta", "beta-token"))
    first = _runtime(cfg, skip_fts_sync=True)
    assert first.knowledge.sync_fts_index() == 2

    # A different set of documents is on disk when the process starts again.
    shutil.rmtree(kb)
    _write(kb, "d.md", _doc("Delta", "delta-token"))
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        restarted = _runtime(cfg)

    assert restarted.db.count_knowledge_fts() == 1
    assert _hits(restarted, "delta-token") == ["lessons/d.md"]
    assert _hits(restarted, "alpha-token") == []
    assert _warnings(caplog) == []


def test_a_root_mixing_zero_byte_and_non_empty_files_is_rebuilt_as_before(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    cfg = _config(tmp_path)
    kb = tmp_path / "kb"
    _write(kb, "a.md", _doc("Alpha", "alpha-token"))
    _write(kb, "b.md", _doc("Beta", "beta-token"))
    first = _runtime(cfg, skip_fts_sync=True)
    assert first.knowledge.sync_fts_index() == 2

    # One candidate still holds content; two others are 0 bytes.
    _write(kb, "a.md", _doc("Alpha", "alpha-token"))
    (kb / "lessons" / "b.md").write_bytes(b"")
    _write(kb, "c.md", "")
    _write(kb, "d.md", _doc("Delta", "delta-token"))
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        restarted = _runtime(cfg)

    # The rebuild runs as usual: the 0-byte files are indexed as empty-body rows next to the
    # documents that carry content.
    assert restarted.db.count_knowledge_fts() == 4
    body_lengths = _body_lengths(restarted)
    assert body_lengths["lessons/a.md"] > 0 and body_lengths["lessons/d.md"] > 0
    assert body_lengths["lessons/b.md"] == 0 and body_lengths["lessons/c.md"] == 0
    assert _hits(restarted, "alpha-token") == ["lessons/a.md"]
    assert _hits(restarted, "delta-token") == ["lessons/d.md"]
    assert _hits(restarted, "beta-token") == []
    assert _warnings(caplog) == []


def test_a_rebuild_that_legitimately_empties_the_table_still_runs(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    cfg = _config(tmp_path)
    kb = tmp_path / "kb"
    _write(kb, "a.md", _doc("Alpha", "alpha-token"))
    _write(kb, "b.md", _doc("Beta", "beta-token"))
    first = _runtime(cfg, skip_fts_sync=True)
    assert first.knowledge.sync_fts_index() == 2

    # Both documents are archived on disk: candidates are there, the rebuild result is empty.
    _write(kb, "a.md", _doc("Alpha", "alpha-token", status="archived"))
    _write(kb, "b.md", _doc("Beta", "beta-token", status="archived"))
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        restarted = _runtime(cfg)

    assert restarted.db.count_knowledge_fts() == 0
    assert _warnings(caplog) == []


def test_a_schema_governed_root_with_zero_byte_pages_keeps_the_index(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    """With a schema the 0-byte pages all fail to parse; without the guard the table loses every row."""
    cfg = _config(tmp_path)
    kb = tmp_path / "kb"
    (kb / "notes").mkdir(parents=True, exist_ok=True)
    schema_path = kb / SCHEMA_FILE_NAME
    schema_path.write_text(SCHEMA, encoding="utf-8", newline="\n")
    for name, token in (("a.md", "alpha-token"), ("b.md", "beta-token")):
        (kb / "notes" / name).write_text(_doc(name, token), encoding="utf-8", newline="\n")
    first = _runtime(cfg, skip_fts_sync=True)
    assert first.knowledge.sync_fts_index() == 2
    before = _snapshot(first)
    _zero_byte_files(kb)
    assert schema_path.stat().st_size > 0  # the schema itself is not a candidate page

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        restarted = _runtime(cfg)

    assert restarted.db.count_knowledge_fts() == 2
    assert _snapshot(restarted) == before
    assert _hits(restarted, "alpha-token") == ["notes/a.md"]
    warnings = _warnings(caplog)
    assert len(warnings) == 1
    assert "candidate files: 2" in warnings[0]
    assert SWITCH in warnings[0]


def test_the_guard_decides_on_stat_alone_without_reading_a_page(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
):
    cfg = _config(tmp_path)
    kb = tmp_path / "kb"
    _write(kb, "a.md", _doc("Alpha", "alpha-token"))
    _write(kb, "b.md", _doc("Beta", "beta-token"))
    first = _runtime(cfg, skip_fts_sync=True)
    assert first.knowledge.sync_fts_index() == 2
    _zero_byte_files(kb)

    read_pages: list[str] = []
    real_build = KnowledgeIndexMixin._build_search_doc

    def spy_build(self: Any, md: Path, rel: str, *args: Any, **kwargs: Any) -> Any:
        read_pages.append(rel)
        return real_build(self, md, rel, *args, **kwargs)

    monkeypatch.setattr(KnowledgeIndexMixin, "_build_search_doc", spy_build)
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        restarted = _runtime(cfg)

    assert restarted.db.count_knowledge_fts() == 2
    assert read_pages == []  # the guard was decided on stat alone
    assert len(_warnings(caplog)) == 1

    # Positive control: once a page holds content again, a sync reads the pages.
    _write(kb, "a.md", _doc("Alpha", "alpha-token"))
    assert restarted.knowledge.sync_fts_index() == 2
    assert read_pages == ["lessons/a.md", "lessons/b.md"]


@pytest.mark.parametrize(
    "content",
    [
        pytest.param(b" \n\t\n", id="whitespace-only"),
        pytest.param(b"\xef\xbb\xbf", id="bom-only"),
        pytest.param(b"---\ntitle: Alpha\n---\n", id="frontmatter-only"),
        pytest.param(b"\xff\xff\xff", id="undecodable"),
    ],
)
def test_non_zero_byte_files_without_a_body_are_not_intercepted(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, content: bytes
):
    """Known boundary: only 0 bytes counts as empty; other contentless files rebuild as before."""
    cfg = _config(tmp_path)
    kb = tmp_path / "kb"
    _write(kb, "a.md", _doc("Alpha", "alpha-token"))
    _write(kb, "b.md", _doc("Beta", "beta-token"))
    first = _runtime(cfg, skip_fts_sync=True)
    assert first.knowledge.sync_fts_index() == 2
    assert _rows_holding(first, "beta-token") == 1

    for path in kb.rglob("*.md"):
        path.write_bytes(content)
    assert all(path.stat().st_size > 0 for path in kb.rglob("*.md"))
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        restarted = _runtime(cfg)

    # Non-zero bytes: the rebuild runs exactly as before the guard existed.
    assert restarted.db.count_knowledge_fts() == 2
    assert _rows_holding(restarted, "beta-token") == 0
    assert _hits(restarted, "beta-token") == []
    assert _warnings(caplog) == []


def test_an_incremental_sync_with_every_document_gone_is_unchanged(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    """Known boundary: the in-process incremental path is not touched by the guard."""
    cfg = _config(tmp_path)
    kb = tmp_path / "kb"
    _write(kb, "a.md", _doc("Alpha", "alpha-token"))
    _write(kb, "b.md", _doc("Beta", "beta-token"))
    rt = _runtime(cfg)
    assert rt.db.count_knowledge_fts() == 2

    for path in kb.rglob("*.md"):
        path.unlink()
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        assert rt.knowledge.sync_fts_index() == 0

    assert rt.db.count_knowledge_fts() == 0
    assert _warnings(caplog) == []


def test_an_incremental_sync_with_every_file_truncated_is_unchanged(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    """Known boundary: an in-process truncation takes the incremental path and is not guarded."""
    cfg = _config(tmp_path)
    kb = tmp_path / "kb"
    _write(kb, "a.md", _doc("Alpha", "alpha-token"))
    _write(kb, "b.md", _doc("Beta", "beta-token"))
    rt = _runtime(cfg)
    assert rt.db.count_knowledge_fts() == 2

    _zero_byte_files(kb)
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        assert rt.knowledge.sync_fts_index() == 2

    assert set(_body_lengths(rt).values()) == {0}
    assert _hits(rt, "alpha-token") == []
    assert _warnings(caplog) == []


# ---------------- the switch ----------------


def test_the_switch_defaults_to_off_and_is_documented():
    assert KnowledgeSinkConfig().allow_empty_root_rebuild is False
    assert SWITCH in EXPLAINED_KEYS
    example = yaml.safe_load((REPO_ROOT / "flywheel.yaml.example").read_text(encoding="utf-8"))
    assert example["knowledge_sink"]["allow_empty_root_rebuild"] is False


def test_config_explain_reports_the_switch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    for name in list(os.environ):
        if name.startswith("FLYWHEEL_"):
            monkeypatch.delenv(name, raising=False)
    config_path = tmp_path / "flywheel.yaml"

    def reported() -> tuple[Any, str]:
        rc = cli.main(["--config", str(config_path), "config", "explain", "--json"])
        assert rc == 0
        out = capsys.readouterr().out
        item = next(item for item in json.loads(out)["items"] if item["key"] == SWITCH)
        return item["value"], item["source"]

    assert reported() == (False, "default")
    config_path.write_text(
        yaml.safe_dump({"knowledge_sink": {"allow_empty_root_rebuild": True}}), encoding="utf-8"
    )
    assert reported() == (True, "yaml")
