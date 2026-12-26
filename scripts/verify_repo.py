#!/usr/bin/env python
"""One-shot verification gate for the public AI Flywheel repository.

Five checks, one command, one exit code:

0. **guardrails** — the positive-control self-check: every checker the gate trusts
   (the hygiene rules, the structural predicates, the Wiki write gate) must catch
   its registered must-fail sample, and every directory scanner must raise on a
   missing target instead of reporting zero findings. The registry lives in
   ``scripts/guardrail_registry.py``.
1. **hygiene** — the public-repo rules: no personal identifiers or local paths, no
   UTF-8 BOM in Python sources, no dead-code markers, no production hold/park
   hooks, and no duplicated CHANGELOG heading inside a release section. It reports
   the scan root, the number of scanned files and the hit count, and fails when the
   scan covers fewer files than the floor in ``MIN_SCAN_FILES``.
2. **openspec** — `openspec validate --all --strict`.
3. **pytest** — the whole test suite, with the interpreter that runs this script.
   The whole suite includes `tests/plugins` (the Wiki-contract and Feishu suites);
   `--core-only` leaves that directory out. A run that reports no passed count, or
   fewer than the floor, fails.
4. **frontend** — `npm run build` (only with `--frontend`).

Usage::

    python scripts/verify_repo.py              # guardrails + hygiene + openspec + pytest (plugins included)
    python scripts/verify_repo.py --core-only  # ... with tests/plugins left out
    python scripts/verify_repo.py --frontend   # ... and the frontend build

The script exits non-zero as soon as any check it ran failed. It never fixes
anything: a failing check is a report, not a repair.

The personal tokens this file forbids are assembled from fragments on purpose:
a guard that spelled them out would trip over itself.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent

# A source checkout must work without an install: the credential patterns live in the package.
if str(REPO_ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "backend"))

# ---------------------------------------------------------------- file surface

#: The file kinds the public-repo rules apply to. SVG is text: a path or a name in a
#: diagram is just as public as one in a Markdown file. SQL is the authoritative DDL.
SCAN_SUFFIXES = frozenset({".py", ".ts", ".tsx", ".md", ".yaml", ".yml", ".example", ".svg", ".sql"})

#: Directories that never hold shipped source.
EXCLUDED_DIRS = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "node_modules",
        ".codegraph",
        "data",
        "__pycache__",
        ".pytest_cache",
        "dist",
        ".vite",
        ".mypy_cache",
        ".ruff_cache",
    }
)

#: Files that hold local configuration and are therefore never part of the public surface.
EXCLUDED_FILES = frozenset({"flywheel.yaml"})

#: User names that are obviously placeholders: a test fixture, not a person.
PLACEHOLDER_USERS = (
    "example",
    "examples",
    "someone",
    "someones",
    "test",
    "tests",
    "tmp",
    "temp",
    "user",
    "username",
    "yourname",
    "your-name",
    "your_name",
    "your-username",
    "dev",
    "developer",
    "sample",
    "demo",
    "placeholder",
    "redacted",
    "xxx",
    "name",
    "someoneelse",
)

# The private home repository, the operator nickname and the public owner handle.
# Assembled from fragments so this file does not contain them verbatim.
_PRIVATE_HOME_REPO = "ai" + "-" + "home"
_OPERATOR_NICKNAME = "J" + "T"
_OWNER_HANDLE = "Bonus" + "Wang"

#: The files allowed to name the owner handle: the licence and the clone URL.
OWNER_HANDLE_ALLOWED_FILES = frozenset({"LICENSE", "README.md"})


def _user_pattern(root: str) -> re.Pattern[str]:
    """A home-directory path that names an account which is not a placeholder."""
    allowed = "|".join(re.escape(name) for name in PLACEHOLDER_USERS)
    return re.compile(
        rf"(?<![A-Za-z0-9]){root}[\\/]+(?!{allowed}(?![A-Za-z0-9_-]))[A-Za-z0-9_.-]+",
        re.IGNORECASE,
    )


#: Windows (`C:\Users\name`) and macOS (`/Users/name`) home directories.
PERSONAL_PATH_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (_user_pattern(r"[A-Za-z]:[\\/]{1}Users"), "a Windows home directory"),
    (re.compile(rf"/Users/(?!{'|'.join(PLACEHOLDER_USERS)}(?![A-Za-z0-9_-]))[A-Za-z0-9_.-]+", re.IGNORECASE), "a macOS home directory"),
    # A local checkout of the private home repository, wherever it sits. (Not an f-string:
    # `{1}` inside one reads as a format field and compiles to a literal "1" — the
    # positive control in guardrail_registry.py caught exactly that dead pattern.)
    (re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]+[^\s\"'<>]*" + re.escape(_PRIVATE_HOME_REPO), re.IGNORECASE), "the private home repository"),
    # A local checkout of the private knowledge base.
    (re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]{1}wiki(?:[\\/]|$)", re.IGNORECASE), "the private knowledge base"),
    # The local `github` checkout folder: the public repo never names a local path.
    (re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]{1}github[\\/]", re.IGNORECASE), "a local checkout path"),
    # The operator's nickname.
    (re.compile(rf"(?<![A-Za-z0-9]){re.escape(_OPERATOR_NICKNAME)}(?![A-Za-z0-9])"), "the operator nickname"),
)

#: The owner's handle: allowed only where the licence and the clone URL live.
OWNER_HANDLE_RE = re.compile(re.escape(_OWNER_HANDLE))

#: A credential-shaped string that reads as a fixture is not a leak: the tests have to
#: feed the privacy gate something that looks like a key.
CREDENTIAL_PLACEHOLDERS = (
    "placeholder",
    "example",
    "dummy",
    "redacted",
    "notreal",
    "not-a-real",
    "your-",
    "xxxx",
)

#: Dead code markers the public repo must not carry.
UNUSED_METHOD_RE = re.compile(r"^\s*def\s+_unused_\w*", re.MULTILINE)
DEAD_BRANCH_RE = re.compile(r"^[ \t]*if\s+False\s*:", re.MULTILINE)

#: Production hooks that would freeze a real run; they must never ship.
HOLD_HOOK_TOKENS = ("FLYWHEEL_HOLD_AT_NODE", "FLYWHEEL_PARK_AFTER_SEND")

#: The CHANGELOG headings a release section may use.
CHANGELOG_SECTION_HEADINGS = ("Added", "Changed", "Deprecated", "Removed", "Fixed", "Security")

#: The marker files that make a directory the repository root. A scan root that
#: lacks them is refused: scanning the wrong directory must fail, not report clean.
REPO_ROOT_MARKERS = ("pyproject.toml", "backend/ai_flywheel/__init__.py", "scripts/verify_repo.py")

#: Floors that stop a scan that lost its target from reading as "clean".
#: Measured on the v1.0.0 public tree (2026-12-25):
#:   - hygiene: 563 scanned files -> floor 500;
#:   - pytest: 1557 passed (296 of them in tests/plugins) -> floor 1500 whole, 1200 core-only;
#:   - openspec: 17 validated items -> floor 10;
#:   - frontend: 1650 Vite modules transformed -> floor 1500.
#: Each floor leaves headroom for ordinary deletions while sitting far above what
#: a missing root, an over-broad exclude list or a dead glob yields.
MIN_SCAN_FILES = 500
MIN_PYTEST_PASSED = 1500
MIN_PYTEST_PASSED_CORE_ONLY = 1200
MIN_OPENSPEC_ITEMS = 10
MIN_FRONTEND_MODULES = 1500

_PYTEST_PASSED_RE = re.compile(r"(\d+)\s+passed")
_OPENSPEC_TOTALS_RE = re.compile(r"Totals:\s*(\d+)\s+passed")
_VITE_MODULES_RE = re.compile(r"(\d+)\s+modules transformed")


# ---------------------------------------------------------------- data model


class GateError(RuntimeError):
    """A gate step could not run safely; it must be reported as a failure."""


class ScanRootError(GateError):
    """The directory a scanner was pointed at is missing or is not the repository root."""


@dataclass
class Violation:
    """One broken rule: where it is and what it says."""

    file: str
    line: int
    kind: str
    detail: str

    def render(self) -> str:
        return f"{self.file}:{self.line}: [{self.kind}] {self.detail}"


@dataclass
class CheckResult:
    """One verification step and what it had to say."""

    name: str
    ok: bool
    summary: str
    details: list[str] = field(default_factory=list)
    skipped: bool = False
    scan_root: str = ""
    scanned: int | None = None
    hits: int | None = None

    def render(self) -> str:
        mark = "SKIP" if self.skipped else ("PASS" if self.ok else "FAIL")
        lines = [f"[{mark}] {self.name}: {self.summary}"]
        if self.scan_root or self.scanned is not None:
            lines.append(
                f"       scan root: {self.scan_root or '(none)'} | scanned: {self.scanned} | hits: {self.hits}"
            )
        lines.extend(f"       {detail}" for detail in self.details)
        return "\n".join(lines)


# ---------------------------------------------------------------- file discovery


def require_scan_root(root: Path = REPO_ROOT) -> Path:
    """The scan root, or an explicit error: it must exist and be the repository root."""
    root = Path(root)
    if not root.is_dir():
        raise ScanRootError(f"scan root {root} does not exist or is not a directory")
    missing = [marker for marker in REPO_ROOT_MARKERS if not (root / marker).is_file()]
    if missing:
        raise ScanRootError(
            f"scan root {root} is not the repository root (missing: {', '.join(missing)})"
        )
    return root


def _git_files(root: Path = REPO_ROOT) -> list[Path] | None:
    """Every file git does not ignore, or None when git cannot answer."""
    git = shutil.which("git")
    if not git:
        return None
    try:
        proc = subprocess.run(
            [git, "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
            cwd=str(root),
            capture_output=True,
            text=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    names = [name for name in proc.stdout.split("\0") if name.strip()]
    return [root / name for name in names]


def _walk_files(root: Path = REPO_ROOT) -> list[Path]:
    """Every file outside the excluded directories, used when git cannot answer."""
    found: list[Path] = []
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(root)
        if any(part in EXCLUDED_DIRS for part in relative.parts[:-1]):
            continue
        if relative.name in EXCLUDED_FILES:
            continue
        found.append(path)
    return found


def repo_files(root: Path = REPO_ROOT) -> list[Path]:
    """The files the public-repo rules apply to."""
    root = require_scan_root(root)
    candidates = _git_files(root)
    if candidates is None:
        candidates = _walk_files(root)
    files: list[Path] = []
    for path in candidates:
        if path.name in EXCLUDED_FILES:
            continue
        if path.suffix not in SCAN_SUFFIXES:
            continue
        if not path.is_file():
            continue
        files.append(path)
    return sorted(files)


def _relative(path: Path, root: Path = REPO_ROOT) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


# ---------------------------------------------------------------- the hygiene check


def _load_secret_patterns() -> tuple[Any, ...]:
    from ai_flywheel.core.privacy import SECRET_PATTERNS

    return SECRET_PATTERNS


def _credential_patterns() -> list[tuple[re.Pattern[str], str]]:
    """The credential shapes the product itself knows, straight from the privacy gate.

    Never falls back to an empty list: zero patterns would report every credential
    as clean. A privacy module that cannot be imported fails the gate loudly.
    """
    try:
        secrets = _load_secret_patterns()
    except Exception as exc:
        raise GateError(f"credential patterns unavailable from ai_flywheel.core.privacy: {exc}") from exc
    patterns = [(secret.pattern, secret.label) for secret in secrets if secret.credential]
    if not patterns:
        raise GateError("ai_flywheel.core.privacy.SECRET_PATTERNS exposes no credential pattern")
    return patterns


def hygiene_violations(root: Path = REPO_ROOT) -> list[Violation]:
    """Every public-repo rule the current tree breaks."""
    root = require_scan_root(root)
    violations: list[Violation] = []
    credentials = _credential_patterns()

    for path in repo_files(root):
        relative = _relative(path, root)
        text = _read(path)

        for pattern, label in PERSONAL_PATH_PATTERNS:
            for match in pattern.finditer(text):
                violations.append(
                    Violation(relative, text[: match.start()].count("\n") + 1, "personal-path", f"{label}: {match.group(0)!r}")
                )

        if relative not in OWNER_HANDLE_ALLOWED_FILES:
            for match in OWNER_HANDLE_RE.finditer(text):
                violations.append(
                    Violation(relative, text[: match.start()].count("\n") + 1, "personal-identity", "the owner handle")
                )

        for pattern, label in credentials:
            for match in pattern.finditer(text):
                matched = match.group(0).lower()
                if any(marker in matched for marker in CREDENTIAL_PLACEHOLDERS):
                    continue
                violations.append(
                    Violation(relative, text[: match.start()].count("\n") + 1, "credential", f"{label}")
                )

        if path.suffix == ".py":
            raw = path.read_bytes()
            if raw.startswith(b"\xef\xbb\xbf"):
                violations.append(Violation(relative, 1, "encoding", "a UTF-8 BOM"))

        for match in UNUSED_METHOD_RE.finditer(text):
            violations.append(
                Violation(relative, text[: match.start()].count("\n") + 1, "dead-code", "an unused method")
            )

        for match in DEAD_BRANCH_RE.finditer(text):
            violations.append(
                Violation(relative, text[: match.start()].count("\n") + 1, "dead-code", "a dead branch")
            )

        if relative.startswith("backend/"):
            for token in HOLD_HOOK_TOKENS:
                for match in re.finditer(re.escape(token), text):
                    violations.append(
                        Violation(relative, text[: match.start()].count("\n") + 1, "production-hook", token)
                    )

    return violations


def changelog_violations(root: Path = REPO_ROOT) -> list[Violation]:
    """Every CHANGELOG heading rule the current file breaks."""
    root = require_scan_root(root)
    path = root / "CHANGELOG.md"
    if not path.is_file():
        return [Violation("CHANGELOG.md", 1, "changelog", "the changelog is missing")]
    violations: list[Violation] = []
    text = _read(path)
    section = ""
    seen: dict[str, list[int]] = {}
    for index, line in enumerate(text.splitlines(), start=1):
        if line.startswith("## "):
            section = line[3:].strip()
            seen = {}
            continue
        if not line.startswith("### "):
            continue
        heading = line[4:].strip()
        if heading in seen:
            violations.append(
                Violation(
                    "CHANGELOG.md",
                    index,
                    "changelog",
                    f"the heading {heading!r} already appears at line {seen[heading]} in {section or 'the preamble'}",
                )
            )
        else:
            seen[heading] = index
        if heading not in CHANGELOG_SECTION_HEADINGS:
            violations.append(
                Violation("CHANGELOG.md", index, "changelog", f"the heading {heading!r} is not a Keep-a-Changelog heading")
            )
    return violations


def check_hygiene(root: Path = REPO_ROOT) -> CheckResult:
    """The public-repo rules and the CHANGELOG heading rules."""
    try:
        root = require_scan_root(root)
        scanned = len(repo_files(root))
        violations = hygiene_violations(root) + changelog_violations(root)
    except GateError as exc:
        return CheckResult("hygiene", False, str(exc), scan_root=str(root), scanned=0, hits=0)
    details = [violation.render() for violation in violations]
    if scanned < MIN_SCAN_FILES:
        return CheckResult(
            "hygiene",
            False,
            f"only {scanned} file(s) scanned under {root}; the floor is {MIN_SCAN_FILES}",
            details,
            scan_root=str(root),
            scanned=scanned,
            hits=len(violations),
        )
    if violations:
        return CheckResult(
            "hygiene",
            False,
            f"{len(violations)} violation(s) in {scanned} scanned file(s)",
            details,
            scan_root=str(root),
            scanned=scanned,
            hits=len(violations),
        )
    return CheckResult("hygiene", True, f"{scanned} file(s) clean", scan_root=str(root), scanned=scanned, hits=0)


# ---------------------------------------------------------------- the guardrail self-check


def _load_guardrail_registry() -> Any:
    spec = importlib.util.spec_from_file_location(
        "flywheel_guardrail_registry", Path(__file__).resolve().with_name("guardrail_registry.py")
    )
    if spec is None or spec.loader is None:
        raise GateError("scripts/guardrail_registry.py cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def check_guardrails() -> CheckResult:
    """Every registered checker catches its must-fail sample; every root guard raises.

    Runs on every invocation and never skips: a gate that cannot prove its own
    checkers still fire is not a gate.
    """
    scripts_dir = Path(__file__).resolve().parent
    try:
        registry = _load_guardrail_registry()
        rows = [*registry.run_self_check(), *registry.run_root_guards()]
    except Exception as exc:
        return CheckResult(
            "guardrails",
            False,
            f"the positive-control registry could not run: {exc}",
            scan_root=str(scripts_dir),
            scanned=0,
            hits=0,
        )
    failed = [row for row in rows if not row.ok]
    families: dict[str, list[Any]] = {}
    for row in rows:
        families.setdefault(row.family, []).append(row)
    details = [
        f"{family}: {sum(1 for row in group if row.ok)}/{len(group)} ok"
        for family, group in families.items()
    ]
    details += [
        f"FAIL {row.id}: {row.error or 'returned no finding for its must-fail sample'}"
        for row in failed
    ]
    if failed:
        return CheckResult(
            "guardrails",
            False,
            f"{len(failed)}/{len(rows)} checker(s) did not catch their must-fail sample",
            details,
            scan_root=str(scripts_dir),
            scanned=len(rows),
            hits=len(failed),
        )
    return CheckResult(
        "guardrails",
        True,
        f"{len(rows)} positive control(s) / root guard(s) held",
        details,
        scan_root=str(scripts_dir),
        scanned=len(rows),
        hits=0,
    )


# ---------------------------------------------------------------- the external checks


def _run(command: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        shell=True,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _parse_int(pattern: re.Pattern[str], output: str) -> int | None:
    match = pattern.search(output)
    return int(match.group(1)) if match else None


def parse_pytest_count(output: str) -> int | None:
    """The ``N passed`` count of a pytest summary line, or None when it is absent."""
    lines = [line for line in output.splitlines() if "passed" in line]
    for line in reversed(lines):
        count = _parse_int(_PYTEST_PASSED_RE, line)
        if count is not None:
            return count
    return None


def parse_openspec_count(output: str) -> int | None:
    """The ``Totals: N passed`` count of ``openspec validate``, or None when it is absent."""
    return _parse_int(_OPENSPEC_TOTALS_RE, output)


def parse_frontend_modules(output: str) -> int | None:
    """The ``N modules transformed`` count of a Vite build, or None when it is absent."""
    return _parse_int(_VITE_MODULES_RE, output)


def check_openspec() -> CheckResult:
    """`openspec validate --all --strict`."""
    openspec_dir = REPO_ROOT / "openspec"
    if not openspec_dir.is_dir():
        return CheckResult(
            "openspec", False, f"the openspec directory {openspec_dir} is missing", scan_root=str(openspec_dir), scanned=0, hits=0
        )
    if not shutil.which("openspec"):
        return CheckResult(
            "openspec",
            False,
            "the openspec CLI is not on PATH",
            ["install it with `npm i -g openspec`"],
            scan_root=str(openspec_dir),
            scanned=0,
            hits=0,
        )
    proc = _run("openspec validate --all --strict", REPO_ROOT)
    output = (proc.stdout or "") + (proc.stderr or "")
    if proc.returncode == 0:
        last = output.strip().splitlines()[-1] if output.strip() else "the specs are valid"
        items = parse_openspec_count(output)
        if items is None:
            return CheckResult(
                "openspec",
                False,
                "openspec exited 0 without a 'Totals: N passed' line",
                output.strip().splitlines()[-25:],
                scan_root=str(openspec_dir),
                scanned=0,
                hits=0,
            )
        if items < MIN_OPENSPEC_ITEMS:
            return CheckResult(
                "openspec",
                False,
                f"only {items} item(s) validated; the floor is {MIN_OPENSPEC_ITEMS}",
                [last],
                scan_root=str(openspec_dir),
                scanned=items,
                hits=0,
            )
        return CheckResult("openspec", True, last, scan_root=str(openspec_dir), scanned=items, hits=0)
    return CheckResult(
        "openspec",
        False,
        f"exit code {proc.returncode}",
        output.strip().splitlines()[-25:],
        scan_root=str(openspec_dir),
        scanned=0,
        hits=0,
    )


#: The directory that holds the plugin suites (the Wiki contract and Feishu). It is part of the
#: default run; `--core-only` is for a contributor who works on the kernel alone.
PLUGIN_TEST_DIR = "tests/plugins"


def pytest_command(*, core_only: bool = False) -> list[str]:
    """The pytest invocation: the whole suite, or the kernel's tests without the plugin suites."""
    command = [sys.executable, "-m", "pytest", "tests"]
    if core_only:
        command.append(f"--ignore={PLUGIN_TEST_DIR}")
    return [*command, "-q"]


def check_pytest(*, core_only: bool = False) -> CheckResult:
    """The test suite, with the interpreter that runs this script."""
    name = "pytest (core-only)" if core_only else "pytest"
    tests_dir = REPO_ROOT / "tests"
    if not tests_dir.is_dir():
        return CheckResult(
            name, False, f"the test directory {tests_dir} is missing", scan_root=str(tests_dir), scanned=0, hits=0
        )
    proc = subprocess.run(
        pytest_command(core_only=core_only),
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    output = (proc.stdout or "") + (proc.stderr or "")
    tail = [line for line in output.strip().splitlines() if line.strip()][-25:]
    passed = parse_pytest_count(output) or 0
    floor = MIN_PYTEST_PASSED_CORE_ONLY if core_only else MIN_PYTEST_PASSED
    if proc.returncode == 0:
        if passed == 0:
            return CheckResult(
                name,
                False,
                "pytest exited 0 without a passed count in its output",
                tail,
                scan_root=str(tests_dir),
                scanned=0,
                hits=0,
            )
        if passed < floor:
            return CheckResult(
                name,
                False,
                f"only {passed} test(s) passed; the floor is {floor}",
                tail,
                scan_root=str(tests_dir),
                scanned=passed,
                hits=0,
            )
        summary = next((line for line in reversed(output.splitlines()) if "passed" in line), "all tests passed")
        return CheckResult(name, True, summary.strip(), scan_root=str(tests_dir), scanned=passed, hits=0)
    return CheckResult(
        name, False, f"exit code {proc.returncode}", tail, scan_root=str(tests_dir), scanned=passed, hits=0
    )


def check_frontend() -> CheckResult:
    """`npm run build` in the frontend."""
    frontend_dir = REPO_ROOT / "frontend"
    package_json = frontend_dir / "package.json"
    if not package_json.is_file():
        return CheckResult(
            "frontend",
            False,
            f"{package_json} is missing (not a frontend checkout)",
            scan_root=str(frontend_dir),
            scanned=0,
            hits=0,
        )
    if not shutil.which("npm"):
        return CheckResult(
            "frontend", False, "npm is not on PATH", [], scan_root=str(frontend_dir), scanned=0, hits=0
        )
    try:
        scripts = json.loads(package_json.read_text(encoding="utf-8")).get("scripts") or {}
    except (OSError, ValueError):
        scripts = {}
    if "test" in scripts:
        test_proc = _run("npm test", frontend_dir)
        if test_proc.returncode != 0:
            test_output = ((test_proc.stdout or "") + (test_proc.stderr or "")).strip()
            return CheckResult(
                "frontend",
                False,
                f"`npm test` exited with code {test_proc.returncode}",
                test_output.splitlines()[-25:],
                scan_root=str(frontend_dir),
                scanned=0,
                hits=0,
            )
    proc = _run("npm run build", frontend_dir)
    output = ((proc.stdout or "") + (proc.stderr or "")).strip()
    if proc.returncode == 0:
        tail = [line for line in output.splitlines() if line.strip()][-3:]
        modules = parse_frontend_modules(output)
        if modules is None:
            return CheckResult(
                "frontend",
                False,
                "the build exited 0 without a 'N modules transformed' line",
                tail,
                scan_root=str(frontend_dir),
                scanned=0,
                hits=0,
            )
        if modules < MIN_FRONTEND_MODULES:
            return CheckResult(
                "frontend",
                False,
                f"only {modules} module(s) transformed; the floor is {MIN_FRONTEND_MODULES}",
                tail,
                scan_root=str(frontend_dir),
                scanned=modules,
                hits=0,
            )
        return CheckResult(
            "frontend", True, "the frontend built", tail, scan_root=str(frontend_dir), scanned=modules, hits=0
        )
    return CheckResult(
        "frontend",
        False,
        f"exit code {proc.returncode}",
        output.splitlines()[-25:],
        scan_root=str(frontend_dir),
        scanned=0,
        hits=0,
    )


# ---------------------------------------------------------------- entry point


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify the AI Flywheel repository in one shot.")
    parser.add_argument("--frontend", action="store_true", help="also run the frontend build")
    parser.add_argument(
        "--core-only",
        action="store_true",
        help=f"run the kernel's tests only ({PLUGIN_TEST_DIR} is left out)",
    )
    args = parser.parse_args(argv)

    results = [check_guardrails(), check_hygiene(), check_openspec(), check_pytest(core_only=args.core_only)]
    if args.frontend:
        results.append(check_frontend())

    print("AI Flywheel · repository verification" + (" · core-only" if args.core_only else ""))
    print("=" * 60)
    for result in results:
        print(result.render())
    print("=" * 60)

    failed = [result for result in results if not result.ok and not result.skipped]
    if failed:
        print(f"FAILED: {len(failed)} check(s) did not pass: {', '.join(result.name for result in failed)}")
        return 1
    print(f"OK: {len(results)} check(s) passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
