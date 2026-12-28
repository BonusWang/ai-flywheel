"""Full-text search, knowledge-card metrics & freshness, and the growth ledger."""
from __future__ import annotations

import json
import math
import re
import sqlite3
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from ai_flywheel.core.time_utils import compute_valid_until, shanghai_today_ymd
from ai_flywheel.storage.db.schema import (
    PREFLIGHT_GENERIC_TECH_ASCII,
    _knowledge_query_terms,
    _knowledge_snippet,
    extract_preflight_signal_terms,
)

#: Raw/index page types that require stronger metadata evidence before auto-injecting into preflight.
_PREFLIGHT_LOW_ACTION_PAGE_TYPES: frozenset[str] = frozenset(
    {
        "source",
        "session-crystallization",
        "project-hub",
        "project-practice-index",
        "project-config-index",
    }
)

#: Page types eligible for automatic zero-help freshness shadow-archiving.
EPISODIC_PRACTICE_PAGE_TYPES: frozenset[str] = frozenset(
    {
        "project-practice-note",
        "project-practice-lite",
    }
)

#: Index filenames that must never be shadow-archived even when residing in a practice directory.
_NON_ARCHIVABLE_INDEX_NAMES: frozenset[str] = frozenset(
    {
        "笔记索引.md",
        "index.md",
        "index-索引.md",
    }
)


def is_episodic_practice_card(doc_path: str, page_type: str = "") -> bool:
    """Whether a document is an episodic practice/lesson card eligible for auto-archiving.

    Canonical non-practice pages (``topics``, ``entities``, ``comparisons``, ``synthesis``,
    ``sources``, project architecture/algorithm/database/config/hub/index pages) are NEVER
    eligible for automatic zero-help shadow-archiving.
    """
    norm = "/" + str(doc_path or "").replace("\\", "/").lstrip("/")
    base = norm.rsplit("/", 1)[-1].casefold()
    if base in _NON_ARCHIVABLE_INDEX_NAMES:
        return False
    pt = (page_type or "").strip().lower()
    if pt:
        return pt in EPISODIC_PRACTICE_PAGE_TYPES
    low = norm.lower()
    return ("/实战笔记/" in norm) or ("/practice/" in low) or ("/lessons/" in low)

# Paths per `DELETE ... WHERE doc_path IN (...)` on the FTS table: far below SQLite's bound on
# host parameters, and few enough statements that a whole-table replacement stays cheap.
_FTS_DELETE_CHUNK = 500

#: A Windows drive prefix (`C:` / `d:`), with or without a following slash.
_DRIVE_PREFIX_RE = re.compile(r"^[A-Za-z]:")


def normalize_knowledge_doc_path(raw: Any, knowledge_root: str | Path | None = None) -> str:
    """The relative POSIX path a knowledge ledger row is keyed by.

    - ``\\`` becomes ``/``;
    - an absolute path under ``knowledge_root`` (Windows drive letters compared
      case-insensitively) loses the root prefix and becomes relative;
    - an empty string, a remaining absolute path (drive letter or leading ``/``),
      a path that climbs out with ``..``, or a non-``.md`` path is not a knowledge
      document: the answer is ``""`` and the caller skips it.
    """
    text = str(raw or "").strip().replace("\\", "/")
    if not text:
        return ""
    root = str(knowledge_root or "").strip().replace("\\", "/").rstrip("/")
    if root:
        flags = re.IGNORECASE if _DRIVE_PREFIX_RE.match(root) else 0
        match = re.match(re.escape(root) + r"(?:/|$)", text, flags)
        if match:
            text = text[match.end():]
    while text.startswith("./"):
        text = text[2:]
    if not text or text.startswith("/") or _DRIVE_PREFIX_RE.match(text):
        return ""
    if ".." in text.split("/"):
        return ""
    if not text.lower().endswith(".md"):
        return ""
    return text


def _normalized_doc_paths(doc_paths: list[str]) -> list[str]:
    """``doc_paths`` as ledger keys: relative, POSIX, ``.md``, de-duplicated in order."""
    cleaned: list[str] = []
    for raw in doc_paths:
        path = normalize_knowledge_doc_path(raw)
        if path and path not in cleaned:
            cleaned.append(path)
    return cleaned


def _ascii_word_present(term: str, haystack: str) -> bool:
    """Whole-word boundary match for ASCII tokens so 3-char words never hit mid-word substrings."""
    return re.search(rf"(?<![a-z0-9_]){re.escape(term)}(?![a-z0-9_])", haystack) is not None


# ---------------- Lean preflight knowledge scope ----------------

#: Which project scope a knowledge document is in for a preflight request.
KNOWLEDGE_SCOPE_SAME_PROJECT = "same_project"
KNOWLEDGE_SCOPE_GENERIC = "generic"
KNOWLEDGE_SCOPE_CROSS_PROJECT = "cross_project"
KNOWLEDGE_SCOPE_UNSCOPED = "unscoped"

#: The keys a scoped preflight search counts under, one per rule that keeps a document out.
KNOWLEDGE_SCOPE_EXCLUDED_KEYS: tuple[str, ...] = (
    "cross_project_excluded",
    "unscoped_excluded",
    "zero_help_excluded",
)


def knowledge_scope_class(doc_project: str, request_project: str) -> str:
    """Which project scope a knowledge document is in for a preflight request.

    ``same_project`` when the document's project is the request's (compared without case and
    end whitespace), ``generic`` when the document is declared ``generic``, ``unscoped`` when it
    carries no project at all (a `legacy-unscoped` document), ``cross_project`` for every other
    project's document. A request that names no project, or names ``generic``, has no project of
    its own: every project's documents are ``cross_project`` to it and only ``generic`` ones
    are in scope.
    """
    doc = (doc_project or "").strip().lower()
    if not doc:
        return KNOWLEDGE_SCOPE_UNSCOPED
    if doc == "generic":
        return KNOWLEDGE_SCOPE_GENERIC
    request = (request_project or "generic").strip().lower()
    if request and request != "generic" and doc == request:
        return KNOWLEDGE_SCOPE_SAME_PROJECT
    return KNOWLEDGE_SCOPE_CROSS_PROJECT


def knowledge_scope_exclusion(
    doc_project: str,
    request_project: str,
    *,
    scope_filter: bool,
    surface_count: int = 0,
    helped_count: int = 0,
    cited_count: int = 0,
    zero_help_surface_threshold: int = 0,
) -> str:
    """The lean rule that keeps a document out of a preflight result, or ``""`` when none does.

    The answer is the key the exclusion is counted under. With ``scope_filter`` on, a
    ``cross_project`` or ``unscoped`` document is out whatever its relevance. Then a card
    surfaced at least ``zero_help_surface_threshold`` times without ever being helped or cited
    is out too (the threshold must be positive for the rule to apply). Scope is judged first,
    so one document is never counted twice. The search and the read-only replay script both ask
    this one question, which keeps the replay's "what would have been kept out" equal to what
    the search really keeps out.
    """
    if scope_filter:
        scope = knowledge_scope_class(doc_project, request_project)
        if scope in (KNOWLEDGE_SCOPE_CROSS_PROJECT, KNOWLEDGE_SCOPE_UNSCOPED):
            return f"{scope}_excluded"
    if (
        zero_help_surface_threshold > 0
        and surface_count >= zero_help_surface_threshold
        and helped_count == 0
        and cited_count == 0
    ):
        return "zero_help_excluded"
    return ""


def list_legacy_unscoped_documents(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Every indexed document that carries no ``project_id``, with its freshness ledger row.

    The read-only `legacy-unscoped` inventory a migration works from: ``doc_path``, ``title``,
    ``page_type``, and the ledger's freshness fields and counters (the defaults of a card that
    has no ledger row yet). Nothing here writes a project back.
    """
    rows = conn.execute(
        """
        SELECT f.doc_path, f.title_raw AS title, f.page_type,
               m.freshness_tier, m.last_verified_at, m.valid_until, m.freshness_state,
               m.surface_count, m.helped_count, m.cited_count
        FROM knowledge_fts f
        LEFT JOIN knowledge_card_metrics m ON m.doc_path = f.doc_path
        WHERE TRIM(COALESCE(f.project_id, '')) = ''
        ORDER BY f.doc_path
        """
    ).fetchall()
    documents: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        item["freshness_tier"] = item.get("freshness_tier") or "evolving"
        item["freshness_state"] = item.get("freshness_state") or "fresh"
        for key in ("surface_count", "helped_count", "cited_count"):
            item[key] = int(item.get(key) or 0)
        documents.append(item)
    return documents


#: ``flywheel_metrics_snapshots`` columns that only Skill usage monitoring read. The DDL keeps
#: ``stale_skill_count`` (NOT NULL DEFAULT 0, no migration), so a stored row still has it while
#: nothing is computed to fill it; every reader of a snapshot row drops it here.
_RETIRED_SNAPSHOT_COLUMNS = frozenset({"stale_skill_count"})


def _metrics_snapshot_row(row: sqlite3.Row | None) -> dict[str, Any] | None:
    """One stored metrics snapshot as a dict, without the retired Skill usage column."""
    if row is None:
        return None
    return {key: row[key] for key in row.keys() if key not in _RETIRED_SNAPSHOT_COLUMNS}


class KnowledgeRepoMixin:
    """Full-text search, knowledge-card metrics & freshness, and the growth ledger."""


    # ---------------- Knowledge FTS5 ----------------
    def rebuild_knowledge_fts(self, docs: list[dict[str, str]]) -> int:
        with self.connect() as conn:
            conn.execute("DELETE FROM knowledge_fts")
            conn.executemany(
                """
                INSERT INTO knowledge_fts (
                    doc_path, title_index, description_index, body, body_index,
                    tags_index, project_id, page_type, status,
                    title_raw, description_raw, tags_raw
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        d["doc_path"],
                        d.get("title_index", d.get("title", "")),
                        d.get("description_index", d.get("description", "")),
                        d.get("body", ""),
                        d.get("body_index", d.get("search_text", "")),
                        d.get("tags_index", d.get("tags", "")),
                        d.get("project_id", ""),
                        d.get("page_type", ""),
                        d.get("status", ""),
                        d.get("title_raw", d.get("title", "")),
                        d.get("description_raw", d.get("description", "")),
                        d.get("tags_raw", d.get("tags", "")),
                    )
                    for d in docs
                ],
            )
        return len(docs)

    def update_knowledge_fts_incremental(
        self,
        upserts: list[dict[str, str]],
        deletes: list[str],
    ) -> None:
        """Replace the rows of ``upserts`` and drop those of ``deletes``, in one transaction.

        Every path is removed before anything is inserted, so a document that changed is
        replaced and never duplicated. Nothing else in the table is touched.
        """
        delete_paths = list(dict.fromkeys([*deletes, *(d["doc_path"] for d in upserts)]))
        with self.connect() as conn:
            # `doc_path` is an UNINDEXED column of the FTS table: each DELETE statement walks the
            # whole table, so all paths go into as few statements as the parameter limit allows.
            for start in range(0, len(delete_paths), _FTS_DELETE_CHUNK):
                chunk = delete_paths[start : start + _FTS_DELETE_CHUNK]
                placeholders = ",".join("?" * len(chunk))
                conn.execute(f"DELETE FROM knowledge_fts WHERE doc_path IN ({placeholders})", chunk)
            if upserts:
                conn.executemany(
                    """
                    INSERT INTO knowledge_fts (
                        doc_path, title_index, description_index, body, body_index,
                        tags_index, project_id, page_type, status,
                        title_raw, description_raw, tags_raw
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            d["doc_path"],
                            d.get("title_index", d.get("title", "")),
                            d.get("description_index", d.get("description", "")),
                            d.get("body", ""),
                            d.get("body_index", d.get("search_text", "")),
                            d.get("tags_index", d.get("tags", "")),
                            d.get("project_id", ""),
                            d.get("page_type", ""),
                            d.get("status", ""),
                            d.get("title_raw", d.get("title", "")),
                            d.get("description_raw", d.get("description", "")),
                            d.get("tags_raw", d.get("tags", "")),
                        )
                        for d in upserts
                    ],
                )

    def count_knowledge_fts(self) -> int:
        """How many rows the knowledge index holds."""
        with self.connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM knowledge_fts").fetchone()
        return int(row["cnt"]) if row else 0

    def search_knowledge_fts_shortlist(
        self,
        terms: list[str],
        *,
        project_prefix: str = "",
        exclude_path: str = "",
        limit: int = 10,
    ) -> dict[str, tuple[int, float]]:
        """Read-only FTS5 BM25 Top-K shortlist for ingress near-duplicate screening.

        Returns ``{doc_path: (rank_1_based, abs_bm25_score)}``.
        """
        cleaned = [t.replace('"', "").strip() for t in terms if t and t.replace('"', "").strip()]
        if not cleaned or limit <= 0:
            return {}
        fts_query = " OR ".join(f'"{t}"' for t in cleaned[:24])
        sql = """
            SELECT doc_path,
                   bm25(knowledge_fts,
                        0.0, 8.0, 5.0, 0.0, 1.0, 4.0,
                        0.0, 0.0, 0.0, 0.0, 0.0, 0.0) AS score
            FROM knowledge_fts
            WHERE knowledge_fts MATCH ?
              AND doc_path NOT IN (
                  SELECT doc_path FROM knowledge_card_metrics
                  WHERE freshness_state IN ('archived', 'superseded')
              )
        """
        params: list[Any] = [fts_query]
        if project_prefix:
            sql += " AND doc_path LIKE ?"
            params.append(project_prefix.replace("\\", "/").rstrip("/") + "/%")
        sql += " ORDER BY score LIMIT ?"
        params.append(limit + 4)
        with self.connect() as conn:
            try:
                rows = conn.execute(sql, params).fetchall()
            except sqlite3.OperationalError:
                return {}
        norm_exclude = exclude_path.replace("\\", "/").lstrip("/")
        out: dict[str, tuple[int, float]] = {}
        rank = 0
        for row in rows:
            dp = str(row["doc_path"] or "")
            if not dp or dp == norm_exclude:
                continue
            rank += 1
            if rank <= limit:
                out[dp] = (rank, abs(float(row["score"] or 0.0)))
        return out

    def search_knowledge_fts(
        self,
        query: str,
        limit: int = 5,
        *,
        preflight_mode: bool = False,
        exclude_paths: set[str] | None = None,
        project: str = "generic",
        scope_filter: bool = False,
        zero_help_surface_threshold: int = 0,
        scope_stats: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """Chinese-capable search over formal Wiki cards.

        FTS5's unicode61 tokenizer treats a whole CJK run as one token, so the
        title/description/tags/body index columns store space-separated CJK
        bigrams while the ``*_raw`` columns keep the original text for display.
        Metadata carries a higher BM25 weight than body text.

        When ``preflight_mode=True`` (automatic prompt-time recall), conversational
        chitchat is silenced before querying SQLite, stopword bigrams are stripped,
        and candidates must pass a corpus-scaled metadata/BM25 relevance gate
        (with per-session dedupe, low-action page tightening, and zero-help fatigue
        dampening) so low-signal prompts inject zero cards rather than polluting context.

        ``scope_filter``, ``zero_help_surface_threshold`` and ``scope_stats`` refine that
        preflight search only; a direct search never applies the first two and refuses them:

        - ``scope_filter``: before ranking, a document of another project
          (``cross_project_excluded``) or without a project (``legacy-unscoped``,
          ``unscoped_excluded``) is dropped. The request's own project and ``generic``
          stay, whatever their rank.
        - ``zero_help_surface_threshold`` (when positive): a card surfaced at least that
          often without ever being helped or cited is dropped outright
          (``zero_help_excluded``) instead of being admitted on two distinctive
          metadata hits.
        - ``scope_stats``: a mapping the search counts into, one key per rule above.
          Only candidates that passed every relevance gate are counted, so the numbers say
          how many *relevant* documents the rules kept out, never how many matched a word.
          The mapping is written in place: the return value stays a plain result list for
          every caller. ``returned`` is left to the caller.

        ``limit`` is an upper bound for both searches: nothing is relaxed to fill it.
        """
        if preflight_mode:
            return self._search_knowledge_fts_preflight(
                query,
                limit=limit,
                exclude_paths=exclude_paths,
                project=project,
                scope_filter=scope_filter,
                zero_help_surface_threshold=zero_help_surface_threshold,
                scope_stats=scope_stats,
            )
        if scope_filter or zero_help_surface_threshold:
            raise ValueError(
                "scope_filter and zero_help_surface_threshold apply to preflight_mode=True only"
            )

        term_plan = _knowledge_query_terms(query)
        if not term_plan.match_terms and not term_plan.like_terms:
            return []

        match_terms = term_plan.match_terms[:16]
        fts_query = " OR ".join('"' + term.replace('"', "") + '"' for term in match_terms)
        rows: list[sqlite3.Row] = []
        with self.connect() as conn:
            if match_terms:
                try:
                    rows = conn.execute(
                        """
                        SELECT doc_path, title_raw AS title, description_raw AS description,
                               body, tags_raw AS tags, project_id, page_type, status,
                               bm25(knowledge_fts,
                                    0.0, 8.0, 5.0, 0.0, 1.0, 4.0,
                                    0.0, 0.0, 0.0, 0.0, 0.0, 0.0) AS score
                        FROM knowledge_fts
                        WHERE knowledge_fts MATCH ?
                          AND doc_path NOT IN (
                              SELECT doc_path FROM knowledge_card_metrics
                              WHERE freshness_state IN ('archived', 'superseded')
                          )
                        ORDER BY score
                        LIMIT ?
                        """,
                        (fts_query, max(limit * 6, 24)),
                    ).fetchall()
                except sqlite3.OperationalError:
                    rows = []
            if len(rows) < limit and term_plan.like_terms:
                rows = list(rows) + self._search_knowledge_like(conn, term_plan.like_terms, limit * 6)

        required_overlap = 2 if len(term_plan.overlap_terms) >= 4 else 1
        scored: list[tuple[int, float, dict[str, Any]]] = []
        for row in rows:
            item = dict(row)
            haystack = "\n".join(
                str(item.get(key) or "") for key in ("title", "description", "body")
            ).casefold()
            overlap = sum(1 for term in term_plan.overlap_terms if term in haystack)
            if overlap < required_overlap:
                continue
            scored.append((overlap, float(item.pop("score", 0.0) or 0.0), item))
        scored.sort(key=lambda entry: (entry[0], -entry[1]), reverse=True)

        results: list[dict[str, Any]] = []
        seen: set[str] = set()
        for _, __, item in scored:
            path = str(item.get("doc_path", ""))
            if not path or path in seen:
                continue
            seen.add(path)
            body = str(item.pop("body", "") or "")
            item["snippet"] = _knowledge_snippet(body, term_plan.overlap_terms)
            results.append(item)
            if len(results) >= limit:
                break
        return results

    def _search_knowledge_fts_preflight(
        self,
        query: str,
        *,
        limit: int = 4,
        exclude_paths: set[str] | None = None,
        project: str = "generic",
        scope_filter: bool = False,
        zero_help_surface_threshold: int = 0,
        scope_stats: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """High-precision preflight card recall with silence, dedupe, page-type, and fatigue gates.

        The lean rules (``scope_filter``, ``zero_help_surface_threshold``) are applied after the
        relevance gates and before the ranking; see ``search_knowledge_fts``.
        """
        if limit <= 0:
            return []
        signal_terms = extract_preflight_signal_terms(query)
        if not signal_terms:
            return []

        excluded = {str(p).strip() for p in (exclude_paths or set()) if str(p).strip()}
        query_terms = signal_terms[:16]
        fts_query = " OR ".join('"' + term.replace('"', "") + '"' for term in query_terms)
        rows: list[sqlite3.Row] = []
        metrics_by_path: dict[str, tuple[int, int, int]] = {}
        corpus_docs = 0
        with self.connect() as conn:
            try:
                count_row = conn.execute("SELECT COUNT(*) FROM knowledge_fts").fetchone()
                corpus_docs = int(count_row[0]) if count_row else 0
                rows = conn.execute(
                    """
                    SELECT doc_path, title_raw AS title, description_raw AS description,
                           body, tags_raw AS tags, project_id, page_type, status,
                           bm25(knowledge_fts,
                                0.0, 8.0, 5.0, 0.0, 1.0, 4.0,
                                0.0, 0.0, 0.0, 0.0, 0.0, 0.0) AS score
                    FROM knowledge_fts
                    WHERE knowledge_fts MATCH ?
                      AND doc_path NOT IN (
                          SELECT doc_path FROM knowledge_card_metrics
                          WHERE freshness_state IN ('archived', 'superseded')
                      )
                    ORDER BY score
                    LIMIT ?
                    """,
                    (fts_query, max(limit * 8, 32)),
                ).fetchall()
                if rows:
                    doc_paths = [str(r["doc_path"]) for r in rows]
                    placeholders = ",".join("?" for _ in doc_paths)
                    mrows = conn.execute(
                        f"""
                        SELECT doc_path, surface_count, cited_count, helped_count
                        FROM knowledge_card_metrics
                        WHERE doc_path IN ({placeholders})
                        """,
                        doc_paths,
                    ).fetchall()
                    for mr in mrows:
                        metrics_by_path[str(mr["doc_path"])] = (
                            int(mr["surface_count"] or 0),
                            int(mr["cited_count"] or 0),
                            int(mr["helped_count"] or 0),
                        )
            except sqlite3.OperationalError:
                rows = []

        if not rows:
            return []

        required_overlap = 2 if len(query_terms) >= 3 else 1
        log_n = math.log(max(corpus_docs, 2))
        enforce_bm25 = corpus_docs >= 20
        proj_lower = (project or "generic").strip().lower()
        lean_rules = scope_filter or zero_help_surface_threshold > 0
        scored: list[tuple[bool, bool, int, float, dict[str, Any]]] = []
        for row in rows:
            item = dict(row)
            path = str(item.get("doc_path", ""))
            if not path or path in excluded:
                continue
            meta_haystack = "\n".join(
                str(item.get(key) or "") for key in ("title", "description", "tags")
            ).casefold()
            full_haystack = f"{meta_haystack}\n{str(item.get('body') or '').casefold()}"
            overlap = sum(
                1
                for term in query_terms
                if (_ascii_word_present(term, full_haystack) if term.isascii() else term in full_haystack)
            )
            if overlap < required_overlap:
                continue
            meta_overlap = sum(
                1
                for term in query_terms
                if (_ascii_word_present(term, meta_haystack) if term.isascii() else term in meta_haystack)
            )
            distinctive_meta_overlap = sum(
                1
                for term in query_terms
                if term not in PREFLIGHT_GENERIC_TECH_ASCII
                and (_ascii_word_present(term, meta_haystack) if term.isascii() else term in meta_haystack)
            )
            overlap_ratio = overlap / max(len(query_terms), 1)
            score = float(item.pop("score", 0.0) or 0.0)
            has_distinctive_ascii = any(
                term.isascii()
                and len(term) >= 3
                and term not in PREFLIGHT_GENERIC_TECH_ASCII
                and _ascii_word_present(term, full_haystack)
                for term in query_terms
            )
            page_type = str(item.get("page_type") or "").strip().lower()
            is_low_action = page_type in _PREFLIGHT_LOW_ACTION_PAGE_TYPES
            surfaces, cited, helped = metrics_by_path.get(path, (0, 0, 0))
            is_fatigued = enforce_bm25 and surfaces >= 15 and helped == 0 and cited == 0

            # High-exposure zero-help cards & raw source/index pages must clear a stricter bar
            # backed by distinctive (non-generic) metadata terms.
            if is_low_action and enforce_bm25:
                if distinctive_meta_overlap < 2 or score > -1.6 * log_n:
                    continue
            if is_fatigued:
                if distinctive_meta_overlap < 2 or score > -2.0 * log_n:
                    continue

            if meta_overlap >= 1:
                if len(query_terms) >= 4 and overlap < 2 and not has_distinctive_ascii:
                    continue
                if enforce_bm25:
                    cutoff = (
                        -0.75 * log_n
                        if (has_distinctive_ascii or meta_overlap >= 2)
                        else -1.5 * log_n
                    )
                    if score > cutoff:
                        continue
            else:
                if has_distinctive_ascii and len(query_terms) <= 2:
                    if enforce_bm25 and score > -0.85 * log_n:
                        continue
                else:
                    if overlap < min(3, len(query_terms)) or overlap_ratio < 0.35:
                        continue
                    if enforce_bm25 and score > -2.4 * log_n:
                        continue

            if lean_rules:
                # A card the gates just admitted is still kept out when it is out of scope or
                # zero-help: it takes no rank and no slot, and is counted under its one reason.
                excluded = knowledge_scope_exclusion(
                    str(item.get("project_id") or ""),
                    project,
                    scope_filter=scope_filter,
                    surface_count=surfaces,
                    helped_count=helped,
                    cited_count=cited,
                    zero_help_surface_threshold=zero_help_surface_threshold,
                )
                if excluded:
                    if scope_stats is not None:
                        scope_stats[excluded] = int(scope_stats.get(excluded, 0)) + 1
                    continue

            item_proj = str(item.get("project_id") or "").strip().lower()
            proj_match = bool(proj_lower and proj_lower != "generic" and item_proj and (proj_lower == item_proj or proj_lower in item_proj or item_proj in proj_lower))
            scored.append((proj_match, meta_overlap > 0, overlap, score, item))

        scored.sort(key=lambda entry: (entry[0], entry[1], entry[2], -entry[3]), reverse=True)
        results: list[dict[str, Any]] = []
        seen: set[str] = set()
        for _, __, ___, ____, item in scored:
            path = str(item.get("doc_path", ""))
            if not path or path in seen:
                continue
            seen.add(path)
            body = str(item.pop("body", "") or "")
            item["snippet"] = _knowledge_snippet(body, query_terms)
            results.append(item)
            if len(results) >= limit:
                break
        return results

    def _search_knowledge_like(
        self, conn: sqlite3.Connection, terms: list[str], limit: int
    ) -> list[sqlite3.Row]:
        clauses = []
        params: list[Any] = []
        for term in terms[:4]:
            clauses.append("(title_raw LIKE ? OR description_raw LIKE ? OR body LIKE ?)")
            pattern = f"%{term}%"
            params.extend([pattern, pattern, pattern])
        if not clauses:
            return []
        try:
            return conn.execute(
                f"""
                SELECT doc_path, title_raw AS title, description_raw AS description,
                       body, tags_raw AS tags, project_id, page_type, status, 0.0 AS score
                FROM knowledge_fts
                WHERE ({' OR '.join(clauses)})
                  AND doc_path NOT IN (
                      SELECT doc_path FROM knowledge_card_metrics
                      WHERE freshness_state IN ('archived', 'superseded')
                  )
                LIMIT ?
                """,
                (*params, limit),
            ).fetchall()
        except sqlite3.OperationalError:
            return []

    def list_legacy_unscoped_knowledge(self) -> list[dict[str, Any]]:
        """The `legacy-unscoped` inventory: every indexed document without a ``project_id``.

        Read-only. Each row carries ``doc_path``, ``title``, ``page_type`` and the freshness
        ledger (tier, dates, state, surface / helped / cited counts). It is what a migration
        works from; nothing here writes a project back.
        """
        with self.connect() as conn:
            return list_legacy_unscoped_documents(conn)

    # ---------------- Knowledge card metrics (D6 + v3 freshness) ----------------
    def _attribution_targets(
        self, conn: sqlite3.Connection, paths: list[str]
    ) -> tuple[dict[str, tuple[str, str]], set[str]]:
        """What the attribution writers may touch among ``paths``: ``(rows, indexed)``.

        The ledger describes the search surface. ``rows`` maps every path that already holds a
        ledger row to ``(freshness_tier, freshness_state)``; ``indexed`` is the set of paths
        without a row that ``knowledge_fts`` holds right now. The three attribution writers
        (``record_knowledge_surfaces``, ``record_knowledge_usage``,
        ``refresh_knowledge_freshness``) all decide through this one helper: an existing row is
        always updated, a new row is created only for a document the full-text index carries.
        Anything else — an off-surface root file, a private credential page, a path with no
        document at all — gets no row, so attribution cannot bring one back for a document the
        index does not hold (the next real full rebuild would delete it).

        Existing rows come from a primary-key lookup; the one scan of the FTS doc paths
        (``doc_path`` is UNINDEXED) runs only when some path has no row yet.
        """
        rows: dict[str, tuple[str, str]] = {}
        for start in range(0, len(paths), _FTS_DELETE_CHUNK):
            chunk = paths[start : start + _FTS_DELETE_CHUNK]
            placeholders = ",".join("?" for _ in chunk)
            for row in conn.execute(
                f"SELECT doc_path, freshness_tier, freshness_state FROM knowledge_card_metrics WHERE doc_path IN ({placeholders})",
                chunk,
            ).fetchall():
                rows[str(row["doc_path"])] = (str(row["freshness_tier"] or ""), str(row["freshness_state"] or ""))
        missing = [path for path in paths if path not in rows]
        indexed: set[str] = set()
        if missing:
            wanted = set(missing)
            indexed = {
                str(row[0])
                for row in conn.execute("SELECT doc_path FROM knowledge_fts").fetchall()
                if str(row[0]) in wanted
            }
        return rows, indexed

    def record_knowledge_surfaces(self, doc_paths: list[str], at: str) -> None:
        """Count a surface of each document; a new row only for a document in ``knowledge_fts``.

        An existing row is always updated. See ``_attribution_targets``.
        """
        paths = _normalized_doc_paths(doc_paths)
        if not paths:
            return
        with self.connect() as conn:
            rows, indexed = self._attribution_targets(conn, paths)
            for path in paths:
                if path not in rows and path not in indexed:
                    continue
                conn.execute(
                    """
                    INSERT INTO knowledge_card_metrics (doc_path, surface_count, last_surfaced_at, created_at, updated_at)
                    VALUES (?, 1, ?, ?, ?)
                    ON CONFLICT(doc_path) DO UPDATE SET
                        surface_count = knowledge_card_metrics.surface_count + 1,
                        last_surfaced_at = excluded.last_surfaced_at,
                        updated_at = excluded.updated_at
                    """,
                    (path, at, at, at),
                )

    def record_knowledge_usage(
        self, doc_paths: list[str], at: str, *, cited_paths: list[str] | None = None
    ) -> None:
        """Count a use of each document; a new row only for a document in ``knowledge_fts``.

        An existing row is always updated. See ``_attribution_targets``.
        """
        paths = _normalized_doc_paths(doc_paths)
        if not paths:
            return
        cited = set(_normalized_doc_paths(cited_paths or []))
        with self.connect() as conn:
            rows, indexed = self._attribution_targets(conn, paths)
            for path in paths:
                if path not in rows and path not in indexed:
                    continue
                conn.execute(
                    """
                    INSERT INTO knowledge_card_metrics (doc_path, helped_count, cited_count, last_helped_at, created_at, updated_at)
                    VALUES (?, 1, ?, ?, ?, ?)
                    ON CONFLICT(doc_path) DO UPDATE SET
                        helped_count = knowledge_card_metrics.helped_count + 1,
                        cited_count = knowledge_card_metrics.cited_count + excluded.cited_count,
                        last_helped_at = excluded.last_helped_at,
                        updated_at = excluded.updated_at
                    """,
                    (path, 1 if path in cited else 0, at, at, at),
                )

    def upsert_knowledge_freshness(
        self,
        doc_path: str,
        *,
        freshness_tier: str = "evolving",
        last_verified_at: str | None = None,
        valid_until: str | None = None,
        freshness_state: str = "fresh",
    ) -> None:
        self.upsert_knowledge_freshness_many(
            [(doc_path, freshness_tier, last_verified_at, valid_until, freshness_state)]
        )

    def upsert_knowledge_freshness_many(
        self,
        rows: list[tuple[str, str, str | None, str | None, str]],
    ) -> None:
        """`upsert_knowledge_freshness` for many documents, in one transaction.

        Each row is ``(doc_path, freshness_tier, last_verified_at, valid_until, freshness_state)``
        and is read exactly as the single call reads it; a row without a ``doc_path`` is skipped.
        The index sync stamps every dated document on every pass, and writing them all in one
        transaction is what keeps that from costing a commit per document.
        """
        now = self._now_iso()
        values: list[tuple[str, str, str, str, str, str, str]] = []
        for doc_path, freshness_tier, last_verified_at, valid_until, freshness_state in rows:
            if not doc_path:
                continue
            tier = freshness_tier if freshness_tier in {"volatile", "evolving", "evergreen"} else "evolving"
            verified = last_verified_at or shanghai_today_ymd()
            until = valid_until or compute_valid_until(tier, verified)
            state = (
                freshness_state if freshness_state in {"fresh", "needs_recheck", "superseded", "archived"} else "fresh"
            )
            values.append((doc_path, tier, verified, until, state, now, now))
        if not values:
            return
        with self.connect() as conn:
            conn.executemany(
                """
                INSERT INTO knowledge_card_metrics (
                    doc_path, freshness_tier, last_verified_at, valid_until, freshness_state, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(doc_path) DO UPDATE SET
                    freshness_tier = excluded.freshness_tier,
                    last_verified_at = COALESCE(excluded.last_verified_at, knowledge_card_metrics.last_verified_at),
                    valid_until = COALESCE(excluded.valid_until, knowledge_card_metrics.valid_until),
                    freshness_state = excluded.freshness_state,
                    updated_at = excluded.updated_at
                """,
                values,
            )

    def refresh_knowledge_freshness(self, doc_paths: list[str], verified_date_ymd: str) -> list[str]:
        """Auto-renew last_verified_at & valid_until when real verification passes.

        Only a document that already holds a ledger row or is in ``knowledge_fts`` is renewed
        (see ``_attribution_targets``); a path with neither gets no row and is left out of the
        returned list. Existing archived / superseded rows are still skipped.
        """
        paths = _normalized_doc_paths(doc_paths)
        if not paths:
            return []
        now = self._now_iso()
        refreshed: list[str] = []
        with self.connect() as conn:
            rows, indexed = self._attribution_targets(conn, paths)
            for path in paths:
                row = rows.get(path)
                if row is not None and row[1] in {"archived", "superseded"}:
                    continue
                if row is None and path not in indexed:
                    continue
                tier = (row[0] if row and row[0] else "evolving")
                new_until = compute_valid_until(tier, verified_date_ymd)
                conn.execute(
                    """
                    INSERT INTO knowledge_card_metrics (
                        doc_path, freshness_tier, last_verified_at, valid_until, freshness_state, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, 'fresh', ?, ?)
                    ON CONFLICT(doc_path) DO UPDATE SET
                        last_verified_at = excluded.last_verified_at,
                        valid_until = excluded.valid_until,
                        freshness_state = 'fresh',
                        updated_at = excluded.updated_at
                    """,
                    (path, tier, verified_date_ymd, new_until, now, now),
                )
                refreshed.append(path)
        return refreshed

    def mark_expired_knowledge_cards(self, today_ymd: str) -> list[dict[str, Any]]:
        """Mark fresh cards past valid_until as needs_recheck and return all cards currently needing recheck."""
        now = self._now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE knowledge_card_metrics
                SET freshness_state = 'needs_recheck', updated_at = ?
                WHERE valid_until IS NOT NULL AND valid_until != ''
                  AND valid_until < ?
                  AND freshness_state = 'fresh'
                """,
                (now, today_ymd),
            )
            rows = conn.execute(
                """
                SELECT doc_path, freshness_tier, last_verified_at, valid_until, freshness_state,
                       surface_count, helped_count
                FROM knowledge_card_metrics
                WHERE freshness_state = 'needs_recheck'
                   OR (valid_until IS NOT NULL AND valid_until != '' AND valid_until < ? AND freshness_state NOT IN ('archived', 'superseded'))
                ORDER BY valid_until ASC
                """,
                (today_ymd,),
            ).fetchall()
            return [dict(r) for r in rows]

    def delete_knowledge_card_metrics(self, doc_paths: list[str]) -> int:
        """Delete stale/orphan/sensitive rows from ``knowledge_card_metrics`` atomically."""
        cleaned = list(dict.fromkeys(str(p).strip() for p in doc_paths if str(p).strip()))
        if not cleaned:
            return 0
        deleted = 0
        with self.connect() as conn:
            for start in range(0, len(cleaned), _FTS_DELETE_CHUNK):
                chunk = cleaned[start : start + _FTS_DELETE_CHUNK]
                placeholders = ",".join("?" for _ in chunk)
                cur = conn.execute(
                    f"DELETE FROM knowledge_card_metrics WHERE doc_path IN ({placeholders})",
                    chunk,
                )
                deleted += int(cur.rowcount or 0)
        return deleted

    def list_stale_zero_help_cards(
        self, today_ymd: str, *, grace_days: int = 30
    ) -> list[dict[str, Any]]:
        """Read-only query for episodic practice cards past valid_until by at least grace_days with helped_count == 0.

        Canonical non-practice pages (topics, entities, comparisons, synthesis, project
        architecture/algorithm/database/config pages) are never returned here.
        """
        cutoff_ymd = (date.fromisoformat(today_ymd) - timedelta(days=grace_days)).isoformat()
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT m.doc_path, m.freshness_tier, m.last_verified_at, m.valid_until, m.freshness_state,
                       m.surface_count, m.helped_count,
                       COALESCE((SELECT f.page_type FROM knowledge_fts f WHERE f.doc_path = m.doc_path LIMIT 1), '') AS page_type
                FROM knowledge_card_metrics m
                WHERE m.valid_until IS NOT NULL AND m.valid_until != ''
                  AND m.valid_until < ?
                  AND COALESCE(m.helped_count, 0) = 0
                  AND m.freshness_state NOT IN ('archived', 'superseded')
                ORDER BY m.valid_until ASC
                """,
                (cutoff_ymd,),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            page_type = str(item.pop("page_type", "") or "")
            if is_episodic_practice_card(str(item.get("doc_path") or ""), page_type):
                out.append(item)
        return out

    def auto_archive_stale_zero_help_cards(
        self, today_ymd: str, *, grace_days: int = 30
    ) -> list[dict[str, Any]]:
        """Auto-archive stale zero-help episodic practice cards into freshness_state='archived' and return the list.

        Strictly restricted to episodic practice/lesson cards so canonical Wiki pages are
        never silently shadow-archived in SQLite while remaining ``status: active`` on disk.
        """
        cutoff_ymd = (date.fromisoformat(today_ymd) - timedelta(days=grace_days)).isoformat()
        now = self._now_iso()
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT m.doc_path, m.freshness_tier, m.last_verified_at, m.valid_until, m.freshness_state,
                       m.surface_count, m.helped_count,
                       COALESCE((SELECT f.page_type FROM knowledge_fts f WHERE f.doc_path = m.doc_path LIMIT 1), '') AS page_type
                FROM knowledge_card_metrics m
                WHERE m.valid_until IS NOT NULL AND m.valid_until != ''
                  AND m.valid_until < ?
                  AND COALESCE(m.helped_count, 0) = 0
                  AND m.freshness_state NOT IN ('archived', 'superseded')
                ORDER BY m.valid_until ASC
                """,
                (cutoff_ymd,),
            ).fetchall()
            cards: list[dict[str, Any]] = []
            for r in rows:
                item = dict(r)
                page_type = str(item.pop("page_type", "") or "")
                if is_episodic_practice_card(str(item.get("doc_path") or ""), page_type):
                    cards.append(item)
            if cards:
                doc_paths = [c["doc_path"] for c in cards]
                placeholders = ",".join("?" for _ in doc_paths)
                conn.execute(
                    f"""
                    UPDATE knowledge_card_metrics
                    SET freshness_state = 'archived', updated_at = ?
                    WHERE doc_path IN ({placeholders})
                    """,
                    (now, *doc_paths),
                )
                for c in cards:
                    c["freshness_state"] = "archived"
            return cards

    def update_knowledge_freshness_action(
        self,
        doc_path: str,
        action: str,
        *,
        today_ymd: str,
        freshness_tier: str | None = None,
    ) -> dict[str, Any]:
        """Update knowledge freshness ledger atomically for portal review.
        Actions: verify, archive, restore, set_tier.
        Strictly modifies SQLite ledger only; never touches markdown files on disk.
        """
        if not doc_path:
            raise ValueError("doc_path is required")
        act = action.strip().lower()
        if act not in {"verify", "archive", "restore", "set_tier"}:
            raise ValueError(f"Invalid action '{action}'. Must be one of verify, archive, restore, set_tier")

        now = self._now_iso()
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT doc_path, freshness_tier, last_verified_at, valid_until, freshness_state,
                       surface_count, helped_count
                FROM knowledge_card_metrics
                WHERE doc_path = ?
                """,
                (doc_path,),
            ).fetchone()
            curr = dict(row) if row else {
                "doc_path": doc_path,
                "freshness_tier": "evolving",
                "last_verified_at": today_ymd,
                "valid_until": compute_valid_until("evolving", today_ymd),
                "freshness_state": "fresh",
                "surface_count": 0,
                "helped_count": 0,
            }

            tier = curr.get("freshness_tier") or "evolving"
            if freshness_tier and freshness_tier in {"volatile", "evolving", "evergreen"}:
                tier = freshness_tier

            last_v = curr.get("last_verified_at") or today_ymd
            valid_u = curr.get("valid_until") or compute_valid_until(tier, last_v)
            state = curr.get("freshness_state") or "fresh"

            if act == "verify":
                last_v = today_ymd
                valid_u = compute_valid_until(tier, today_ymd)
                state = "fresh"
            elif act == "archive":
                state = "archived"
            elif act == "restore":
                state = "fresh"
                last_v = today_ymd
                valid_u = compute_valid_until(tier, today_ymd)
            elif act == "set_tier":
                if not freshness_tier or freshness_tier not in {"volatile", "evolving", "evergreen"}:
                    raise ValueError(f"Invalid freshness_tier '{freshness_tier}' for set_tier")
                tier = freshness_tier
                valid_u = compute_valid_until(tier, last_v)
                if state == "needs_recheck" and valid_u >= today_ymd:
                    state = "fresh"

            conn.execute(
                """
                INSERT INTO knowledge_card_metrics (
                    doc_path, freshness_tier, last_verified_at, valid_until, freshness_state, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(doc_path) DO UPDATE SET
                    freshness_tier = excluded.freshness_tier,
                    last_verified_at = excluded.last_verified_at,
                    valid_until = excluded.valid_until,
                    freshness_state = excluded.freshness_state,
                    updated_at = excluded.updated_at
                """,
                (doc_path, tier, last_v, valid_u, state, now, now),
            )

            is_expired = bool(
                state == "needs_recheck"
                or (valid_u and valid_u < today_ymd and state not in {"archived", "superseded"})
            )
            return {
                "doc_path": doc_path,
                "freshness_tier": tier,
                "last_verified_at": last_v,
                "valid_until": valid_u,
                "freshness_state": state,
                "is_expired": is_expired,
                "surface_count": int(curr.get("surface_count") or 0),
                "helped_count": int(curr.get("helped_count") or 0),
            }

    def get_knowledge_freshness_map(self, doc_paths: list[str] | None = None) -> dict[str, dict[str, Any]]:
        today_ymd = shanghai_today_ymd()
        with self.connect() as conn:
            if doc_paths:
                placeholders = ",".join("?" for _ in doc_paths)
                rows = conn.execute(
                    f"""
                    SELECT doc_path, freshness_tier, last_verified_at, valid_until, freshness_state,
                           surface_count, helped_count
                    FROM knowledge_card_metrics
                    WHERE doc_path IN ({placeholders})
                    """,
                    tuple(doc_paths),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT doc_path, freshness_tier, last_verified_at, valid_until, freshness_state,
                           surface_count, helped_count
                    FROM knowledge_card_metrics
                    """
                ).fetchall()
        out: dict[str, dict[str, Any]] = {}
        for r in rows:
            item = dict(r)
            valid_until = item.get("valid_until") or ""
            is_expired = bool(
                item.get("freshness_state") == "needs_recheck"
                or (valid_until and valid_until < today_ymd and item.get("freshness_state") not in {"archived", "superseded"})
            )
            item["is_expired"] = is_expired
            out[item["doc_path"]] = item
        return out

    def get_knowledge_card_metrics(self, limit: int = 50) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT doc_path, surface_count, cited_count, helped_count,
                       last_surfaced_at, last_helped_at,
                       freshness_tier, last_verified_at, valid_until, freshness_state
                FROM knowledge_card_metrics
                ORDER BY helped_count DESC, surface_count DESC, doc_path
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def save_metrics_snapshot(self, snapshot: dict[str, Any]) -> dict[str, Any]:
        now = self._now_iso()
        period_key = str(snapshot["period_key"])
        snap_id = snapshot.get("snapshot_id") or f"snap-{period_key}"
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO flywheel_metrics_snapshots (
                    snapshot_id, period_key, red_count, yellow_count, green_count,
                    repeat_mistake_rate, self_catch_rate, active_rule_count, dormant_rule_count,
                    open_dissent_count, expired_card_count, stale_skill_count, sample_sufficient,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(period_key) DO UPDATE SET
                    red_count = excluded.red_count,
                    yellow_count = excluded.yellow_count,
                    green_count = excluded.green_count,
                    repeat_mistake_rate = excluded.repeat_mistake_rate,
                    self_catch_rate = excluded.self_catch_rate,
                    active_rule_count = excluded.active_rule_count,
                    dormant_rule_count = excluded.dormant_rule_count,
                    open_dissent_count = excluded.open_dissent_count,
                    expired_card_count = excluded.expired_card_count,
                    stale_skill_count = excluded.stale_skill_count,
                    sample_sufficient = excluded.sample_sufficient,
                    updated_at = excluded.updated_at
                """,
                (
                    snap_id,
                    period_key,
                    int(snapshot.get("red_count", 0)),
                    int(snapshot.get("yellow_count", 0)),
                    int(snapshot.get("green_count", 0)),
                    float(snapshot.get("repeat_mistake_rate", 0.0)),
                    float(snapshot.get("self_catch_rate", 0.0)),
                    int(snapshot.get("active_rule_count", 0)),
                    int(snapshot.get("dormant_rule_count", 0)),
                    int(snapshot.get("open_dissent_count", 0)),
                    int(snapshot.get("expired_card_count", 0)),
                    0,  # stale_skill_count: frozen at 0, Skill usage monitoring is retired
                    1 if snapshot.get("sample_sufficient") else 0,
                    now,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM flywheel_metrics_snapshots WHERE period_key = ?",
                (period_key,),
            ).fetchone()
            return _metrics_snapshot_row(row) or {}

    def get_latest_metrics_snapshot(self) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM flywheel_metrics_snapshots ORDER BY period_key DESC LIMIT 1"
            ).fetchone()
            return _metrics_snapshot_row(row)

    def list_metrics_snapshots(self, limit: int = 12) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM flywheel_metrics_snapshots ORDER BY period_key DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [_metrics_snapshot_row(r) or {} for r in rows]

    def compute_live_growth_metrics(self, today_ymd: str | None = None) -> dict[str, Any]:
        today = today_ymd or shanghai_today_ymd()
        with self.connect() as conn:
            obs_rows = conn.execute(
                "SELECT severity_grade, occurrence_count, caught_by, status FROM mistake_observations WHERE status != 'archived'"
            ).fetchall()
            red_count = sum(1 for r in obs_rows if r["severity_grade"] == "red_silent")
            yellow_count = sum(1 for r in obs_rows if r["severity_grade"] == "yellow_caught")
            green_count = sum(1 for r in obs_rows if r["severity_grade"] == "green_minor")
            total_obs = len(obs_rows)
            repeat_obs = sum(1 for r in obs_rows if int(r["occurrence_count"] or 1) >= 2)
            self_caught = sum(1 for r in obs_rows if r["caught_by"] in {"self", "tool"})

            active_rule_count = int(
                conn.execute(
                    "SELECT COUNT(1) AS c FROM rules WHERE status IN ('verified_active', 'unverified_active')"
                ).fetchone()["c"]
            )
            dormant_rule_count = int(
                conn.execute(
                    "SELECT COUNT(1) AS c FROM rules WHERE status = 'dormant'"
                ).fetchone()["c"]
            )
            open_dissent_count = int(
                conn.execute(
                    "SELECT COUNT(1) AS c FROM dissent_records WHERE status = 'open'"
                ).fetchone()["c"]
            )
            expired_card_count = int(
                conn.execute(
                    """
                    SELECT COUNT(1) AS c FROM knowledge_card_metrics
                    WHERE freshness_state = 'needs_recheck'
                       OR (valid_until IS NOT NULL AND valid_until != '' AND valid_until < ? AND freshness_state NOT IN ('archived', 'superseded'))
                    """,
                    (today,),
                ).fetchone()["c"]
            )
            observing_pool_count = sum(1 for r in obs_rows if r["status"] == "observing")

        return {
            "red_count": red_count,
            "yellow_count": yellow_count,
            "green_count": green_count,
            "total_mistakes": total_obs,
            "observing_pool_count": observing_pool_count,
            "repeat_mistake_rate": round(repeat_obs / total_obs, 4) if total_obs > 0 else 0.0,
            "self_catch_rate": round(self_caught / total_obs, 4) if total_obs > 0 else 0.0,
            "active_rule_count": active_rule_count,
            "dormant_rule_count": dormant_rule_count,
            "open_dissent_count": open_dissent_count,
            "expired_card_count": expired_card_count,
            "sample_sufficient": total_obs >= 5,
        }

    # ---------------- Passive knowledge-card attribution (P05 settle) ----------------

    def list_session_preflight_knowledge_pointers(self, session_key: str) -> list[str]:
        """Every knowledge pointer a session was pushed, in the order it was pushed.

        A preflight receipt stores its client and session id in their own columns; the
        session key is ``client:session_id``. Pointers are read from the immutable
        payload, so several turns of one session collapse into one ordered list and the
        same card surfaced twice keeps its first position.
        """
        key = str(session_key or "")
        client, separator, session_id = key.partition(":")
        if not separator or not client:
            return []
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT payload_json FROM preflight_receipts
                WHERE client = ? AND session_id = ?
                ORDER BY created_at ASC, receipt_id ASC
                """,
                (client, session_id),
            ).fetchall()
        pointers: list[str] = []
        seen: set[str] = set()
        for row in rows:
            try:
                payload = json.loads(row["payload_json"] or "{}")
            except (TypeError, ValueError):
                continue
            raw = payload.get("knowledge_pointers") if isinstance(payload, dict) else None
            for pointer in raw if isinstance(raw, list) else []:
                value = str(pointer or "").strip()
                if value and value not in seen:
                    seen.add(value)
                    pointers.append(value)
        return pointers

    def list_session_explicit_knowledge_paths(self, session_key: str) -> set[str]:
        """The knowledge paths a session already reported through explicit outcomes.

        Reads ``used_knowledge_paths_json`` from the ``outcomes`` table first, and
        falls back to the immutable receipt payload next to the database
        (``data/receipts/outcomes``) only when the column is empty (historical rows
        written before the column existed). A missing or unreadable receipt means
        "no explicit path": attribution must never fail a settlement over a file.
        """
        key = str(session_key or "")
        if not key:
            return set()
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT outcome_id, receipt_hash, used_knowledge_paths_json FROM outcomes WHERE session_key = ?",
                (key,),
            ).fetchall()
        root = self.db_path.parent / "receipts" / "outcomes"
        paths: set[str] = set()
        for row in rows:
            col_paths: list[str] = []
            raw_col = row["used_knowledge_paths_json"] if "used_knowledge_paths_json" in row.keys() else None
            if raw_col:
                try:
                    parsed = json.loads(raw_col)
                except (TypeError, ValueError):
                    parsed = None
                if isinstance(parsed, list):
                    col_paths = [str(path or "").strip() for path in parsed if str(path or "").strip()]
            if col_paths:
                paths.update(col_paths)
                continue
            outcome_id = str(row["outcome_id"] or "")
            digest = str(row["receipt_hash"] or "")
            if not outcome_id or not digest:
                continue
            safe_id = re.sub(r"[^A-Za-z0-9._-]+", "_", outcome_id)[:64]
            receipt = root / f"{safe_id}-{digest[:12]}.json"
            try:
                envelope = json.loads(receipt.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            payload = envelope.get("payload") if isinstance(envelope, dict) else None
            raw = payload.get("used_knowledge_paths") if isinstance(payload, dict) else None
            for path in raw if isinstance(raw, list) else []:
                value = str(path or "").strip()
                if value:
                    paths.add(value)
        return paths
