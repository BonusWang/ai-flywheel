"""The knowledge sink's index and read surface, split from the write path.

With a mounted Wiki schema, only ``formal_active`` partitions are indexed and
the schema's exclusion rules apply; without one the whole root is walked
leniently. The write path lives in :mod:`ai_flywheel.adapters.knowledge_write`;
both mixins compose into :class:`ai_flywheel.adapters.knowledge.KnowledgeSinkAdapter`.
"""
from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import yaml

from ai_flywheel.adapters.knowledge_types import KnowledgeWriteError
from ai_flywheel.adapters.wiki import (
    FORBIDDEN_PATH_SEGMENTS,
    SCHEMA_FILE_NAME,
    WikiGateError,
    split_frontmatter,
)
from ai_flywheel.core.time_utils import compute_valid_until, shanghai_today_ymd
from ai_flywheel.storage.db import build_knowledge_search_text
from ai_flywheel.storage.fs_store import file_sha256

# D4/Batch-2 (2026-11-23): default search surface = formal_active partitions
# minus the derived `queries` partition, matching the audit's P-2 spec.
FTS_PARTITION_IDS = {"entities", "topics", "sources", "comparisons", "synthesis", "projects"}
EXCLUDED_STATUSES = {"archived", "deprecated", "retired", "snapshot", "placeholder", "process_data"}


class KnowledgeIndexMixin:
    """Schema-aware indexing, listing, reading, and FTS synchronization."""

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
        sensitivity = str(fm.get("sensitivity") or "").strip().lower()
        if sensitivity == "private_sensitive":
            return None
        if str(fm.get("contains_credentials")).strip().lower() in {"1", "true", "yes", "on"}:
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
            try:
                text = md.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                skipped += 1
                continue
            if schema is not None:
                parsed = self._parse_page(text)
                if parsed is None:
                    skipped += 1
                    continue
            else:
                parsed = self._parse_page_lenient(text)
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
            docs.append(
                {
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
            )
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

    def sync_fts_index(self) -> int:
        docs, _skipped = self._search_documents()
        existing_map = self.db.get_knowledge_freshness_map()

        def _should_index_in_fts(doc: dict[str, Any]) -> bool:
            doc_status = str(doc.get("status") or "").strip().lower()
            if doc_status in {"archived", "superseded"}:
                return False
            prev = existing_map.get(doc["doc_path"])
            if prev and prev.get("freshness_state") in {"archived", "superseded"}:
                last_v = str(doc.get("last_verified") or "").strip()
                if not (last_v and last_v > str(prev.get("last_verified_at") or "")):
                    return False
            return True

        fts_docs = [d for d in docs if _should_index_in_fts(d)]
        count = self.db.rebuild_knowledge_fts(fts_docs)
        synced_paths: set[str] = set()

        def _sync_freshness_entry(
            rel: str, doc_status: str, tier: str, last_v: str, valid_u: str
        ) -> None:
            synced_paths.add(rel)
            prev = existing_map.get(rel)
            if doc_status in {"archived", "superseded"}:
                if not (tier or last_v or valid_u or prev):
                    return
                if not prev or prev.get("freshness_state") != doc_status:
                    effective_tier = tier or (prev.get("freshness_tier") if prev else "") or "evolving"
                    if effective_tier not in {"volatile", "evolving", "evergreen"}:
                        effective_tier = "evolving"
                    effective_v = last_v or (prev.get("last_verified_at") if prev else "") or shanghai_today_ymd()
                    effective_u = (
                        valid_u
                        or (prev.get("valid_until") if prev else "")
                        or compute_valid_until(effective_tier, effective_v)
                    )
                    self.db.upsert_knowledge_freshness(
                        rel,
                        freshness_tier=effective_tier,
                        last_verified_at=effective_v,
                        valid_until=effective_u,
                        freshness_state=doc_status,
                    )
                return

            if not (tier or last_v or valid_u):
                return

            if prev and prev.get("freshness_state") in {"archived", "superseded"}:
                if not (last_v and last_v > str(prev.get("last_verified_at") or "")):
                    return

            if prev and prev.get("last_verified_at") and last_v and str(prev["last_verified_at"]) >= last_v:
                return

            effective_tier = tier if tier in {"volatile", "evolving", "evergreen"} else "evolving"
            effective_v = last_v or shanghai_today_ymd()
            effective_u = valid_u or compute_valid_until(effective_tier, effective_v)
            self.db.upsert_knowledge_freshness(
                rel,
                freshness_tier=effective_tier,
                last_verified_at=effective_v,
                valid_until=effective_u,
                freshness_state="fresh",
            )

        for doc in docs:
            _sync_freshness_entry(
                doc["doc_path"],
                str(doc.get("status") or "").strip().lower(),
                doc.get("freshness_tier") or "",
                doc.get("last_verified") or "",
                doc.get("valid_until") or "",
            )

        # In schema-governed Wikis, `_search_documents` excludes `status: archived`
        # from `knowledge_fts`; still inspect those skipped files leniently so
        # `knowledge_card_metrics` retires them cleanly without indexing them.
        for md, rel in self._iter_candidate_files():
            if rel in synced_paths:
                continue
            try:
                text = md.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            fm = self._parse_page_lenient(text).get("frontmatter") or {}
            doc_status = str(fm.get("status") or "").strip().lower()
            if doc_status not in {"archived", "superseded"}:
                continue
            _sync_freshness_entry(
                rel,
                doc_status,
                str(fm.get("freshness_tier") or "").strip(),
                str(fm.get("last_verified") or "").strip(),
                str(fm.get("valid_until") or "").strip(),
            )
        return count
