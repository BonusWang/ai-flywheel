"""Positive controls and scan-count guardrails for the repository gate and the Wiki write gate.

Rule ``rule-01b6f21d``: a check that can only say "clean" is not evidence. Every checker the
gate trusts must catch a known-bad sample, every directory scanner must raise on a missing
target instead of returning zero findings, and a scan that covers fewer files than the
floor must fail the gate rather than report success.

These tests drive the same registry ``scripts/verify_repo.py`` runs on every invocation
(``scripts/guardrail_registry.py``) and pin that the registry covers the live inventory of
patterns, labels and issue codes: a new pattern or validator code added without a
positive-control sample turns this file red.
"""
from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"


def _load_module(name: str, path: Path) -> Any:
    existing = sys.modules.get(name)
    if existing is not None:
        return existing
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


verify_repo = _load_module("flywheel_verify_repo", SCRIPTS_DIR / "verify_repo.py")
registry = verify_repo._load_guardrail_registry()


# ---------------------------------------------------------------- the registry self-check


def test_every_registered_checker_catches_its_must_fail_sample():
    """集中注册表里的每条阳性对照都必须报出至少 1 条；必有样本返回 0 条即失败。"""
    rows = registry.run_self_check()
    assert len(rows) >= 100, f"the registry holds only {len(rows)} positive control(s)"
    failed = [f"{row.id}: {row.error}" for row in rows if not row.ok]
    assert failed == [], f"positive controls that did not catch their must-fail sample: {failed}"
    families = {row.family for row in rows}
    assert {"repo-hygiene", "arch-structure", "wiki-validator", "wiki-postflight", "wiki-checker"} <= families


def test_every_directory_scanner_raises_on_a_missing_target():
    """目录缺失或不是仓库根时，扫描入口必须显式报错，而不是返回 0 条。"""
    rows = registry.run_root_guards()
    assert len(rows) >= 8
    failed = [f"{row.id}: {row.error}" for row in rows if not row.ok]
    assert failed == [], f"root guards that did not raise: {failed}"


def test_the_gate_runs_the_self_check_and_reports_scan_numbers():
    result = verify_repo.check_guardrails()
    assert result.ok is True, result.render()
    assert result.scanned == len(registry.checker_controls()) + len(registry.root_guards())
    assert result.hits == 0
    rendered = result.render()
    assert "scan root:" in rendered and "scanned:" in rendered and "hits:" in rendered


# ---------------------------------------------------------------- registry completeness


def test_every_hygiene_pattern_has_a_positive_control():
    controls = registry.checker_controls()
    path_controls = [
        control
        for control in controls
        if control.id.startswith("hygiene.personal-path.") and control.id != "hygiene.personal-path.placeholder-clean"
    ]
    assert len(path_controls) >= len(verify_repo.PERSONAL_PATH_PATTERNS)
    for _pattern, detail in verify_repo.PERSONAL_PATH_PATTERNS:
        assert any(detail in control.summary for control in path_controls), detail

    credential_summaries = " | ".join(
        control.summary for control in controls if control.id.startswith("hygiene.credential.")
    )
    labels = {label for _pattern, label in verify_repo._credential_patterns()}
    assert labels, "the privacy gate exposed no credential pattern"
    missing = sorted(label for label in labels if label not in credential_summaries)
    assert missing == [], f"credential pattern(s) without a positive-control sample: {missing}"

    ids = {control.id for control in controls}
    for token in verify_repo.HOLD_HOOK_TOKENS:
        assert f"hygiene.production-hook.{token.lower()}" in ids
    assert {"hygiene.encoding.utf8-bom", "hygiene.dead-code.unused-method", "hygiene.dead-code.if-false"} <= ids
    assert {
        "hygiene.changelog.duplicate-heading",
        "hygiene.changelog.non-keep-a-changelog-heading",
    } <= ids


def test_every_wiki_validator_issue_code_has_a_positive_control():
    """validator.py / domain_page_issues 的每个 issue code 都必须在注册表里有必坏样本。"""
    source = (REPO_ROOT / "backend" / "ai_flywheel" / "plugins" / "wiki_schema" / "validator.py").read_text(
        encoding="utf-8"
    )
    raised = set(re.findall(r'result\.error\(\s*"([A-Z][A-Z0-9_]+)"', source))
    tuples = set(re.findall(r'^[ \t]*"([A-Z][A-Z0-9_]{3,})",\s*$', source, re.M))
    source_codes = raised | tuples
    assert len(source_codes) >= 40
    assert source_codes == set(registry.wiki_validator_codes())


def test_every_postflight_issue_code_has_a_positive_control():
    source = (
        REPO_ROOT / "backend" / "ai_flywheel" / "plugins" / "wiki_schema" / "postflight.py"
    ).read_text(encoding="utf-8")
    codes = set(re.findall(r'result\.error\(\s*\n?\s*"([A-Z][A-Z0-9_]+)"', source))
    assert codes == {"LINT_SCRIPT_MISSING", "LINT_FAILED", "D2_SCRIPT_MISSING", "D2_FAILED", "D2_BLOCKED"}
    ids = {control.id for control in registry.checker_controls()}
    for code in codes:
        assert f"wiki.postflight.{code}" in ids, code


def test_the_wiki_checker_controls_cover_dedupe_merge_build_and_secret_shape():
    ids = {control.id for control in registry.checker_controls() if control.family == "wiki-checker"}
    assert {
        "wiki.dedupe.practice_duplicate_session",
        "wiki.dedupe.practice_near_duplicate",
        "wiki.merge.unknown-section",
        "wiki.merge.row-width-mismatch",
        "wiki.preserves-existing",
        "wiki.build-domain-page.multiple-h1",
        "wiki.build-domain-page.unknown-section",
        "wiki.build-incident-card.missing-required-field",
        "wiki.build-incident-card.empty-draft",
        "wiki.secret-shape.strict-credential",
        "wiki.single-table-name",
        "wiki.gate.normalize-unlandable",
        "wiki.gate.normalize-clean",
    } <= ids


# ---------------------------------------------------------------- verify_repo scanner semantics


def test_repo_files_requires_a_real_repository_root(tmp_path: Path):
    with pytest.raises(verify_repo.ScanRootError):
        verify_repo.repo_files(tmp_path / "does-not-exist")
    with pytest.raises(verify_repo.ScanRootError):
        verify_repo.repo_files(tmp_path)
    with pytest.raises(verify_repo.ScanRootError):
        verify_repo.hygiene_violations(tmp_path)


def test_credential_patterns_never_fall_back_to_an_empty_list(monkeypatch: pytest.MonkeyPatch):
    def broken() -> Any:
        raise ImportError("synthetic privacy import failure")

    monkeypatch.setattr(verify_repo, "_load_secret_patterns", broken)
    with pytest.raises(verify_repo.GateError):
        verify_repo._credential_patterns()


def _seed_mini_root(root: Path) -> None:
    (root / "backend" / "ai_flywheel").mkdir(parents=True)
    (root / "scripts").mkdir(parents=True)
    (root / "pyproject.toml").write_text("", encoding="utf-8")
    (root / "backend" / "ai_flywheel" / "__init__.py").write_text("", encoding="utf-8")
    (root / "scripts" / "verify_repo.py").write_text("", encoding="utf-8")
    (root / "CHANGELOG.md").write_text("## [Unreleased]\n", encoding="utf-8")


def test_check_hygiene_fails_when_the_scan_is_below_the_floor(tmp_path: Path):
    root = tmp_path / "mini"
    _seed_mini_root(root)
    result = verify_repo.check_hygiene(root)
    assert result.ok is False
    assert "floor" in result.summary
    assert result.scanned is not None and 0 < result.scanned < verify_repo.MIN_SCAN_FILES
    assert result.scan_root == str(root)


def test_check_hygiene_fails_when_the_root_is_missing(tmp_path: Path):
    result = verify_repo.check_hygiene(tmp_path / "ghost")
    assert result.ok is False
    assert result.scanned == 0
    assert "does not exist" in result.summary


def test_the_other_checks_fail_on_a_missing_target(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    ghost = tmp_path / "ghost"
    monkeypatch.setattr(verify_repo, "REPO_ROOT", ghost)
    openspec = verify_repo.check_openspec()
    assert openspec.ok is False and openspec.scanned == 0
    pytest_result = verify_repo.check_pytest()
    assert pytest_result.ok is False and pytest_result.scanned == 0
    frontend = verify_repo.check_frontend()
    assert frontend.ok is False and frontend.scanned == 0 and "missing" in frontend.summary


def test_the_measured_tree_sits_above_the_scan_floor():
    scanned = len(verify_repo.repo_files())
    assert scanned >= verify_repo.MIN_SCAN_FILES
    assert verify_repo.MIN_SCAN_FILES >= 100
    assert verify_repo.MIN_PYTEST_PASSED >= 100
    assert verify_repo.MIN_PYTEST_PASSED_CORE_ONLY < verify_repo.MIN_PYTEST_PASSED
    assert verify_repo.MIN_OPENSPEC_ITEMS >= 1
    assert verify_repo.MIN_FRONTEND_MODULES >= 100


def test_the_output_parsers_read_the_counts_they_gate_on():
    assert verify_repo.parse_pytest_count("3 failed, 1557 passed, 2 skipped in 395.10s") == 1557
    assert verify_repo.parse_pytest_count("no tests ran in 0.01s") is None
    assert verify_repo.parse_openspec_count("Totals: 17 passed, 0 failed (17 items)") == 17
    assert verify_repo.parse_openspec_count("no totals line") is None
    assert verify_repo.parse_frontend_modules("✓ 1650 modules transformed.") == 1650
    assert verify_repo.parse_frontend_modules("built in 2.70s") is None


def test_check_result_renders_root_and_counts():
    rendered = verify_repo.CheckResult(
        "hygiene", True, "1 file(s) clean", scan_root="/repo", scanned=1, hits=0
    ).render()
    assert "scan root: /repo | scanned: 1 | hits: 0" in rendered


# ---------------------------------------------------------------- wiki practice scan counts


def test_scan_project_practice_cards_reports_its_counts_and_rejects_a_missing_project(tmp_path: Path):
    from ai_flywheel.core.privacy import is_sensitive_frontmatter  # noqa: F401 - ensure the package loads
    from ai_flywheel.plugins.wiki_schema.practice_dedup import scan_project_practice_cards
    from ai_flywheel.plugins.wiki_schema.schema import WikiGateError

    wiki_root = tmp_path / "wiki"
    projects_rel = "wiki-知识库/projects-项目"
    project_dir = wiki_root / projects_rel / "demo"
    practice_dir = project_dir / "实战笔记"
    practice_dir.mkdir(parents=True)
    (practice_dir / "笔记索引.md").write_text("# 索引\n", encoding="utf-8")
    (practice_dir / "demo-2026-11-23-cache.md").write_text(
        "---\ntitle: 缓存排查\ndescription: 缓存命中率骤降\ntype: project-practice-note\n"
        "project_id: demo\nrecord_id: demo-1\nstatus: active\n---\n\n# 缓存排查\n",
        encoding="utf-8",
    )
    (practice_dir / "demo-private.md").write_text(
        "---\ntitle: 私密\nsensitivity: private_sensitive\ntype: project-practice-note\n---\n\n# 私密\n",
        encoding="utf-8",
    )

    stats: dict[str, Any] = {}
    cards = scan_project_practice_cards(wiki_root, projects_rel, "demo", stats=stats)
    assert len(cards) == 1
    assert stats["scanned_files"] == 2
    assert stats["scanned_cards"] == 1
    assert stats["root"].replace("\\", "/").endswith("/projects-项目/demo")

    with pytest.raises(WikiGateError):
        scan_project_practice_cards(wiki_root, projects_rel, "ghost-project")
