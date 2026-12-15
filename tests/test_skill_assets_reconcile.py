"""Tests for reconciling removed/parked local skills into ``retired`` health state."""
from __future__ import annotations

import shutil
from datetime import datetime, timezone
from pathlib import Path

from ai_flywheel.config import FlywheelConfig
from ai_flywheel.core.dream import _collect_skill_alerts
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
    # Record an external observed skill (no source_dir) and historical usage on beta-skill
    rt.db.record_skill_usage(["beta-skill", "external-plugin"], status="success")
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
    assert by_name["beta-skill"]["invoke_count"] == 1
    assert by_name["external-plugin"]["health_state"] == "external"

    # Weekly health sync & outcome reconciliation must preserve `retired`
    rt2.db.sync_skill_health_states(stale_days=1)
    rt2.db.reconcile_skill_usage_from_outcomes()
    by_name = {s["skill_name"]: s for s in rt2.db.list_skill_assets()}
    assert by_name["beta-skill"]["health_state"] == "retired"

    # Dream alerts must skip retired skills
    alerts = _collect_skill_alerts(rt2.db, datetime.now(timezone.utc), stale_skill_days=0)
    assert all(a["skill_name"] != "beta-skill" for a in alerts)

    # Restore beta-skill back to disk -> automatically returns to active
    (skills_dir / "beta-skill").mkdir(parents=True)
    (skills_dir / "beta-skill" / "SKILL.md").write_text(
        "---\nname: beta-skill\ndescription: \"Restored beta skill\"\n---\n# beta\n",
        encoding="utf-8",
    )
    rt3 = FlywheelRuntime(rt.cfg)
    by_name = {s["skill_name"]: s for s in rt3.db.list_skill_assets()}
    assert by_name["beta-skill"]["health_state"] == "active"


def test_reconcile_guard_skips_when_scan_empty(tmp_path: Path) -> None:
    rt, skills_dir = _make_runtime(tmp_path, ["alpha-skill"])
    # Empty present_names must NOT wipe existing active rows
    retired = rt.db.reconcile_missing_local_skills(set(), [str(skills_dir)])
    assert retired == []
    by_name = {s["skill_name"]: s for s in rt.db.list_skill_assets()}
    assert by_name["alpha-skill"]["health_state"] == "active"
