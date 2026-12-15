"""The knowledge sink: one facade over the index surface and the write path.

:class:`KnowledgeSinkAdapter` composes :class:`KnowledgeIndexMixin`
(:mod:`ai_flywheel.adapters.knowledge_index`: schema-aware indexing, listing,
reading, FTS synchronization) with :class:`KnowledgeWriteMixin`
(:mod:`ai_flywheel.adapters.knowledge_write`: privacy gate → schema gate →
atomic LF write → read-back verification → postflight rollback). The shared
errors and receipt types live in :mod:`ai_flywheel.adapters.knowledge_types`.

Everything that used to be importable from this module stays importable here:
the adapter, ``KnowledgeWriteError``, ``DeferredWriteRollback``,
``MERGE_ATTEMPTS``, the index constants, and the module-level helpers.
"""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from ai_flywheel.adapters.knowledge_fs import (
    _PAGE_LOCKS,
    _PAGE_LOCKS_GUARD,
    _atomic_write_text,
    _is_unchanged,
    _on_disk_sha256,
    _page_write_lock,
    _read_page_base,
    _read_text_exact,
)
from ai_flywheel.adapters.knowledge_index import (
    EXCLUDED_STATUSES,
    FTS_PARTITION_IDS,
    KnowledgeIndexMixin,
)
from ai_flywheel.adapters.knowledge_types import (
    DeferredWriteRollback,
    KnowledgeWriteError,
    _PageChangedUnderMerge,
)
from ai_flywheel.adapters.knowledge_write import (
    MERGE_ATTEMPTS,
    KnowledgeWriteMixin,
    _format_gate_failure,
)
from ai_flywheel.plugins.wiki_schema import (
    FORBIDDEN_PATH_SEGMENTS,
    PracticeIndexError,
    PracticeIndexRegistration,
    SCHEMA_FILE_NAME,
    UPDATE_NO_NEW_CONTENT,
    WikiGate,
    WikiGateError,
    WikiIndexError,
    WikiIndexRegistration,
    WikiSchemaLoader,
    approved_registration_matches,
    approved_wiki_index_registration_matches,
    merge_domain_increment,
    practice_index_write_lock,
    preserves_existing,
    split_frontmatter,
)
from ai_flywheel.plugins.wiki_schema.validator import WikiGateResult
from ai_flywheel.config import FlywheelConfig
from ai_flywheel.core.privacy import refuse_credential_shapes, sanitize_and_check_secrets
from ai_flywheel.core.time_utils import compute_valid_until, shanghai_today_ymd
from ai_flywheel.storage.db import FlywheelDB, build_knowledge_search_text
from ai_flywheel.storage.fs_store import file_sha256


class KnowledgeSinkAdapter(KnowledgeIndexMixin, KnowledgeWriteMixin):
    """Decoupled knowledge storage adapter supporting built-in KB or mounted local Markdown Wiki."""

    def __init__(self, cfg: FlywheelConfig, db: FlywheelDB) -> None:
        self.cfg = cfg
        self.db = db
        self.wiki_gate = WikiGate(cfg, fts_shortlist_fn=db.search_knowledge_fts_shortlist)
        self._fts_sync_lock = threading.RLock()
        self._fts_snapshot: dict[str, Any] | None = None
        self._fts_schema_sig: tuple[bool, int, int] | None = None

    @property
    def root(self) -> Path:
        root = self.cfg.knowledge_root_path
        root.mkdir(parents=True, exist_ok=True)
        return root

    @property
    def schema_path(self) -> Path:
        return self.root / SCHEMA_FILE_NAME

    @property
    def schema_loader(self) -> WikiSchemaLoader:
        """The single contract reader shared with ``wiki_gate`` for the current root."""
        return self.wiki_gate.schema_loader

    def _safe_resolve(self, relative_path: str) -> Path:
        norm = relative_path.replace("\\", "/").lstrip("/")
        target = (self.root / norm).resolve()
        root_resolved = self.root.resolve()
        if root_resolved not in target.parents and target != root_resolved:
            raise KnowledgeWriteError(f"Path traversal blocked: {relative_path}")

        allowed = [p.replace("\\", "/").lstrip("/") for p in self.cfg.knowledge_sink.allowed_write_prefixes]
        if allowed and not any(norm.startswith(prefix) for prefix in allowed):
            raise KnowledgeWriteError(
                f"Write path '{norm}' is outside allowed_write_prefixes {allowed}"
            )
        return target

    def _merge_domain_increment(
        self, rel: str, increment: str, *, existing: str | None = None
    ) -> tuple[str, dict[str, Any] | None]:
        """Merge an increment into the project-domain page at ``rel`` as it is on disk.

        ``existing`` is the page as the caller read it; without it the page is read here.
        Returns the merged page and what the merge did, or ``(page, None)`` when the page
        already holds everything the increment says. Raises when the increment cannot
        enter the page without loss, or when it carries a credential: a configuration
        page is read by the strict privacy check here as it was at planning time.

        Kept in this module on purpose: ``merge_domain_increment`` is resolved from this
        module's namespace at call time, which is what lets tests patch
        ``ai_flywheel.adapters.knowledge.merge_domain_increment``.
        """
        if existing is None:
            existing = self.wiki_gate.read_domain_page(rel)
        if existing is None:
            raise KnowledgeWriteError(f"Domain update target is missing, nothing to merge into: {rel}")
        template = self.wiki_gate.domain_page_template(rel, existing)
        if template is None:
            raise KnowledgeWriteError(f"Target is not a project-domain page the Wiki contract declares: {rel}")
        # Run strict credential guard on ALL domain increments (service cards, topology,
        # algorithms, DDL, and configuration pages alike).
        refuse_credential_shapes(increment, context=f"knowledge_doc:{rel}")
        merge = merge_domain_increment(
            existing,
            increment,
            template_sections=[str(name) for name in (template.get("body_sections") or [])],
            today=shanghai_today_ymd(),
        )
        if not merge.ok:
            raise KnowledgeWriteError(
                f"Domain increment cannot be merged without loss into {rel}: {'；'.join(merge.problems)}"
            )
        if not merge.has_additions:
            return existing, None
        if not preserves_existing(existing, merge.merged):
            # The merge is additive by construction. A result that dropped a line of the
            # page is a defect, and it never reaches the file.
            raise KnowledgeWriteError(f"Domain merge would not preserve the existing page: {rel}")
        return merge.merged, {
            "incremental": True,
            "existing_lines": len(existing.splitlines()),
            "added_lines": merge.added,
            "duplicates_removed": merge.duplicates,
            "placeholders_replaced": list(merge.placeholders),
            "existing_preserved": True,
        }
