"""Error and receipt types shared by the knowledge sink's index and write mixins.

The classes stay importable from :mod:`ai_flywheel.adapters.knowledge`, which
re-exports them; keeping them in one small module means the index mixin and the
write mixin share one identity for each type without importing one another.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ai_flywheel.plugins.wiki_schema.validator import WikiGateResult

# One mapping from a document's frontmatter ``status`` to the freshness-ledger state it folds
# into. A non-None value means the page is out of the default search surface and its ledger row
# takes that terminal state (``archived`` or ``superseded``); ``None`` means the status is kept
# out of the search surface without touching the ledger (``snapshot`` / ``process_data``).
# The index surface (``EXCLUDED_STATUSES``), the ledger sync and the write path's initial state
# all derive from this one table so the vocabulary cannot fork again.
TERMINAL_STATUS_LEDGER: dict[str, str | None] = {
    "archived": "archived",
    "superseded": "superseded",
    "retired": "archived",
    "deprecated": "archived",
    "placeholder": "archived",
    "snapshot": None,
    "process_data": None,
}


class KnowledgeWriteError(ValueError):
    """Raised when a knowledge write violates allowed prefixes, path traversal, or read-back checks."""


class _PageChangedUnderMerge(Exception):
    """The page on disk is no longer the page a merge was computed on.

    Internal to the write path: caught by the merge loop, which merges again on the page
    that is there now. Nothing has been written when it is raised.
    """


@dataclass
class DeferredWriteRollback:
    """Captured preimage state for one document write whose D2 postflight is deferred to batch end."""

    rel: str
    target: Path
    preimage_bytes: bytes | None
    index_target: Path | None
    index_preimage: bytes | None
    wiki_index_target: Path | None
    wiki_index_preimage: bytes | None
    postflight_paths: list[str]
    gate_result: WikiGateResult
    registration_receipt: dict[str, Any] | None
    wiki_index_receipt: dict[str, Any] | None
