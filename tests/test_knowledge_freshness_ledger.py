"""Knowledge freshness ledger: terminal-status folding, orphan cleanup and rollback cleanup.

The ledger ``knowledge_card_metrics`` speaks four states (``fresh``, ``needs_recheck``,
``superseded``, ``archived``). One shared mapping, ``TERMINAL_STATUS_LEDGER``, folds the
document statuses the search surface excludes into those terminal states (``retired``,
``deprecated`` and ``placeholder`` fold into ``archived``; ``snapshot`` and ``process_data``
do not fold). A full rebuild that really runs under a usable root also converges the ledger
to the candidate surface (rows whose file is gone or sits outside the surface, such as
root-level core files and ``raw-原始素材/`` pages, are dropped), while the empty-root guard
and an empty table on an empty root leave the ledger untouched; the incremental sync never
deletes ledger rows off the surface. A P04 batch rollback that deletes a new file drops the
row the write had registered. (The ledger surface and the private-page rules are pinned in
``test_knowledge_ledger_surface.py``.)
"""
from __future__ import annotations

import logging
import os
import shutil
import textwrap
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from ai_flywheel.adapters.knowledge import EXCLUDED_STATUSES
from ai_flywheel.app import create_app
from ai_flywheel.config import FlywheelConfig
from ai_flywheel.core.time_utils import shanghai_today_ymd
from ai_flywheel.plugins.contracts import SCHEMA_FILE_NAME
from ai_flywheel.runtime import FlywheelRuntime

REPO_ROOT = Path(__file__).resolve().parents[1]
LOGGER = "ai_flywheel.adapters.knowledge_index"
PROJECT_NOTE_DIR = "wiki-知识库/projects-项目/demo/实战笔记"

# The smallest Wiki contract the index sync loads: two formal_active partitions, one page
# type whose status list carries every status the mapping knows.
WIKI_SCHEMA = textwrap.dedent(
    """\
    ---
    title: Freshness ledger test schema
    description: Minimal schema for the freshness ledger tests
    type: protocol
    created: 2026-01-01
    updated: 2026-01-01
    status: active
    authority: test
    load_policy: always
    core_contract:
      version: "2.1"
      core_files:
        - .wiki-schema.md
      required_fields: [title, description, type, created, updated]
    partition_contract:
      version: "1.0"
      partitions:
        entities:
          root: notes
        projects:
          root: wiki-知识库/projects-项目
    content_contract:
      schema_id: freshness-ledger-test-contract
      version: "1.4.1"
      legacy_type_aliases: {}
      scope_profiles:
        formal_active:
          partition_ids: [entities, projects]
          exclude_status: [archived, deprecated, retired, placeholder, superseded]
      status_semantics:
        active: {searchable: true}
        superseded: {searchable: false}
        retired: {searchable: false}
        archived: {searchable: false}
        deprecated: {searchable: false}
        placeholder: {searchable: false}
        snapshot: {searchable: false}
        process_data: {searchable: false}
      page_types:
        project-practice-lite:
          partition: projects
          required_fields: [title, description, type, project_id, record_id, load_policy, default_load, created, updated, status]
          path_pattern: "^[^/]+/实战笔记/[^/]+\\\\.md$"
          allowed_status: [active, deprecated, archived, retired, placeholder, superseded, snapshot, process_data]
    ---

    # Freshness ledger test schema
    """
)


# ---------------- helpers ----------------


def _config(
    tmp_path: Path,
    *,
    schema: str | None = None,
    allow_empty_root_rebuild: bool = False,
) -> FlywheelConfig:
    if not (tmp_path / "profile").is_dir():
        shutil.copytree(REPO_ROOT / "profile", tmp_path / "profile")
    kb = tmp_path / "kb"
    kb.mkdir(parents=True, exist_ok=True)
    if schema is not None and not (kb / SCHEMA_FILE_NAME).exists():
        (kb / SCHEMA_FILE_NAME).write_text(schema, encoding="utf-8", newline="\n")
    cfg = FlywheelConfig(base_dir=tmp_path)
    cfg.knowledge_sink.root = str(kb)
    cfg.knowledge_sink.allowed_write_prefixes = ["wiki-知识库/", "notes/"]
    cfg.knowledge_sink.wiki_gate_require_scripts = False
    cfg.knowledge_sink.allow_empty_root_rebuild = allow_empty_root_rebuild
    cfg.capabilities.skills_dirs = []
    return cfg


def _changed(path: Path, text: str) -> None:
    """Rewrite a document so that the sync cannot miss that it changed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    previous = path.stat().st_mtime_ns if path.exists() else None
    path.write_text(text, encoding="utf-8", newline="\n")
    stat = path.stat()
    mtime = stat.st_mtime_ns if previous != stat.st_mtime_ns else stat.st_mtime_ns + 1_000_000
    os.utime(path, ns=(stat.st_atime_ns, mtime))


def _doc(title: str, token: str, *, status: str = "active", **frontmatter: str) -> str:
    extra = "".join(f"{key}: {value}\n" for key, value in frontmatter.items())
    return f"---\ntitle: {title}\nstatus: {status}\n{extra}---\n{token}\n"


def _dated_doc(title: str, token: str, *, status: str = "active") -> str:
    """A page whose ledger dates are already in the past."""
    return _doc(
        title,
        token,
        status=status,
        freshness_tier="evolving",
        last_verified="2000-01-01",
        valid_until="2000-06-01",
    )


def _entity_doc(title: str, token: str, *, status: str = "active") -> str:
    head = (
        f"---\ntitle: {title}\ndescription: entity fixture\ntype: entity\ntags: [fixture]\n"
        f"sources: [fixture]\nconfidence: STATED\ncreated: 2026-01-01\nupdated: 2026-01-01\n"
        f"status: {status}\nfreshness_tier: evolving\nlast_verified: 2000-01-01\nvalid_until: 2000-06-01\n---\n"
    )
    return head + f"# {title}\n\n{token}\n"


def _lite(status: str, title: str, body: str = "replay body") -> str:
    return textwrap.dedent(
        f"""\
        ---
        title: {title}
        description: 症状：回放；组件：台账；环境：沙箱
        type: project-practice-lite
        project_id: demo
        record_id: replay-2026-12-27-ledger
        load_policy: on_demand
        default_load: false
        created: 2026-12-27
        updated: 2026-12-27
        status: {status}
        tags: [replay, ledger]
        ---

        # {title}

        ## 结论

        {body}

        ## 适用范围

        仅测试夹具。

        ## 来源

        [[demo 实战笔记索引]]
        """
    )


def _seed_row(rt: FlywheelRuntime, rel: str, state: str = "fresh") -> None:
    rt.db.upsert_knowledge_freshness(
        doc_path=rel,
        freshness_tier="evolving",
        last_verified_at="2000-01-01",
        valid_until="2000-06-01",
        freshness_state=state,
    )


def _hits(rt: FlywheelRuntime, token: str) -> list[str]:
    return [str(hit.get("doc_path")) for hit in rt.db.search_knowledge_fts(token)]


def _snapshot(rt: FlywheelRuntime) -> tuple[list[tuple[Any, ...]], list[tuple[Any, ...]]]:
    with rt.db.connect() as conn:
        fts = [tuple(row) for row in conn.execute("SELECT * FROM knowledge_fts ORDER BY doc_path").fetchall()]
        ledger = [
            tuple(row)
            for row in conn.execute("SELECT * FROM knowledge_card_metrics ORDER BY doc_path").fetchall()
        ]
    return fts, ledger


def _indexed_paths(rt: FlywheelRuntime) -> set[str]:
    with rt.db.connect() as conn:
        return {str(row[0]) for row in conn.execute("SELECT doc_path FROM knowledge_fts").fetchall()}


def _warnings(caplog: Any) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == LOGGER and record.levelno == logging.WARNING
    ]


# ---------------- A. terminal status vocabulary ----------------


def test_the_shared_mapping_feeds_the_index_and_ledger_vocabularies():
    from ai_flywheel.adapters.knowledge_index import RETIRED_LEDGER_STATES
    from ai_flywheel.adapters.knowledge_types import TERMINAL_STATUS_LEDGER

    assert TERMINAL_STATUS_LEDGER == {
        "archived": "archived",
        "superseded": "superseded",
        "retired": "archived",
        "deprecated": "archived",
        "placeholder": "archived",
        "snapshot": None,
        "process_data": None,
    }
    assert EXCLUDED_STATUSES == frozenset(TERMINAL_STATUS_LEDGER)
    assert RETIRED_LEDGER_STATES == frozenset({"archived", "superseded"})


def test_terminal_statuses_fold_into_archived_and_leave_the_index(tmp_path: Path):
    cfg = _config(tmp_path)
    kb = tmp_path / "kb"
    statuses = ["active", "retired", "deprecated", "placeholder", "superseded", "snapshot", "process_data"]
    for status in statuses:
        _changed(kb / "lessons" / f"{status}.md", _dated_doc(f"{status} card", f"{status}-token", status=status))

    rt = FlywheelRuntime(cfg)  # the constructor's startup sync is a full rebuild

    rows = rt.db.get_knowledge_freshness_map()
    expected = {
        "active": "fresh",
        "retired": "archived",
        "deprecated": "archived",
        "placeholder": "archived",
        "superseded": "superseded",
        "snapshot": "fresh",
        "process_data": "fresh",
    }
    for status, state in expected.items():
        row = rows[f"lessons/{status}.md"]
        assert row["freshness_state"] == state, status
    # The folded rows are archived: not expired, never in the index.
    for status in ("retired", "deprecated", "placeholder"):
        assert rows[f"lessons/{status}.md"]["is_expired"] is False, status
        assert _hits(rt, f"{status}-token") == [], status
    assert _hits(rt, "superseded-token") == []
    # snapshot / process_data do not fold: their row stays fresh and they stay indexed.
    for status in ("snapshot", "process_data"):
        assert _hits(rt, f"{status}-token") == [f"lessons/{status}.md"], status
    assert _hits(rt, "active-token") == ["lessons/active.md"]


def test_schema_governed_root_folds_terminal_statuses_and_keeps_snapshot_ledger_row(tmp_path: Path):
    cfg = _config(tmp_path, schema=WIKI_SCHEMA)
    kb = tmp_path / "kb"
    statuses = ["active", "retired", "deprecated", "placeholder", "superseded", "snapshot", "process_data"]
    for status in statuses:
        _changed(kb / "notes" / f"{status}.md", _entity_doc(f"{status} entity", f"{status}-token", status=status))

    rt = FlywheelRuntime(cfg, skip_fts_sync=True)
    # Pre-existing ledger rows for the two statuses that must not fold.
    for status in ("snapshot", "process_data"):
        _seed_row(rt, f"notes/{status}.md")

    assert rt.knowledge.sync_fts_index() == 1

    rows = rt.db.get_knowledge_freshness_map()
    assert rows["notes/retired.md"]["freshness_state"] == "archived"
    assert rows["notes/deprecated.md"]["freshness_state"] == "archived"
    assert rows["notes/placeholder.md"]["freshness_state"] == "archived"
    assert rows["notes/superseded.md"]["freshness_state"] == "superseded"
    assert rows["notes/active.md"]["freshness_state"] == "fresh"
    # snapshot / process_data keep the state they had; they are not folded into archived.
    assert rows["notes/snapshot.md"]["freshness_state"] == "fresh"
    assert rows["notes/process_data.md"]["freshness_state"] == "fresh"
    assert _indexed_paths(rt) == {"notes/active.md"}
    for status in ("retired", "deprecated", "placeholder", "superseded", "snapshot", "process_data"):
        assert _hits(rt, f"{status}-token") == [], status


def test_a_folded_status_reactivates_only_with_a_strictly_later_last_verified(tmp_path: Path):
    cfg = _config(tmp_path)
    kb = tmp_path / "kb"
    card = kb / "lessons" / "card.md"
    _changed(card, _dated_doc("Card", "card-token", status="retired"))
    rt = FlywheelRuntime(cfg)
    assert rt.db.get_knowledge_freshness_map()["lessons/card.md"]["freshness_state"] == "archived"
    assert _hits(rt, "card-token") == []

    # Active again, but not verified later than the ledger says: it stays folded and out.
    _changed(card, _dated_doc("Card", "card-token", status="active"))
    rt.knowledge.sync_fts_index()
    assert rt.db.get_knowledge_freshness_map()["lessons/card.md"]["freshness_state"] == "archived"
    assert _hits(rt, "card-token") == []

    # Verified later than the ledger says: back in the index and fresh again.
    today = shanghai_today_ymd()
    _changed(
        card,
        _doc("Card", "card-token", status="active", freshness_tier="evolving", last_verified=today),
    )
    rt.knowledge.sync_fts_index()
    row = rt.db.get_knowledge_freshness_map()["lessons/card.md"]
    assert row["freshness_state"] == "fresh"
    assert row["last_verified_at"] == today
    assert _hits(rt, "card-token") == ["lessons/card.md"]


# ---------------- B. orphan ledger rows ----------------


def test_a_deleted_file_loses_its_ledger_row_on_the_next_full_sync_and_rebuilds_when_written_back(
    tmp_path: Path,
):
    cfg = _config(tmp_path)
    kb = tmp_path / "kb"
    gone = kb / "lessons" / "gone.md"
    stay = kb / "lessons" / "stay.md"
    _changed(gone, _dated_doc("Gone", "gone-token"))
    _changed(stay, _dated_doc("Stay", "stay-token"))
    rt = FlywheelRuntime(cfg)
    assert rt.db.count_knowledge_fts() == 2
    assert set(rt.db.get_knowledge_freshness_map()) == {"lessons/gone.md", "lessons/stay.md"}

    saved = gone.read_bytes()
    gone.unlink()
    restarted = FlywheelRuntime(cfg)  # a new runtime's first sync is a full rebuild

    rows = restarted.db.get_knowledge_freshness_map()
    assert "lessons/gone.md" not in rows
    assert rows["lessons/stay.md"]["freshness_state"] == "fresh"
    assert _hits(restarted, "gone-token") == []
    assert _hits(restarted, "stay-token") == ["lessons/stay.md"]

    # Written back: the next full sync rebuilds the row.
    gone.write_bytes(saved)
    again = FlywheelRuntime(cfg)
    row = again.db.get_knowledge_freshness_map()["lessons/gone.md"]
    assert row["freshness_state"] == "fresh"
    assert row["last_verified_at"] == "2000-01-01"
    assert _hits(again, "gone-token") == ["lessons/gone.md"]


def test_full_rebuild_drops_rows_off_the_candidate_surface(tmp_path: Path):
    cfg = _config(tmp_path, schema=WIKI_SCHEMA)
    kb = tmp_path / "kb"
    _changed(kb / "notes" / "live.md", _entity_doc("Live Entity", "live-token"))
    (kb / "README.md").write_text("# Root readme\n", encoding="utf-8", newline="\n")
    (kb / "raw-原始素材").mkdir(parents=True)
    (kb / "raw-原始素材" / "raw.md").write_text("# Raw material\n", encoding="utf-8", newline="\n")

    rt = FlywheelRuntime(cfg, skip_fts_sync=True)
    for rel in ("README.md", "raw-原始素材/raw.md", "notes/ghost.md"):
        _seed_row(rt, rel)
    with rt.db.connect() as conn:
        conn.execute(
            "UPDATE knowledge_card_metrics SET surface_count = 3, helped_count = 1 WHERE doc_path = 'README.md'"
        )

    assert rt.knowledge.sync_fts_index() == 1

    rows = rt.db.get_knowledge_freshness_map()
    assert "notes/ghost.md" not in rows  # the file is gone
    assert rows["notes/live.md"]["freshness_state"] == "fresh"
    # The ledger surface is the candidate surface: files still on disk outside it lose their rows.
    assert "README.md" not in rows
    assert "raw-原始素材/raw.md" not in rows


def test_an_incremental_sync_removes_the_index_row_but_keeps_the_ledger_row(tmp_path: Path):
    cfg = _config(tmp_path)
    kb = tmp_path / "kb"
    gone = kb / "lessons" / "gone.md"
    _changed(gone, _dated_doc("Gone", "gone-token"))
    _changed(kb / "lessons" / "stay.md", _dated_doc("Stay", "stay-token"))
    rt = FlywheelRuntime(cfg)
    assert "lessons/gone.md" in rt.db.get_knowledge_freshness_map()

    gone.unlink()
    assert rt.knowledge.sync_fts_index() == 1  # same process: incremental
    assert _hits(rt, "gone-token") == []
    assert "lessons/gone.md" in rt.db.get_knowledge_freshness_map()

    restarted = FlywheelRuntime(cfg)  # next full rebuild cleans the row
    rows = restarted.db.get_knowledge_freshness_map()
    assert "lessons/gone.md" not in rows
    assert rows["lessons/stay.md"]["freshness_state"] == "fresh"


def test_an_empty_root_guard_keeps_the_ledger_untouched_and_the_next_real_rebuild_cleans_it(
    tmp_path: Path, caplog: Any
):
    cfg = _config(tmp_path)
    kb = tmp_path / "kb"
    _changed(kb / "lessons" / "a.md", _dated_doc("Alpha", "alpha-token"))
    _changed(kb / "lessons" / "b.md", _dated_doc("Beta", "beta-token"))
    rt = FlywheelRuntime(cfg, skip_fts_sync=True)
    assert rt.knowledge.sync_fts_index() == 2
    _seed_row(rt, "lessons/ghost.md")  # a row whose file no longer exists
    before = _snapshot(rt)

    aside = tmp_path / "kb-aside"
    kb.rename(aside)
    kb.mkdir()
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        guarded = FlywheelRuntime(cfg)
    assert guarded.db.count_knowledge_fts() == 2
    assert _snapshot(guarded) == before
    assert len(_warnings(caplog)) == 1

    # Positive control: with the root back, the next full rebuild is real and cleans the orphan.
    shutil.rmtree(kb)
    aside.rename(kb)
    rebuilt = FlywheelRuntime(cfg)
    rows = rebuilt.db.get_knowledge_freshness_map()
    assert "lessons/ghost.md" not in rows
    assert set(rows) == {"lessons/a.md", "lessons/b.md"}
    assert len(_warnings(caplog)) == 1  # the real rebuild logs no warning


def test_an_all_zero_byte_root_keeps_the_ledger_untouched(tmp_path: Path):
    cfg = _config(tmp_path)
    kb = tmp_path / "kb"
    _changed(kb / "lessons" / "a.md", _dated_doc("Alpha", "alpha-token"))
    _changed(kb / "lessons" / "b.md", _dated_doc("Beta", "beta-token"))
    rt = FlywheelRuntime(cfg, skip_fts_sync=True)
    assert rt.knowledge.sync_fts_index() == 2
    _seed_row(rt, "lessons/ghost.md")
    before = _snapshot(rt)

    for path in kb.rglob("*.md"):
        path.write_bytes(b"")
    guarded = FlywheelRuntime(cfg)
    assert guarded.db.count_knowledge_fts() == 2
    assert _snapshot(guarded) == before


def test_an_empty_table_with_an_empty_root_rebuilds_without_cleaning_the_ledger(
    tmp_path: Path, caplog: Any
):
    cfg = _config(tmp_path)
    rt = FlywheelRuntime(cfg, skip_fts_sync=True)
    _seed_row(rt, "lessons/ghost.md")
    _seed_row(rt, "README.md")
    led_before = _snapshot(rt)[1]

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        assert rt.knowledge.sync_fts_index() == 0

    # The table was empty, so the guard had nothing to keep and the rebuild ran as before;
    # the ledger is still left alone because the root holds no content and the switch is off.
    assert _warnings(caplog) == []
    assert _snapshot(rt)[1] == led_before
    assert set(rt.db.get_knowledge_freshness_map()) == {"lessons/ghost.md", "README.md"}


def test_the_switch_cleans_missing_rows_on_an_empty_root_rebuild(tmp_path: Path):
    cfg = _config(tmp_path, allow_empty_root_rebuild=True)
    kb = tmp_path / "kb"
    _changed(kb / "lessons" / "a.md", _dated_doc("Alpha", "alpha-token"))
    rt = FlywheelRuntime(cfg, skip_fts_sync=True)
    assert rt.knowledge.sync_fts_index() == 1
    _seed_row(rt, "lessons/ghost.md")

    aside = tmp_path / "kb-aside"
    kb.rename(aside)
    kb.mkdir()
    rebuilt = FlywheelRuntime(cfg)

    assert rebuilt.db.count_knowledge_fts() == 0
    # Every file is missing from the empty root: the real rebuild clears their rows too.
    assert rebuilt.db.get_knowledge_freshness_map() == {}


def test_a_zero_byte_root_with_the_switch_on_keeps_rows_whose_files_remain(tmp_path: Path):
    cfg = _config(tmp_path, allow_empty_root_rebuild=True)
    kb = tmp_path / "kb"
    a = kb / "lessons" / "a.md"
    _changed(a, _dated_doc("Alpha", "alpha-token"))
    rt = FlywheelRuntime(cfg, skip_fts_sync=True)
    assert rt.knowledge.sync_fts_index() == 1
    _seed_row(rt, "lessons/ghost.md")

    for path in kb.rglob("*.md"):
        path.write_bytes(b"")
    rebuilt = FlywheelRuntime(cfg)

    # The rebuild ran (lenient root: the 0-byte page becomes an empty index row) ...
    assert rebuilt.db.count_knowledge_fts() == 1
    rows = rebuilt.db.get_knowledge_freshness_map()
    # ... the 0-byte file still exists, so its row stays; the file that is gone is cleaned.
    assert rows["lessons/a.md"]["freshness_state"] == "fresh"
    assert "lessons/ghost.md" not in rows


# ---------------- F. console buckets ----------------


def test_console_buckets_put_a_folded_retired_page_in_archived_not_needs_recheck(tmp_path: Path):
    cfg = _config(tmp_path)
    kb = tmp_path / "kb"
    _changed(kb / "lessons" / "old-retired.md", _dated_doc("Old Retired", "old-retired-token", status="retired"))
    _changed(kb / "lessons" / "old-active.md", _dated_doc("Old Active", "old-active-token"))
    rt = FlywheelRuntime(cfg)
    client = TestClient(create_app(runtime=rt))

    res = client.get("/api/site/knowledge")
    assert res.status_code == 200
    body = res.json()
    docs = {d["doc_path"]: d for d in body["documents"]}

    retired = docs["lessons/old-retired.md"]
    assert retired["freshness_state"] == "archived"
    assert retired["is_expired"] is False

    active = docs["lessons/old-active.md"]
    assert active["freshness_state"] == "fresh"
    assert active["is_expired"] is True

    needs_recheck = [
        d["doc_path"]
        for d in body["documents"]
        if d["is_expired"] and d["freshness_state"] not in {"archived", "superseded"}
    ]
    archived = [
        d["doc_path"] for d in body["documents"] if d["freshness_state"] in {"archived", "superseded"}
    ]
    assert needs_recheck == ["lessons/old-active.md"]
    assert archived == ["lessons/old-retired.md"]
    assert body["expired_total"] == 1


# ---------------- C. retired restore helper ----------------


def test_restore_misarchived_canonical_cards_is_gone():
    import ai_flywheel.core.dream as dream

    assert not hasattr(dream, "restore_misarchived_canonical_cards")
    assert "restore_misarchived_canonical_cards" not in dream.__all__


# ---------------- E. write initial state and rollback ----------------


def test_write_initial_state_follows_the_shared_status_mapping(tmp_path: Path):
    cfg = _config(tmp_path, schema=WIKI_SCHEMA)
    rt = FlywheelRuntime(cfg, skip_fts_sync=True)
    expected = {
        "active": "fresh",
        "retired": "archived",
        "deprecated": "archived",
        "placeholder": "archived",
        "superseded": "superseded",
        "snapshot": "fresh",
        "process_data": "fresh",
    }
    rels: dict[str, str] = {}
    for status, state in expected.items():
        rel = f"{PROJECT_NOTE_DIR}/2026-12-27-status-{status}.md"
        rels[status] = rel
        receipt = rt.knowledge.write_document_verified(
            rel, _lite(status, f"Status {status}"), "create", sync_fts=False
        )
        assert receipt["wiki_gate"] is not None  # the gate was applicable and passed
        row = rt.db.get_knowledge_freshness_map([rel]).get(rel, {})
        assert row.get("freshness_state") == state, status

    # A full sync keeps the same ledger states and indexes only the active page.
    rt.knowledge._fts_snapshot = None
    rt.knowledge.sync_fts_index()
    rows = rt.db.get_knowledge_freshness_map()
    for status, state in expected.items():
        assert rows[rels[status]]["freshness_state"] == state, status
    assert _indexed_paths(rt) == {rels["active"]}


def test_rollback_deletes_the_ledger_row_of_a_new_file(tmp_path: Path):
    cfg = _config(tmp_path, schema=WIKI_SCHEMA)
    rt = FlywheelRuntime(cfg, skip_fts_sync=True)
    rel = f"{PROJECT_NOTE_DIR}/2026-12-27-rolled-back-new.md"
    target = Path(rt.cfg.knowledge_sink.root) / rel
    deferred: list[Any] = []
    rt.knowledge.write_document_verified(
        rel, _lite("active", "Rolled back new card"), "create", sync_fts=False, defer_postflight=deferred
    )
    assert target.is_file()
    assert rt.db.get_knowledge_freshness_map([rel])[rel]["freshness_state"] == "fresh"

    result = rt.knowledge.rollback_deferred_writes(deferred, sync_fts=False)

    entry = result["entries"][0]
    assert entry["document"]["state"] == "deleted_new_file"
    assert not target.exists()
    assert entry["freshness_ledger"] == {"state": "deleted", "rows": 1}
    assert rel not in rt.db.get_knowledge_freshness_map()


def test_rollback_of_an_existing_file_keeps_its_ledger_row(tmp_path: Path):
    cfg = _config(tmp_path, schema=WIKI_SCHEMA)
    rt = FlywheelRuntime(cfg, skip_fts_sync=True)
    rel = f"{PROJECT_NOTE_DIR}/2026-12-27-rolled-back-existing.md"
    target = Path(rt.cfg.knowledge_sink.root) / rel
    rt.knowledge.write_document_verified(
        rel, _lite("active", "Existing card", body="first body"), "create", sync_fts=False
    )
    first_bytes = target.read_bytes()
    deferred: list[Any] = []
    rt.knowledge.write_document_verified(
        rel,
        _lite("active", "Existing card", body="second body"),
        "update",
        sync_fts=False,
        defer_postflight=deferred,
    )
    assert target.read_bytes() != first_bytes

    result = rt.knowledge.rollback_deferred_writes(deferred, sync_fts=False)

    entry = result["entries"][0]
    assert entry["document"]["state"] == "restored_preimage"
    assert target.read_bytes() == first_bytes
    assert "freshness_ledger" not in entry
    assert rel in rt.db.get_knowledge_freshness_map()


def test_rollback_keeps_the_ledger_row_when_the_new_file_is_not_deleted(tmp_path: Path, monkeypatch: Any):
    cfg = _config(tmp_path, schema=WIKI_SCHEMA)
    rt = FlywheelRuntime(cfg, skip_fts_sync=True)
    rel = f"{PROJECT_NOTE_DIR}/2026-12-27-rollback-failed.md"
    deferred: list[Any] = []
    rt.knowledge.write_document_verified(
        rel, _lite("active", "Rollback failed card"), "create", sync_fts=False, defer_postflight=deferred
    )
    monkeypatch.setattr(
        type(rt.knowledge),
        "_rollback",
        staticmethod(lambda target, preimage: {"state": "rollback_failed", "error": "file is busy"}),
    )

    result = rt.knowledge.rollback_deferred_writes(deferred, sync_fts=False)

    entry = result["entries"][0]
    assert entry["document"]["state"] == "rollback_failed"
    assert entry["freshness_ledger"] == {"state": "kept", "reason": "rollback_failed"}
    assert rel in rt.db.get_knowledge_freshness_map()


def test_a_ledger_cleanup_error_does_not_mask_the_rollback(tmp_path: Path, monkeypatch: Any):
    cfg = _config(tmp_path, schema=WIKI_SCHEMA)
    rt = FlywheelRuntime(cfg, skip_fts_sync=True)
    rel = f"{PROJECT_NOTE_DIR}/2026-12-27-ledger-cleanup-error.md"
    target = Path(rt.cfg.knowledge_sink.root) / rel
    deferred: list[Any] = []
    rt.knowledge.write_document_verified(
        rel, _lite("active", "Ledger cleanup error card"), "create", sync_fts=False, defer_postflight=deferred
    )

    def boom(paths: list[str]) -> int:
        raise RuntimeError("ledger locked")

    monkeypatch.setattr(rt.db, "delete_knowledge_card_metrics", boom)

    result = rt.knowledge.rollback_deferred_writes(deferred, sync_fts=False)

    entry = result["entries"][0]
    assert entry["document"]["state"] == "deleted_new_file"
    assert not target.exists()
    assert entry["freshness_ledger"]["state"] == "error"
    assert "ledger locked" in entry["freshness_ledger"]["error"]
    assert rel in rt.db.get_knowledge_freshness_map()
