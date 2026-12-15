"""3-tier pure-YAML policy engine, editable-field contract, preview, and card rendering."""
from __future__ import annotations

import copy
import logging
import os
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from ai_flywheel.config import FlywheelConfig, deep_merge
from ai_flywheel.core.policy_loader import (
    BUNDLED_PROFILE_DIR,
    MAX_RAW_YAML_CHARS,
    NON_POLICY_ROOT_FILES,
    PUBLIC_SITE_BRAND_KEYS,
    _SAFE_POLICY_ID_RE,
    _apply_file_ops_with_rollback,
    _atomic_write_bytes,
    _atomic_write_lf,
    _check_privacy_in_text,
    _check_privacy_in_value,
    _dump_policy_yaml,
    _parse_local_override,
    _parse_strict_yaml,
    _render_thinking_entry,
    _restore_file_preimages,
    _string_list,
    _yaml_error_text,
    render_anti_laziness_text,
    render_hard_gates_summary,
    render_user_preferences_text,
)
from ai_flywheel.core.privacy import SecretLeakError
from ai_flywheel.storage.db import FlywheelDB

logger = logging.getLogger(__name__)

#: Which runtime modules actually read each policy. A file in the policy directory with
#: no entry here has no runtime consumer, and the MCP policy resource says so instead of
#: presenting "loaded" as "executed".
RUNTIME_CONSUMERS: dict[str, tuple[str, ...]] = {
    "anti_laziness": (
        "core/policies.py::determine_anti_laziness_mode",
        "core/policies.py::render_anti_laziness_card",
        "core/activation.py::preflight_activate",
    ),
    "user_preferences": (
        "core/policies.py::render_user_preferences_card",
        "core/activation.py::preflight_activate",
    ),
    "hard_gates": (
        "core/hooks.py::ThinHookProcessor._handle_pre_tool",
        "core/receipts.py::validate_outcome_request",
        "core/retro_advisory.py::advise_retro_item",
    ),
}

_MISSING = object()


# ---------------------------------------------------------------- the web-editable contract

#: The kinds of value a web-editable field takes.
KIND_BOOL = "bool"
KIND_INT = "int"
KIND_TEXT = "text"
KIND_TEXT_LIST = "text_list"
#: A list of non-empty substring/keyword patterns (blank strings would match everything).
KIND_PATTERN_LIST = "pattern_list"
#: A list of text that also takes one structured entry type, because its card renders it.
KIND_THINKING_LIST = "thinking_list"

#: The keys a structured ``thinking_framework`` entry may carry, all with string values.
THINKING_ENTRY_KEYS = frozenset({"id", "when", "action", "done_when"})
#: A form of address, not a paragraph.
ADDRESS_AS_MAX_LENGTH = 64
#: The alert threshold the web may set: below 2 the first repeat would already alert, far
#: above it the alert would come later than anyone waits.
ALERT_ATTEMPT_RANGE = (2, 10)


@dataclass(frozen=True)
class EditableField:
    """One field the web layer may override: where it sits in the policy and what it accepts."""

    path: str
    kind: str
    minimum: int | None = None
    maximum: int | None = None
    max_length: int | None = None


#: The authoritative list of what the web layer may change, policy by policy. Every other key
#: of a policy — the tool lists, the section switches, the name, the version — is read-only
#: here and changes only in a policy file. Every path names a key a runtime consumer reads
#: (``RUNTIME_CONSUMERS``); nothing is accepted that no consumer would read.
EDITABLE_FIELDS: dict[str, tuple[EditableField, ...]] = {
    "anti_laziness": (
        EditableField("enabled", KIND_BOOL),
        EditableField("fast.rules", KIND_TEXT_LIST),
        EditableField("baseline.rules", KIND_TEXT_LIST),
        EditableField("execution.rules", KIND_TEXT_LIST),
        EditableField("execution.trigger_keywords", KIND_PATTERN_LIST),
        EditableField("deep.rules", KIND_TEXT_LIST),
        EditableField("deep.trigger_keywords", KIND_PATTERN_LIST),
    ),
    "user_preferences": (
        EditableField("address_as", KIND_TEXT, max_length=ADDRESS_AS_MAX_LENGTH),
        EditableField("expression_style", KIND_TEXT_LIST),
        EditableField("thinking_framework", KIND_THINKING_LIST),
        EditableField("non_negotiables", KIND_TEXT_LIST),
    ),
    "hard_gates": (
        EditableField("enabled", KIND_BOOL),
        EditableField("retry_breaker.enabled", KIND_BOOL),
        EditableField("retry_breaker.alert_at_attempt", KIND_INT, *ALERT_ATTEMPT_RANGE),
        EditableField("outcome_gate.require_evidence_for_applied_rules", KIND_BOOL),
        EditableField("high_risk_patterns", KIND_PATTERN_LIST),
    ),
}
EDITABLE_POLICY_IDS: tuple[str, ...] = tuple(EDITABLE_FIELDS)


def _editable_tree(fields: tuple[EditableField, ...]) -> dict[str, Any]:
    """The editable paths as a tree: a group key maps to a dict, a leaf to its field."""
    tree: dict[str, Any] = {}
    for spec in fields:
        parts = spec.path.split(".")
        node = tree
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = spec
    return tree


EDITABLE_TREES: dict[str, dict[str, Any]] = {
    pid: _editable_tree(fields) for pid, fields in EDITABLE_FIELDS.items()
}


def _same_value(left: Any, right: Any) -> bool:
    """True when two policy values are recursively equal, treating ``True`` and ``1`` as different."""
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        if left.keys() != right.keys():
            return False
        return all(_same_value(left[k], right[k]) for k in left)
    if isinstance(left, list):
        if len(left) != len(right):
            return False
        return all(_same_value(a, b) for a, b in zip(left, right))
    return bool(left == right)


def _leaf_paths(node: dict[str, Any], where: str = "") -> list[str]:
    """The sorted dotted paths of all leaves in ``node``."""
    paths: list[str] = []
    for key, value in node.items():
        if str(key).startswith("_"):
            continue
        path = f"{where}.{key}" if where else str(key)
        if isinstance(value, dict) and value:
            paths.extend(_leaf_paths(value, path))
        else:
            paths.append(path)
    return sorted(paths)


def _sparse_override(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """The part of ``override`` that actually differs from ``base``.

    A leaf equal to the lower layers adds nothing and is dropped, keeping local overrides
    sparse so later updates to lower YAML layers show through for untouched fields.
    """
    sparse: dict[str, Any] = {}
    for key, value in override.items():
        if key.startswith("_"):
            continue
        current = base.get(key, _MISSING)
        if isinstance(value, dict) and isinstance(current, dict):
            nested = _sparse_override(current, value)
            if nested:
                sparse[key] = nested
        elif current is _MISSING or not _same_value(current, value):
            sparse[key] = copy.deepcopy(value)
    return sparse


def _checked_leaf(spec: EditableField, where: str, value: Any) -> Any:
    """The value as it is stored when it fits the field; ``ValueError``, in Chinese and
    naming the field, when it does not."""
    if spec.kind == KIND_BOOL:
        if not isinstance(value, bool):
            raise ValueError(f"{where} 必须是布尔值（true / false），收到 {type(value).__name__}")
        return value
    if spec.kind == KIND_INT:
        # ``True`` is an ``int`` in Python and never a threshold.
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"{where} 必须是整数，收到 {type(value).__name__}")
        if not (spec.minimum <= value <= spec.maximum):  # type: ignore[operator]
            raise ValueError(
                f"{where} 必须是 {spec.minimum} 到 {spec.maximum} 之间的整数，收到 {value}"
            )
        return value
    if spec.kind == KIND_TEXT:
        if not isinstance(value, str):
            raise ValueError(f"{where} 必须是字符串，收到 {type(value).__name__}")
        text = value.strip()
        if not text:
            raise ValueError(f"{where} 不能为空")
        if len(text) > (spec.max_length or 0):
            raise ValueError(f"{where} 不能超过 {spec.max_length} 个字符，收到 {len(text)} 个")
        # Stored without surrounding whitespace, so the same address saved twice is identical.
        return text
    if not isinstance(value, list):
        raise ValueError(f"{where} 必须是列表，收到 {type(value).__name__}")
    for index, item in enumerate(value):
        if isinstance(item, str):
            if spec.kind == KIND_PATTERN_LIST and not item.strip():
                raise ValueError(f"{where}[{index}] 不能为空白匹配模式（空串会匹配所有输入）")
            continue
        if spec.kind == KIND_THINKING_LIST and (
            isinstance(item, dict)
            and item
            and set(item) <= THINKING_ENTRY_KEYS
            and all(isinstance(part, str) for part in item.values())
        ):
            continue
        allowed = (
            f"字符串，或只含 {', '.join(sorted(THINKING_ENTRY_KEYS))} 字符串字段的对象"
            if spec.kind == KIND_THINKING_LIST
            else "字符串"
        )
        raise ValueError(f"{where}[{index}] 必须是{allowed}，收到 {type(item).__name__}")
    if spec.kind == KIND_PATTERN_LIST:
        return [item.strip() for item in value]
    return value


def _validate_yaml_document_collect(
    policy_id: str, parsed: dict[str, Any], base: dict[str, Any]
) -> tuple[dict[str, Any], list[str]]:
    """Validate a parsed YAML mapping against ``EDITABLE_FIELDS`` and collect all issues.

    Accepts either a sparse override YAML (editable fields only) or an edited
    ``effective_yaml`` document: read-only fields declared in ``base`` are allowed only
    when unchanged; any modified read-only key, unknown key, internal ``_`` key, or
    invalid value is recorded in ``issues``.
    """
    editable = ", ".join(spec.path for spec in EDITABLE_FIELDS[policy_id])
    issues: list[str] = []

    def walk(
        tree: dict[str, Any], node: dict[str, Any], node_base: Any, where: str
    ) -> dict[str, Any]:
        cleaned: dict[str, Any] = {}
        for key, value in node.items():
            if not isinstance(key, str):
                issues.append(f"{where} 包含非字符串键 {key!r}；所有策略字段名必须是字符串")
                continue
            if key.startswith("_"):
                issues.append(
                    f"{where}.{key} 是内部只读字段，不能写入覆盖文件；"
                    f"{policy_id} 网页可改的字段只有：{editable}"
                )
                continue
            spec = tree.get(key)
            if spec is None:
                if isinstance(node_base, dict) and key in node_base:
                    if _same_value(value, node_base[key]):
                        continue
                    issues.append(
                        f"{where}.{key} 是只读字段，只能在策略文件里修改；"
                        f"{policy_id} 网页可改的字段只有：{editable}"
                    )
                    continue
                issues.append(
                    f"{where}.{key} 是未知字段；{policy_id} 网页可改的字段只有：{editable}"
                )
                continue
            if isinstance(spec, EditableField):
                try:
                    cleaned[key] = _checked_leaf(spec, f"{where}.{key}", value)
                except ValueError as exc:
                    issues.append(str(exc))
                continue
            if not isinstance(value, dict):
                issues.append(f"{where}.{key} 必须是对象，收到 {type(value).__name__}")
                continue
            nested = walk(
                spec,
                value,
                node_base.get(key) if isinstance(node_base, dict) else None,
                f"{where}.{key}",
            )
            if nested:
                cleaned[key] = nested
        return cleaned

    cleaned_doc = walk(EDITABLE_TREES[policy_id], parsed, base, policy_id)
    return cleaned_doc, issues


def _validated_yaml_document(
    policy_id: str, parsed: dict[str, Any], base: dict[str, Any]
) -> dict[str, Any]:
    """Validate a raw YAML policy document against the editable contract, raising on first issue."""
    cleaned, issues = _validate_yaml_document_collect(policy_id, parsed, base)
    if issues:
        raise ValueError(issues[0])
    return cleaned


def _parse_policy_yaml_input(policy_id: str, raw_yaml: str) -> dict[str, Any]:
    """Size-check, privacy-check, and strictly parse a raw YAML policy string into a dict."""
    if not isinstance(raw_yaml, str):
        raise ValueError(f"{policy_id}.raw_yaml 必须是字符串，收到 {type(raw_yaml).__name__}")
    if len(raw_yaml) > MAX_RAW_YAML_CHARS:
        raise ValueError(
            f"{policy_id} 的 YAML 内容过长（{len(raw_yaml)} 字符，上限 {MAX_RAW_YAML_CHARS} 字符）"
        )
    _check_privacy_in_text(policy_id, raw_yaml)
    try:
        parsed = _parse_strict_yaml(raw_yaml)
    except RecursionError as exc:
        raise ValueError(f"{policy_id} 的 YAML 嵌套层级过深") from exc
    except yaml.YAMLError as exc:
        raise ValueError(f"{policy_id} 的 YAML 语法校验失败：{_yaml_error_text(exc)}") from exc
    if parsed is None:
        return {}
    if isinstance(parsed, dict):
        return parsed
    raise ValueError(
        f"{policy_id} 的 YAML 顶层必须是键值映射（mapping），收到 {type(parsed).__name__}"
    )


class PolicyEngine:
    """Hosts flywheel methodology policies independently of any external Wiki.

    Merge precedence (lowest -> highest, all pure YAML files):
      1. Built-in default profile (`<profile.default_dir>/policies/*.yaml`)
      2. Optional external override directory (`<profile.override_dir>`, strictly read-only)
      3. Local runtime YAML overrides (`<data_dir>/policies/<policy_id>.yaml`, sparse, gitignored)
    """

    def __init__(self, cfg: FlywheelConfig, db: FlywheelDB) -> None:
        self.cfg = cfg
        self.db = db
        self._cache_lock = threading.Lock()
        self._yaml_cache: dict[Path, tuple[int, int, dict[str, Any]]] = {}
        # Parsed local override files by policy id: the (mtime, size) each was read at, its
        # document, and the parse error of a file that could not be read.
        self._local_override_cache: dict[str, tuple[tuple[int, int], Any, str]] = {}
        self._ui_override_gen = 0
        self._rendered_card_cache: dict[tuple[Any, ...], tuple[Any, str]] = {}
        # A web update writes one local YAML file and records an audit event: two requests
        # take turns under this lock, and SQLite's write transaction takes turns across engines.
        self._write_lock = threading.Lock()

    # ---------------- local override YAML (layer 3) ----------------

    @property
    def local_overrides_dir(self) -> Path:
        """Directory holding the local YAML overrides (``<data_dir>/policies``, gitignored)."""
        return self.cfg.data_path / "policies"

    def _read_only_reason(self, target: Path) -> str | None:
        """Why ``target`` may not be written, or ``None``: it would land in a read-only policy directory."""
        resolved = target.resolve()
        for name, directory in (
            ("profile.override_dir", self.cfg.override_profile_path),
            ("profile.default_dir", self.cfg.default_profile_path),
        ):
            if directory is None:
                continue
            boundary = directory.resolve()
            if resolved == boundary or resolved.is_relative_to(boundary):
                return name
        return None

    def local_override_path(self, policy_id: str) -> Path:
        """Where the local override of ``policy_id`` lives: one safe path segment under the data directory.

        Raises ``ValueError`` for an id that is not one safe file name, and for a data
        directory that would put the file inside a policy directory the engine only reads.
        """
        if not isinstance(policy_id, str) or not _SAFE_POLICY_ID_RE.match(policy_id):
            raise ValueError(f"非法策略标识 '{policy_id}'")
        root = self.local_overrides_dir.resolve()
        target = (root / f"{policy_id}.yaml").resolve()
        if target.parent != root:
            raise ValueError(f"非法策略标识 '{policy_id}'")
        read_only = self._read_only_reason(target)
        if read_only is not None:
            raise ValueError(
                f"拒绝写入 {read_only}（只读策略目录）：网页策略覆盖只能写入本机 data/policies/"
            )
        return target

    def relative_override_path(self, policy_id: str) -> str:
        """Where the local override of ``policy_id`` lives, relative to the base directory.

        Never an absolute path: when the data directory is outside the base directory,
        only the part below it is named.
        """
        try:
            relative = (self.local_overrides_dir / f"{policy_id}.yaml").relative_to(
                Path(self.cfg.base_dir).resolve()
            )
        except ValueError:
            return f"policies/{policy_id}.yaml"
        return relative.as_posix()

    def _local_override_files(self) -> list[tuple[str, Path]]:
        """``(policy_id, path)`` of every file under ``<data_dir>/policies`` named like an override."""
        found: list[tuple[str, Path]] = []
        try:
            with os.scandir(self.local_overrides_dir) as entries:
                for entry in entries:
                    policy_id, extension = os.path.splitext(entry.name)
                    if extension == ".yaml" and _SAFE_POLICY_ID_RE.match(policy_id):
                        found.append((policy_id, Path(entry.path)))
        except (FileNotFoundError, NotADirectoryError):
            return []
        return sorted(found)

    def _read_local_override_file(self, policy_id: str) -> tuple[bool, Any, str]:
        """``(exists, document, error)`` of one local override file, read straight from disk."""
        path = self.local_override_path(policy_id)
        if not path.is_file():
            return False, None, ""
        document, error = _parse_local_override(path)
        if error:
            logger.warning("Local policy override %s is not in force: %s", path.name, error)
        return True, document, error

    def _load_yaml_if_exists(self, path: Path) -> dict[str, Any]:
        try:
            st = path.stat()
        except OSError:
            with self._cache_lock:
                self._yaml_cache.pop(path, None)
            return {}
        sig = (st.st_mtime_ns, st.st_size)
        with self._cache_lock:
            cached = self._yaml_cache.get(path)
            if cached is not None and cached[0] == sig[0] and cached[1] == sig[1]:
                return copy.deepcopy(cached[2])
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        parsed = data if isinstance(data, dict) else {}
        with self._cache_lock:
            self._yaml_cache[path] = (sig[0], sig[1], parsed)
        return copy.deepcopy(parsed)

    def _get_local_overrides(self) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
        """Every local override mapping by policy id, and the parse error of each unreadable file.

        Cached per file on its ``(mtime, size)``: a file written by this engine, by another
        engine or by hand is read again as soon as its signature moves. The mappings are
        shared with the cache and must only be read. A file that cannot be parsed is never
        applied — the layers below stay in force — and is reported through ``errors``.
        """
        overrides: dict[str, dict[str, Any]] = {}
        errors: dict[str, str] = {}
        cached: dict[str, tuple[tuple[int, int], Any, str]] = {}
        for policy_id, path in self._local_override_files():
            try:
                stat = path.stat()
                signature = (stat.st_mtime_ns, stat.st_size)
            except OSError:
                continue
            with self._cache_lock:
                hit = self._local_override_cache.get(policy_id)
            if hit is None or hit[0] != signature:
                document, error = _parse_local_override(path)
                if error:
                    logger.warning("Local policy override %s is not in force: %s", path.name, error)
                hit = (signature, document, error)
            cached[policy_id] = hit
            if hit[2]:
                errors[policy_id] = hit[2]
            elif isinstance(hit[1], dict):
                overrides[policy_id] = hit[1]
        with self._cache_lock:
            self._local_override_cache = cached
        return overrides, errors

    def invalidate_cache(self) -> None:
        """Forget cached YAML documents, local overrides, and rendered policy cards."""
        with self._cache_lock:
            self._ui_override_gen += 1
            self._yaml_cache.clear()
            self._local_override_cache.clear()
            self._rendered_card_cache.clear()

    def _policy_render_signature(self) -> tuple[Any, ...]:
        """Lightweight signature of all three policy YAML tiers and cache generation."""
        dirs: list[Path] = [self.cfg.default_profile_path / "policies"]
        if self.cfg.override_profile_path:
            dirs.append(self.cfg.override_profile_path / "policies")
            dirs.append(self.cfg.override_profile_path)
        dirs.append(self.local_overrides_dir)
        file_sigs: list[tuple[str, int, int]] = []
        for directory in dirs:
            if not directory.exists() or not directory.is_dir():
                continue
            for path in sorted(directory.glob("*.yaml")):
                try:
                    st = path.stat()
                except OSError:
                    continue
                file_sigs.append((str(path), st.st_mtime_ns, st.st_size))
        with self._cache_lock:
            gen = self._ui_override_gen
        return (tuple(file_sigs), gen)

    # ---------------- the site profile ----------------

    def load_site_profile(self) -> dict[str, Any]:
        """The site profile of this installation: the default file with the external override."""
        base = self._load_yaml_if_exists(self.cfg.default_profile_path / "site.yaml")
        if self.cfg.override_profile_path:
            ov = self._load_yaml_if_exists(self.cfg.override_profile_path / "site.yaml")
            base = deep_merge(base, ov)
        return base

    def load_public_site_profile(self) -> dict[str, Any]:
        """The bundled site profile exposed in ``/llms.txt``: the shipped default file alone.

        The external override directory and any custom ``profile.default_dir`` are never read
        here, so private brand copy cannot leak through ``/llms.txt``.
        """
        doc = self._load_yaml_if_exists(BUNDLED_PROFILE_DIR / "site.yaml")
        brand = doc.get("brand") if isinstance(doc.get("brand"), dict) else {}

        def _text(value: Any) -> str | None:
            return value.strip() if isinstance(value, str) and value.strip() else None

        return {
            "brand": {
                key: text
                for key in PUBLIC_SITE_BRAND_KEYS
                if (text := _text(brand.get(key)))
            }
        }

    # ---------------- loading ----------------

    def _policy_documents(self, directory: Path) -> list[tuple[str, dict[str, Any]]]:
        """The policy files of one directory, in name order, as ``(policy_id, document)``.

        One rule for every directory, built-in or external: a YAML mapping that declares a
        non-empty ``policy_id`` is a policy, and nothing else is.
        """
        if not directory.exists():
            return []
        found: list[tuple[str, dict[str, Any]]] = []
        for fp in sorted(directory.glob("*.yaml")):
            if fp.name in NON_POLICY_ROOT_FILES:
                continue
            doc = self._load_yaml_if_exists(fp)
            pid = str(doc.get("policy_id") or "").strip()
            if pid:
                found.append((pid, doc))
        return found

    def _base_policies(self) -> dict[str, dict[str, Any]]:
        """Built-in defaults merged with the external override directory (no web overrides)."""
        policies: dict[str, dict[str, Any]] = {}
        for pid, doc in self._policy_documents(self.cfg.default_profile_path / "policies"):
            doc["policy_id"] = pid
            doc["_source"] = "default"
            policies[pid] = doc

        if self.cfg.override_profile_path:
            candidates = [
                *self._policy_documents(self.cfg.override_profile_path / "policies"),
                *self._policy_documents(self.cfg.override_profile_path),
            ]
            for pid, doc in candidates:
                existing = policies.get(pid)
                policies[pid] = deep_merge(existing, doc) if existing else doc
                policies[pid]["policy_id"] = pid
                policies[pid]["_source"] = "profile_override"
        return policies

    def list_policies(self) -> dict[str, dict[str, Any]]:
        """Every policy in effect, lowest layer merged with the ones above it.

        Besides ``_source``, each document reports:
        - ``_override_fields``: dotted leaf paths whose effective value differs from lower layers;
        - ``_has_ui_override``: whether a local override file is stored for the policy;
        - ``_override_error``: why the stored file is not in force (only when unreadable/unparseable).
        """
        policies = self._base_policies()
        for doc in policies.values():
            doc["_override_fields"] = []
            doc["_has_ui_override"] = False

        local_overrides, local_errors = self._get_local_overrides()
        for pid, err in local_errors.items():
            base = policies.get(pid)
            if base is not None:
                base["_override_error"] = err

        for pid, override in local_overrides.items():
            base = policies.get(pid)
            if base is None or not isinstance(override, dict):
                continue
            saved_fields = _leaf_paths(override)
            base["_has_ui_override"] = bool(saved_fields)
            sparse = _sparse_override(base, override)
            if sparse:
                policies[pid] = deep_merge(base, sparse)
                policies[pid]["policy_id"] = pid
                policies[pid]["_source"] = "ui_override"
                policies[pid]["_override_fields"] = _leaf_paths(sparse)
        return policies

    def get_policy(self, policy_id: str) -> dict[str, Any] | None:
        return self.list_policies().get(policy_id)

    def format_policy_for_api(self, policy_id: str, doc: dict[str, Any]) -> dict[str, Any]:
        """Enrich one effective policy dict with YAML editor metadata for HTTP routes.

        Kept outside ``list_policies()`` / ``get_policy()`` so internal consumers and MCP
        resources see only policy fields and ``_`` metadata without bloating snapshots.
        """
        public_doc = {k: v for k, v in doc.items() if not k.startswith("_")}
        effective_yaml = _dump_policy_yaml(public_doc)
        override_yaml = ""
        if _SAFE_POLICY_ID_RE.match(policy_id):
            root = self.local_overrides_dir.resolve()
            path = (root / f"{policy_id}.yaml").resolve()
            if path.parent == root and path.is_file():
                try:
                    raw_text = path.read_text(encoding="utf-8-sig")
                except (OSError, UnicodeDecodeError):
                    raw_text = ""
                override_yaml = raw_text.replace("\r\n", "\n").replace("\r", "\n")
                if override_yaml and not override_yaml.endswith("\n"):
                    override_yaml += "\n"
            override_path = self.relative_override_path(policy_id)
        else:
            override_path = ""
        return {
            **doc,
            "effective_yaml": effective_yaml,
            "override_yaml": override_yaml,
            "override_path": override_path,
            "editable_fields": [spec.path for spec in EDITABLE_FIELDS.get(policy_id, ())],
        }

    def list_policies_for_api(self) -> dict[str, dict[str, Any]]:
        """Effective policies enriched with ``effective_yaml``, ``override_yaml``, ``override_path``, and ``editable_fields``."""
        return {
            pid: self.format_policy_for_api(pid, doc)
            for pid, doc in self.list_policies().items()
        }

    # ---------------- server-side read-only preview ----------------

    def _render_preview_for_doc(
        self, policy_id: str, effective: dict[str, Any]
    ) -> tuple[str, dict[str, str]]:
        """Render the primary preview text and optional mode map for one in-memory policy."""
        if policy_id == "anti_laziness":
            execution_text = render_anti_laziness_text(effective, "execution")
            modes: dict[str, str] = {
                "execution": execution_text,
                "baseline": render_anti_laziness_text(effective, "baseline"),
            }
            fast_cfg = effective.get("fast")
            if isinstance(fast_cfg, dict) and fast_cfg.get("enabled", False):
                modes["fast"] = render_anti_laziness_text(effective, "fast")
            deep_cfg = effective.get("deep")
            if isinstance(deep_cfg, dict) and deep_cfg.get("enabled", False):
                modes["deep"] = render_anti_laziness_text(effective, "deep")
            return execution_text, modes
        if policy_id == "user_preferences":
            return render_user_preferences_text(effective), {}
        return render_hard_gates_summary(effective), {}

    def preview_policy_yaml(self, policy_id: str, raw_yaml: str) -> dict[str, Any]:
        """Strictly read-only preview of a raw YAML policy draft (zero disk or DB writes).

        Parses strict YAML, validates against ``EDITABLE_FIELDS`` and ``core/privacy.py``,
        merges onto the lower layers in memory, and renders the real injected preview text.
        """
        def _fail(issues: list[str]) -> dict[str, Any]:
            return {
                "ok": False,
                "issues": issues,
                "effective_yaml": "",
                "preview_text": "",
                "preview_modes": {},
                "override_fields": [],
                "has_override": False,
            }

        if policy_id not in EDITABLE_FIELDS:
            return _fail(
                [f"未知策略 '{policy_id}'：网页可编辑的策略只有 {', '.join(EDITABLE_POLICY_IDS)}"]
            )
        base = self._base_policies().get(policy_id)
        if base is None:
            return _fail([f"{policy_id} 未加载：没有策略文件声明这个 policy_id"])

        try:
            parsed_dict = _parse_policy_yaml_input(policy_id, raw_yaml)
        except (SecretLeakError, ValueError) as exc:
            return _fail([str(exc)])

        cleaned, issues = _validate_yaml_document_collect(policy_id, parsed_dict, base)
        try:
            _check_privacy_in_value(policy_id, cleaned)
        except SecretLeakError as exc:
            issues.append(str(exc))

        if issues:
            return _fail(issues)

        sparse = _sparse_override(base, cleaned)
        effective = deep_merge(base, sparse) if sparse else copy.deepcopy(base)
        public_effective = {k: v for k, v in effective.items() if not k.startswith("_")}
        try:
            effective_yaml = _dump_policy_yaml(public_effective)
        except ValueError as exc:
            return _fail([str(exc)])

        override_fields = _leaf_paths(sparse)
        preview_text, preview_modes = self._render_preview_for_doc(policy_id, effective)
        return {
            "ok": True,
            "issues": [],
            "effective_yaml": effective_yaml,
            "preview_text": preview_text,
            "preview_modes": preview_modes,
            "override_fields": override_fields,
            "has_override": bool(override_fields),
        }

    # ---------------- the web layer (layer-3 local YAML) ----------------

    def update_policy_yaml(self, policy_id: str, raw_yaml: str) -> dict[str, Any]:
        """Parse, validate, privacy-check and atomically persist a local policy YAML override.

        Accepts either a sparse override YAML (editable fields only) or an edited full
        ``effective_yaml`` document. Only editable fields differing from the lower layers
        (`default` + read-only `profile.override_dir`) are written to
        `<data_dir>/policies/<policy_id>.yaml` with LF endings; when all editable fields
        match the lower layers (or YAML is empty), the local override file is removed.
        """
        if policy_id not in EDITABLE_FIELDS:
            raise ValueError(
                f"未知策略 '{policy_id}'：网页可编辑的策略只有 {', '.join(EDITABLE_POLICY_IDS)}"
            )
        parsed_dict = _parse_policy_yaml_input(policy_id, raw_yaml)
        target = self.local_override_path(policy_id)

        with self._write_lock:
            base = self._base_policies().get(policy_id)
            if base is None:
                raise ValueError(f"{policy_id} 未加载：没有策略文件声明这个 policy_id")
            cleaned = _validated_yaml_document(policy_id, parsed_dict, base)
            _check_privacy_in_value(policy_id, cleaned)
            stored = _sparse_override(base, cleaned)
            payload_text = _dump_policy_yaml(stored) if stored else None

            preimages: list[tuple[Path, bytes | None]] = []
            try:
                with self.db.write_tx() as conn:
                    _, existing, _ = self._read_local_override_file(policy_id)
                    stored_fields = (
                        {k: v for k, v in existing.items() if not k.startswith("_")}
                        if isinstance(existing, dict)
                        else {}
                    )
                    previous = _sparse_override(base, stored_fields)
                    self.db.insert_audit_event(
                        conn,
                        entity_type="policy",
                        entity_id=policy_id,
                        event_type="policy_override_updated",
                        actor="policy_engine",
                        summary=(
                            f"策略 {policy_id} 通过 YAML 编辑器保存覆盖："
                            f"生效覆盖字段 {len(_leaf_paths(stored))} 个"
                        ),
                        payload={
                            "mode": "yaml",
                            "fields": sorted(cleaned),
                            "patch": copy.deepcopy(cleaned),
                            "previous_override": previous,
                            "override_fields": sorted(k for k in stored if not k.startswith("_")),
                            "stripped_fields": {},
                        },
                    )
                    preimages = _apply_file_ops_with_rollback([(target, payload_text)])
            except Exception:
                if preimages:
                    _restore_file_preimages(preimages)
                raise
        self.invalidate_cache()
        return self.get_policy(policy_id)  # type: ignore[return-value]

    def reset_policy(self, policy_id: str) -> dict[str, Any] | None:
        """Delete `<data_dir>/policies/<policy_id>.yaml` and clear render caches.

        The local override file is deleted whenever it exists (even if its values currently
        equal the lower layers). Returns the effective policy from the layers below, or
        ``None`` if no policy file declares ``policy_id``.
        """
        if not isinstance(policy_id, str) or not _SAFE_POLICY_ID_RE.match(policy_id):
            return None
        target = self.local_override_path(policy_id)
        cleared = False
        with self._write_lock:
            preimages: list[tuple[Path, bytes | None]] = []
            try:
                with self.db.write_tx() as conn:
                    exists, previous, _ = self._read_local_override_file(policy_id)
                    if exists:
                        fields = (
                            {k: v for k, v in previous.items() if not str(k).startswith("_")}
                            if isinstance(previous, dict)
                            else {}
                        )
                        self.db.insert_audit_event(
                            conn,
                            entity_type="policy",
                            entity_id=policy_id,
                            event_type="policy_override_reset",
                            actor="policy_engine",
                            summary=f"清除策略 {policy_id} 的网页自定义",
                            payload={
                                "cleared_fields": sorted(fields),
                                "previous_override": copy.deepcopy(fields),
                            },
                        )
                        preimages = _apply_file_ops_with_rollback([(target, None)])
                        cleared = True
            except Exception:
                if preimages:
                    _restore_file_preimages(preimages)
                raise
        if cleared:
            self.invalidate_cache()
        return self.get_policy(policy_id)

    # ---------------- what the policies say ----------------

    @staticmethod
    def _keyword_matches(token: str, lower_task: str) -> bool:
        if not token:
            return False
        if re.fullmatch(r"[a-z0-9_-]+", token):
            return re.search(rf"(?<![a-z0-9_]){re.escape(token)}(?![a-z0-9_])", lower_task) is not None
        return token in lower_task

    def determine_anti_laziness_mode(self, task: str, requested_mode: str | None = None) -> str:
        """Pick the injection mode across fast / baseline / execution / deep.

        When ``fast`` / ``deep`` tiers are absent or disabled (bundled default),
        this stays strictly two-tier (``baseline`` / ``execution``).
        """
        if requested_mode in {"fast", "baseline", "execution", "deep"}:
            return requested_mode
        policy = self.get_policy("anti_laziness") or {}
        lower_task = task.lower()

        deep_cfg = policy.get("deep")
        if isinstance(deep_cfg, dict) and deep_cfg.get("enabled", False):
            deep_keywords = deep_cfg.get("trigger_keywords", [])
            if isinstance(deep_keywords, list):
                for kw in deep_keywords:
                    if self._keyword_matches(str(kw).strip().lower(), lower_task):
                        return "deep"

        exec_cfg = policy.get("execution")
        if isinstance(exec_cfg, dict) and exec_cfg.get("enabled", True):
            keywords = exec_cfg.get("trigger_keywords", [])
            if isinstance(keywords, list):
                for kw in keywords:
                    if self._keyword_matches(str(kw).strip().lower(), lower_task):
                        return "execution"

        fast_cfg = policy.get("fast")
        if isinstance(fast_cfg, dict) and fast_cfg.get("enabled", False):
            return "fast"
        return "baseline"

    def render_anti_laziness_card(
        self,
        mode: str,
        *,
        include_baseline: bool = True,
        include_execution: bool = True,
    ) -> str:
        cache_key = ("anti_laziness", mode, bool(include_baseline), bool(include_execution))
        sig = self._policy_render_signature()
        with self._cache_lock:
            cached = self._rendered_card_cache.get(cache_key)
            if cached is not None and cached[0] == sig:
                return cached[1]
        policy = self.get_policy("anti_laziness") or {}
        rendered = render_anti_laziness_text(
            policy,
            mode,
            include_baseline=include_baseline,
            include_execution=include_execution,
        )
        with self._cache_lock:
            self._rendered_card_cache[cache_key] = (sig, rendered)
        return rendered

    def render_user_preferences_card(self, mode: str | None = None) -> str:
        """The three-dimension collaboration card: address, expression, thinking, red lines.

        In ``fast`` mode only address and expression style are emitted to keep
        lightweight turns compact; ``None`` / ``baseline`` / ``execution`` / ``deep``
        emit the full card.
        """
        tier = "fast" if mode == "fast" else "full"
        cache_key = ("user_preferences", tier)
        sig = self._policy_render_signature()
        with self._cache_lock:
            cached = self._rendered_card_cache.get(cache_key)
            if cached is not None and cached[0] == sig:
                return cached[1]
        prefs = self.get_policy("user_preferences") or {}
        rendered = render_user_preferences_text(prefs, mode=mode)
        with self._cache_lock:
            self._rendered_card_cache[cache_key] = (sig, rendered)
        return rendered

    def runtime_consumers(self, policy_id: str) -> list[str]:
        """The runtime modules that read this policy (empty when nothing does)."""
        return list(RUNTIME_CONSUMERS.get(policy_id, ()))

    def get_hard_gates(self) -> dict[str, Any]:
        return self.get_policy("hard_gates") or {}


__all__ = [
    "ADDRESS_AS_MAX_LENGTH",
    "ALERT_ATTEMPT_RANGE",
    "BUNDLED_PROFILE_DIR",
    "EDITABLE_FIELDS",
    "EDITABLE_POLICY_IDS",
    "EDITABLE_TREES",
    "EditableField",
    "KIND_BOOL",
    "KIND_INT",
    "KIND_PATTERN_LIST",
    "KIND_TEXT",
    "KIND_TEXT_LIST",
    "KIND_THINKING_LIST",
    "MAX_RAW_YAML_CHARS",
    "NON_POLICY_ROOT_FILES",
    "PUBLIC_SITE_BRAND_KEYS",
    "PolicyEngine",
    "RUNTIME_CONSUMERS",
    "THINKING_ENTRY_KEYS",
    "_SAFE_POLICY_ID_RE",
    "_apply_file_ops_with_rollback",
    "_atomic_write_bytes",
    "_atomic_write_lf",
    "_check_privacy_in_text",
    "_check_privacy_in_value",
    "_dump_policy_yaml",
    "_parse_local_override",
    "_parse_strict_yaml",
    "_render_thinking_entry",
    "_restore_file_preimages",
    "_string_list",
    "_yaml_error_text",
    "render_anti_laziness_text",
    "render_hard_gates_summary",
    "render_user_preferences_text",
]
