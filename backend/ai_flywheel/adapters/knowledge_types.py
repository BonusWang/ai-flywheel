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
