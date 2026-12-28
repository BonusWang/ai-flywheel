"""Tests for reconciling removed/parked local skills into ``retired`` health state."""
from __future__ import annotations

import shutil
from pathlib import Path

from ai_flywheel.config import FlywheelConfig
from ai_flywheel.core.dream import run_dream_consolidation
from ai_flywheel.runtime import FlywheelRuntime

REPO_ROOT = Path(__file__).resolve().parent.parent


def _make_runtime(tmp_path: Path, skill_names: list[str]) -> tuple[FlywheelRuntime, Path]:
    profile_dir = tmp_path / "profile"
    if not profile_dir.exists():
        shutil.copytree(REPO_ROOT / "profile", profile_dir)
    skills_dir = tmp_path / "skills"
    skills_dir.mkdir(parents=True, exist_ok=True)
    for name in skill_names:
        sdir = skills_dir / name
        sdir.mkdir(parents=True, exist_ok=True)
        (sdir / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: \"Skill {name} description\"\n---\n# {name}\n",
            encoding="utf-8",
        )
    kb = tmp_path / "kb"
    kb.mkdir(parents=True, exist_ok=True)
    cfg = FlywheelConfig(base_dir=tmp_path)
    cfg.capabilities.skills_dirs = [str(skills_dir)]
    cfg.knowledge_sink.root = str(kb)
    cfg.knowledge_sink.wiki_gate_enabled = False
    return FlywheelRuntime(cfg), skills_dir


def test_missing_local_skill_retires_and_restores_cleanly(tmp_path: Path) -> None:
    rt, skills_dir = _make_runtime(tmp_path, ["alpha-skill", "beta-skill"])
    # A legacy observed row (no local source_dir) plus frozen legacy counters on beta-skill:
    # neither stops the local retire/restore lifecycle.
    with rt.db.connect() as conn:
        conn.execute(
            "INSERT INTO skill_assets (skill_name, source_dir, description, origin, sha256, version, "
            "health_state, created_at, updated_at) "
            "VALUES ('external-plugin', '', '', 'observed', '', 1, 'external', ?, ?)",
            ("2026-01-01T00:00:00+00:00", "2026-01-01T00:00:00+00:00"),
        )
        conn.execute(
            "UPDATE skill_assets SET invoke_count = 5, fail_count = 5 "
            "WHERE skill_name = 'beta-skill'"
        )
    by_name = {s["skill_name"]: s for s in rt.db.list_skill_assets()}
    assert by_name["alpha-skill"]["health_state"] == "active"
    assert by_name["beta-skill"]["health_state"] == "active"
    assert by_name["external-plugin"]["health_state"] == "external"

    # Remove/park beta-skill from disk and re-initialize runtime
    shutil.rmtree(skills_dir / "beta-skill")
    rt2 = FlywheelRuntime(rt.cfg)
    by_name = {s["skill_name"]: s for s in rt2.db.list_skill_assets()}
    assert by_name["alpha-skill"]["health_state"] == "active"
    assert by_name["beta-skill"]["health_state"] == "retired"
    assert by_name["beta-skill"]["invoke_count"] == 5
    assert by_name["beta-skill"]["fail_count"] == 5
    assert by_name["external-plugin"]["health_state"] == "external"

    # Weekly dream no longer syncs Skill health; the retired row stays retired.
    run_dream_consolidation(rt2.cfg, rt2.db)
    by_name = {s["skill_name"]: s for s in rt2.db.list_skill_assets()}
    assert by_name["beta-skill"]["health_state"] == "retired"

    # Restore beta-skill back to disk -> automatically returns to active even with the
    # frozen legacy fail_count (the lifecycle no longer depends on usage counters).
    (skills_dir / "beta-skill").mkdir(parents=True)
    (skills_dir / "beta-skill" / "SKILL.md").write_text(
        "---\nname: beta-skill\ndescription: \"Restored beta skill\"\n---\n# beta\n",
        encoding="utf-8",
    )
    rt3 = FlywheelRuntime(rt.cfg)
    by_name = {s["skill_name"]: s for s in rt3.db.list_skill_assets()}
    assert by_name["beta-skill"]["health_state"] == "active"
    assert by_name["beta-skill"]["fail_count"] == 5


def test_reconcile_guard_skips_when_scan_empty(tmp_path: Path) -> None:
    rt, skills_dir = _make_runtime(tmp_path, ["alpha-skill"])
    # Empty present_names must NOT wipe existing active rows
    retired = rt.db.reconcile_missing_local_skills(set(), [str(skills_dir)])
    assert retired == []
    by_name = {s["skill_name"]: s for s in rt.db.list_skill_assets()}
    assert by_name["alpha-skill"]["health_state"] == "active"
