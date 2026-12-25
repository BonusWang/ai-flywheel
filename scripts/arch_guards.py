"""Pure structural guard predicates shared by the repo gate and its positive controls.

Every predicate here judges an in-memory snapshot (module import edges or a
``{relative path: source}`` mapping) and returns its findings — an empty list
means "nothing found". Keeping the predicates pure lets ``verify_repo.py`` run
a must-fail sample through each one on every invocation: a guard that stopped
catching its sample fails the gate instead of reporting the tree clean.

Stdlib only: the test suite and ``scripts/verify_repo.py`` both import it
without installing the package.
"""
from __future__ import annotations

import ast
import re
from collections import defaultdict
from typing import Mapping

#: Shared leaf primitives: every module may import them, they import nothing upward.
SHARED_LEAF_PRIMITIVES = frozenset(
    {
        "ai_flywheel.models",
        "ai_flywheel.config",
        "ai_flywheel.core.time_utils",
        "ai_flywheel.core.privacy",
        "ai_flywheel.core.markdown_utils",
        "ai_flywheel.core.approval_channel",
        "ai_flywheel.plugins",
        "ai_flywheel.plugins.contracts",
    }
)

#: Legacy compatibility shims and migrated plugin paths retired in v1.0.
DEPRECATED_SHIM_MODULES = frozenset(
    {
        "ai_flywheel.adapters.wiki_gate",
        "ai_flywheel.adapters.wiki",
        "ai_flywheel.adapters.channels.feishu",
        "ai_flywheel.adapters.lark_cli",
        "ai_flywheel.core.feishu_card",
        "ai_flywheel.core.feishu_channel",
        "ai_flywheel.core.feishu_listen",
        "ai_flywheel.core.feishu_check",
    }
)

#: Zero upward layer exceptions across the backend (PD-002 resolved in B10).
KNOWN_LAYER_EXCEPTIONS: frozenset[tuple[str, str]] = frozenset()

#: The concrete plugin packages of the repository (`ai_flywheel.plugins.contracts.PLUGIN_NAMES`
#: mirrored here because this module is stdlib-only; `tests/test_arch_invariants.py` pins
#: the two equal).
DEFAULT_CONCRETE_PLUGINS: tuple[str, ...] = (
    "ai_flywheel.plugins.wiki_schema",
    "ai_flywheel.plugins.feishu",
)

LAYER_RANK = {"entry": 6, "runtime": 5, "core": 4, "adapters": 3, "plugins": 2, "storage": 1, "leaf": 0}


def runtime_cycles(edges: Mapping[str, set[str]]) -> list[list[str]]:
    """Every strongly connected component of more than one module, each sorted."""
    idx = 0
    indices: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    cycles: list[list[str]] = []

    def _strongconnect(v: str) -> None:
        nonlocal idx
        indices[v] = low[v] = idx
        idx += 1
        stack.append(v)
        on_stack.add(v)
        for w in sorted(edges.get(v, ())):
            if w not in indices:
                _strongconnect(w)
                low[v] = min(low[v], low[w])
            elif w in on_stack:
                low[v] = min(low[v], indices[w])
        if low[v] == indices[v]:
            comp: list[str] = []
            while True:
                w = stack.pop()
                on_stack.remove(w)
                comp.append(w)
                if w == v:
                    break
            if len(comp) > 1:
                cycles.append(sorted(comp))

    for node in sorted(set(edges) | {t for ts in edges.values() for t in ts}):
        if node not in indices:
            _strongconnect(node)

    return cycles


def layer(mod: str) -> str:
    if mod == "ai_flywheel" or mod in SHARED_LEAF_PRIMITIVES:
        return "leaf"
    parts = mod.split(".")
    top = parts[1] if len(parts) > 1 else ""
    if top in {"app", "cli", "mcp_server", "routes"}:
        return "entry"
    if top in {"runtime", "core", "adapters", "plugins", "storage"}:
        return top
    return "leaf"


def layer_direction_violations(edges: Mapping[str, set[str]]) -> list[str]:
    """Every edge that points up the layer order instead of down."""
    violations: list[str] = []
    for src, targets in sorted(edges.items()):
        if src in DEPRECATED_SHIM_MODULES:
            continue
        sl = layer(src)
        for target in sorted(targets):
            tl = layer(target)
            if tl == "leaf" or sl == "leaf":
                continue
            if LAYER_RANK[sl] < LAYER_RANK[tl] and (src, target) not in KNOWN_LAYER_EXCEPTIONS:
                violations.append(f"[{sl}->{tl}] {src} -> {target}")
    return violations


def is_module_or_child(mod: str, prefix: str) -> bool:
    return mod == prefix or mod.startswith(prefix + ".")


def is_plugin_assembly_point(mod: str) -> bool:
    """The only kernel modules that may import a concrete plugin.

    ``runtime.py`` and ``adapters/delivery.py`` assemble the Feishu channel; the
    knowledge adapters, the runners and the pipeline use the Wiki contract. Anything
    else in the kernel takes what it needs from ``plugins.contracts``.
    """
    if mod in {"ai_flywheel.runtime", "ai_flywheel.adapters.delivery"}:
        return True
    if mod == "ai_flywheel.adapters.knowledge" or mod.startswith("ai_flywheel.adapters.knowledge_"):
        return True
    return is_module_or_child(mod, "ai_flywheel.adapters.runners") or is_module_or_child(
        mod, "ai_flywheel.core.pipeline"
    )


def plugin_isolation_violations(
    edges: Mapping[str, set[str]],
    concrete_plugins: tuple[str, ...] = DEFAULT_CONCRETE_PLUGINS,
) -> list[str]:
    """Every import that crosses the plugin boundary where it must not.

    1. ``storage/`` never imports ``plugins/`` — not even ``plugins.contracts``.
    2. ``core/`` never imports ``plugins.feishu``: the orchestrator and the runtime
       know the channel only as ``core.approval_channel.ApprovalChannel``.
    3. A concrete plugin (``plugins.wiki_schema`` / ``plugins.feishu``) is imported
       only by its own modules or by an assembly point (``is_plugin_assembly_point``).
    """
    violations: list[str] = []
    for src, targets in sorted(edges.items()):
        for target in sorted(targets):
            if is_module_or_child(src, "ai_flywheel.storage") and is_module_or_child(
                target, "ai_flywheel.plugins"
            ):
                violations.append(f"[storage->plugins] {src} -> {target}")
                continue
            if is_module_or_child(src, "ai_flywheel.core") and is_module_or_child(
                target, "ai_flywheel.plugins.feishu"
            ):
                violations.append(f"[core->plugins.feishu] {src} -> {target}")
                continue
            for plugin in concrete_plugins:
                if not is_module_or_child(target, plugin):
                    continue
                if is_module_or_child(src, plugin) or is_plugin_assembly_point(src):
                    continue
                violations.append(f"[kernel->plugins] {src} -> {target}")
    return violations


def shared_leaf_upward_deps(
    edges: Mapping[str, set[str]], *, allowed_extra: tuple[str, ...] = ("ai_flywheel",)
) -> list[str]:
    allowed = SHARED_LEAF_PRIMITIVES | set(allowed_extra)
    offenders: list[str] = []
    for mod in sorted(SHARED_LEAF_PRIMITIVES):
        for target in sorted(edges.get(mod, ())):
            if target not in allowed:
                offenders.append(f"{mod} -> {target}")
    return offenders


def _module_name(rel: str) -> str:
    """The dotted module name of a source path relative to ``backend/ai_flywheel``."""
    path = rel[:-3] if rel.endswith(".py") else rel
    parts = [part for part in path.split("/") if part]
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return "ai_flywheel" + ("." + ".".join(parts) if parts else "")


def runtime_import_edges(sources: Mapping[str, str]) -> dict[str, set[str]]:
    """Runtime-only internal import graph from ``{path under ai_flywheel/: source}``.

    Imports inside ``if TYPE_CHECKING:`` blocks are skipped: they never run.
    """
    edges: dict[str, set[str]] = defaultdict(set)
    for rel, source in sorted(sources.items()):
        mod = _module_name(rel)
        edges.setdefault(mod, set())
        tree = ast.parse(source, filename=rel)

        class _Visitor(ast.NodeVisitor):
            def visit_If(self, node: ast.If) -> None:
                if isinstance(node.test, ast.Name) and node.test.id == "TYPE_CHECKING":
                    return
                self.generic_visit(node)

            def visit_Import(self, node: ast.Import) -> None:
                for alias in node.names:
                    if alias.name.startswith("ai_flywheel"):
                        edges[mod].add(alias.name)

            def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
                if node.module and node.module.startswith("ai_flywheel"):
                    edges[mod].add(node.module)
                elif node.level > 0:
                    base = mod.split(".")
                    if not rel.endswith("__init__.py"):
                        base = base[:-1]
                    up = node.level - 1
                    if up > 0:
                        base = base[:-up]
                    target = ".".join(base + ([node.module] if node.module else []))
                    edges[mod].add(target)

        _Visitor().visit(tree)
    return edges


def duplicate_method_definitions(sources: Mapping[str, str]) -> list[str]:
    """Classes that define the same method name twice (setters excluded)."""
    findings: list[str] = []
    for rel, source in sorted(sources.items()):
        tree = ast.parse(source, filename=rel)
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            seen: dict[str, list[int]] = defaultdict(list)
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    is_setter = any(
                        isinstance(d, ast.Attribute) and d.attr == "setter"
                        for d in item.decorator_list
                    )
                    if not is_setter:
                        seen[item.name].append(item.lineno)
            for name, lines in sorted(seen.items()):
                if len(lines) > 1:
                    findings.append(f"{rel}::{node.name}.{name} at lines {lines}")
    return findings


def mixin_method_collisions(sources: Mapping[str, str]) -> dict[str, list[str]]:
    """Method names defined by more than one repository mixin class."""
    locations: dict[str, list[str]] = defaultdict(list)
    for rel, source in sorted(sources.items()):
        tree = ast.parse(source, filename=rel)
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                for item in node.body:
                    if isinstance(item, ast.FunctionDef):
                        locations[item.name].append(f"{rel}:{node.name}:{item.lineno}")
    return {name: locs for name, locs in sorted(locations.items()) if len(locs) > 1}


def _matches_deprecated(mod_name: str) -> bool:
    return any(
        mod_name == dep or mod_name.startswith(dep + ".") for dep in DEPRECATED_SHIM_MODULES
    )


def legacy_shim_import_offenders(sources: Mapping[str, str]) -> list[str]:
    """Imports of a retired shim module anywhere in ``{label: source}``."""
    offenders: list[str] = []
    for rel, source in sorted(sources.items()):
        tree = ast.parse(source, filename=rel)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if _matches_deprecated(alias.name):
                        offenders.append(f"{rel} -> {alias.name}")
            elif isinstance(node, ast.ImportFrom) and node.module:
                if _matches_deprecated(node.module):
                    offenders.append(f"{rel} -> {node.module}")
                for alias in node.names:
                    cand = f"{node.module}.{alias.name}"
                    if _matches_deprecated(cand):
                        offenders.append(f"{rel} -> {cand}")
    return offenders


_AD_HOC_SPLIT_RE = re.compile(r'\.split\(\s*["\']---["\']\s*,\s*2\s*\)')


def ad_hoc_frontmatter_split_offenders(
    sources: Mapping[str, str], *, allowed: tuple[str, ...] = ("core/markdown_utils.py",)
) -> list[str]:
    """Sources that split frontmatter with a literal ``.split('---', 2)`` outside the leaf."""
    return [
        rel
        for rel, source in sorted(sources.items())
        if rel not in allowed and _AD_HOC_SPLIT_RE.search(source)
    ]


_FORBIDDEN_SENSITIVITY_SYMBOLS = frozenset(
    {
        "_is_private_sensitive_fm",
        "_fm_is_sensitive",
        "_CONTAINS_CREDENTIALS_LINE_RE",
        "_SENSITIVITY_LINE_RE",
    }
)
_FORBIDDEN_FRONTMATTER_SYMBOLS = frozenset(
    {
        "_read_frontmatter_only",
        "_DRAFT_FRONTMATTER_RE",
    }
)
_TRUTHY_CRED_LITERALS = frozenset({"true", "yes", "on"})


def sensitivity_parser_offenders(
    source: str,
    rel: str,
    *,
    sensitivity_home: str = "core/privacy.py",
    frontmatter_home: str = "core/markdown_utils.py",
) -> list[str]:
    """Detect ad-hoc sensitivity or frontmatter parsers outside their leaf SSOT modules."""
    tree = ast.parse(source, filename=rel)
    findings: list[str] = []

    def _is_triple_dash_cmp(node: ast.AST) -> bool:
        if not isinstance(node, ast.Compare):
            return False
        if not any(isinstance(op, (ast.Eq, ast.NotEq)) for op in node.ops):
            return False
        return any(
            isinstance(comp, ast.Constant) and comp.value == "---"
            for comp in node.comparators
        )

    def _calls_yaml_safe_load(node: ast.AST) -> bool:
        for sub in ast.walk(node):
            if not isinstance(sub, ast.Call):
                continue
            func = sub.func
            if isinstance(func, ast.Attribute) and func.attr == "safe_load":
                return True
            if isinstance(func, ast.Name) and func.id == "safe_load":
                return True
        return False

    def _has_ad_hoc_contains_credentials_parse(node: ast.AST) -> bool:
        mentions_key = any(
            isinstance(sub, ast.Constant) and sub.value == "contains_credentials"
            for sub in ast.walk(node)
        )
        if not mentions_key:
            return False
        for sub in ast.walk(node):
            if isinstance(sub, ast.Compare):
                # `raw_creds is True` / `fm.get("contains_credentials") == True`
                if any(isinstance(op, (ast.Is, ast.Eq)) for op in sub.ops) and any(
                    isinstance(comp, ast.Constant) and comp.value is True
                    for comp in sub.comparators
                ):
                    return True
                # `str(...).lower() in {"1", "true", "yes", "on"}`
                if any(isinstance(op, (ast.In, ast.NotIn)) for op in sub.ops):
                    for comp in sub.comparators:
                        if isinstance(comp, (ast.Set, ast.Tuple, ast.List)):
                            str_elts = {
                                el.value.lower()
                                for el in comp.elts
                                if isinstance(el, ast.Constant) and isinstance(el.value, str)
                            }
                            if len(str_elts & _TRUTHY_CRED_LITERALS) >= 2:
                                return True
        return False

    # 1. Forbidden duplicate symbol definitions or regex literals.
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if rel != sensitivity_home and node.name in _FORBIDDEN_SENSITIVITY_SYMBOLS:
                findings.append(f"{rel}:{node.lineno}: duplicate sensitivity helper `{node.name}`")
            if rel != frontmatter_home and node.name in _FORBIDDEN_FRONTMATTER_SYMBOLS:
                findings.append(f"{rel}:{node.lineno}: duplicate frontmatter helper `{node.name}`")
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    if rel != sensitivity_home and target.id in _FORBIDDEN_SENSITIVITY_SYMBOLS:
                        findings.append(f"{rel}:{node.lineno}: duplicate sensitivity symbol `{target.id}`")
                    if rel != frontmatter_home and target.id in _FORBIDDEN_FRONTMATTER_SYMBOLS:
                        findings.append(f"{rel}:{node.lineno}: duplicate frontmatter symbol `{target.id}`")
        elif isinstance(node, ast.Call):
            func = node.func
            is_re_compile = (
                isinstance(func, ast.Attribute)
                and func.attr == "compile"
                and isinstance(func.value, ast.Name)
                and func.value.id == "re"
            )
            if is_re_compile and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                pat = node.args[0].value
                if rel != sensitivity_home and re.search(r"contains_credentials\s*:", pat):
                    findings.append(f"{rel}:{node.lineno}: ad-hoc contains_credentials regex parser")
                if rel != frontmatter_home and re.search(r"(?:\\A|\^)[^\n]*---[^\n]*---", pat):
                    findings.append(f"{rel}:{node.lineno}: ad-hoc frontmatter regex parser")

    # 2. Function-level structural checks (ad-hoc contains_credentials parsing & line-loop YAML frontmatter parsers).
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if rel != sensitivity_home and _has_ad_hoc_contains_credentials_parse(node):
            findings.append(
                f"{rel}:{node.lineno}::{node.name}: ad-hoc contains_credentials boolean/string parsing"
            )
        if rel != frontmatter_home:
            has_dash_loop = any(
                any(_is_triple_dash_cmp(sub) for sub in ast.walk(loop))
                for loop in ast.walk(node)
                if isinstance(loop, (ast.For, ast.While))
            )
            if has_dash_loop and _calls_yaml_safe_load(node):
                findings.append(
                    f"{rel}:{node.lineno}::{node.name}: ad-hoc '---' line-loop frontmatter YAML parser"
                )

    if rel != frontmatter_home and _AD_HOC_SPLIT_RE.search(source):
        findings.append(f"{rel}: ad-hoc .split('---', 2)")

    return findings


def frontend_direct_fetch_offenders(
    sources: Mapping[str, str], *, allowed: tuple[str, ...] = ("api.ts",)
) -> list[str]:
    """Frontend modules calling ``fetch(...)`` outside the one transport module."""
    pattern = re.compile(r"\bfetch\s*\(")
    return [
        rel
        for rel, source in sorted(sources.items())
        if rel not in allowed and pattern.search(source)
    ]


def frontend_event_source_offenders(
    sources: Mapping[str, str], *, allowed: tuple[str, ...] = ("App.tsx",)
) -> list[str]:
    """Frontend modules opening ``new EventSource(...)`` outside the shell."""
    pattern = re.compile(r"\bnew\s+EventSource\s*\(")
    return [
        rel
        for rel, source in sorted(sources.items())
        if rel not in allowed and pattern.search(source)
    ]


def frontend_typed_any_catch_offenders(sources: Mapping[str, str]) -> list[str]:
    pattern = re.compile(r"(?:\bcatch\s*\([^)]*:\s*any\b|\.catch\s*\(\s*\([^)]*:\s*any\b)")
    return [rel for rel, source in sorted(sources.items()) if pattern.search(source)]


def frontend_as_any_offenders(sources: Mapping[str, str]) -> list[str]:
    pattern = re.compile(r"\bas\s+any\b")
    return [rel for rel, source in sorted(sources.items()) if pattern.search(source)]
