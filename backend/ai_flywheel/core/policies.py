from __future__ import annotations

import copy
import json
import logging
import os
import re
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from ai_flywheel.config import FlywheelConfig, deep_merge
from ai_flywheel.core.privacy import SecretLeakError, find_secret_shape, has_private_tags
from ai_flywheel.storage.db import FlywheelDB

logger = logging.getLogger(__name__)

#: A policy id is also a file name of its local override: one safe segment, never a path.
_SAFE_POLICY_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
#: The largest raw YAML document the editor may save: a policy is a few kilobytes.
MAX_RAW_YAML_CHARS = 256_000


class _StrictYamlLoader(yaml.SafeLoader):
    """PyYAML SafeLoader whose mappings never silently drop a duplicated key."""


def _construct_mapping_no_duplicates(
    loader: yaml.SafeLoader, node: yaml.nodes.MappingNode, deep: bool = False
) -> dict[Any, Any]:
    seen: set[Any] = set()
    for key_node, _ in node.value:
        if key_node.tag == "tag:yaml.org,2002:merge":
            continue
        key = loader.construct_object(key_node, deep=deep)
        try:
            duplicated = key in seen
        except TypeError as exc:
            raise yaml.constructor.ConstructorError(
                "while constructing a mapping",
                node.start_mark,
                f"found unhashable key {key!r}",
                key_node.start_mark,
            ) from exc
        if duplicated:
            raise yaml.constructor.ConstructorError(
                "while constructing a mapping",
                node.start_mark,
                f"found duplicate key {key!r}",
                key_node.start_mark,
            )
        seen.add(key)
    return yaml.SafeLoader.construct_mapping(loader, node, deep=deep)


_StrictYamlLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
    _construct_mapping_no_duplicates,
)


def _parse_strict_yaml(text: str) -> Any:
    """Load YAML with the safe constructor, refusing duplicate keys and unsafe tags."""
    return yaml.load(text, Loader=_StrictYamlLoader)


def _dump_policy_yaml(data: dict[str, Any]) -> str:
    """Serialize a policy mapping to clean UTF-8 YAML with LF line endings.

    The text is read back and compared with ``data`` before it is returned: a string PyYAML
    would emit unquoted although it holds a line separator is emitted quoted instead, so
    what a file says on disk is always what was meant.
    """
    dumped = yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=4096)
    try:
        if yaml.safe_load(dumped) != data:
            dumped = yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=4096, default_style='"')
            if yaml.safe_load(dumped) != data:
                raise ValueError("策略内容无法无损写入 YAML")
    except yaml.YAMLError as exc:
        raise ValueError(f"策略内容无法无损写入 YAML：{exc}") from exc
    normalized = dumped.replace("\r\n", "\n").replace("\r", "\n")
    if normalized and not normalized.endswith("\n"):
        normalized += "\n"
    return normalized


def _yaml_error_text(exc: yaml.YAMLError) -> str:
    """A parser error on one line: its reason and position, without the echoed source."""
    problem = getattr(exc, "problem", None) or str(exc).splitlines()[0] or "YAML 无法解析"
    mark = getattr(exc, "problem_mark", None) or getattr(exc, "context_mark", None)
    if mark is not None:
        return f"{problem}（第 {mark.line + 1} 行，第 {mark.column + 1} 列）"
    return str(problem)


def _parse_local_override(path: Path) -> tuple[Any, str]:
    """``(document, error)`` of one local override file read straight from disk.

    ``document`` is whatever the file says; ``error`` is non-empty when it could not be
    read or parsed as strict YAML, and then the caller leaves the file alone.
    """
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        return None, f"无法读取本机覆盖文件：{exc.__class__.__name__}"
    try:
        return _parse_strict_yaml(text), ""
    except RecursionError:
        return None, "YAML 嵌套层级过深"
    except yaml.YAMLError as exc:
        return None, f"YAML 无法解析：{_yaml_error_text(exc)}"


def _atomic_write_bytes(target: Path, payload: bytes) -> None:
    """Atomically replace ``target`` via a unique sibling temp file and read-back verification."""
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
        if tmp_path.read_bytes() != payload:
            raise OSError(f"read-back mismatch on temporary policy file {tmp_path.name}")
        os.replace(tmp_path, target)
        if target.read_bytes() != payload:
            raise OSError(f"read-back mismatch after replacing policy file {target.name}")
    finally:
        tmp_path.unlink(missing_ok=True)


def _atomic_write_lf(target: Path, text: str) -> None:
    """Atomically write UTF-8 LF text to ``target`` with read-back verification."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    if normalized and not normalized.endswith("\n"):
        normalized += "\n"
    _atomic_write_bytes(target, normalized.encode("utf-8"))


def _check_privacy_in_text(policy_id: str, text: str, where: str = "") -> None:
    """Reject credentials and ``<private>`` blocks before writing a local policy override."""
    loc = f"{policy_id}.{where}" if where else f"{policy_id} 的 YAML"
    if has_private_tags(text):
        raise SecretLeakError(
            f"{loc} 包含 <private> 隐私标签，已由隐私门禁拦截，请移除敏感内容后再保存"
        )
    label = find_secret_shape(text, strict=True)
    if label:
        raise SecretLeakError(
            f"{loc} 包含疑似凭据（{label}），已由隐私门禁拦截，请移除凭据后再保存"
        )


def _check_privacy_in_value(policy_id: str, value: Any, where: str = "") -> None:
    """Recursively scan strings (and mapping keys) in a policy patch for credentials/privacy leaks."""
    if isinstance(value, str):
        _check_privacy_in_text(policy_id, value, where)
    elif isinstance(value, list):
        for idx, item in enumerate(value):
            _check_privacy_in_value(policy_id, item, f"{where}[{idx}]" if where else f"[{idx}]")
    elif isinstance(value, dict):
        for key, sub in value.items():
            key_path = f"{where}.{key}" if where else str(key)
            if isinstance(key, str):
                _check_privacy_in_text(policy_id, key, key_path)
            _check_privacy_in_value(policy_id, sub, key_path)

#: The shipped default profile directory bundled with this package. Public exports
#: ALWAYS read from here — never from a user-customized ``profile.default_dir`` or
#: ``profile.override_dir`` — so pointing ``default_dir`` at a private profile can
#: never leak private brand copy or private policy text through public endpoints.
BUNDLED_PROFILE_DIR: Path = Path(__file__).resolve().parents[3] / "profile"

#: YAML files that live in the root of an external override directory and belong to other
#: loaders, never to the policy set: the site profile, the taxonomy and the workspace→project
#: mappings (read by the triage configuration loader alone). Excluded by reserved filename
#: unconditionally, even if a file happens to carry a ``policy_id`` key.
NON_POLICY_ROOT_FILES = frozenset({"site.yaml", "taxonomy.yaml", "project_mappings.yaml"})

#: What a public export may show of the site profile: the brand block and the loop steps of
#: the built-in default file, and of them only these keys. Text fields stay strings.
PUBLIC_SITE_BRAND_KEYS: tuple[str, ...] = (
    "name",
    "tagline",
    "motto",
    "subtitle",
    "owner_display",
    "mcp_prefix",
    "version",
)
PUBLIC_SITE_STEP_KEYS: tuple[str, ...] = ("step", "key", "title", "short", "phase")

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


#: The authoritative list of what the web layer may change, policy by policy. A patch may
#: name these fields and nothing else: every other key of a policy — the tool lists, the
#: section switches, the name, the version — is read-only here and changes only in a policy
#: file. Every path names a key a runtime consumer reads (``RUNTIME_CONSUMERS``); nothing is
#: accepted that no consumer would read. This table alone decides whether a value fits a
#: field: never the values a policy happens to hold, which may themselves be malformed.
EDITABLE_FIELDS: dict[str, tuple[EditableField, ...]] = {
    "anti_laziness": (
        EditableField("enabled", KIND_BOOL),
        EditableField("baseline.rules", KIND_TEXT_LIST),
        EditableField("execution.rules", KIND_TEXT_LIST),
        EditableField("execution.trigger_keywords", KIND_PATTERN_LIST),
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


EDITABLE_TREES: dict[str, dict[str, Any]] = {pid: _editable_tree(fields) for pid, fields in EDITABLE_FIELDS.items()}

#: Why a stored field is not allowed in a web override: the policy declares it but the web
#: may not change it; no layer declares it at all; or it is editable but the value does not fit.
REASON_READ_ONLY = "read_only_field"
REASON_UNKNOWN = "unknown_field"
REASON_INVALID = "invalid_value"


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


def _dropped_leaf_paths(content: dict[str, Any], sparse: dict[str, Any], where: str = "") -> list[str]:
    """The sorted dotted paths of the leaves of ``content`` that ``_sparse_override`` left out."""
    dropped: list[str] = []
    for key, value in content.items():
        path = f"{where}.{key}" if where else str(key)
        kept = sparse.get(key)
        if isinstance(value, dict) and isinstance(kept, dict):
            dropped.extend(_dropped_leaf_paths(value, kept, path))
        elif key not in sparse:
            dropped.append(path)
    return sorted(dropped)


def _sparse_override(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """The part of ``override`` that actually differs from ``base``.

    A leaf equal to the lower layers adds nothing and is dropped. Applied on every read it
    keeps an override that only repeats the lower layers from claiming the web layer; the
    legacy whole snapshots older builds stored are rewritten for good by
    ``migrate_legacy_overrides``, because a stale copy of an old default does differ from
    a YAML that changed since and would otherwise mask it.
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
            raise ValueError(f"{where} 必须是 {spec.minimum} 到 {spec.maximum} 之间的整数，收到 {value}")
        return value
    if spec.kind == KIND_TEXT:
        if not isinstance(value, str):
            raise ValueError(f"{where} 必须是字符串，收到 {type(value).__name__}")
        text = value.strip()
        if not text:
            raise ValueError(f"{where} 不能为空")
        if len(text) > (spec.max_length or 0):
            raise ValueError(f"{where} 不能超过 {spec.max_length} 个字符，收到 {len(text)} 个")
        # Stored without the surrounding whitespace, so the same address saved twice is the same value.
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


def _validated_patch(policy_id: str, patch: dict[str, Any], current: dict[str, Any]) -> dict[str, Any]:
    """The patch reduced to what the contract allows, every value checked against the contract.

    Raises ``ValueError`` for a key the contract does not list — a field of the policy the
    web may not change, or one nothing declares — and for a value that does not fit its
    field. ``current`` is the policy as it is in effect, read only to tell a read-only field
    from an unknown one in the message. An empty group (``{"baseline": {}}``) changes
    nothing and is left out.
    """
    editable = ", ".join(spec.path for spec in EDITABLE_FIELDS[policy_id])

    def walk(tree: dict[str, Any], node: dict[str, Any], node_current: Any, where: str) -> dict[str, Any]:
        cleaned: dict[str, Any] = {}
        for key, value in node.items():
            spec = tree.get(key)
            if spec is None:
                declared = isinstance(node_current, dict) and key in node_current
                raise ValueError(
                    f"{where}.{key} 是{'只读字段，只能在策略文件里修改' if declared else '未知字段'}；"
                    f"{policy_id} 网页可改的字段只有：{editable}"
                )
            if isinstance(spec, EditableField):
                cleaned[key] = _checked_leaf(spec, f"{where}.{key}", value)
                continue
            if not isinstance(value, dict):
                raise ValueError(f"{where}.{key} 必须是对象，收到 {type(value).__name__}")
            nested = walk(
                spec,
                value,
                node_current.get(key) if isinstance(node_current, dict) else None,
                f"{where}.{key}",
            )
            if nested:
                cleaned[key] = nested
        return cleaned

    return walk(EDITABLE_TREES[policy_id], patch, current, policy_id)


def _validated_yaml_document(
    policy_id: str, parsed: dict[str, Any], base: dict[str, Any]
) -> dict[str, Any]:
    """Validate a raw YAML policy document against the editable contract.

    Accepts either a sparse override YAML (editable fields only) or an edited
    ``effective_yaml`` document: read-only fields declared in ``base`` are allowed only
    when unchanged; any modified read-only key, unknown key, internal ``_`` key, or
    invalid value raises ``ValueError`` (HTTP 422) naming the field.
    """
    editable = ", ".join(spec.path for spec in EDITABLE_FIELDS[policy_id])

    def walk(tree: dict[str, Any], node: dict[str, Any], node_base: Any, where: str) -> dict[str, Any]:
        cleaned: dict[str, Any] = {}
        for key, value in node.items():
            if not isinstance(key, str):
                raise ValueError(f"{where} 包含非字符串键 {key!r}；所有策略字段名必须是字符串")
            if key.startswith("_"):
                raise ValueError(
                    f"{where}.{key} 是内部只读字段，不能写入覆盖文件；"
                    f"{policy_id} 网页可改的字段只有：{editable}"
                )
            spec = tree.get(key)
            if spec is None:
                if isinstance(node_base, dict) and key in node_base:
                    if _same_value(value, node_base[key]):
                        continue
                    raise ValueError(
                        f"{where}.{key} 是只读字段，只能在策略文件里修改；"
                        f"{policy_id} 网页可改的字段只有：{editable}"
                    )
                raise ValueError(
                    f"{where}.{key} 是未知字段；"
                    f"{policy_id} 网页可改的字段只有：{editable}"
                )
            if isinstance(spec, EditableField):
                cleaned[key] = _checked_leaf(spec, f"{where}.{key}", value)
                continue
            if not isinstance(value, dict):
                raise ValueError(f"{where}.{key} 必须是对象，收到 {type(value).__name__}")
            nested = walk(
                spec,
                value,
                node_base.get(key) if isinstance(node_base, dict) else None,
                f"{where}.{key}",
            )
            if nested:
                cleaned[key] = nested
        return cleaned

    return walk(EDITABLE_TREES[policy_id], parsed, base, policy_id)


def _restore_file_preimages(preimages: list[tuple[Path, bytes | None]]) -> None:
    """Best-effort rollback of local YAML override files to their captured pre-images."""
    for target, pre in reversed(preimages):
        try:
            if pre is None:
                target.unlink(missing_ok=True)
            else:
                _atomic_write_bytes(target, pre)
        except OSError:
            pass


def _apply_file_ops_with_rollback(ops: list[tuple[Path, str | None]]) -> list[tuple[Path, bytes | None]]:
    """Apply ``(path, text_or_none)`` local YAML writes/deletes and return pre-images."""
    preimages: list[tuple[Path, bytes | None]] = []
    try:
        for target, text in ops:
            pre = target.read_bytes() if target.exists() else None
            preimages.append((target, pre))
            if text is None:
                target.unlink(missing_ok=True)
            else:
                _atomic_write_lf(target, text)
    except Exception:
        _restore_file_preimages(preimages)
        raise
    return preimages


def _split_editable(
    policy_id: str, override: dict[str, Any], base: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, str]]:
    """An override divided into what the contract allows and what it does not.

    Returns the allowed part, and every other field by dotted path with the reason it is
    not allowed (``read_only_field``, ``unknown_field`` or ``invalid_value``). A valid value
    is kept as it is stored; nothing is reformatted.
    """
    legal: dict[str, Any] = {}
    stripped: dict[str, str] = {}

    def put(path: tuple[str, ...], value: Any) -> None:
        node = legal
        for part in path[:-1]:
            node = node.setdefault(part, {})
        node[path[-1]] = copy.deepcopy(value)

    def walk(tree: dict[str, Any], node: Any, node_base: Any, where: str, path: tuple[str, ...]) -> None:
        if not isinstance(node, dict):
            stripped[where or policy_id] = REASON_INVALID
            return
        for key, value in node.items():
            field_path = f"{where}.{key}" if where else str(key)
            spec = tree.get(key)
            if spec is None:
                declared = isinstance(node_base, dict) and key in node_base
                stripped[field_path] = REASON_READ_ONLY if declared else REASON_UNKNOWN
                continue
            if isinstance(spec, EditableField):
                try:
                    _checked_leaf(spec, f"{policy_id}.{field_path}", value)
                except ValueError:
                    stripped[field_path] = REASON_INVALID
                    continue
                put((*path, key), value)
                continue
            walk(
                spec,
                value,
                node_base.get(key) if isinstance(node_base, dict) else None,
                field_path,
                (*path, key),
            )

    walk(EDITABLE_TREES[policy_id], override, base, "", ())
    return legal, stripped


#: Stored on a migrated override whose recorded version differed from the policy's current
#: version: a field it still overrides may be an intentional edit or a stale copy of an
#: older default, and nothing can tell the two apart from the row alone.
LEGACY_SNAPSHOT_FLAG = "_legacy_snapshot"


def _flatten_leaf_values(data: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    """Flatten a nested dict into `{dotted_leaf_path: value}`, skipping `_` metadata keys."""
    out: dict[str, Any] = {}
    for key, value in data.items():
        if key.startswith("_"):
            continue
        path = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict) and value:
            out.update(_flatten_leaf_values(value, path))
        else:
            out[path] = value
    return out


def _confirmed_override_values(conn: Any, policy_id: str) -> dict[str, Any]:
    """Latest leaf values explicitly confirmed by the user since the last reset or migration boundary."""
    rows = conn.execute(
        """
        SELECT event_type, payload_json FROM audit_events
        WHERE entity_type = 'policy' AND entity_id = ?
          AND event_type IN ('policy_override_updated', 'policy_override_reset', 'policy_override_migrated')
        ORDER BY rowid ASC
        """,
        (policy_id,),
    ).fetchall()
    confirmed: dict[str, Any] = {}
    for row in rows:
        if row["event_type"] in ("policy_override_reset", "policy_override_migrated"):
            confirmed.clear()
            continue
        try:
            payload = json.loads(row["payload_json"] or "{}")
        except Exception:
            continue
        if isinstance(payload, dict) and isinstance(payload.get("patch"), dict):
            confirmed.update(_flatten_leaf_values(payload["patch"]))
    return confirmed


def _split_by_confirmed_values(
    data: dict[str, Any], confirmed_values: dict[str, Any], prefix: str = ""
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Split a nested dict into `(kept, quarantined)` keeping only leaf entries whose value matches confirmation."""
    kept: dict[str, Any] = {}
    quarantined: dict[str, Any] = {}
    for key, value in data.items():
        if key.startswith("_"):
            continue
        path = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict) and value:
            k_sub, q_sub = _split_by_confirmed_values(value, confirmed_values, path)
            if k_sub:
                kept[key] = k_sub
            if q_sub:
                quarantined[key] = q_sub
        elif path in confirmed_values and confirmed_values[path] == value:
            kept[key] = value
        else:
            quarantined[key] = value
    return kept, quarantined


def _string_list(value: Any) -> list[str]:
    """The non-empty strings of a list field; anything else reads as an empty list."""
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if isinstance(item, str) and item.strip()]


def _render_thinking_entry(entry: Any) -> str:
    """One ``thinking_framework`` entry as a readable sentence.

    A string is carried as it is. A structured ``{id, when, action, done_when}`` entry
    becomes "when：action（收口：done_when）", dropping the parts it does not state.
    """
    if isinstance(entry, str):
        return entry.strip()
    if not isinstance(entry, dict):
        return str(entry).strip()
    when = str(entry.get("when") or "").strip()
    action = str(entry.get("action") or "").strip()
    done = str(entry.get("done_when") or "").strip()
    text = "：".join(part for part in (when, action) if part)
    return f"{text}（收口：{done}）" if done else text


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
        # A web update is read-merge-write on one local YAML file: two requests for the
        # same policy take turns under this lock, and SQLite's write transaction
        # (``BEGIN IMMEDIATE``) takes turns for two engines on one data directory.
        self._write_lock = threading.Lock()
        # Opening a store whose local overrides predate the contract brings them in line once.
        self.migrate_legacy_overrides()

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

    def _read_all_local_overrides_raw_uncached(self) -> dict[str, Any]:
        """Every parseable local override file by policy id, read straight from disk."""
        found: dict[str, Any] = {}
        for policy_id, path in self._local_override_files():
            document, error = _parse_local_override(path)
            if error:
                # Not deleted and not rewritten: a file nobody could read is left for its owner.
                logger.warning("Local policy override %s is left as it is: %s", path.name, error)
                continue
            found[policy_id] = document
        return found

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
        """The site profile a public export may show: the built-in default file alone.

        The external override directory is never read here, whatever it holds under
        ``site.yaml``: a private motto, owner name or subtitle belongs to the local portal
        (``load_site_profile``), not to a public export. Only the whitelisted keys of the
        brand block and of each loop step are returned, and only when they hold text.
        """
        doc = self._load_yaml_if_exists(BUNDLED_PROFILE_DIR / "site.yaml")
        brand = doc.get("brand") if isinstance(doc.get("brand"), dict) else {}

        def _text(value: Any) -> str | None:
            return value.strip() if isinstance(value, str) and value.strip() else None

        def _step_value(key: str, value: Any) -> Any:
            if key == "step":
                return value if isinstance(value, int) and not isinstance(value, bool) else None
            return _text(value)

        public: dict[str, Any] = {
            "brand": {key: text for key in PUBLIC_SITE_BRAND_KEYS if (text := _text(brand.get(key)))}
        }
        steps = doc.get("loop_steps") if isinstance(doc.get("loop_steps"), list) else []
        public["loop_steps"] = [
            {key: val for key in PUBLIC_SITE_STEP_KEYS if (val := _step_value(key, step.get(key))) is not None}
            for step in steps
            if isinstance(step, dict)
        ]
        return public

    # ---------------- loading ----------------

    def _policy_documents(self, directory: Path) -> list[tuple[str, dict[str, Any]]]:
        """The policy files of one directory, in name order, as ``(policy_id, document)``.

        One rule for every directory, built-in or external: a YAML mapping that declares a
        non-empty ``policy_id`` is a policy, and nothing else is. A file without one has no
        identity to merge by, whatever its name says — ``project_mappings.yaml``, a stray
        ``notes.yaml`` and an empty file all contribute nothing.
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
            # Both `override_dir/policies/*.yaml` and flat `override_dir/*.yaml`, under the
            # same rule as the built-in directory.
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

        Besides ``_source``, each document says what the local override layer holds for it:

        - ``_override_fields``: the dotted leaf paths whose value in effect differs from the
          YAML layers below (what the local layer is still deciding);
        - ``_has_ui_override``: whether a local override file is stored for the policy,
          whatever its values — one that merely repeats the YAML is stored all the same and
          takes effect again as soon as the YAML moves;
        - ``_ui_override_fields``: the dotted leaf paths that stored file holds;
        - ``_override_legacy``: the stored file still carries a legacy-snapshot marker awaiting
          migration/quarantine and is not allowed to override the upgraded YAML below;
        - ``_override_error``: why the stored file is not in force at all (it could not be
          read or parsed), present only then.
        """
        policies = self._base_policies()
        for doc in policies.values():
            doc["_override_fields"] = []
            doc["_has_ui_override"] = False
            doc["_ui_override_fields"] = []

        local_overrides, local_errors = self._get_local_overrides()
        for pid, err in local_errors.items():
            base = policies.get(pid)
            if base is not None:
                base["_override_error"] = err

        for pid, override in local_overrides.items():
            base = policies.get(pid)
            # A web override for a policy no lower layer declares is not a policy: there is
            # nothing under it to customize. It is never surfaced as one.
            if base is None or not isinstance(override, dict):
                continue
            saved_fields = _leaf_paths(override)
            base["_has_ui_override"] = bool(saved_fields)
            base["_ui_override_fields"] = saved_fields
            if override.get(LEGACY_SNAPSHOT_FLAG):
                # An unconfirmed legacy-marked row (from an older migration) must never silently
                # shadow the upgraded YAML layers below, even if read before migration runs.
                if saved_fields:
                    base["_override_legacy"] = True
                continue
            # Only what differs from the lower layers is applied, and the doc names those
            # leaf paths: a reader can see exactly which field the web layer still decides.
            sparse = _sparse_override(base, override)
            if sparse:
                policies[pid] = deep_merge(base, sparse)
                policies[pid]["policy_id"] = pid
                policies[pid]["_source"] = "ui_override"
                policies[pid]["_override_fields"] = _leaf_paths(sparse)
        return policies

    def migrate_legacy_overrides(self) -> list[dict[str, Any]]:
        """Bring local override YAML files in line with the web-editable contract, once.

        One ``BEGIN IMMEDIATE`` transaction coordinates the SQLite audit ledger and local
        YAML file writes: audit events are recorded first and file mutations roll back to
        captured pre-images if anything fails, while the read cache is dropped only after
        the commit. What happens to each `<data_dir>/policies/<id>.yaml` file depends on
        what it holds:

        - **Orphan** — no policy file declares its ``policy_id`` any more (or the YAML is
          not a mapping): the file is removed and ``policy_override_retired`` keeps it.
        - **Whole snapshot / legacy-marked file** — carries the ``policy_id`` key or the
          ``_legacy_snapshot`` marker. What repeats the lower layers is dropped; cross-
          version or legacy-marked unconfirmed fields are quarantined into the ledger.
        - **Sparse, but holding** a read-only/unknown/invalid field: stripped with reasons.

        Idempotent: a second pass writes nothing. Returns the events it wrote.
        """
        events: list[dict[str, Any]] = []
        with self._write_lock:
            preimages: list[tuple[Path, bytes | None]] = []
            try:
                with self.db.write_tx() as conn:
                    stored = self._read_all_local_overrides_raw_uncached()
                    base_policies = self._base_policies() if stored else {}
                    file_ops: list[tuple[Path, str | None]] = []
                    for pid, row in stored.items():
                        target = self.local_override_path(pid)
                        if not isinstance(row, dict):
                            self._retire_override(conn, pid, row, "not_an_object", events)
                            file_ops.append((target, None))
                            continue
                        base = base_policies.get(pid)
                        if base is None:
                            self._retire_override(conn, pid, row, "no_policy_below", events)
                            file_ops.append((target, None))
                            continue
                        legacy = "policy_id" in row
                        legacy_marked = bool(row.get(LEGACY_SNAPSHOT_FLAG))
                        if legacy:
                            content = {k: v for k, v in row.items() if not k.startswith("_")}
                            sparse = _sparse_override(base, content)
                            dropped = _dropped_leaf_paths(content, sparse)
                            snapshot_version = row.get("version")
                            version_changed = snapshot_version is not None and snapshot_version != base.get("version")
                        elif legacy_marked:
                            content = {k: v for k, v in row.items() if not k.startswith("_")}
                            sparse = _sparse_override(base, content)
                            dropped = _dropped_leaf_paths(content, sparse)
                            snapshot_version = None
                            version_changed = True
                        else:
                            sparse = dict(row)
                            dropped = []
                            snapshot_version = None
                            version_changed = False
                        fields = {k: v for k, v in sparse.items() if not k.startswith("_")}
                        kept, stripped = _split_editable(pid, fields, base)
                        if not legacy and not legacy_marked and not stripped:
                            continue  # already a sparse override the contract allows
                        quarantined_fields: list[str] = []
                        if ((legacy and version_changed) or legacy_marked) and kept:
                            confirmed_values = _confirmed_override_values(conn, pid) if legacy_marked else {}
                            if confirmed_values:
                                kept, quarantined_map = _split_by_confirmed_values(kept, confirmed_values)
                                quarantined_fields = _leaf_paths(quarantined_map)
                            else:
                                quarantined_fields = _leaf_paths(kept)
                                kept = {}
                        stored_row = dict(kept)
                        file_ops.append((target, _dump_policy_yaml(stored_row) if stored_row else None))
                        kept_paths = _leaf_paths(kept)
                        event = {
                            "policy_id": pid,
                            "event_type": "policy_override_migrated",
                            "kept_fields": kept_paths,
                            "dropped_fields": dropped,
                            "stripped_fields": stripped,
                            "quarantined_fields": quarantined_fields,
                            "quarantined_for_confirmation": bool(quarantined_fields),
                            "snapshot_version": snapshot_version,
                            "current_version": base.get("version"),
                            "version_changed": version_changed,
                            "previous_snapshot": copy.deepcopy(row),
                        }
                        self.db.insert_audit_event(
                            conn,
                            entity_type="policy",
                            entity_id=pid,
                            event_type="policy_override_migrated",
                            actor="policy_engine",
                            summary=(
                                f"策略 {pid} 的网页覆盖已按网页可改字段清单迁移：保留 {len(kept_paths)} 个字段，"
                                f"隔离待确认 {len(quarantined_fields)} 个跨版本旧字段，"
                                f"丢弃 {len(dropped)} 个与下层相同的字段，"
                                f"剥离 {len(stripped)} 个不允许的字段"
                            ),
                            payload={k: v for k, v in event.items() if k not in {"policy_id", "event_type"}},
                        )
                        events.append(event)
                    if file_ops:
                        preimages = _apply_file_ops_with_rollback(file_ops)
            except Exception:
                if preimages:
                    _restore_file_preimages(preimages)
                raise
        if events:
            self.invalidate_cache()
        return events

    def _retire_override(
        self, conn: Any, policy_id: str, row: Any, reason: str, events: list[dict[str, Any]]
    ) -> None:
        """Record retirement of an orphan/malformed local override file on the audit ledger."""
        event = {
            "policy_id": policy_id,
            "event_type": "policy_override_retired",
            "reason": reason,
            "previous_snapshot": copy.deepcopy(row),
        }
        self.db.insert_audit_event(
            conn,
            entity_type="policy",
            entity_id=policy_id,
            event_type="policy_override_retired",
            actor="policy_engine",
            summary=f"策略 {policy_id} 已没有下层策略文件，其网页覆盖作为幽灵策略移除，原值留在台账",
            payload={"reason": reason, "previous_snapshot": copy.deepcopy(row)},
        )
        events.append(event)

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
        }

    def list_policies_for_api(self) -> dict[str, dict[str, Any]]:
        """Effective policies enriched with ``effective_yaml``, ``override_yaml`` and ``override_path``."""
        return {
            pid: self.format_policy_for_api(pid, doc)
            for pid, doc in self.list_policies().items()
        }

    # ---------------- the web layer (layer-3 local YAML) ----------------

    def update_policy(self, policy_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        """Persist a typed, sparse local YAML override for one policy.

        Writes `<data_dir>/policies/<policy_id>.yaml` atomically with LF endings (never
        touching ``profile.override_dir``). Validates against ``EDITABLE_FIELDS`` and
        ``core/privacy.py`` before mutating disk or audit ledger.
        """
        if policy_id not in EDITABLE_FIELDS:
            raise ValueError(f"未知策略 '{policy_id}'：网页可编辑的策略只有 {', '.join(EDITABLE_POLICY_IDS)}")
        if not isinstance(patch, dict):
            raise ValueError(f"{policy_id} 的网页覆盖必须是对象，收到 {type(patch).__name__}")
        current = self.get_policy(policy_id)
        if current is None:
            raise ValueError(f"{policy_id} 未加载：没有策略文件声明这个 policy_id")
        if "policy_id" in patch:
            if str(patch["policy_id"]) != policy_id:
                raise ValueError(
                    f"{policy_id}.policy_id 与请求的策略 '{patch['policy_id']}' 不一致："
                    "策略标识由请求路径决定，请求体不能修改"
                )
        cleaned = _validated_patch(policy_id, {k: v for k, v in patch.items() if k != "policy_id"}, current)
        if not cleaned:
            raise ValueError(f"{policy_id} 的请求里没有可更新的字段")
        _check_privacy_in_value(policy_id, cleaned)
        target = self.local_override_path(policy_id)

        with self._write_lock:
            preimages: list[tuple[Path, bytes | None]] = []
            try:
                with self.db.write_tx() as conn:
                    base = self._base_policies().get(policy_id) or {}
                    _, existing, _ = self._read_local_override_file(policy_id)
                    existing_legacy_marked = isinstance(existing, dict) and bool(existing.get(LEGACY_SNAPSHOT_FLAG))
                    stored_fields = (
                        {k: v for k, v in existing.items() if not k.startswith("_")}
                        if isinstance(existing, dict)
                        else {}
                    )
                    previous = _sparse_override(base, stored_fields)
                    legal, carried_out = _split_editable(policy_id, stored_fields, base)
                    if existing_legacy_marked:
                        confirmed_values = _confirmed_override_values(conn, policy_id)
                        legal, quarantined_map = _split_by_confirmed_values(legal, confirmed_values)
                        quarantined_fields = _leaf_paths(quarantined_map)
                        self.db.insert_audit_event(
                            conn,
                            entity_type="policy",
                            entity_id=policy_id,
                            event_type="policy_override_migrated",
                            actor="policy_engine",
                            summary=(
                                f"策略 {policy_id} 在更新前隔离了 {len(quarantined_fields)} 个未确认的遗留快照字段"
                            ),
                            payload={
                                "kept_fields": _leaf_paths(legal),
                                "dropped_fields": [],
                                "stripped_fields": carried_out,
                                "quarantined_fields": quarantined_fields,
                                "quarantined_for_confirmation": bool(quarantined_fields),
                                "snapshot_version": None,
                                "current_version": base.get("version"),
                                "version_changed": True,
                                "previous_snapshot": copy.deepcopy(existing),
                            },
                        )
                        previous = _sparse_override(base, legal)
                    stored = _sparse_override(base, deep_merge(legal, cleaned))
                    self.db.insert_audit_event(
                        conn,
                        entity_type="policy",
                        entity_id=policy_id,
                        event_type="policy_override_updated",
                        actor="policy_engine",
                        summary=f"策略 {policy_id} 的网页覆盖更新了 {len(cleaned)} 个字段：{', '.join(sorted(cleaned))}",
                        payload={
                            "fields": sorted(cleaned),
                            "patch": copy.deepcopy(cleaned),
                            "previous_override": previous,
                            "override_fields": sorted(k for k in stored if not k.startswith("_")),
                            "stripped_fields": carried_out,
                        },
                    )
                    preimages = _apply_file_ops_with_rollback(
                        [(target, _dump_policy_yaml(stored) if stored else None)]
                    )
            except Exception:
                if preimages:
                    _restore_file_preimages(preimages)
                raise
        self.invalidate_cache()
        return self.get_policy(policy_id)  # type: ignore[return-value]

    def update_policy_yaml(self, policy_id: str, raw_yaml: str) -> dict[str, Any]:
        """Parse, validate, privacy-check and atomically persist a local policy YAML override.

        Accepts either a sparse override YAML (editable fields only) or an edited full
        ``effective_yaml`` document. Only editable fields differing from the lower layers
        (`default` + read-only `profile.override_dir`) are written to
        `<data_dir>/policies/<policy_id>.yaml` with LF endings; when all editable fields
        match the lower layers (or YAML is empty), the local override file is removed.
        """
        if policy_id not in EDITABLE_FIELDS:
            raise ValueError(f"未知策略 '{policy_id}'：网页可编辑的策略只有 {', '.join(EDITABLE_POLICY_IDS)}")
        if not isinstance(raw_yaml, str):
            raise ValueError(f"{policy_id}.raw_yaml 必须是字符串，收到 {type(raw_yaml).__name__}")
        current = self.get_policy(policy_id)
        if current is None:
            raise ValueError(f"{policy_id} 未加载：没有策略文件声明这个 policy_id")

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
            parsed_dict: dict[str, Any] = {}
        elif isinstance(parsed, dict):
            parsed_dict = parsed
        else:
            raise ValueError(
                f"{policy_id} 的 YAML 顶层必须是键值映射（mapping），收到 {type(parsed).__name__}"
            )

        base_preview = self._base_policies().get(policy_id) or {}
        cleaned_preview = _validated_yaml_document(policy_id, parsed_dict, base_preview)
        _check_privacy_in_value(policy_id, cleaned_preview)
        target = self.local_override_path(policy_id)

        with self._write_lock:
            preimages: list[tuple[Path, bytes | None]] = []
            try:
                with self.db.write_tx() as conn:
                    base = self._base_policies().get(policy_id) or {}
                    cleaned = _validated_yaml_document(policy_id, parsed_dict, base)
                    _check_privacy_in_value(policy_id, cleaned)
                    _, existing, _ = self._read_local_override_file(policy_id)
                    stored_fields = (
                        {k: v for k, v in existing.items() if not k.startswith("_")}
                        if isinstance(existing, dict)
                        else {}
                    )
                    previous = _sparse_override(base, stored_fields)
                    stored = _sparse_override(base, cleaned)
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
                    preimages = _apply_file_ops_with_rollback(
                        [(target, _dump_policy_yaml(stored) if stored else None)]
                    )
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

        The mode never depends on how long the task text is: a one-line "fix the
        deploy" is an execution task and a three-paragraph question is not.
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
        if not policy.get("enabled", True):
            rendered = ""
        else:
            lines: list[str] = []
            if mode == "fast":
                fast = policy.get("fast", {})
                if isinstance(fast, dict) and fast.get("enabled", False):
                    tag = fast.get("tag", "[反偷懒·轻量]")
                    rules = "；".join(_string_list(fast.get("rules")))
                    if rules:
                        lines.append(f"{tag} {rules}")
                elif include_baseline:
                    baseline = policy.get("baseline", {})
                    if isinstance(baseline, dict) and baseline.get("enabled", True):
                        tag = baseline.get("tag", "[反偷懒·基线]")
                        rules = "；".join(_string_list(baseline.get("rules")))
                        if rules:
                            lines.append(f"{tag} {rules}")
            else:
                if include_baseline:
                    baseline = policy.get("baseline", {})
                    if isinstance(baseline, dict) and baseline.get("enabled", True):
                        tag = baseline.get("tag", "[反偷懒·基线]")
                        rules = "；".join(_string_list(baseline.get("rules")))
                        if rules:
                            lines.append(f"{tag} {rules}")
                if mode in {"execution", "deep"} and include_execution:
                    execution = policy.get("execution", {})
                    if isinstance(execution, dict) and execution.get("enabled", True):
                        tag = execution.get("tag", "[反偷懒·执行]")
                        rules = "；".join(_string_list(execution.get("rules")))
                        if rules:
                            lines.append(f"{tag} {rules}")
                if mode == "deep":
                    deep = policy.get("deep", {})
                    if isinstance(deep, dict) and deep.get("enabled", False):
                        tag = deep.get("tag", "[反偷懒·深审]")
                        rules = "；".join(_string_list(deep.get("rules")))
                        if rules:
                            lines.append(f"{tag} {rules}")
            rendered = "\n".join(lines)
        with self._cache_lock:
            self._rendered_card_cache[cache_key] = (sig, rendered)
        return rendered

    def render_user_preferences_card(self, mode: str | None = None) -> str:
        """The three-dimension collaboration card: address, expression, thinking, red lines.

        In ``fast`` mode only address and expression style are emitted to keep
        lightweight turns compact; ``None`` / ``baseline`` / ``execution`` / ``deep``
        emit the full card.

        Every list is read defensively: a malformed value stored by an older build reads
        as an empty section instead of being joined character by character.
        """
        tier = "fast" if mode == "fast" else "full"
        cache_key = ("user_preferences", tier)
        sig = self._policy_render_signature()
        with self._cache_lock:
            cached = self._rendered_card_cache.get(cache_key)
            if cached is not None and cached[0] == sig:
                return cached[1]
        prefs = self.get_policy("user_preferences") or {}
        if not prefs.get("enabled", True):
            rendered = ""
        else:
            parts: list[str] = []
            address = prefs.get("address_as")
            if isinstance(address, str) and address.strip():
                parts.append(f"[协作对象] 称呼：{address.strip()}")
            styles = _string_list(prefs.get("expression_style"))
            if styles:
                parts.append("[表达偏好] " + "；".join(styles))
            if tier == "full":
                thinking = prefs.get("thinking_framework")
                thinking_lines = (
                    [_render_thinking_entry(entry) for entry in thinking]
                    if isinstance(thinking, list)
                    else []
                )
                thinking_lines = [line for line in thinking_lines if line]
                if thinking_lines:
                    parts.append("[思考判断] " + "；".join(thinking_lines))
                redlines = _string_list(prefs.get("non_negotiables"))
                if redlines:
                    parts.append("[协作红线] " + "；".join(redlines))
            rendered = "\n".join(parts)
        with self._cache_lock:
            self._rendered_card_cache[cache_key] = (sig, rendered)
        return rendered

    def runtime_consumers(self, policy_id: str) -> list[str]:
        """The runtime modules that read this policy (empty when nothing does)."""
        return list(RUNTIME_CONSUMERS.get(policy_id, ()))

    def get_hard_gates(self) -> dict[str, Any]:
        return self.get_policy("hard_gates") or {}
