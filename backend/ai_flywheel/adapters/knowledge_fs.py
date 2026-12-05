"""Page file primitives for the knowledge sink write path.

One lock per target page, a single-read page snapshot with its digest, an
atomic UTF-8/LF replace, and an exact read-back. Kept apart from
:mod:`ai_flywheel.adapters.knowledge_write` so the transaction logic and the
file mechanics can be read separately.
"""
from __future__ import annotations

import hashlib
import os
import tempfile
import threading
from pathlib import Path
from typing import Any

# One lock per target page, for the threads of this process. Keyed by the page's resolved path.
_PAGE_LOCKS: dict[str, Any] = {}
_PAGE_LOCKS_GUARD = threading.Lock()


def _page_write_lock(target: Path) -> Any:
    """The lock of one target page, shared by every thread of this process.

    A merge reads a page, computes, and replaces it. Two merges of the same page running
    at once would both read the first page and the later one would overwrite the other's
    result, so they take turns.
    """
    key = os.path.normcase(str(target))
    with _PAGE_LOCKS_GUARD:
        return _PAGE_LOCKS.setdefault(key, threading.RLock())


def _read_page_base(target: Path) -> tuple[str, str] | None:
    """The page as it is on disk — its text, and the SHA-256 of the bytes read — from one read.

    ``None`` when there is no page. The text is read exactly as the Wiki gate reads a
    domain page (UTF-8, undecodable bytes replaced, line ends normalised). The digest is
    taken over the same bytes, so it names the page the text came from and no other:
    read in two steps, an edit landing between them would give a digest that does not
    belong to the text, and a merge computed on the text would then pass as current.
    """
    try:
        raw = target.read_bytes() if target.is_file() else None
    except OSError:
        return None
    if raw is None:
        return None
    text = raw.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
    return text, hashlib.sha256(raw).hexdigest()


def _on_disk_sha256(target: Path) -> str:
    """The SHA-256 of the page's bytes right now; ``ABSENT`` when there is no page."""
    if not target.exists():
        return "ABSENT"
    return hashlib.sha256(target.read_bytes()).hexdigest()


def _is_unchanged(preimage_bytes: bytes | None, content: str) -> bool:
    """True when an update would not change the document: identical bytes, or the same
    text modulo line endings (an LF-governed Wiki rewrites CRLF as LF)."""
    if preimage_bytes is None:
        return False
    if preimage_bytes == content.encode("utf-8"):
        return True
    try:
        previous = preimage_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return previous.replace("\r\n", "\n") == content


def _atomic_write_text(target: Path, content: str) -> None:
    """Write UTF-8/LF through a unique sibling temp file and atomically replace."""
    descriptor, temp_name = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=target.parent,
    )
    temp_path = Path(temp_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
        temp_path.replace(target)
    finally:
        temp_path.unlink(missing_ok=True)


def _read_text_exact(target: Path) -> str:
    with target.open("r", encoding="utf-8", newline="") as handle:
        return handle.read()
