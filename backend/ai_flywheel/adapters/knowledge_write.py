"""The knowledge sink's controlled write path, split from the index surface.

One document write is a compensating transaction: the privacy gate, the Wiki
schema gate, an optional practice-index / root-index side effect, an atomic
replace, a read-back comparison, and the D2 postflight with rollback. Batch
writes can defer the postflight to one combined check at the end
(``finalize_batch_postflight``), rolling every deferred write back on failure.

The read/index surface lives in :mod:`ai_flywheel.adapters.knowledge_index`;
both mixins compose into :class:`ai_flywheel.adapters.knowledge.KnowledgeSinkAdapter`.
"""
from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path
from typing import Any

from ai_flywheel.adapters.knowledge_fs import (
    _atomic_write_text,
    _is_unchanged,
    _on_disk_sha256,
    _page_write_lock,
    _read_page_base,
    _read_text_exact,
)
from ai_flywheel.adapters.knowledge_types import (
    TERMINAL_STATUS_LEDGER,
    DeferredWriteRollback,
    KnowledgeWriteError,
    _PageChangedUnderMerge,
)
from ai_flywheel.plugins.wiki_schema import (
    PracticeIndexError,
    PracticeIndexRegistration,
    UPDATE_NO_NEW_CONTENT,
    WikiGateError,
    WikiIndexError,
    WikiIndexRegistration,
    approved_registration_matches,
    approved_wiki_index_registration_matches,
    practice_index_write_lock,
)
from ai_flywheel.plugins.wiki_schema.validator import WikiGateResult
from ai_flywheel.core.privacy import is_sensitive_frontmatter, sanitize_and_check_secrets
from ai_flywheel.core.time_utils import compute_valid_until, shanghai_today_ymd
from ai_flywheel.storage.fs_store import file_sha256

# How many times a domain increment is merged when the page keeps changing under it. A page
# edited by a person, an editor that rewrites files, or another Flywheel process changes
# every now and then, not several times within one merge.
MERGE_ATTEMPTS = 3


class KnowledgeWriteMixin:
    """Controlled writes, domain-increment merges, and batch postflight rollback."""

    # ---------------- write path ----------------

    def write_document_verified(
        self,
        relative_path: str,
        content: str,
        action: str = "create",
        *,
        sync_fts: bool = True,
        sync_practice_index: bool = False,
        approved_side_effects: list[dict[str, object]] | None = None,
        merge_increment: bool = False,
        defer_postflight: list[DeferredWriteRollback] | None = None,
    ) -> dict[str, Any]:
        """Controlled atomic write with privacy/secrets gate, pre-write schema gate, and post-write verification.

        ``sync_fts=False`` skips the search-index rebuild: a batch that writes several
        documents rebuilds the index once at the end instead of once per document.

        ``sync_practice_index`` is enabled by P04 for schema-governed project practice
        cards. The card and its project notes-index entry are committed as one
        compensating transaction, with both paths included in postflight.

        ``merge_increment`` is for a project-domain page: ``content`` is then only what
        the session verified, and it is merged into the page as it is on disk at this
        moment, never written over it. The merged page goes through the same gates as
        any other document. An increment the page already holds writes nothing and
        returns a receipt marked ``UPDATE_NO_NEW_CONTENT``.

        The merge reads, computes and replaces under one lock per target page, and it
        replaces only the page it read: when the page on disk turns out to have changed
        in between — a person's edit, an editor that rewrites files, another process —
        nothing is written, and the increment is merged again into the page that is
        there now, gates included. A page that keeps changing is left as it is and the
        write fails; it is never overwritten with a merge of an older page.
        """
        target = self._safe_resolve(relative_path)
        rel = relative_path.replace("\\", "/").lstrip("/")
        if merge_increment:
            with _page_write_lock(target):
                return self._write_domain_increment(
                    target=target,
                    rel=rel,
                    increment=content,
                    action=action,
                    sync_fts=sync_fts,
                    sync_practice_index=sync_practice_index,
                    approved_side_effects=approved_side_effects,
                    defer_postflight=defer_postflight,
                )
        return self._commit_document(
            target=target,
            rel=rel,
            content=self._prepare_document(rel, content),
            action=action,
            sync_fts=sync_fts,
            sync_practice_index=sync_practice_index,
            approved_side_effects=approved_side_effects,
            defer_postflight=defer_postflight,
        )

    @staticmethod
    def _prepare_document(rel: str, content: str) -> str:
        """The document as it is written: private spans redacted, no credential, LF line ends."""
        # v3 write-time privacy & secret leak gate (<private> redaction + refuseSecrets)
        content = sanitize_and_check_secrets(content, context=f"knowledge_doc:{rel}")
        # LF-only documents: a Windows write must never introduce CRLF into an
        # LF-governed Wiki, so the line endings are normalised before the gate sees it.
        return content.replace("\r\n", "\n")

    def _write_domain_increment(
        self,
        *,
        target: Path,
        rel: str,
        increment: str,
        action: str,
        sync_fts: bool,
        sync_practice_index: bool,
        approved_side_effects: list[dict[str, object]] | None,
        defer_postflight: list[DeferredWriteRollback] | None = None,
    ) -> dict[str, Any]:
        """Merge ``increment`` into the page at ``target`` and replace the page. The page lock is held.

        Each attempt reads the page once (text and digest together), merges on that text,
        and commits against that digest. A page that changed after the read is not written:
        the attempt starts over on the page that is there now.
        """
        for attempt in range(1, MERGE_ATTEMPTS + 1):
            base = _read_page_base(target)
            if base is None:
                raise KnowledgeWriteError(f"Domain update target is missing, nothing to merge into: {rel}")
            content, merge_receipt = self._merge_domain_increment(rel, increment, existing=base[0])
            if merge_receipt is None:
                return {
                    "relative_path": rel,
                    "action": "update",
                    "status": UPDATE_NO_NEW_CONTENT,
                    "skipped": True,
                    "written": False,
                    "reason": "增量内容均已存在于目标页，没有新增实质内容",
                }
            try:
                receipt = self._commit_document(
                    target=target,
                    rel=rel,
                    content=self._prepare_document(rel, content),
                    action=action,
                    sync_fts=sync_fts,
                    sync_practice_index=sync_practice_index,
                    approved_side_effects=approved_side_effects,
                    expected_preimage_sha256=base[1],
                    defer_postflight=defer_postflight,
                )
            except _PageChangedUnderMerge:
                continue
            if attempt > 1:
                merge_receipt = {**merge_receipt, "remerged": attempt - 1}
            receipt["merge"] = merge_receipt
            return receipt
        raise KnowledgeWriteError(
            f"Domain page kept changing under the merge, nothing was written and the page was "
            f"left as it is: {rel}"
        )

    def _commit_document(
        self,
        *,
        target: Path,
        rel: str,
        content: str,
        action: str,
        sync_fts: bool,
        sync_practice_index: bool,
        approved_side_effects: list[dict[str, object]] | None,
        expected_preimage_sha256: str | None = None,
        defer_postflight: list[DeferredWriteRollback] | None = None,
    ) -> dict[str, Any]:
        """Write a prepared document: any index side-effect transaction, then the document itself."""
        registration = (
            self._plan_practice_index_registration(rel, content)
            if sync_practice_index
            else None
        )
        wiki_index_registration = (
            self._plan_wiki_index_registration(rel, content)
            if sync_practice_index
            else None
        )
        self._require_approved_practice_index(registration, approved_side_effects)
        self._require_approved_wiki_index(wiki_index_registration, approved_side_effects)

        def _commit_with_wiki_index(locked_practice: PracticeIndexRegistration | None) -> dict[str, Any]:
            if wiki_index_registration is not None:
                wiki_index_target = self._safe_resolve_wiki_index(
                    wiki_index_registration.target_relative_path
                )
                with practice_index_write_lock(wiki_index_target):
                    # Re-read under the lock: sequential writes in the same batch or another
                    # process may have appended entries to the root index since P03.
                    refreshed = self._plan_wiki_index_registration(rel, content)
                    self._require_approved_wiki_index(refreshed, approved_side_effects)
                    return self._write_document_transaction(
                        target=target,
                        rel=rel,
                        content=content,
                        action=action,
                        sync_fts=sync_fts,
                        registration=locked_practice,
                        wiki_index_registration=refreshed,
                        expected_preimage_sha256=expected_preimage_sha256,
                        defer_postflight=defer_postflight,
                    )
            return self._write_document_transaction(
                target=target,
                rel=rel,
                content=content,
                action=action,
                sync_fts=sync_fts,
                registration=locked_practice,
                wiki_index_registration=None,
                expected_preimage_sha256=expected_preimage_sha256,
                defer_postflight=defer_postflight,
            )

        if registration is not None:
            index_target = self._safe_resolve(registration.target_relative_path)
            with practice_index_write_lock(index_target):
                # Re-read under the lock: another process may have changed the index
                # between the approved preview and this write.
                registration = self._plan_practice_index_registration(rel, content)
                self._require_approved_practice_index(registration, approved_side_effects)
                return _commit_with_wiki_index(registration)
        return _commit_with_wiki_index(None)

    def _write_document_transaction(
        self,
        *,
        target: Path,
        rel: str,
        content: str,
        action: str,
        sync_fts: bool,
        registration: PracticeIndexRegistration | None,
        wiki_index_registration: WikiIndexRegistration | None = None,
        expected_preimage_sha256: str | None = None,
        defer_postflight: list[DeferredWriteRollback] | None = None,
    ) -> dict[str, Any]:
        """Write one document and verify it. Raises `_PageChangedUnderMerge` before anything
        is written when ``expected_preimage_sha256`` is given and the page is no longer the
        page ``content`` was computed from."""
        gate_result = self.wiki_gate.validate_document(rel, content)
        if gate_result.applicable and not gate_result.ok:
            self.wiki_gate.write_artifact(
                gate_result,
                rel,
                {
                    "stage": "pre_write",
                    "practice_index": registration.side_effect() if registration else None,
                    "wiki_index": wiki_index_registration.side_effect() if wiki_index_registration else None,
                },
            )
            raise WikiGateError(_format_gate_failure(rel, gate_result))

        preimage_bytes = target.read_bytes() if target.exists() else None
        preimage_sha = (
            hashlib.sha256(preimage_bytes).hexdigest()
            if preimage_bytes is not None
            else "ABSENT"
        )
        if action == "update" and _is_unchanged(preimage_bytes, content):
            raise KnowledgeWriteError(f"Update action produced no content change on {rel}")
        if expected_preimage_sha256 is not None and preimage_sha != expected_preimage_sha256:
            # A merge of a page that is no longer on disk: written now, it would overwrite
            # whatever changed the page. Nothing has been written.
            raise _PageChangedUnderMerge(rel)

        # Differential postflight (opt-in): capture the contract's issue list before the
        # first byte is written, so the post-write hook can tell standing debt from the
        # damage this write did. No baseline → the hook keeps its strict whole-wiki verdict.
        # When `defer_postflight` is provided, the batch orchestrator captured the single
        # pre-batch baseline once before the loop.
        d2_baseline = ""
        if gate_result.applicable and defer_postflight is None:
            preflight = self.wiki_gate.run_preflight()
            if preflight.get("status") == "captured":
                d2_baseline = str(preflight.get("evidence") or "")
            elif preflight.get("status") == "error":
                gate_result.warn(
                    "D2 preflight baseline unavailable "
                    f"({preflight.get('reason')}); postflight keeps the strict whole-wiki verdict."
                )

        index_target: Path | None = None
        index_preimage: bytes | None = None
        index_written = False
        if registration is not None and registration.status == "update":
            index_target = self._safe_resolve(registration.target_relative_path)
            index_gate = self.wiki_gate.validate_document(
                registration.target_relative_path,
                registration.new_content,
            )
            if index_gate.applicable and not index_gate.ok:
                self.wiki_gate.write_artifact(
                    index_gate,
                    registration.target_relative_path,
                    {
                        "stage": "pre_write",
                        "practice_index": registration.side_effect(),
                        "card_relative_path": rel,
                    },
                )
                raise WikiGateError(
                    _format_gate_failure(registration.target_relative_path, index_gate)
                )
            index_preimage = index_target.read_bytes()
            try:
                _atomic_write_text(index_target, registration.new_content)
                index_written = True
            except OSError as exc:
                raise KnowledgeWriteError(
                    f"Practice index write failed for "
                    f"'{registration.target_relative_path}': {exc}"
                ) from exc

        wiki_index_target: Path | None = None
        wiki_index_preimage: bytes | None = None
        wiki_index_written = False
        if wiki_index_registration is not None and wiki_index_registration.status == "update":
            wiki_index_target = self._safe_resolve_wiki_index(
                wiki_index_registration.target_relative_path
            )
            wiki_index_preimage = wiki_index_target.read_bytes()
            try:
                _atomic_write_text(wiki_index_target, wiki_index_registration.new_content)
                wiki_index_written = True
            except OSError as exc:
                if index_written and index_target is not None:
                    self._rollback(index_target, index_preimage)
                raise KnowledgeWriteError(
                    f"Wiki index write failed for "
                    f"'{wiki_index_registration.target_relative_path}': {exc}"
                ) from exc

        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            if expected_preimage_sha256 is not None and _on_disk_sha256(target) != expected_preimage_sha256:
                # Read once more right before the replace: the index write above took time.
                # The index goes back to what it was along with this document's not being written.
                raise _PageChangedUnderMerge(rel)
            _atomic_write_text(target, content)
        except Exception:
            if wiki_index_written and wiki_index_target is not None:
                self._rollback(wiki_index_target, wiki_index_preimage)
            if index_written and index_target is not None:
                self._rollback(index_target, index_preimage)
            raise

        readback = _read_text_exact(target)
        postimage_sha = file_sha256(target)
        if readback != content:
            rollback = self._rollback(target, preimage_bytes)
            if wiki_index_written and wiki_index_target is not None:
                rollback["wiki_index"] = self._rollback(wiki_index_target, wiki_index_preimage)
            if index_written and index_target is not None:
                rollback["practice_index"] = self._rollback(index_target, index_preimage)
            raise KnowledgeWriteError(f"Read-back content mismatch on {rel}: {rollback}")
        if (
            index_target is not None
            and registration is not None
            and _read_text_exact(index_target) != registration.new_content
        ):
            self._rollback(target, preimage_bytes)
            if wiki_index_written and wiki_index_target is not None:
                self._rollback(wiki_index_target, wiki_index_preimage)
            self._rollback(index_target, index_preimage)
            raise KnowledgeWriteError(
                f"Read-back mismatch on practice index "
                f"'{registration.target_relative_path}'"
            )
        if (
            wiki_index_target is not None
            and wiki_index_registration is not None
            and _read_text_exact(wiki_index_target) != wiki_index_registration.new_content
        ):
            self._rollback(target, preimage_bytes)
            self._rollback(wiki_index_target, wiki_index_preimage)
            if index_written and index_target is not None:
                self._rollback(index_target, index_preimage)
            raise KnowledgeWriteError(
                f"Read-back mismatch on wiki index "
                f"'{wiki_index_registration.target_relative_path}'"
            )

        postflight_paths = [rel]
        if registration is not None:
            postflight_paths.append(registration.target_relative_path)
        if wiki_index_registration is not None and wiki_index_registration.status == "update":
            postflight_paths.append(wiki_index_registration.target_relative_path)
        rollback_info: dict[str, Any] | None = None
        if gate_result.applicable:
            try:
                self.wiki_gate.run_topic_lint(gate_result, rel)
                if gate_result.ok and defer_postflight is None:
                    if d2_baseline:
                        self.wiki_gate.run_postflight(gate_result, postflight_paths, baseline=d2_baseline)
                    else:
                        self.wiki_gate.run_postflight(gate_result, postflight_paths)
            except Exception as exc:
                gate_result.error(
                    "D2_FAILED",
                    f"post-write verification raised {type(exc).__name__}: {exc}",
                )
            if not gate_result.ok:
                rollback_info = self._rollback(target, preimage_bytes)
                if wiki_index_written and wiki_index_target is not None:
                    rollback_info["wiki_index"] = self._rollback(
                        wiki_index_target,
                        wiki_index_preimage,
                    )
                if index_written and index_target is not None:
                    rollback_info["practice_index"] = self._rollback(
                        index_target,
                        index_preimage,
                    )
                try:
                    rollback_info["resync"] = self.wiki_gate.resync_after_rollback(
                        postflight_paths
                    )
                except Exception as exc:
                    rollback_info["resync"] = {
                        "status": "error",
                        "error": f"{type(exc).__name__}: {exc}",
                    }
                if sync_fts:
                    try:
                        self.sync_fts_index()
                    except Exception as exc:
                        rollback_info["fts_resync"] = {
                            "status": "error",
                            "error": f"{type(exc).__name__}: {exc}",
                        }
                self.wiki_gate.write_artifact(
                    gate_result,
                    rel,
                    {
                        "stage": "post_write",
                        "rollback": rollback_info,
                        "practice_index": registration.receipt() if registration else None,
                        "wiki_index": wiki_index_registration.receipt() if wiki_index_registration else None,
                    },
                )
                raise WikiGateError(_format_gate_failure(rel, gate_result, rollback_info))
            if defer_postflight is not None:
                defer_postflight.append(
                    DeferredWriteRollback(
                        rel=rel,
                        target=target,
                        preimage_bytes=preimage_bytes,
                        index_target=index_target if index_written else None,
                        index_preimage=index_preimage if index_written else None,
                        wiki_index_target=wiki_index_target if wiki_index_written else None,
                        wiki_index_preimage=wiki_index_preimage if wiki_index_written else None,
                        postflight_paths=list(postflight_paths),
                        gate_result=gate_result,
                        registration_receipt=registration.receipt() if registration else None,
                        wiki_index_receipt=(
                            wiki_index_registration.receipt() if wiki_index_registration else None
                        ),
                    )
                )
            else:
                self.wiki_gate.write_artifact(
                    gate_result,
                    rel,
                    {
                        "stage": "post_write",
                        "practice_index": registration.receipt() if registration else None,
                        "wiki_index": wiki_index_registration.receipt() if wiki_index_registration else None,
                    },
                )

        if sync_fts:
            self.sync_fts_index()
        fm_parsed = self._parse_page_lenient(content).get("frontmatter") or {}
        tier = str(fm_parsed.get("freshness_tier") or "evolving").strip().lower()
        if tier not in {"volatile", "evolving", "evergreen"}:
            tier = "evolving"
        last_verified = str(fm_parsed.get("last_verified") or shanghai_today_ymd()).strip()
        valid_until = str(
            fm_parsed.get("valid_until")
            or compute_valid_until(tier, last_verified)
        ).strip()
        doc_status = str(fm_parsed.get("status") or "").strip().lower()
        initial_state = TERMINAL_STATUS_LEDGER.get(doc_status) or "fresh"
        if not is_sensitive_frontmatter(fm_parsed):
            self.db.upsert_knowledge_freshness(
                rel,
                freshness_tier=tier,
                last_verified_at=last_verified,
                valid_until=valid_until,
                freshness_state=initial_state,
            )
        else:
            # A private credential page holds no ledger row: a new one registers none, and an
            # existing page just updated into one loses the row it had. The delete happens with
            # the write, whether or not the FTS sync runs here; a later rollback restores file
            # bytes only and does not bring the row back.
            self.db.delete_knowledge_card_metrics([rel])
        return {
            "relative_path": rel,
            "absolute_path": str(target),
            "preimage_sha256": preimage_sha,
            "postimage_sha256": postimage_sha,
            "freshness_tier": tier,
            "valid_until": valid_until,
            "verified": True,
            "wiki_gate": gate_result.to_dict() if gate_result.applicable else None,
            "practice_index": registration.receipt() if registration else None,
            "wiki_index": wiki_index_registration.receipt() if wiki_index_registration else None,
        }

    def rollback_deferred_writes(
        self,
        deferred: list[DeferredWriteRollback],
        *,
        sync_fts: bool = False,
    ) -> dict[str, Any]:
        """Roll back all deferred batch writes and their index updates in reverse order.

        A new file that gets deleted here also loses its freshness-ledger row; the row the write
        had registered would otherwise describe a file that no longer exists.
        """
        if not deferred:
            return {"entries": [], "resync": None}
        all_paths = list(dict.fromkeys(p for entry in deferred for p in entry.postflight_paths))
        entries_info: list[dict[str, Any]] = []
        for entry in reversed(deferred):
            rec: dict[str, Any] = {
                "relative_path": entry.rel,
                "document": self._rollback(entry.target, entry.preimage_bytes),
            }
            if entry.preimage_bytes is None:
                rec["freshness_ledger"] = self._clear_ledger_row_after_rollback(entry.rel, rec["document"])
            if entry.wiki_index_target is not None:
                rec["wiki_index"] = self._rollback(entry.wiki_index_target, entry.wiki_index_preimage)
            if entry.index_target is not None:
                rec["practice_index"] = self._rollback(entry.index_target, entry.index_preimage)
            entries_info.append(rec)
        resync_info: dict[str, Any]
        try:
            resync_info = self.wiki_gate.resync_after_rollback(all_paths)
        except Exception as exc:
            resync_info = {"status": "error", "error": f"{type(exc).__name__}: {exc}"}
        result: dict[str, Any] = {"entries": entries_info, "resync": resync_info}
        if sync_fts:
            try:
                self.sync_fts_index()
            except Exception as exc:
                result["fts_resync"] = {"status": "error", "error": f"{type(exc).__name__}: {exc}"}
        return result

    def finalize_batch_postflight(
        self,
        deferred: list[DeferredWriteRollback],
        *,
        baseline: str = "",
        sync_fts: bool = False,
    ) -> dict[str, Any]:
        """Run one combined D2 postflight over all deferred batch writes; roll back all on failure."""
        if not deferred:
            return {"ok": True, "paths": [], "wiki_gate": None}
        all_paths = list(dict.fromkeys(p for entry in deferred for p in entry.postflight_paths))
        batch_gate = WikiGateResult(
            applicable=True,
            schema_version=deferred[0].gate_result.schema_version,
        )
        try:
            if baseline:
                self.wiki_gate.run_postflight(batch_gate, all_paths, baseline=baseline)
            else:
                self.wiki_gate.run_postflight(batch_gate, all_paths)
        except Exception as exc:
            batch_gate.error(
                "D2_FAILED",
                f"batch post-write verification raised {type(exc).__name__}: {exc}",
            )
        if not batch_gate.ok:
            rollback_info = self.rollback_deferred_writes(deferred, sync_fts=sync_fts)
            self.wiki_gate.write_artifact(
                batch_gate,
                all_paths[0],
                {
                    "stage": "batch_post_write",
                    "batch_paths": all_paths,
                    "rollback": rollback_info,
                },
            )
            raise WikiGateError(_format_gate_failure(", ".join(all_paths), batch_gate, rollback_info))
        for entry in deferred:
            entry.gate_result.postflight = batch_gate.postflight
            for warn in batch_gate.warnings:
                if warn not in entry.gate_result.warnings:
                    entry.gate_result.warnings.append(warn)
            for chk in batch_gate.checks:
                if chk not in entry.gate_result.checks:
                    entry.gate_result.checks.append(chk)
            self.wiki_gate.write_artifact(
                entry.gate_result,
                entry.rel,
                {
                    "stage": "post_write",
                    "batch_postflight": True,
                    "batch_paths": all_paths,
                    "practice_index": entry.registration_receipt,
                    "wiki_index": entry.wiki_index_receipt,
                },
            )
        return {
            "ok": True,
            "paths": all_paths,
            "wiki_gate": batch_gate.to_dict(),
        }

    def _safe_resolve_wiki_index(self, relative_path: str) -> Path:
        """Resolve the Wiki's root index path inside the knowledge root.

        Root index files sit at the Wiki root (outside ``allowed_write_prefixes`` on
        purpose, so user-planned ``knowledge_doc`` writes never reach them directly).
        Only schema-declared root index side effects use this resolver.
        """
        norm = relative_path.replace("\\", "/").lstrip("/")
        target = (self.root / norm).resolve()
        root_resolved = self.root.resolve()
        if root_resolved not in target.parents or target == root_resolved:
            raise KnowledgeWriteError(f"Path traversal blocked: {relative_path}")
        return target

    def _plan_practice_index_registration(
        self,
        relative_path: str,
        content: str,
    ) -> PracticeIndexRegistration | None:
        try:
            return self.wiki_gate.plan_practice_index_registration(relative_path, content)
        except PracticeIndexError as exc:
            raise KnowledgeWriteError(str(exc)) from None

    def _plan_wiki_index_registration(
        self,
        relative_path: str,
        content: str,
    ) -> WikiIndexRegistration | None:
        try:
            return self.wiki_gate.plan_wiki_index_registration(relative_path, content)
        except WikiIndexError as exc:
            raise KnowledgeWriteError(str(exc)) from None

    @staticmethod
    def _require_approved_practice_index(
        registration: PracticeIndexRegistration | None,
        approved_side_effects: list[dict[str, object]] | None,
    ) -> None:
        if registration is not None and not approved_registration_matches(
            registration,
            approved_side_effects,
        ):
            raise KnowledgeWriteError(
                "Practice index registration is not in the approved write scope "
                f"for '{registration.target_relative_path}'. Re-plan and approve it."
            )

    @staticmethod
    def _require_approved_wiki_index(
        registration: WikiIndexRegistration | None,
        approved_side_effects: list[dict[str, object]] | None,
    ) -> None:
        if registration is not None and not approved_wiki_index_registration_matches(
            registration,
            approved_side_effects,
        ):
            raise KnowledgeWriteError(
                "Wiki index registration is not in the approved write scope "
                f"for '{registration.target_relative_path}'. Re-plan and approve it."
            )

    @staticmethod
    def _rollback(target: Path, preimage_bytes: bytes | None) -> dict[str, Any]:
        try:
            if preimage_bytes is None:
                target.unlink(missing_ok=True)
                state = "deleted_new_file"
            else:
                descriptor, temp_name = tempfile.mkstemp(
                    prefix=f".{target.name}.rollback.",
                    suffix=".tmp",
                    dir=target.parent,
                )
                temp_path = Path(temp_name)
                try:
                    with os.fdopen(descriptor, "wb") as handle:
                        handle.write(preimage_bytes)
                    temp_path.replace(target)
                finally:
                    temp_path.unlink(missing_ok=True)
                state = "restored_preimage"
        except OSError as exc:
            return {"state": "rollback_failed", "error": str(exc)}
        return {"state": state}

    def _clear_ledger_row_after_rollback(self, rel: str, document: dict[str, Any]) -> dict[str, Any]:
        """Drop the ledger row a rolled-back new file was given when it was written.

        Only a new file that is really gone (``deleted_new_file``) loses its row: the file the
        row describes no longer exists. A failed unlink leaves the file in place, and a rollback
        of an existing page restores its preimage, so both keep the row. A failure to delete the
        row is recorded instead of raised, so it never masks the rollback result itself.
        """
        if document.get("state") != "deleted_new_file":
            return {"state": "kept", "reason": document.get("state")}
        try:
            deleted = self.db.delete_knowledge_card_metrics([rel])
        except Exception as exc:  # noqa: BLE001 - reported, never allowed to mask the rollback
            return {"state": "error", "error": f"{type(exc).__name__}: {exc}"}
        return {"state": "deleted", "rows": deleted}


def _format_gate_failure(
    relative_path: str,
    result: Any,
    rollback_info: dict[str, Any] | None = None,
) -> str:
    lines = [f"Wiki gate blocked write to '{relative_path}'."]
    for issue in result.issues:
        field_name = f" [{issue['field']}]" if issue.get("field") else ""
        lines.append(f"- {issue['code']}{field_name}: {issue['message']}")
    if result.postflight and result.postflight.get("status") in {"blocked", "fail", "error"}:
        lines.append(f"- postflight: {result.postflight.get('status')} rc={result.postflight.get('returncode')}")
    if rollback_info:
        lines.append(f"- rollback: {rollback_info.get('state')}")
        resync = rollback_info.get("resync") or {}
        if resync:
            lines.append(f"- index resync after rollback: {resync.get('status')}")
    if result.artifact_path:
        lines.append(f"- evidence: {result.artifact_path}")
    return "\n".join(lines)
