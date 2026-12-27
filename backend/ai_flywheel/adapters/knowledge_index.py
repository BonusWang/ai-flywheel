"""The knowledge sink's index and read surface, split from the write path.

With a mounted Wiki schema, only ``formal_active`` partitions are indexed and
the schema's exclusion rules apply; without one the whole root is walked
leniently. The write path lives in :mod:`ai_flywheel.adapters.knowledge_write`;
both mixins compose into :class:`ai_flywheel.adapters.knowledge.KnowledgeSinkAdapter`.
"""
from __future__ import annotations

import logging
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import yaml

from ai_flywheel.adapters.knowledge_types import TERMINAL_STATUS_LEDGER, KnowledgeWriteError
from ai_flywheel.core.markdown_utils import split_frontmatter
from ai_flywheel.core.privacy import is_sensitive_frontmatter
from ai_flywheel.core.time_utils import compute_valid_until, shanghai_today_ymd
from ai_flywheel.plugins.wiki_schema import (
    FORBIDDEN_PATH_SEGMENTS,
    SCHEMA_FILE_NAME,
    WikiGateError,
)
from ai_flywheel.storage.db import build_knowledge_search_text
from ai_flywheel.storage.fs_store import file_sha256

logger = logging.getLogger(__name__)

# D4/Batch-2 (2026-11-23): default search surface = formal_active partitions
# minus the derived `queries` partition, matching the audit's P-2 spec.
FTS_PARTITION_IDS = {"entities", "topics", "sources", "comparisons", "synthesis", "projects"}
# Every document status the search surface leaves out, derived from the shared mapping.
EXCLUDED_STATUSES = frozenset(TERMINAL_STATUS_LEDGER)

# A freshness-ledger row in one of these states is out of the default search surface until the
# document is verified again later than the row says. The values are the ledger states the
# shared mapping can fold a document status into.
RETIRED_LEDGER_STATES = frozenset(v for v in TERMINAL_STATUS_LEDGER.values() if v)


class KnowledgeIndexMixin:
    """Schema-aware indexing, listing, reading, and FTS synchronization."""

    # What the last `sync_fts_index` left, per candidate file (its signature, whether its row is
    # in the index and the fields the ledger was told about it), and the Wiki-schema signature
    # that sync ran under. Both live in memory per instance: a new process starts with a full
    # rebuild. One sync at a time per instance, because the snapshot and the index are written
    # as a unit.
    _fts_snapshot: dict[str, Any] | None = None
    _fts_schema_sig: tuple[bool, int, int] | None = None
    _fts_sync_lock: threading.RLock | None = None
    _fts_lock_init_guard = threading.Lock()

    def _ensure_fts_sync_lock(self) -> threading.RLock:
        lock = self.__dict__.get("_fts_sync_lock")
        if lock is None:
            with KnowledgeIndexMixin._fts_lock_init_guard:
                lock = self.__dict__.get("_fts_sync_lock")
                if lock is None:
                    lock = threading.RLock()
                    self._fts_sync_lock = lock
        return lock

    # ---------------- schema-aware indexing surface ----------------

    def _load_schema(self) -> dict[str, Any] | None:
        if not self.schema_path.is_file():
            return None
        try:
            return self.schema_loader.load(required_blocks=("partition_contract", "content_contract"))
        except WikiGateError as exc:
            raise KnowledgeWriteError(str(exc)) from None

    def _partition_roots(self, schema: dict[str, Any]) -> list[Path]:
        content = schema["content_contract"]
        partition_contract = schema["partition_contract"]
        profile = (content.get("scope_profiles") or {}).get("formal_active") or {}
        declared = [str(x) for x in (profile.get("partition_ids") or [])]
        partitions = partition_contract.get("partitions") or {}
        roots: list[Path] = []
        for partition_id in declared:
            if partition_id not in FTS_PARTITION_IDS:
                continue
            root = str((partitions.get(partition_id) or {}).get("root") or "")
            if root:
                roots.append(self.root.resolve() / root)
        return roots

    @staticmethod
    def _is_excluded_path(relative_path: str) -> bool:
        return any(
            segment in FORBIDDEN_PATH_SEGMENTS or segment.startswith("archive-")
            for segment in relative_path.split("/")
        )

    def _iter_candidate_files(self) -> Iterator[tuple[Path, str]]:
        """Yield (path, relative_path) for the indexable surface.

        With a schema, only formal_active partitions are walked.  Without one
        (builtin_kb / tests), the whole root is walked as before.
        """
        root_resolved = self.root.resolve()
        schema = self._load_schema()
        if schema is None:
            paths = sorted(root_resolved.rglob("*.md"))
        else:
            paths = []
            for partition_root in self._partition_roots(schema):
                if partition_root.is_dir():
                    paths.extend(sorted(partition_root.rglob("*.md")))
        for md in paths:
            rel = md.relative_to(root_resolved).as_posix()
            if self._is_excluded_path(rel):
                continue
            yield md, rel

    @staticmethod
    def _parse_page(text: str) -> dict[str, Any] | None:
        """Parse frontmatter; None means the page must not enter default search."""
        fm_text, body = split_frontmatter(text)
        if fm_text is None:
            return None
        try:
            fm = yaml.safe_load(fm_text)
        except yaml.YAMLError:
            return None
        if not isinstance(fm, dict):
            return None
        status = str(fm.get("status") or "").strip().lower()
        if status in EXCLUDED_STATUSES:
            return None
        page_type = str(fm.get("type") or "").strip()
        if page_type == "redirect":
            return None
        if is_sensitive_frontmatter(fm):
            return None
        return {"frontmatter": fm, "body": body, "page_type": page_type}

    @staticmethod
    def _parse_page_lenient(text: str) -> dict[str, Any]:
        """Non-Wiki roots keep the pre-2026-11-23 behaviour: index every Markdown file."""
        fm_text, body = split_frontmatter(text)
        fm: dict[str, Any] = {}
        if fm_text is not None:
            try:
                loaded = yaml.safe_load(fm_text)
                if isinstance(loaded, dict):
                    fm = loaded
            except yaml.YAMLError:
                fm = {}
        return {
            "frontmatter": fm,
            "body": body,
            "page_type": str(fm.get("type") or ""),
        }

    @staticmethod
    def _title(fm: dict[str, Any], body: str, fallback: str) -> str:
        title = str(fm.get("title") or "").strip()
        if title:
            return title
        for line in body.splitlines():
            if line.startswith("# "):
                return line[2:].strip()
        return fallback

    @staticmethod
    def _tags_text(fm: dict[str, Any]) -> str:
        tags = fm.get("tags")
        if isinstance(tags, list):
            return " ".join(str(tag).strip() for tag in tags if str(tag).strip())
        if isinstance(tags, str):
            return tags.strip()
        return ""

    def _build_search_doc(
        self,
        md: Path,
        rel: str,
        schema: dict[str, Any] | None,
        alias_map: dict[str, Any],
        projects_root_rel: str,
    ) -> dict[str, str] | None:
        try:
            text = md.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return None
        if schema is not None:
            parsed = self._parse_page(text)
            if parsed is None:
                return None
        else:
            parsed = self._parse_page_lenient(text)
            if is_sensitive_frontmatter(parsed["frontmatter"]):
                return None
        fm = parsed["frontmatter"]
        body = parsed["body"]
        page_type = parsed["page_type"]
        if page_type in alias_map:
            page_type = str(alias_map[page_type])
        title = self._title(fm, body, md.stem)
        description = str(fm.get("description") or "").strip()
        tags_text = self._tags_text(fm)
        body_text = body[:20000]
        project_id = str(fm.get("project_id") or "").strip()
        if not project_id and projects_root_rel and rel.startswith(projects_root_rel + "/"):
            root_parts = projects_root_rel.split("/")
            parts = rel.split("/")
            if len(parts) > len(root_parts):
                project_id = parts[len(root_parts)]
        tags_value = tags_text or rel.split("/")[0]
        return {
            "doc_path": rel,
            "title": title,
            "description": description,
            "body": body_text,
            "title_index": build_knowledge_search_text(title),
            "description_index": build_knowledge_search_text(description),
            "body_index": build_knowledge_search_text(body_text),
            "tags_index": build_knowledge_search_text(tags_value),
            "title_raw": title,
            "description_raw": description,
            "tags_raw": tags_value,
            "project_id": project_id,
            "page_type": page_type,
            "status": str(fm.get("status") or "").strip(),
            "freshness_tier": str(fm.get("freshness_tier") or "").strip(),
            "last_verified": str(fm.get("last_verified") or "").strip(),
            "valid_until": str(fm.get("valid_until") or "").strip(),
        }

    def _search_documents(self, limit: int | None = None) -> tuple[list[dict[str, str]], int]:
        schema = self._load_schema()
        alias_map = {}
        projects_root_rel = ""
        if schema is not None:
            alias_map = (schema["content_contract"].get("legacy_type_aliases") or {})
            # The project partition is declared by the contract, never hardcoded.
            projects_root_rel = self.schema_loader.projects_root_rel(schema)
        docs: list[dict[str, str]] = []
        skipped = 0
        for md, rel in self._iter_candidate_files():
            doc = self._build_search_doc(md, rel, schema, alias_map, projects_root_rel)
            if doc is None:
                skipped += 1
                continue
            docs.append(doc)
            if limit is not None and len(docs) >= limit:
                break
        return docs, skipped

    # ---------------- public read surface ----------------

    def list_documents(self, limit: int = 100) -> list[dict[str, Any]]:
        root_resolved = self.root.resolve()
        files = sorted(root_resolved.rglob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)
        docs: list[dict[str, Any]] = []
        for md in files:
            rel = md.relative_to(root_resolved).as_posix()
            if self._is_excluded_path(rel):
                continue
            try:
                text = md.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            parsed = self._parse_page(text) if self.schema_path.is_file() else None
            if self.schema_path.is_file() and parsed is None:
                continue
            fm = parsed["frontmatter"] if parsed else {}
            body = parsed["body"] if parsed else text
            title = self._title(fm, body, md.stem)
            docs.append(
                {
                    "doc_path": rel,
                    "title": title,
                    "size_bytes": md.stat().st_size,
                    "excerpt": body[:280],
                }
            )
            if len(docs) >= limit:
                break
        return docs

    def read_document(self, relative_path: str) -> dict[str, Any] | None:
        norm = relative_path.replace("\\", "/").lstrip("/")
        target = (self.root / norm).resolve()
        root_resolved = self.root.resolve()
        if root_resolved not in target.parents or not target.exists():
            return None
        # Read guard: the excluded roots (raw / archive / process memory), the schema
        # contract itself, and — on a schema-governed Wiki — every page the schema keeps
        # out of the default surface (private_sensitive / contains_credentials) stay unreadable.
        if self._is_excluded_path(norm):
            return None
        if norm == SCHEMA_FILE_NAME or target == self.schema_path.resolve():
            return None
        content = target.read_text(encoding="utf-8", errors="ignore")
        if self.schema_path.is_file() and self._parse_page(content) is None:
            return None
        return {
            "doc_path": norm,
            "content": content,
            "sha256": file_sha256(target),
        }

    def _schema_signature(self) -> tuple[bool, int, int]:
        try:
            st = self.schema_path.stat()
            return (True, st.st_mtime_ns, st.st_size)
        except OSError:
            return (False, 0, 0)

    @staticmethod
    def _doc_freshness_fields(doc: dict[str, Any]) -> tuple[str, str, str, str]:
        """What the ledger is told about a document: its status and its three dates."""
        return (
            str(doc.get("status") or "").strip().lower(),
            doc.get("freshness_tier") or "",
            doc.get("last_verified") or "",
            doc.get("valid_until") or "",
        )

    def _retired_file_fields(self, md: Path) -> tuple[bool, tuple[str, str, str, str] | None]:
        """``(readable, fields)`` for a candidate file that is not a search document.

        The search surface leaves out every page the schema keeps from it. The ones whose
        document status maps onto a ledger terminal state (``TERMINAL_STATUS_LEDGER``) are
        still read leniently, so the ledger can fold them into that state; ``fields`` is
        ``None`` for a page whose status maps to nothing (``snapshot`` / ``process_data``).
        ``readable`` is False for a file that could not be read at all, which says nothing
        about what is in it.
        """
        try:
            text = md.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return False, None
        fm = self._parse_page_lenient(text).get("frontmatter") or {}
        if is_sensitive_frontmatter(fm):
            return True, None
        doc_status = str(fm.get("status") or "").strip().lower()
        ledger_state = TERMINAL_STATUS_LEDGER.get(doc_status)
        if ledger_state is None:
            return True, None
        return True, (
            ledger_state,
            str(fm.get("freshness_tier") or "").strip(),
            str(fm.get("last_verified") or "").strip(),
            str(fm.get("valid_until") or "").strip(),
        )

    def _root_rebuild_usable(self, current_files: dict[str, tuple[Path, int, int]]) -> bool:
        """Whether the knowledge root can drive a real full rebuild right now.

        True when at least one candidate file holds content, or when
        ``knowledge_sink.allow_empty_root_rebuild`` asks for a rebuild from an empty root anyway.
        The empty-root guard and the ledger convergence share this one reading of the stat
        scan: while the root holds nothing with content and the switch is off, neither the index
        nor the freshness ledger is allowed to lose rows that the root cannot give back.
        """
        return any(size for _md, _mtime_ns, size in current_files.values()) or bool(
            self.cfg.knowledge_sink.allow_empty_root_rebuild
        )

    def _kept_rows_for_an_empty_root(
        self, current_files: dict[str, tuple[Path, int, int]]
    ) -> int | None:
        """The rows a full rebuild would wipe although the root holds nothing with content.

        "Empty" is read off the stat scan the sync has already made: the root holds no candidate
        file, or every candidate file is 0 bytes. A root that was deleted or emptied gives a full
        rebuild no page to read; a root whose files were all truncated to 0 bytes gives it pages
        with nothing in them. Either way the table would be emptied or refilled with empty bodies
        while the knowledge base is simply not there, so the rebuild is skipped and the table
        keeps its rows, unless ``knowledge_sink.allow_empty_root_rebuild`` asks for the rebuild
        anyway. Returns the rows kept, or ``None`` when the rebuild may run: a candidate file
        holds content, or the table holds nothing to lose.
        """
        if self._root_rebuild_usable(current_files):
            return None
        kept = self.db.count_knowledge_fts()
        if not kept:
            return None
        candidates = len(current_files)
        if candidates:
            state = (
                f"every candidate document under the knowledge root is 0 bytes "
                f"(candidate files: {candidates}, with content: 0)"
            )
        else:
            state = "the knowledge root holds no candidate document (candidate files: 0)"
        logger.warning(
            "knowledge_fts rebuild skipped: %s while the index still has %d row(s); the index is "
            "kept as it is (root: %s). Restore the knowledge root and sync again, or set "
            "knowledge_sink.allow_empty_root_rebuild: true to rebuild from an empty root.",
            state,
            kept,
            self.cfg.knowledge_root_path,
        )
        return kept

    @staticmethod
    def _is_sensitive_candidate_file(md: Path) -> bool:
        """Whether a candidate file's frontmatter makes it a private credential page."""
        try:
            text = md.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return False
        fm = KnowledgeIndexMixin._parse_page_lenient(text).get("frontmatter") or {}
        return is_sensitive_frontmatter(fm)

    def _ledger_rows_off_the_candidate_surface(
        self,
        existing_map: dict[str, dict[str, Any]],
        current_files: dict[str, tuple[Path, int, int]],
        sensitive_paths: set[str] | frozenset[str] = frozenset(),
    ) -> list[str]:
        """Ledger rows a real full rebuild drops: off the candidate surface, or private pages.

        The ledger surface is the candidate surface: a row whose ``doc_path`` is not among the
        candidate files this sync stat-scanned goes, whether the file was deleted or still sits
        on disk outside the surface (root-level core files, ``raw-原始素材/`` pages, files under
        an excluded path segment). A candidate file whose frontmatter makes it a private
        credential page (``is_sensitive_frontmatter``) loses its row as well. Rows of the other
        candidate files are kept.
        """
        sensitive = set(sensitive_paths)
        return [doc_path for doc_path in existing_map if doc_path not in current_files or doc_path in sensitive]

    def sync_fts_index(self) -> int:
        """Bring ``knowledge_fts`` in line with the knowledge base; returns how many documents it holds.

        The first sync of a process reads every candidate file and rebuilds the table, and so
        does any sync after the Wiki schema changed or after the table stopped matching what this
        process last wrote into it. Every other sync stats the files instead of reading them: only
        the ones added, changed or gone, and the ones whose ledger row moved, are read again, and
        only their rows are replaced. The freshness ledger is still walked in full each time,
        because a document's dates move with the calendar whether or not its file changed.

        A full rebuild that finds nothing with content under the root (no candidate document, or
        candidate files that are all 0 bytes) while the table still holds rows is skipped: the
        table is kept and the rows it holds are returned, and the next sync walks the root again.
        ``knowledge_sink.allow_empty_root_rebuild`` lifts that guard. A full rebuild that really
        runs under a usable root (the root holds content, or the switch is on) also converges the
        ledger to the candidate surface: every row whose path is not a candidate file (deleted
        files and files outside the surface alike) and the row of every candidate that is a
        private credential page are deleted. An empty root with the switch off leaves the ledger as
        it is even when the table had no rows to keep. The incremental path drops the row of a
        changed candidate file whose frontmatter is a private credential page, and never deletes
        rows that are off the candidate surface.
        """
        with self._ensure_fts_sync_lock():
            return self._sync_fts_index()

    def _sync_fts_index(self) -> int:
        schema_sig = self._schema_signature()
        existing_map = self.db.get_knowledge_freshness_map()

        def _freshness_token(rel: str) -> str:
            """The part of a document's ledger row that decides whether it is indexed."""
            prev = existing_map.get(rel)
            if not prev:
                return ""
            state = str(prev.get("freshness_state") or "")
            verified = str(prev.get("last_verified_at") or "")
            return state + "|" + verified

        def _should_index_in_fts(doc: dict[str, Any]) -> bool:
            doc_status = str(doc.get("status") or "").strip().lower()
            if TERMINAL_STATUS_LEDGER.get(doc_status) is not None:
                return False
            prev = existing_map.get(doc["doc_path"])
            if prev and prev.get("freshness_state") in RETIRED_LEDGER_STATES:
                last_v = str(doc.get("last_verified") or "").strip()
                if not (last_v and last_v > str(prev.get("last_verified_at") or "")):
                    return False
            return True

        # The ledger rows this sync decides on. They are written together once everything is decided.
        pending_rows: list[tuple[str, str, str, str, str]] = []

        def _sync_freshness_entry(
            rel: str, doc_status: str, tier: str, last_v: str, valid_u: str
        ) -> None:
            # ``doc_status`` is a page's frontmatter status or an already folded ledger state
            # (the shared mapping is idempotent on its own values).
            prev = existing_map.get(rel)
            ledger_state = TERMINAL_STATUS_LEDGER.get(doc_status)
            if ledger_state is not None:
                if not (tier or last_v or valid_u or prev):
                    return
                if not prev or prev.get("freshness_state") != ledger_state:
                    effective_tier = tier or (prev.get("freshness_tier") if prev else "") or "evolving"
                    if effective_tier not in {"volatile", "evolving", "evergreen"}:
                        effective_tier = "evolving"
                    effective_v = last_v or (prev.get("last_verified_at") if prev else "") or shanghai_today_ymd()
                    effective_u = (
                        valid_u
                        or (prev.get("valid_until") if prev else "")
                        or compute_valid_until(effective_tier, effective_v)
                    )
                    pending_rows.append((rel, effective_tier, effective_v, effective_u, ledger_state))
                    existing_map[rel] = {
                        **(prev or {}),
                        "freshness_tier": effective_tier,
                        "last_verified_at": effective_v,
                        "valid_until": effective_u,
                        "freshness_state": ledger_state,
                    }
                return

            if not (tier or last_v or valid_u):
                return

            if prev and prev.get("freshness_state") in RETIRED_LEDGER_STATES:
                if not (last_v and last_v > str(prev.get("last_verified_at") or "")):
                    return

            if prev and prev.get("last_verified_at") and last_v and str(prev["last_verified_at"]) >= last_v:
                return

            effective_tier = tier if tier in {"volatile", "evolving", "evergreen"} else "evolving"
            effective_v = last_v or shanghai_today_ymd()
            effective_u = valid_u or compute_valid_until(effective_tier, effective_v)
            pending_rows.append((rel, effective_tier, effective_v, effective_u, "fresh"))
            existing_map[rel] = {
                **(prev or {}),
                "freshness_tier": effective_tier,
                "last_verified_at": effective_v,
                "valid_until": effective_u,
                "freshness_state": "fresh",
            }

        # Every candidate file by stat() alone: this is what tells additions, changes and
        # deletions apart without reading a page.
        current_files: dict[str, tuple[Path, int, int]] = {}
        for md, rel in self._iter_candidate_files():
            try:
                st = md.stat()
            except OSError:
                continue
            current_files[rel] = (md, st.st_mtime_ns, st.st_size)

        previous = self._fts_snapshot
        incremental = (
            previous is not None
            and self._fts_schema_sig == schema_sig
            # The table holds what the last sync left. When it does not (it was replaced or
            # rebuilt underneath this process), the snapshot says nothing and is not trusted.
            and self.db.count_knowledge_fts() == sum(1 for entry in previous.values() if entry[1])
        )
        # Per file, while the sync runs: whether its row is in the table and its ledger fields.
        # (The snapshot kept between syncs puts the file's signature in front of this pair.)
        snapshot: dict[str, Any] = {}

        if not incremental:
            kept = self._kept_rows_for_an_empty_root(current_files)
            if kept is not None:
                return kept
            docs, _skipped = self._search_documents()
            fts_docs = [d for d in docs if _should_index_in_fts(d)]
            indexed_paths = {d["doc_path"] for d in fts_docs}
            self.db.rebuild_knowledge_fts(fts_docs)
            for doc in docs:
                fields = self._doc_freshness_fields(doc)
                _sync_freshness_entry(doc["doc_path"], *fields)
                snapshot[doc["doc_path"]] = (doc["doc_path"] in indexed_paths, fields)
            # A page the schema keeps from the search surface is not among the documents above.
            # The ones whose document status maps onto a ledger terminal state
            # (TERMINAL_STATUS_LEDGER) are still read leniently, so the ledger folds them into
            # it; the rest (snapshot / process_data) are left as they are. A candidate whose
            # frontmatter makes it a private credential page loses its ledger row below.
            sensitive_paths: set[str] = set()
            for rel, (md, _mtime_ns, _size) in current_files.items():
                if rel in snapshot:
                    continue
                readable, fields = self._retired_file_fields(md)
                if readable:
                    if fields is not None:
                        _sync_freshness_entry(rel, *fields)
                    snapshot[rel] = (False, fields)
                    if self._is_sensitive_candidate_file(md):
                        sensitive_paths.add(rel)
            # Off-surface rows go only when the rebuild was real: the guard above let it run
            # and the root is usable (it holds content, or the switch asks for a rebuild from an
            # empty root). With an empty root and the switch off (the table happened to be
            # empty, so the guard had nothing to keep) the ledger is left untouched as well.
            if self._root_rebuild_usable(current_files):
                off_surface = self._ledger_rows_off_the_candidate_surface(
                    existing_map, current_files, sensitive_paths
                )
                if off_surface:
                    self.db.delete_knowledge_card_metrics(off_surface)
        else:
            schema = self._load_schema()
            alias_map = (schema["content_contract"].get("legacy_type_aliases") or {}) if schema is not None else {}
            projects_root_rel = self.schema_loader.projects_root_rel(schema) if schema is not None else ""
            upserts: list[dict[str, str]] = []
            deletes: list[str] = []
            ledger_drops: list[str] = []
            for rel, (md, mtime_ns, size) in current_files.items():
                seen = previous.get(rel)
                if seen is not None and seen[0] == (mtime_ns, size, _freshness_token(rel)):
                    # An unchanged file whose ledger row did not move: it is neither read again
                    # nor re-indexed, only stamped in the ledger as on any other pass.
                    snapshot[rel] = (seen[1], seen[2])
                    if seen[2] is not None:
                        _sync_freshness_entry(rel, *seen[2])
                    continue
                # Added, changed, or its ledger row moved since it was last read.
                was_indexed = bool(seen and seen[1])
                doc = self._build_search_doc(md, rel, schema, alias_map, projects_root_rel)
                if doc is not None:
                    fields = self._doc_freshness_fields(doc)
                    indexed = _should_index_in_fts(doc)
                    _sync_freshness_entry(rel, *fields)
                    if indexed:
                        upserts.append(doc)
                    elif was_indexed:
                        deletes.append(rel)
                    snapshot[rel] = (indexed, fields)
                    continue
                readable, fields = self._retired_file_fields(md)
                if was_indexed:
                    deletes.append(rel)
                if not readable:
                    # Not readable right now (a writer may hold it): its row goes, as it would in
                    # a full rebuild, and the file is left out so that the next sync reads it again.
                    continue
                if self._is_sensitive_candidate_file(md):
                    # The candidate turned into a private credential page on disk: its ledger
                    # row goes now instead of at the next full rebuild.
                    ledger_drops.append(rel)
                elif fields is not None:
                    _sync_freshness_entry(rel, *fields)
                snapshot[rel] = (False, fields)
            for rel, seen in previous.items():
                if rel not in current_files and seen[1]:
                    deletes.append(rel)
            if upserts or deletes:
                self.db.update_knowledge_fts_incremental(upserts, deletes)
            if ledger_drops:
                self.db.delete_knowledge_card_metrics(ledger_drops)

        if pending_rows:
            self.db.upsert_knowledge_freshness_many(pending_rows)
        # Each file's signature as the ledger reads it once this sync is written: a date this sync
        # moved must not make an unchanged file look changed the next time. A file left out of
        # `snapshot` is not remembered, so the next sync reads it again.
        self._fts_snapshot = {
            rel: ((mtime_ns, size, _freshness_token(rel)), *snapshot[rel])
            for rel, (_md, mtime_ns, size) in current_files.items()
            if rel in snapshot
        }
        self._fts_schema_sig = schema_sig
        return sum(1 for entry in self._fts_snapshot.values() if entry[1])
