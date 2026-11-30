"""Atomic registration of non-project formal pages in the mounted Wiki's root index.

Schema-governed Wikis keep project pages under project-level indexes (handled by
``practice_index.py``) and non-project formal pages (e.g. ``synthesis`` / ``incident``)
under the Wiki's root classified index (a ``core_files`` document declaring
``type: index``).  D2 postflight blocks writes that enter ``index`` statistics without a
corresponding path-qualified WikiLink in the index body (``INDEX_BODY_ENTRY_MISSING``).

Everything is driven by ``.wiki-schema.md``: the root index file, the formal non-project
partitions, their indexable statuses, and their section labels are all read from the
contract — nothing is hardcoded to one Wiki layout.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import yaml

from ai_flywheel.adapters.wiki.schema import (
    FORBIDDEN_PATH_SEGMENTS,
    normalize_relative_path,
    split_frontmatter,
)

WIKI_INDEX_TYPE = "index"
WIKI_INDEX_SIDE_EFFECT_KIND = "wiki_index_entry"

_WIKILINK_RE = re.compile(r"\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|[^\]]*)?\]\]")
_HEADING_H2_RE = re.compile(r"^##\s+(.+?)\s*$")
_LIST_ITEM_RE = re.compile(r"^\s*-\s+\[\[")


class WikiIndexError(ValueError):
    """Raised when a formal page cannot be registered in the Wiki's root index."""


@dataclass(frozen=True)
class WikiIndexRegistration:
    target_relative_path: str
    status: str
    entry_markdown: str
    new_content: str
    preimage_sha256: str
    page_relative_path: str
    partition_id: str

    def side_effect(self) -> dict[str, str]:
        return {
            "kind": WIKI_INDEX_SIDE_EFFECT_KIND,
            "target_path": self.target_relative_path,
            "action": "append_entry",
            "status": self.status,
            "entry_preview": self.entry_markdown,
        }

    def receipt(self) -> dict[str, str]:
        return {
            "target_path": self.target_relative_path,
            "status": self.status,
            "entry_markdown": self.entry_markdown,
            "partition_id": self.partition_id,
            "preimage_sha256": self.preimage_sha256,
            "postimage_sha256": _sha256_text(self.new_content),
        }


def _sha256_text(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _link_key(target: str) -> str:
    text = unquote(target.strip().replace("\\", "/")).split("#", 1)[0]
    if text.casefold().endswith(".md"):
        text = text[:-3]
    return text.casefold()


def _index_contains_path_link(body: str, target_without_md: str) -> bool:
    """Whether ``body`` already has a path-qualified WikiLink pointing to ``target_without_md``."""
    expected = _link_key(target_without_md)
    for match in _WIKILINK_RE.finditer(body):
        if _link_key(match.group(1)) == expected:
            return True
    return False


def _project_partition_ids(schema: dict[str, Any], formal_ids: list[str]) -> set[str]:
    partition_contract = schema.get("partition_contract") or {}
    families = partition_contract.get("families") if isinstance(partition_contract, dict) else None
    project_ids = {
        str(item).strip()
        for item in ((families or {}).get("project") or [])
        if isinstance(item, str) and str(item).strip()
    }
    if project_ids:
        return project_ids
    content = schema.get("content_contract") or {}
    partitions = content.get("partitions") or {}
    page_types = content.get("page_types") or {}
    inferred: set[str] = set()
    for pid in formal_ids:
        allowed = (partitions.get(pid) or {}).get("allowed_page_types") or []
        if any(
            "project_id" in ((page_types.get(str(pt)) or {}).get("required_fields") or [])
            for pt in allowed
        ):
            inferred.add(pid)
    return inferred


def _discover_root_index_file(root: Path, schema: dict[str, Any]) -> tuple[str, Path, str] | None:
    """Find the Wiki's root ``type: index`` file from ``core_contract.core_files``.

    Returns ``(relative_path, absolute_path, file_text)`` or ``None`` when the mounted
    Wiki has no root index file on disk.
    """
    core_files = (schema.get("core_contract") or {}).get("core_files") or []
    root_resolved = root.resolve()
    for raw in core_files:
        rel = normalize_relative_path(str(raw or ""))
        if not rel or not rel.lower().endswith(".md"):
            continue
        candidate = (root / rel).resolve()
        if not candidate.is_relative_to(root_resolved) or not candidate.is_file():
            continue
        try:
            text = candidate.read_text(encoding="utf-8")
        except OSError:
            continue
        fm_text, _body = split_frontmatter(text)
        if fm_text is None:
            continue
        try:
            fm = yaml.safe_load(fm_text)
        except yaml.YAMLError:
            continue
        if isinstance(fm, dict) and str(fm.get("type") or "").strip().lower() == WIKI_INDEX_TYPE:
            return rel, candidate, text
    return None


def _insert_entry_into_index_body(
    body: str,
    entry: str,
    *,
    parent_prefix: str,
    partition_root: str,
    partition_label: str,
    index_rel: str,
    partition_id: str,
) -> str:
    """Insert ``entry`` into the matching partition section of the root index body.

    Placement priority:
    1. Immediately after the last existing list item sharing the same parent directory
       (keeps sibling subdirectory pages such as incident cards grouped together).
    2. Immediately after the last existing list item under the ``## <partition_label>``
       section (or inside the section sharing ``partition_root`` links).
    3. Immediately after the section heading/blockquote when that section has no list
       items yet.

    Raises :class:`WikiIndexError` if no matching section exists.
    """
    normalized_body = body.replace("\r\n", "\n")
    lines = normalized_body.splitlines()
    parent_marker = f"[[{parent_prefix.rstrip('/')}/".casefold()
    root_marker = f"[[{partition_root.rstrip('/')}/".casefold()

    # 1. Group alongside existing links in the exact same subdirectory when present.
    if parent_prefix.rstrip("/").casefold() != partition_root.rstrip("/").casefold():
        same_parent_indices = [
            idx
            for idx, line in enumerate(lines)
            if _LIST_ITEM_RE.match(line) and parent_marker in line.casefold()
        ]
        if same_parent_indices:
            insert_at = same_parent_indices[-1] + 1
            lines.insert(insert_at, entry)
            return "\n".join(lines) + ("\n" if normalized_body.endswith("\n") else "")

    # 2. Locate the partition's H2 section by contract label or existing partition links.
    sections: list[tuple[int, int, str]] = []
    h2_starts = [
        (idx, match.group(1).strip())
        for idx, line in enumerate(lines)
        if (match := _HEADING_H2_RE.match(line)) is not None
    ]
    for pos, (start, heading) in enumerate(h2_starts):
        end = h2_starts[pos + 1][0] if pos + 1 < len(h2_starts) else len(lines)
        sections.append((start, end, heading))

    target_section: tuple[int, int, str] | None = None
    label_cf = partition_label.strip().casefold()
    if label_cf:
        for sec in sections:
            heading_cf = sec[2].casefold()
            if heading_cf == label_cf or heading_cf.startswith(label_cf):
                target_section = sec
                break
    if target_section is None:
        for sec in sections:
            start, end, _ = sec
            if any(root_marker in lines[i].casefold() for i in range(start + 1, end)):
                target_section = sec
                break
    if target_section is None:
        raise WikiIndexError(
            f"wiki root index '{index_rel}' has no section for partition '{partition_id}' "
            f"(label='{partition_label}')"
        )

    sec_start, sec_end, _ = target_section
    # Find the last list item in this section (preferring ones matching partition_root).
    list_indices = [
        idx
        for idx in range(sec_start + 1, sec_end)
        if _LIST_ITEM_RE.match(lines[idx]) and root_marker in lines[idx].casefold()
    ]
    if not list_indices:
        list_indices = [
            idx
            for idx in range(sec_start + 1, sec_end)
            if _LIST_ITEM_RE.match(lines[idx])
        ]
    if list_indices:
        insert_at = list_indices[-1] + 1
        lines.insert(insert_at, entry)
    else:
        # Empty section: insert after heading + optional leading blank/blockquote lines.
        insert_at = sec_start + 1
        while insert_at < sec_end and (
            not lines[insert_at].strip() or lines[insert_at].lstrip().startswith(">")
        ):
            insert_at += 1
        if insert_at > sec_start + 1 and lines[insert_at - 1].strip():
            lines.insert(insert_at, "")
            insert_at += 1
        lines.insert(insert_at, entry)
    return "\n".join(lines) + ("\n" if normalized_body.endswith("\n") else "")


def plan_wiki_index_registration(
    root: Path,
    schema: dict[str, Any],
    relative_path: str,
    content: str,
) -> WikiIndexRegistration | None:
    """Return the root-index mutation a non-project formal page write needs, or ``None``.

    Returns ``None`` when:
    - the document is not an indexable active page of a non-project ``formal_active`` partition, or
    - the mounted Wiki has no root ``type: index`` file on disk.
    """
    rel = normalize_relative_path(relative_path)
    if not rel or not rel.lower().endswith(".md"):
        return None
    segments = rel.split("/")
    if any(seg in FORBIDDEN_PATH_SEGMENTS or seg.startswith("archive-") for seg in segments):
        return None

    fm_text, _body = split_frontmatter(content)
    if fm_text is None:
        return None
    try:
        frontmatter = yaml.safe_load(fm_text)
    except yaml.YAMLError:
        return None
    if not isinstance(frontmatter, dict):
        return None

    page_type = str(frontmatter.get("type") or "").strip()
    if not page_type:
        return None
    status = str(frontmatter.get("status") or "").strip().lower() or "active"

    content_contract = schema.get("content_contract") or {}
    partition_contract = schema.get("partition_contract") or {}
    formal_profile = (content_contract.get("scope_profiles") or {}).get("formal_active") or {}
    formal_ids = [str(pid).strip() for pid in (formal_profile.get("partition_ids") or []) if str(pid).strip()]
    if not formal_ids:
        return None
    project_ids = _project_partition_ids(schema, formal_ids)

    type_cfg = (content_contract.get("page_types") or {}).get(page_type)
    if not isinstance(type_cfg, dict):
        return None
    partition_id = str(type_cfg.get("partition") or "").strip()
    if not partition_id or partition_id not in formal_ids or partition_id in project_ids:
        return None

    indexable_statuses = {
        str(val).strip().lower()
        for val in (type_cfg.get("indexable_status") or [])
        if isinstance(val, str) and str(val).strip()
    }
    if not indexable_statuses or status not in indexable_statuses:
        return None

    partition_meta = (partition_contract.get("partitions") or {}).get(partition_id) or {}
    partition_root = normalize_relative_path(str(partition_meta.get("root") or ""))
    if not partition_root or not rel.lower().startswith(partition_root.lower() + "/"):
        return None

    discovered = _discover_root_index_file(root, schema)
    if discovered is None:
        return None
    index_rel, _index_path, index_text = discovered
    preimage_sha = _sha256_text(index_text)

    index_fm, index_body = split_frontmatter(index_text)
    if index_fm is None:
        raise WikiIndexError(f"wiki root index has no frontmatter: {index_rel}")

    target_without_md = rel[:-3]
    if _index_contains_path_link(index_body, target_without_md):
        return WikiIndexRegistration(
            target_relative_path=index_rel,
            status="already_present",
            entry_markdown="",
            new_content=index_text,
            preimage_sha256=preimage_sha,
            page_relative_path=rel,
            partition_id=partition_id,
        )

    stem = Path(target_without_md).name
    entry = f"- [[{target_without_md}|{stem}]]"
    content_part_meta = (content_contract.get("partitions") or {}).get(partition_id) or {}
    partition_label = str(content_part_meta.get("label") or "").strip()
    parent_prefix = rel.rsplit("/", 1)[0]

    new_body = _insert_entry_into_index_body(
        index_body,
        entry,
        parent_prefix=parent_prefix,
        partition_root=partition_root,
        partition_label=partition_label,
        index_rel=index_rel,
        partition_id=partition_id,
    )
    normalized_fm = index_fm.replace("\r\n", "\n").rstrip()
    normalized_body = new_body.lstrip("\n")
    new_content = "---\n" + normalized_fm + "\n---\n\n" + normalized_body
    if new_content == index_text:
        raise WikiIndexError(f"wiki root index registration produced no change: {index_rel}")

    return WikiIndexRegistration(
        target_relative_path=index_rel,
        status="update",
        entry_markdown=entry,
        new_content=new_content,
        preimage_sha256=preimage_sha,
        page_relative_path=rel,
        partition_id=partition_id,
    )


def approved_wiki_index_registration_matches(
    registration: WikiIndexRegistration,
    approved_side_effects: list[dict[str, object]] | None,
) -> bool:
    if registration.status != "update":
        return True
    for effect in approved_side_effects or []:
        if not isinstance(effect, dict):
            continue
        if (
            effect.get("kind") == WIKI_INDEX_SIDE_EFFECT_KIND
            and effect.get("target_path") == registration.target_relative_path
            and effect.get("action") == "append_entry"
            and effect.get("status") == "update"
            and effect.get("entry_preview") == registration.entry_markdown
        ):
            return True
    return False
