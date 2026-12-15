"""Low-level policy YAML I/O, strict parsing, privacy gating, and card renderers."""
from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path
from typing import Any

import yaml

from ai_flywheel.core.privacy import SecretLeakError, find_secret_shape, has_private_tags

#: A policy id is also a file name of its local override: one safe segment, never a path.
_SAFE_POLICY_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
#: The largest raw YAML document the editor may save: a policy is a few kilobytes.
MAX_RAW_YAML_CHARS = 256_000

#: The shipped default profile directory bundled with this package. Public exports
#: ALWAYS read from here — never from a user-customized ``profile.default_dir`` or
#: ``profile.override_dir`` — so pointing ``default_dir`` at a private profile can
#: never leak private brand copy through ``/llms.txt``.
BUNDLED_PROFILE_DIR: Path = Path(__file__).resolve().parents[3] / "profile"

#: YAML files that live in the root of an external override directory and belong to other
#: loaders, never to the policy set: the site profile, the taxonomy and the workspace->project
#: mappings (read by the triage configuration loader alone). Excluded by reserved filename
#: unconditionally, even if a file happens to carry a ``policy_id`` key.
NON_POLICY_ROOT_FILES = frozenset({"site.yaml", "taxonomy.yaml", "project_mappings.yaml"})

#: Whitelisted brand keys of the built-in default site profile exposed in ``/llms.txt``.
PUBLIC_SITE_BRAND_KEYS: tuple[str, ...] = (
    "name",
    "tagline",
    "motto",
    "subtitle",
    "owner_display",
    "mcp_prefix",
    "version",
)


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
            dumped = yaml.safe_dump(
                data, allow_unicode=True, sort_keys=False, width=4096, default_style='"'
            )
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


def _apply_file_ops_with_rollback(
    ops: list[tuple[Path, str | None]],
) -> list[tuple[Path, bytes | None]]:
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


def _check_privacy_in_text(policy_id: str, text: str, where: str = "") -> None:
    """Reject credentials and ``<private>`` blocks before writing or previewing a policy override."""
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
    """Recursively scan strings (and mapping keys) in a policy mapping for credentials/privacy leaks."""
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


# ---------------- pure card & summary renderers ----------------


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


def render_anti_laziness_text(
    policy: dict[str, Any],
    mode: str,
    *,
    include_baseline: bool = True,
    include_execution: bool = True,
) -> str:
    """Render the injected anti-laziness card for one policy document and mode."""
    if not policy.get("enabled", True):
        return ""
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
    return "\n".join(lines)


def render_user_preferences_text(prefs: dict[str, Any], mode: str | None = None) -> str:
    """Render the injected collaboration preferences card for one policy document."""
    if not prefs.get("enabled", True):
        return ""
    tier = "fast" if mode == "fast" else "full"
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
    return "\n".join(parts)


def render_hard_gates_summary(policy: dict[str, Any]) -> str:
    """Summarize effective hard-gate readings for the console preview pane."""
    breaker = policy.get("retry_breaker") if isinstance(policy.get("retry_breaker"), dict) else {}
    gate = policy.get("outcome_gate") if isinstance(policy.get("outcome_gate"), dict) else {}
    enabled = bool(policy.get("enabled", True))
    breaker_enabled = bool(breaker.get("enabled", True))
    alert_at = breaker.get("alert_at_attempt")
    alert_str = str(alert_at) if alert_at is not None else "—"
    high_risk = policy.get("high_risk_patterns")
    high_risk_count = len(high_risk) if isinstance(high_risk, list) else 0
    cmd_tools = policy.get("command_tool_patterns")
    cmd_tools_count = len(cmd_tools) if isinstance(cmd_tools, list) else 0
    req_ev = bool(gate.get("require_evidence_for_applied_rules", False))
    return "\n".join(
        [
            f"总开关：{'开' if enabled else '关'}",
            (
                f"重试提醒：同一工具第 {alert_str} 次相同失败起提醒"
                if breaker_enabled
                else "重试提醒：已关闭"
            ),
            f"高危操作观察：{high_risk_count} 条模式",
            f"命令工具范围：{cmd_tools_count} 条模式",
            f"回执证据门禁：{'已应用的规则必须附检查项与证据' if req_ev else '未开启'}",
        ]
    )
