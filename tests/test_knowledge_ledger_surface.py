"""Knowledge ledger surface: the ledger only keeps rows for non-private candidate documents.

The ledger surface is the candidate surface that ``_iter_candidate_files`` defines: with a Wiki
schema the ``formal_active`` partitions, without one the whole knowledge root. A full rebuild
that really runs (empty-root guard passed, root usable) drops every row whose path is not a
candidate file — whether the file was deleted or still sits outside the surface — and the row
of a candidate whose frontmatter is a private credential page. An incremental sync drops the
row of a candidate that turned private on disk but never drops an off-surface row. The write
path drops the row of a document it just turned private. The three attribution writers only
create a row for a document that is in ``knowledge_fts`` right now; existing rows are updated
whether or not the document is indexed.
"""
from __future__ import annotations

import logging
import os
import shutil
import textwrap
from pathlib import Path
from typing import Any

from ai_flywheel.adapters.knowledge import EXCLUDED_STATUSES
from ai_flywheel.config import FlywheelConfig
from ai_flywheel.core.core_card import render_core_card
from ai_flywheel.core.privacy import is_sensitive_frontmatter
from ai_flywheel.core.time_utils import shanghai_today_ymd
from ai_flywheel.plugins.contracts import SCHEMA_FILE_NAME
from ai_flywheel.runtime import FlywheelRuntime

REPO_ROOT = Path(__file__).resolve().parents[1]
LOGGER = "ai_flywheel.adapters.knowledge_index"
PROJECT_NOTE_DIR = "wiki-知识库/projects-项目/demo/实战笔记"
CONFIG_DIR = "wiki-知识库/projects-项目/demo/项目配置"
AT = "2026-12-20T00:00:00+00:00"

# The smallest Wiki contract the sync and the write gate load: two formal_active partitions
# (entities under notes/, projects under wiki-知识库/projects-项目) and the page types the
# fixtures write (a practice note and a project-config page, the vault private pages live in).
WIKI_SCHEMA = textwrap.dedent(
    """\
    ---
    title: Ledger surface test schema
    description: Minimal schema for the ledger surface tests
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
      schema_id: ledger-surface-test-contract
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
        entity:
          partition: entities
          required_fields: [title, description, type, created, updated, status]
          path_pattern: "^notes/[^/]+\\\\.md$"
          allowed_status: [active, archived]
        project-practice-lite:
          partition: projects
          required_fields: [title, description, type, project_id, record_id, load_policy, default_load, created, updated, status]
          path_pattern: "^[^/]+/实战笔记/[^/]+\\\\.md$"
          allowed_status: [active, deprecated, archived, retired, placeholder, superseded, snapshot, process_data]
        project-config:
          partition: projects
          required_fields: [title, description, type, project_id, load_policy, default_load, created, updated, status]
          path_pattern: "^[^/]+/项目配置/.+\\\\.md$"
          allowed_status: [active, deprecated, archived]
    ---

    # Ledger surface test schema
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


def _entity_doc(
    title: str,
    token: str,
    *,
    status: str = "active",
    dated: bool = True,
    **frontmatter: str,
) -> str:
    dates = "freshness_tier: evolving\nlast_verified: 2000-01-01\nvalid_until: 2000-06-01\n" if dated else ""
    extra = "".join(f"{key}: {value}\n" for key, value in frontmatter.items())
    return (
        "---\n"
        f"title: {title}\n"
        "description: ledger surface fixture\n"
        "type: entity\n"
        "created: 2026-01-01\n"
        "updated: 2026-01-01\n"
        f"status: {status}\n"
        f"{dates}{extra}"
        "---\n\n"
        f"# {title}\n\n{token}\n"
    )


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
        freshness_tier: evolving
        last_verified: 2026-01-02
        valid_until: 2026-04-02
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


def _config_page(title: str, *, private: bool, body: str = "replay config body") -> str:
    """A project-config vault page: non-private when created, private once updated."""
    extra = "sensitivity: private_sensitive\naccess_scope: maintainers\n" if private else ""
    return (
        "---\n"
        f"title: {title}\n"
        "description: replay config page\n"
        "type: project-config\n"
        "project_id: demo\n"
        "load_policy: explicit_or_task_required\n"
        "default_load: false\n"
        f"{extra}"
        "created: 2026-12-27\n"
        "updated: 2026-12-27\n"
        "status: active\n"
        "freshness_tier: evolving\n"
        "last_verified: 2026-01-02\n"
        "valid_until: 2026-04-02\n"
        "---\n\n"
        f"# {title}\n\n"
        "## 用途一行\n\n"
        f"{body}\n"
    )


def _seed_row(
    rt: FlywheelRuntime,
    rel: str,
    *,
    state: str = "fresh",
    surface: int = 0,
    helped: int = 0,
    cited: int = 0,
) -> None:
    rt.db.upsert_knowledge_freshness(
        doc_path=rel,
        freshness_tier="evolving",
        last_verified_at="2000-01-01",
        valid_until="2000-06-01",
        freshness_state=state,
    )
    if surface or helped or cited:
        with rt.db.connect() as conn:
            conn.execute(
                "UPDATE knowledge_card_metrics SET surface_count = ?, helped_count = ?, cited_count = ? WHERE doc_path = ?",
                (surface, helped, cited, rel),
            )


def _rows(rt: FlywheelRuntime) -> dict[str, dict[str, Any]]:
    return rt.db.get_knowledge_freshness_map()


def _indexed_paths(rt: FlywheelRuntime) -> set[str]:
    with rt.db.connect() as conn:
        return {str(row[0]) for row in conn.execute("SELECT doc_path FROM knowledge_fts").fetchall()}


def _ledger_row(rt: FlywheelRuntime, rel: str) -> dict[str, Any] | None:
    with rt.db.connect() as conn:
        row = conn.execute("SELECT * FROM knowledge_card_metrics WHERE doc_path = ?", (rel,)).fetchone()
    return dict(row) if row is not None else None


# ---------------- A. full rebuild converges the ledger to the candidate surface ----------------


def test_full_rebuild_deletes_off_surface_orphan_and_private_rows_and_keeps_candidate_rows(tmp_path: Path):
    cfg = _config(tmp_path, schema=WIKI_SCHEMA)
    kb = tmp_path / "kb"
    _changed(kb / "notes" / "live.md", _entity_doc("Live Entity", "live-token"))
    _changed(kb / "notes" / "undated.md", _entity_doc("Undated Entity", "undated-token", dated=False))
    _changed(kb / "notes" / "private.md", _entity_doc("Private Entity", "private-token", sensitivity="private_sensitive"))
    _changed(kb / "notes" / "archived.md", _entity_doc("Archived Entity", "archived-token", status="archived"))
    _changed(kb / "notes" / "snapshot.md", _entity_doc("Snapshot Entity", "snapshot-token", status="snapshot"))
    (kb / "README.md").write_text("# Root readme\n\nroot-token\n", encoding="utf-8", newline="\n")
    (kb / "raw-原始素材").mkdir(parents=True)
    (kb / "raw-原始素材" / "raw.md").write_text("# Raw material\n\nraw-token\n", encoding="utf-8", newline="\n")

    rt = FlywheelRuntime(cfg, skip_fts_sync=True)
    # Rows the previous ledger kept: off-surface files that still exist, a private candidate, a
    # missing file, plus rows of candidate pages that must survive.
    for rel in ("README.md", "raw-原始素材/raw.md", "notes/private.md", "notes/ghost.md", "notes/undated.md", "notes/snapshot.md"):
        _seed_row(rt, rel, helped=2 if rel == "README.md" else 0)
    with rt.db.connect() as conn:
        conn.execute("UPDATE knowledge_card_metrics SET surface_count = 4, helped_count = 2 WHERE doc_path = 'README.md'")

    assert rt.knowledge.sync_fts_index() == 2  # live, undated (snapshot is excluded from search under a schema)

    rows = _rows(rt)
    assert "README.md" not in rows  # root-level core file: outside the candidate surface
    assert "raw-原始素材/raw.md" not in rows  # excluded path segment
    assert "notes/private.md" not in rows  # private credential page
    assert "notes/ghost.md" not in rows  # file is gone
    assert rows["notes/live.md"]["freshness_state"] == "fresh"
    assert rows["notes/undated.md"]["freshness_state"] == "fresh"
    assert rows["notes/archived.md"]["freshness_state"] == "archived"
    assert rows["notes/snapshot.md"]["freshness_state"] == "fresh"
    assert _indexed_paths(rt) == {"notes/live.md", "notes/undated.md"}


def test_core_card_drops_off_surface_rows_after_the_full_rebuild(tmp_path: Path):
    cfg = _config(tmp_path, schema=WIKI_SCHEMA)
    kb = tmp_path / "kb"
    _changed(kb / "notes" / "live.md", _entity_doc("Live Entity", "live-token"))
    (kb / "README.md").write_text("# Root readme\n\nroot-token\n", encoding="utf-8", newline="\n")

    rt = FlywheelRuntime(cfg, skip_fts_sync=True)
    _seed_row(rt, "README.md", surface=6, helped=9, cited=2)
    _seed_row(rt, "notes/live.md", surface=1, helped=1)
    assert "README.md" in render_core_card(rt.db)
    assert "notes/live.md" in render_core_card(rt.db)

    rt.knowledge.sync_fts_index()

    card = render_core_card(rt.db)
    assert "README.md" not in card
    assert "notes/live.md" in card


def test_the_empty_root_guard_keeps_off_surface_rows_and_the_switch_lets_the_rebuild_clear_them(tmp_path: Path, caplog: Any):
    cfg = _config(tmp_path, schema=WIKI_SCHEMA)
    kb = tmp_path / "kb"
    _changed(kb / "notes" / "live.md", _entity_doc("Live Entity", "live-token"))
    rt = FlywheelRuntime(cfg, skip_fts_sync=True)
    assert rt.knowledge.sync_fts_index() == 1
    _seed_row(rt, "README.md", helped=3)
    before = _rows(rt)

    aside = tmp_path / "kb-aside"
    kb.rename(aside)
    kb.mkdir()
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        guarded = FlywheelRuntime(cfg)
    assert _rows(guarded) == before  # the guard leaves the off-surface row alone too
    assert "README.md" in _rows(guarded)

    # Zero-byte shape: the schema stays, every candidate page is emptied.
    shutil.rmtree(kb)
    aside.rename(kb)
    FlywheelRuntime(cfg)  # converge first so only candidate rows remain
    _seed_row(FlywheelRuntime(cfg), "README.md", helped=3)
    for path in kb.rglob("*.md"):
        if path.name != SCHEMA_FILE_NAME:
            path.write_bytes(b"")
    zero_before = _rows(FlywheelRuntime(cfg, skip_fts_sync=True))
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        guarded_zero = FlywheelRuntime(cfg)
    assert _rows(guarded_zero) == zero_before
    assert "README.md" in _rows(guarded_zero)

    # Switch on: the empty-root rebuild runs and clears every row that is not a candidate file.
    shutil.rmtree(kb)
    kb.mkdir()
    switched = FlywheelRuntime(_config(tmp_path, schema=WIKI_SCHEMA, allow_empty_root_rebuild=True))
    assert _rows(switched) == {}


def test_incremental_sync_keeps_off_surface_and_orphan_rows(tmp_path: Path):
    cfg = _config(tmp_path, schema=WIKI_SCHEMA)
    kb = tmp_path / "kb"
    _changed(kb / "notes" / "keep.md", _entity_doc("Keep Entity", "keep-token"))
    _changed(kb / "notes" / "gone.md", _entity_doc("Gone Entity", "gone-token"))
    (kb / "README.md").write_text("# Root readme\n", encoding="utf-8", newline="\n")

    rt = FlywheelRuntime(cfg, skip_fts_sync=True)
    assert rt.knowledge.sync_fts_index() == 2
    _seed_row(rt, "README.md", helped=2)
    _seed_row(rt, "notes/ghost.md")
    (kb / "notes" / "gone.md").unlink()

    assert rt.knowledge.sync_fts_index() == 1  # same process: incremental

    assert _indexed_paths(rt) == {"notes/keep.md"}
    rows = _rows(rt)
    assert rows["README.md"]["helped_count"] == 2  # off-surface row untouched by the incremental pass
    assert "notes/ghost.md" in rows  # missing-file row kept until the next full rebuild
    assert "notes/gone.md" in rows  # deleted candidate row kept until the next full rebuild

    restarted = FlywheelRuntime(cfg)  # next full rebuild converges the ledger
    assert set(_rows(restarted)) == {"notes/keep.md"}


# ---------------- B. private pages ----------------


def test_incremental_sync_deletes_the_row_of_a_candidate_that_turned_private(tmp_path: Path):
    cfg = _config(tmp_path, schema=WIKI_SCHEMA)
    kb = tmp_path / "kb"
    _changed(kb / "notes" / "secret.md", _entity_doc("Secret Entity", "secret-token"))
    _changed(kb / "notes" / "cred.md", _entity_doc("Cred Entity", "cred-token"))
    _changed(kb / "notes" / "keep.md", _entity_doc("Keep Entity", "keep-token"))
    _changed(kb / "notes" / "new-secret.md", _entity_doc("New Secret", "new-secret-token", sensitivity="private_sensitive"))

    rt = FlywheelRuntime(cfg, skip_fts_sync=True)
    assert rt.knowledge.sync_fts_index() == 3  # secret, cred, keep (new-secret is private from the start)
    assert set(_rows(rt)) == {"notes/secret.md", "notes/cred.md", "notes/keep.md"}
    assert "notes/new-secret.md" not in _rows(rt)  # private from the start: no row

    # The two pages turn private on disk (one by sensitivity, one by contains_credentials).
    _changed(kb / "notes" / "secret.md", _entity_doc("Secret Entity", "secret-token", sensitivity="private_sensitive"))
    _changed(kb / "notes" / "cred.md", _entity_doc("Cred Entity", "cred-token", contains_credentials="true"))
    assert rt.knowledge.sync_fts_index() == 1  # incremental

    rows = _rows(rt)
    assert "notes/secret.md" not in rows
    assert "notes/cred.md" not in rows
    assert "notes/new-secret.md" not in rows
    assert rows["notes/keep.md"]["freshness_state"] == "fresh"
    assert _indexed_paths(rt) == {"notes/keep.md"}


def test_a_private_page_that_turns_public_again_registers_from_its_dates_or_attribution(tmp_path: Path):
    cfg = _config(tmp_path, schema=WIKI_SCHEMA)
    kb = tmp_path / "kb"
    dated = kb / "notes" / "dated.md"
    undated = kb / "notes" / "undated.md"
    _changed(dated, _entity_doc("Dated Entity", "dated-token"))
    _changed(undated, _entity_doc("Undated Entity", "undated-token", dated=False))
    rt = FlywheelRuntime(cfg, skip_fts_sync=True)
    rt.knowledge.sync_fts_index()
    assert "notes/dated.md" in _rows(rt) and "notes/undated.md" not in _rows(rt)
    rt.db.record_knowledge_surfaces(["notes/undated.md"], AT)
    assert "notes/undated.md" in _rows(rt)

    _changed(dated, _entity_doc("Dated Entity", "dated-token", sensitivity="private_sensitive"))
    _changed(undated, _entity_doc("Undated Entity", "undated-token", dated=False, sensitivity="private_sensitive"))
    rt.knowledge.sync_fts_index()
    assert "notes/dated.md" not in _rows(rt) and "notes/undated.md" not in _rows(rt)

    _changed(dated, _entity_doc("Dated Entity", "dated-token"))
    _changed(undated, _entity_doc("Undated Entity", "undated-token", dated=False))
    rt.knowledge.sync_fts_index()
    rows = _rows(rt)
    assert rows["notes/dated.md"]["freshness_state"] == "fresh"  # dated: sync registers it again
    assert "notes/undated.md" not in rows  # undated: back in FTS but no row yet
    assert _indexed_paths(rt) == {"notes/dated.md", "notes/undated.md"}

    rt.db.record_knowledge_surfaces(["notes/undated.md"], AT)
    assert "notes/undated.md" in _rows(rt)  # attribution creates it now that it is indexed


def test_full_rebuild_deletes_the_row_of_a_candidate_that_turned_private_and_deletes_nothing_else(tmp_path: Path):
    cfg = _config(tmp_path, schema=WIKI_SCHEMA)
    kb = tmp_path / "kb"
    _changed(kb / "notes" / "turn.md", _entity_doc("Turn Entity", "turn-token"))
    _changed(kb / "notes" / "stay.md", _entity_doc("Stay Entity", "stay-token"))
    rt = FlywheelRuntime(cfg, skip_fts_sync=True)
    rt.knowledge.sync_fts_index()
    assert set(_rows(rt)) == {"notes/turn.md", "notes/stay.md"}

    _changed(kb / "notes" / "turn.md", _entity_doc("Turn Entity", "turn-token", sensitivity="private_sensitive"))
    restarted = FlywheelRuntime(cfg)  # a new runtime's first sync is a full rebuild

    assert set(_rows(restarted)) == {"notes/stay.md"}
    assert _indexed_paths(restarted) == {"notes/stay.md"}


# ---------------- C. lenient root and the schema appearing ----------------


def test_a_lenient_root_keeps_root_level_rows_and_a_later_schema_removes_them(tmp_path: Path):
    cfg = _config(tmp_path)  # no schema: the whole root is the candidate surface
    kb = tmp_path / "kb"
    (kb / "README.md").write_text("# Root readme\n\nroot-token\n", encoding="utf-8", newline="\n")
    _changed(kb / "lessons" / "dated.md", _entity_doc("Dated Lesson", "dated-token"))
    _changed(kb / "lessons" / "undated.md", _entity_doc("Undated Lesson", "undated-token", dated=False))
    rt = FlywheelRuntime(cfg, skip_fts_sync=True)
    assert rt.knowledge.sync_fts_index() == 3
    rt.db.record_knowledge_surfaces(["README.md"], AT)
    rt.db.record_knowledge_surfaces(["lessons/undated.md"], AT)
    assert set(_rows(rt)) == {"README.md", "lessons/dated.md", "lessons/undated.md"}
    assert _indexed_paths(rt) == {"README.md", "lessons/dated.md", "lessons/undated.md"}

    # A second full rebuild in the lenient root keeps every row: the root-level file is a candidate.
    again = FlywheelRuntime(cfg)
    assert set(_rows(again)) == {"README.md", "lessons/dated.md", "lessons/undated.md"}
    assert _rows(again)["README.md"]["surface_count"] == 1

    # The Wiki schema arrives: only the formal_active partitions (notes/) are candidates now.
    (kb / SCHEMA_FILE_NAME).write_text(WIKI_SCHEMA, encoding="utf-8", newline="\n")
    _changed(kb / "notes" / "active.md", _entity_doc("Active Entity", "active-token"))
    restarted = FlywheelRuntime(cfg)

    assert set(_rows(restarted)) == {"notes/active.md"}
    assert _indexed_paths(restarted) == {"notes/active.md"}


# ---------------- D. write path ----------------


def test_write_path_deletes_the_row_when_an_existing_document_turns_private(tmp_path: Path):
    for sync_fts in (False, True):
        case = tmp_path / ("synced" if sync_fts else "unsynced")
        cfg = _config(case, schema=WIKI_SCHEMA)
        rt = FlywheelRuntime(cfg, skip_fts_sync=True)
        rel = f"{CONFIG_DIR}/credentials.md"
        other = f"{CONFIG_DIR}/other.md"
        rt.knowledge.write_document_verified(rel, _config_page("Credentials", private=False), "create", sync_fts=sync_fts)
        rt.knowledge.write_document_verified(other, _config_page("Other", private=False), "create", sync_fts=sync_fts)
        assert _ledger_row(rt, rel) is not None, sync_fts
        assert _ledger_row(rt, other) is not None, sync_fts

        rt.knowledge.write_document_verified(rel, _config_page("Credentials", private=True), "update", sync_fts=sync_fts)

        assert _ledger_row(rt, rel) is None, sync_fts
        assert _ledger_row(rt, other) is not None, sync_fts
        rt.knowledge.sync_fts_index()  # the sync after the write (P04 batch end) never indexes the private page
        assert rel not in _indexed_paths(rt), sync_fts
        assert _ledger_row(rt, rel) is None, sync_fts


def test_write_path_registers_no_row_for_a_new_private_page_and_removes_a_stale_one(tmp_path: Path):
    cfg = _config(tmp_path, schema=WIKI_SCHEMA)
    rt = FlywheelRuntime(cfg, skip_fts_sync=True)
    fresh_rel = f"{CONFIG_DIR}/new-private.md"
    rt.knowledge.write_document_verified(fresh_rel, _config_page("New private", private=True), "create", sync_fts=True)
    assert _ledger_row(rt, fresh_rel) is None
    assert fresh_rel not in _indexed_paths(rt)
    assert rt.db.count_knowledge_fts() == 0

    stale_rel = f"{CONFIG_DIR}/stale-private.md"
    rt.knowledge.write_document_verified(stale_rel, _config_page("Stale private", private=True), "create", sync_fts=False)
    _seed_row(rt, stale_rel, helped=2)
    assert _ledger_row(rt, stale_rel) is not None
    rt.knowledge.write_document_verified(
        stale_rel, _config_page("Stale private", private=True, body="second body"), "update", sync_fts=False
    )
    assert _ledger_row(rt, stale_rel) is None


def test_rollback_of_an_existing_document_does_not_restore_a_row_deleted_by_the_private_write(tmp_path: Path):
    cfg = _config(tmp_path, schema=WIKI_SCHEMA)
    rt = FlywheelRuntime(cfg, skip_fts_sync=True)
    rel = f"{CONFIG_DIR}/rollback-private.md"
    target = Path(cfg.knowledge_sink.root) / rel
    rt.knowledge.write_document_verified(rel, _config_page("Rollback", private=False), "create", sync_fts=False)
    assert _ledger_row(rt, rel) is not None
    preimage = target.read_bytes()

    deferred: list[Any] = []
    rt.knowledge.write_document_verified(
        rel, _config_page("Rollback", private=True), "update", sync_fts=False, defer_postflight=deferred
    )
    assert _ledger_row(rt, rel) is None

    result = rt.knowledge.rollback_deferred_writes(deferred, sync_fts=False)

    assert result["entries"][0]["document"]["state"] == "restored_preimage"
    assert target.read_bytes() == preimage
    assert _ledger_row(rt, rel) is None  # the rollback restores file bytes, not the deleted row

    # The next sync registers the restored (non-private, dated) page again.
    rt.knowledge.sync_fts_index()
    row = _ledger_row(rt, rel)
    assert row is not None and row["freshness_state"] == "fresh"


# ---------------- E. attribution writers ----------------


def _attribution_root(tmp_path: Path) -> FlywheelRuntime:
    cfg = _config(tmp_path, schema=WIKI_SCHEMA)
    kb = tmp_path / "kb"
    _changed(kb / "notes" / "indexed-undated.md", _entity_doc("Indexed Undated", "indexed-undated-token", dated=False))
    _changed(kb / "notes" / "has-row.md", _entity_doc("Has Row", "has-row-token", dated=False))
    _changed(kb / "notes" / "private.md", _entity_doc("Private", "private-token", sensitivity="private_sensitive"))
    (kb / "README.md").write_text("# Root readme\n\nroot-token\n", encoding="utf-8", newline="\n")
    rt = FlywheelRuntime(cfg, skip_fts_sync=True)
    assert rt.knowledge.sync_fts_index() == 2  # indexed-undated, has-row
    _seed_row(rt, "notes/has-row.md", surface=1, helped=1, cited=1)
    _seed_row(rt, "README.md", surface=1, helped=1)
    _seed_row(rt, "notes/archived-row.md", state="archived")
    return rt


TARGETS = [
    "notes/indexed-undated.md",  # in FTS, no row
    "notes/private.md",  # private page, no row, not indexed
    "README.md",  # off-surface, existing row
    "notes/has-row.md",  # candidate, existing row, indexed
    "notes/ghost.md",  # no file, no row, not indexed
    "notes/archived-row.md",  # existing archived row
]


def test_record_knowledge_surfaces_creates_rows_only_for_indexed_documents(tmp_path: Path):
    rt = _attribution_root(tmp_path)
    assert is_sensitive_frontmatter({"sensitivity": "private_sensitive"})  # the fixture page is private
    rt.db.record_knowledge_surfaces(TARGETS, AT)

    assert _ledger_row(rt, "notes/indexed-undated.md")["surface_count"] == 1
    assert _ledger_row(rt, "notes/private.md") is None
    assert _ledger_row(rt, "notes/ghost.md") is None
    assert _ledger_row(rt, "README.md")["surface_count"] == 2  # existing row updated
    assert _ledger_row(rt, "notes/has-row.md")["surface_count"] == 2
    assert _ledger_row(rt, "notes/archived-row.md")["surface_count"] == 1


def test_record_knowledge_usage_creates_rows_only_for_indexed_documents(tmp_path: Path):
    rt = _attribution_root(tmp_path)
    rt.db.record_knowledge_usage(TARGETS, AT, cited_paths=["notes/has-row.md", "notes/indexed-undated.md"])

    created = _ledger_row(rt, "notes/indexed-undated.md")
    assert created["helped_count"] == 1 and created["cited_count"] == 1
    assert _ledger_row(rt, "notes/private.md") is None
    assert _ledger_row(rt, "notes/ghost.md") is None
    assert _ledger_row(rt, "README.md")["helped_count"] == 2
    has_row = _ledger_row(rt, "notes/has-row.md")
    assert has_row["helped_count"] == 2 and has_row["cited_count"] == 2
    assert _ledger_row(rt, "notes/archived-row.md")["helped_count"] == 1


def test_refresh_knowledge_freshness_renews_only_indexed_or_existing_documents(tmp_path: Path):
    rt = _attribution_root(tmp_path)
    today = shanghai_today_ymd()
    refreshed = rt.db.refresh_knowledge_freshness(TARGETS, today)

    assert set(refreshed) == {"notes/indexed-undated.md", "README.md", "notes/has-row.md"}
    created = _ledger_row(rt, "notes/indexed-undated.md")
    assert created["freshness_state"] == "fresh" and created["last_verified_at"] == today
    assert created["valid_until"]
    assert _ledger_row(rt, "notes/private.md") is None
    assert _ledger_row(rt, "notes/ghost.md") is None
    assert _ledger_row(rt, "README.md")["last_verified_at"] == today  # existing off-surface row updated
    assert _ledger_row(rt, "notes/has-row.md")["last_verified_at"] == today
    archived = _ledger_row(rt, "notes/archived-row.md")
    assert archived["freshness_state"] == "archived" and archived["last_verified_at"] == "2000-01-01"
