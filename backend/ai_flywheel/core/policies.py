from __future__ import annotations

import copy
import json
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from ai_flywheel.config import FlywheelConfig, deep_merge
from ai_flywheel.storage.db import FlywheelDB

UI_OVERRIDE_CACHE_TTL_SECONDS = 5.0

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

#: The built-in default policies a public snapshot may carry, as metadata only. A public
#: export is a whitelist, never "everything except one id": a private override, a web
#: override or a custom policy has no way into it.
PUBLIC_DEFAULT_POLICY_IDS: tuple[str, ...] = ("anti_laziness", "hard_gates")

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
    """True when two policy values are equal, treating ``True`` and ``1`` as different."""
    return type(left) is type(right) and left == right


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

    Merge precedence (lowest -> highest):
      1. Built-in default profile (`./profile/policies/*.yaml`)
      2. Optional external override directory (e.g. private Home Repo `flywheel-profile/`)
      3. Runtime UI/API edits persisted in SQLite `policy_overrides` (sparse, typed)
    """

    def __init__(self, cfg: FlywheelConfig, db: FlywheelDB) -> None:
        self.cfg = cfg
        self.db = db
        self._cache_lock = threading.Lock()
        self._yaml_cache: dict[Path, tuple[int, int, dict[str, Any]]] = {}
        self._ui_overrides_cache: tuple[float, dict[str, dict[str, Any]]] | None = None
        self._ui_override_gen = 0
        self._rendered_card_cache: dict[tuple[Any, ...], tuple[Any, str]] = {}
        # A web update is read-merge-write on one row: two requests for the same policy
        # must take turns, or the later write would drop the field the earlier one saved.
        self._write_lock = threading.Lock()
        # Opening a store whose web overrides predate the contract brings them in line once.
        self.migrate_legacy_overrides()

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

    def _get_ui_overrides(self) -> dict[str, dict[str, Any]]:
        now = time.monotonic()
        with self._cache_lock:
            cached = self._ui_overrides_cache
            if cached is not None and (now - cached[0]) < UI_OVERRIDE_CACHE_TTL_SECONDS:
                return copy.deepcopy(cached[1])
            gen = self._ui_override_gen
        overrides = self.db.get_policy_overrides()
        with self._cache_lock:
            if self._ui_override_gen == gen:
                self._ui_overrides_cache = (time.monotonic(), overrides)
        return copy.deepcopy(overrides)

    def invalidate_cache(self) -> None:
        """Forget the cached web overrides, so the next read goes back to the store."""
        with self._cache_lock:
            self._ui_override_gen += 1
            self._ui_overrides_cache = None
            self._rendered_card_cache.clear()

    def _policy_render_signature(self) -> tuple[Any, ...]:
        """Lightweight signature of policy YAML files and UI override cache generation."""
        dirs: list[Path] = [self.cfg.default_profile_path / "policies"]
        if self.cfg.override_profile_path:
            dirs.append(self.cfg.override_profile_path / "policies")
            dirs.append(self.cfg.override_profile_path)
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
        now = time.monotonic()
        with self._cache_lock:
            cached = self._ui_overrides_cache
            if cached is not None and (now - cached[0]) < UI_OVERRIDE_CACHE_TTL_SECONDS:
                ui_token: Any = (self._ui_override_gen, cached[0])
            else:
                ui_token = None
        if ui_token is None:
            # Refresh UI override cache once so consecutive renders hit the cache.
            self._get_ui_overrides()
            with self._cache_lock:
                cached = self._ui_overrides_cache
                ui_token = (self._ui_override_gen, cached[0] if cached is not None else -1.0)
        return (tuple(file_sigs), ui_token)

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

        Besides ``_source``, each document says what the web layer holds for it:

        - ``_override_fields``: the dotted leaf paths whose value in effect differs from the
          YAML layers below (what the web layer is still deciding);
        - ``_has_ui_override``: whether a web override row is stored for the policy, whatever
          its values — one that merely repeats the YAML is stored all the same and takes
          effect again as soon as the YAML moves;
        - ``_ui_override_fields``: the dotted leaf paths that stored row holds;
        - ``_override_legacy``: the stored row still carries a legacy-snapshot marker awaiting
          migration/quarantine and is not allowed to override the upgraded YAML below.
        """
        policies = self._base_policies()
        for doc in policies.values():
            doc["_override_fields"] = []
            doc["_has_ui_override"] = False
            doc["_ui_override_fields"] = []

        for pid, override in self._get_ui_overrides().items():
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
        """Bring the stored web overrides in line with the web-editable contract, once.

        One ``BEGIN IMMEDIATE`` transaction reads every row, decides and writes: a row and
        its audit event commit or roll back together, and the read cache is dropped only
        after the commit. What happens to a row depends on what it is:

        - **Orphan** — no policy file declares its ``policy_id`` any more (a policy retired
          from the profile, or one only an older build invented): a ghost policy nothing can
          trace. The row is deleted and ``policy_override_retired`` keeps it as it was.
        - **Whole snapshot / legacy-marked row** — carries the ``policy_id`` key an older build
          stored with the whole merged policy, or the ``_legacy_snapshot`` marker left by an
          earlier migration. What merely repeats the lower layers is dropped. For a same-version
          whole snapshot, differing editable fields are kept; for a cross-version whole snapshot
          or a ``_legacy_snapshot``-marked row, differing fields cannot be told apart from stale
          copies of older defaults, so only leaf values matching an explicit ``policy_override_updated``
          confirmation after the last reset/migration boundary are kept, while all unconfirmed
          fields are quarantined into ``policy_override_migrated`` (leaving the upgraded YAML in
          force until re-applied).
        - **Sparse, but holding** a field the web may not change or a value that does not
          fit its field: those are stripped and the rest kept.

        Every rewrite records ``policy_override_migrated`` with the row as it was, what was
        kept, what was dropped for repeating the lower layers and what was stripped with the
        reason, so the change can be undone by hand from the ledger. Idempotent: a second
        pass over a migrated store writes nothing. Returns the events it wrote.
        """
        events: list[dict[str, Any]] = []
        with self._write_lock:
            with self.db.write_tx() as conn:
                stored = self.db.read_policy_overrides(conn)
                base_policies = self._base_policies() if stored else {}
                for pid, row in stored.items():
                    if not isinstance(row, dict):
                        # Not a mapping at all: a list, a scalar or nothing to merge from.
                        self._retire_override(conn, pid, row, "not_an_object", events)
                        continue
                    base = base_policies.get(pid)
                    if base is None:
                        self._retire_override(conn, pid, row, "no_policy_below", events)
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
                    # A whole snapshot saved against an older policy version — or a row still
                    # carrying `_legacy_snapshot: true` from an earlier migration — cannot
                    # distinguish a real user customization from a stale copy of an older
                    # default. Quarantine unconfirmed differing fields into the migration audit
                    # ledger instead of silently overriding the upgraded YAML; any field
                    # explicitly confirmed by a subsequent `policy_override_updated` audit
                    # event (not later reset) is preserved cleanly without the legacy flag.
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
                    if stored_row:
                        self.db.write_policy_override(conn, pid, stored_row)
                    else:
                        self.db.delete_policy_override_row(conn, pid)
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
                        # The row as it was, so the rewrite can be undone by hand from the ledger.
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
        if events:
            self.invalidate_cache()
        return events

    def _retire_override(
        self, conn: Any, policy_id: str, row: Any, reason: str, events: list[dict[str, Any]]
    ) -> None:
        """Delete an orphan override row and keep it on the ledger."""
        self.db.delete_policy_override_row(conn, policy_id)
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

    def list_public_default_policies(self) -> dict[str, dict[str, Any]]:
        """The built-in default public policies, as metadata only.

        Reads nothing but the built-in default directory, and only the whitelisted ids:
        no external override, no web override, no custom policy. This is the single
        source of the ``policies`` block of a public snapshot.
        """
        public: dict[str, dict[str, Any]] = {}
        for pid, doc in self._policy_documents(BUNDLED_PROFILE_DIR / "policies"):
            if pid not in PUBLIC_DEFAULT_POLICY_IDS:
                continue
            entry = {
                key: doc[key]
                for key in ("policy_id", "name", "version", "description", "enabled")
                if key in doc
            }
            entry["policy_id"] = pid
            entry["_source"] = "default"
            public[pid] = entry
        return public

    def get_policy(self, policy_id: str) -> dict[str, Any] | None:
        return self.list_policies().get(policy_id)

    # ---------------- the web layer ----------------

    def update_policy(self, policy_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        """Persist a typed, sparse web override for one policy.

        The patch may name the policy's editable fields (``EDITABLE_FIELDS``) and nothing
        else; each value is checked against the contract for that field alone. An unknown
        policy, a read-only or unknown key, or a value that does not fit raises
        ``ValueError`` (the route answers 422) and nothing is written. Only the patch is
        stored, merged into the sparse override already there — never the whole merged
        policy: a field the patch leaves out keeps following the YAML layers below.

        The read, the merge, the write and the audit event are one ``BEGIN IMMEDIATE``
        transaction: two writers (in one process or two) take turns on the row, and a
        failure anywhere leaves the store and the read cache as they were.
        """
        if policy_id not in EDITABLE_FIELDS:
            raise ValueError(f"未知策略 '{policy_id}'：网页可编辑的策略只有 {', '.join(EDITABLE_POLICY_IDS)}")
        if not isinstance(patch, dict):
            raise ValueError(f"{policy_id} 的网页覆盖必须是对象，收到 {type(patch).__name__}")
        current = self.get_policy(policy_id)
        if current is None:
            raise ValueError(f"{policy_id} 未加载：没有策略文件声明这个 policy_id")
        if "policy_id" in patch:
            # The identity of a policy is named by the request, not set by the patch: the
            # stored row never carries it, so it is never mistaken for a whole snapshot.
            if str(patch["policy_id"]) != policy_id:
                raise ValueError(
                    f"{policy_id}.policy_id 与请求的策略 '{patch['policy_id']}' 不一致："
                    "策略标识由请求路径决定，请求体不能修改"
                )
        cleaned = _validated_patch(policy_id, {k: v for k, v in patch.items() if k != "policy_id"}, current)
        if not cleaned:
            raise ValueError(f"{policy_id} 的请求里没有可更新的字段")

        with self._write_lock:
            with self.db.write_tx() as conn:
                base = self._base_policies().get(policy_id) or {}
                existing = self.db.read_policy_overrides(conn).get(policy_id)
                existing_legacy_marked = isinstance(existing, dict) and bool(existing.get(LEGACY_SNAPSHOT_FLAG))
                stored_fields = (
                    {k: v for k, v in existing.items() if not k.startswith("_")}
                    if isinstance(existing, dict)
                    else {}
                )
                previous = _sparse_override(base, stored_fields)
                # What an older build left in the row and the contract does not allow is not carried forward.
                legal, carried_out = _split_editable(policy_id, stored_fields, base)
                if existing_legacy_marked:
                    # Quarantine unconfirmed fields from a legacy-marked row in the same transaction
                    # before applying the new patch, and clear the legacy flag so the confirmed update
                    # takes effect immediately without dragging unconfirmed stale values along.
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
                # A field the patch sets back to the value of the layers below stops overriding it.
                stored = _sparse_override(base, deep_merge(legal, cleaned))
                if stored:
                    self.db.write_policy_override(conn, policy_id, stored)
                else:
                    self.db.delete_policy_override_row(conn, policy_id)
                # On the ledger: a web edit changes what every later session is told.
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
                        # Set only when the stored row still held a field the contract forbids.
                        "stripped_fields": carried_out,
                    },
                )
        self.invalidate_cache()
        return self.get_policy(policy_id)  # type: ignore[return-value]

    def reset_policy(self, policy_id: str) -> dict[str, Any] | None:
        """Clear the web customization of one policy; the YAML layers below stay in force.

        The stored row is deleted whenever there is one, also when its values happen to
        equal the YAML today: left in place it would take effect again with the next YAML
        change. The returned document carries ``_source``: the layer that is in force
        afterwards.
        """
        cleared = False
        with self._write_lock:
            with self.db.write_tx() as conn:
                previous = self.db.read_policy_overrides(conn).get(policy_id)
                # Whenever a row is stored, also when its values equal the YAML today.
                if previous is not None:
                    fields = (
                        {k: v for k, v in previous.items() if not str(k).startswith("_")}
                        if isinstance(previous, dict)
                        else {}
                    )
                    self.db.delete_policy_override_row(conn, policy_id)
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
                    cleared = True
        if cleared:
            self.invalidate_cache()
        return self.get_policy(policy_id)

    # ---------------- what the policies say ----------------

    def determine_anti_laziness_mode(self, task: str, requested_mode: str | None = None) -> str:
        """Pick the injection mode: execution only when asked for or triggered by a keyword.

        The mode never depends on how long the task text is: a one-line "fix the
        deploy" is an execution task and a three-paragraph question is not.
        """
        if requested_mode in {"baseline", "execution"}:
            return requested_mode
        policy = self.get_policy("anti_laziness") or {}
        exec_cfg = policy.get("execution")
        keywords = exec_cfg.get("trigger_keywords", []) if isinstance(exec_cfg, dict) else []
        if not isinstance(keywords, list):
            return "baseline"
        lower_task = task.lower()
        for kw in keywords:
            token = str(kw).strip().lower()
            if token and token in lower_task:
                return "execution"
        return "baseline"

    def render_anti_laziness_card(self, mode: str, *, include_baseline: bool = True) -> str:
        cache_key = ("anti_laziness", mode, bool(include_baseline))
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
            if include_baseline:
                baseline = policy.get("baseline", {})
                if isinstance(baseline, dict) and baseline.get("enabled", True):
                    tag = baseline.get("tag", "[反偷懒·基线]")
                    rules = "；".join(_string_list(baseline.get("rules")))
                    if rules:
                        lines.append(f"{tag} {rules}")
            if mode == "execution":
                execution = policy.get("execution", {})
                if isinstance(execution, dict) and execution.get("enabled", True):
                    tag = execution.get("tag", "[反偷懒·执行]")
                    rules = "；".join(_string_list(execution.get("rules")))
                    if rules:
                        lines.append(f"{tag} {rules}")
            rendered = "\n".join(lines)
        with self._cache_lock:
            self._rendered_card_cache[cache_key] = (sig, rendered)
        return rendered

    def render_user_preferences_card(self) -> str:
        """The three-dimension collaboration card: address, expression, thinking, red lines.

        Every list is read defensively: a malformed value stored by an older build reads
        as an empty section instead of being joined character by character.
        """
        cache_key = ("user_preferences",)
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
