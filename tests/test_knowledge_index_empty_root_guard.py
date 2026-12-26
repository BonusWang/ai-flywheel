"""Empty-knowledge-root guard for the FTS index sync.

When a full rebuild of ``knowledge_fts`` finds no candidate document under the knowledge
root while the table still holds rows (the root was deleted or emptied), the rebuild is
skipped: the table and the freshness ledger stay as they are, and a WARNING names the
root, the rows kept and the switch that lets the rebuild run anyway. The guard keys on
candidate files only, so a root that still holds files, an empty table and the incremental
sync keep their pre-guard behaviour.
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
from ai_flywheel.config import EXPLAINED_KEYS, FlywheelConfig, KnowledgeSinkConfig
from ai_flywheel.runtime import FlywheelRuntime

REPO_ROOT = Path(__file__).resolve().parents[1]
LOGGER = "ai_flywheel.adapters.knowledge_index"
SWITCH = "knowledge_sink.allow_empty_root_rebuild"


def _doc(title: str, token: str, *, status: str = "active", **frontmatter: str) -> str:
    extra = "".join(f"{key}: {value}\n" for key, value in frontmatter.items())
    return f"---\ntitle: {title}\nstatus: {status}\n{extra}---\n{token}\n"


def _write(kb: Path, name: str, text: str) -> Path:
    path = kb / "lessons" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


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
    assert "knowledge_fts rebuild skipped" in message
    assert str(kb) in message
    assert "3 row(s)" in message
    assert SWITCH in message

    # The skipped sync returned the rows it kept, and a later sync while the root is still
    # absent is skipped again with the same warning.
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        assert restarted.knowledge.sync_fts_index() == 3
    assert restarted.db.count_knowledge_fts() == 3
    assert _snapshot(restarted) == before
    assert len(_warnings(caplog)) == 1


def test_the_warning_reaches_the_startup_output_without_any_logging_setup(tmp_path: Path):
    cfg = _config(tmp_path)
    kb = tmp_path / "kb"
    _write(kb, "a.md", _doc("Alpha", "alpha-token"))
    _write(kb, "b.md", _doc("Beta", "beta-token"))
    _write(kb, "c.md", _doc("Gamma", "gamma-token"))
    first = _runtime(cfg, skip_fts_sync=True)
    assert first.knowledge.sync_fts_index() == 3
    shutil.rmtree(kb)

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
    assert SWITCH in proc.stderr


def test_the_index_rebuilds_once_the_root_is_back(tmp_path: Path, caplog: pytest.LogCaptureFixture):
    cfg = _config(tmp_path)
    kb = tmp_path / "kb"
    _write(kb, "a.md", _doc("Alpha", "alpha-token"))
    _write(kb, "b.md", _doc("Beta", "beta-token"))
    first = _runtime(cfg, skip_fts_sync=True)
    assert first.knowledge.sync_fts_index() == 2
    shutil.rmtree(kb)
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        restarted = _runtime(cfg)
    assert restarted.db.count_knowledge_fts() == 2

    # The root returns with what is on disk now: the skipped sync left nothing to trust.
    _write(kb, "a.md", _doc("Alpha", "alpha-token"))
    _write(kb, "d.md", _doc("Delta", "delta-token"))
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


def test_the_guard_keys_on_candidate_files_not_on_what_they_yield(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    """Known boundary: files that are present but hold nothing are still candidates."""
    cfg = _config(tmp_path)
    kb = tmp_path / "kb"
    _write(kb, "a.md", _doc("Alpha", "alpha-token"))
    _write(kb, "b.md", _doc("Beta", "beta-token"))
    first = _runtime(cfg, skip_fts_sync=True)
    assert first.knowledge.sync_fts_index() == 2
    for path in kb.rglob("*.md"):
        path.write_bytes(b"")

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        restarted = _runtime(cfg)

    assert restarted.db.count_knowledge_fts() == 2
    with restarted.db.connect() as conn:
        body_lengths = [row[0] for row in conn.execute("SELECT LENGTH(body) FROM knowledge_fts").fetchall()]
    assert body_lengths == [0, 0]
    assert _hits(restarted, "alpha-token") == []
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
