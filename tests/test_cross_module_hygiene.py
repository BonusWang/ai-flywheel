"""Cross-module anti-bloat and signal-calibration contracts.

Covers the pieces that must agree across layers:

- governance config thresholds, and the retirement of the Skill usage monitor
  (`stale_skill_days` removed, legacy `skill_assets` rows frozen);
- the core card: no Skill usage ledger section, knowledge-card filtering and cap;
- knowledge path normalization (relative POSIX `.md` keys) at the receipt and
  repository boundaries;
- the live growth ledger without `stale_skill_count`;
- the weekly dream's 14-day observation sweep, untouched `skill_assets` and the
  retired-rule dissent closure;
- the read-only rule audit's `missing_fields` / `incomplete_active_count`.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from ai_flywheel.config import FlywheelConfig, GovernanceConfig
from ai_flywheel.core.core_card import render_core_card
from ai_flywheel.core.dream import (
    audit_rules_report,
    preview_dream_consolidation,
    run_dream_consolidation,
)
from ai_flywheel.models import (
    CreateRuleRequest,
    OutcomeStatus,
    RecordOutcomeRequest,
    RuleRecord,
    RuleStatus,
)
from ai_flywheel.runtime import FlywheelRuntime
from ai_flywheel.storage.db.knowledge_repo import normalize_knowledge_doc_path


def _runtime(tmp_path: Path) -> FlywheelRuntime:
    cfg = FlywheelConfig(base_dir=tmp_path)
    cfg.server.data_dir = str(tmp_path / "data")
    cfg.knowledge_sink.type = "builtin_kb"
    cfg.knowledge_sink.root = str(tmp_path / "data" / "knowledge")
    cfg.sessions.scan_sources = []
    cfg.workflow.schedule_enabled = False
    cfg.runner.mode = "dry_run"
    return FlywheelRuntime(cfg, skip_fts_sync=True, process_role="cli")


def _seed_index_row(rt: FlywheelRuntime, doc_path: str) -> None:
    """Put a document in ``knowledge_fts``: the attribution writers create a ledger row only for
    a document the full-text index holds (the ledger surface is the candidate surface)."""
    with rt.db.connect() as conn:
        conn.execute(
            "INSERT INTO knowledge_fts (doc_path, title_index, description_index, body_index, tags_index, body) "
            "VALUES (?, '', '', '', '', '')",
            (doc_path,),
        )


def _age_skill(rt: FlywheelRuntime, name: str, *, days: int, now: datetime) -> None:
    with rt.db.connect() as conn:
        conn.execute(
            "UPDATE skill_assets SET created_at = ? WHERE skill_name = ?",
            ((now - timedelta(days=days)).isoformat(), name),
        )


# ---------------------------------------------------------------- A1: config defaults


def test_governance_stale_observation_days_default_and_no_skill_monitor_key(tmp_path: Path) -> None:
    cfg = FlywheelConfig(base_dir=tmp_path)
    assert cfg.governance.stale_observation_days == 14
    assert "stale_skill_days" not in GovernanceConfig.model_fields
    # A legacy flywheel.yaml still carrying the retired key loads cleanly (unknown keys ignored).
    legacy = FlywheelConfig.model_validate(
        {"base_dir": str(tmp_path), "governance": {"stale_skill_days": 21}}
    )
    assert legacy.governance.stale_observation_days == 14


# ---------------------------------------------------------------- A2: core card signal


def test_core_card_has_no_skill_usage_ledger_section(tmp_path: Path) -> None:
    rt = _runtime(tmp_path)
    rt.db.upsert_skill_asset(
        skill_name="alpha-skill", source_dir="skills/alpha-skill", description="alpha desc", origin="manual"
    )
    rt.db.upsert_skill_asset(
        skill_name="fail-skill",
        source_dir="skills/fail-skill",
        description="fail desc",
        origin="flywheel_created",
    )
    # Legacy frozen usage counters and health state must never resurface on the card.
    with rt.db.connect() as conn:
        conn.execute(
            "UPDATE skill_assets SET invoke_count = 7, verified_pass_count = 4, fail_count = 3, "
            "health_state = 'failing' WHERE skill_name = 'fail-skill'"
        )

    card = render_core_card(rt.db)
    assert "活跃 Skill 与实效账本" not in card
    assert "成功回执" not in card
    assert "需检修" not in card
    assert "调用 7" not in card
    # The registration count stays in the header; sections renumber 1..3.
    assert "已登记 Skill：2 个" in card
    headings = [line for line in card.splitlines() if line.startswith("## ")]
    assert headings == [
        "## 1. 生效避坑规则（按验证级别与命中排序）",
        "## 2. 错题观察池（事不过三聚类 / 高危直通）",
        "## 3. 关键经验卡与时效提醒",
    ]


def test_core_card_knowledge_section_drops_archived_absolute_and_non_markdown(
    tmp_path: Path,
) -> None:
    rt = _runtime(tmp_path)
    rows = [
        {"doc_path": "lessons/good.md", "helped_count": 3, "freshness_state": "fresh"},
        {"doc_path": "lessons/archived.md", "helped_count": 9, "freshness_state": "archived"},
        {"doc_path": "lessons/superseded.md", "helped_count": 8, "freshness_state": "superseded"},
        {"doc_path": "D:/elsewhere/absolute.md", "helped_count": 7, "freshness_state": "fresh"},
        {"doc_path": "/var/elsewhere/absolute.md", "helped_count": 6, "freshness_state": "fresh"},
        {"doc_path": "lessons/metrics.json", "helped_count": 5, "freshness_state": "fresh"},
        # A duplicate ledger key: rendered once even if a reader returns it twice.
        {"doc_path": "lessons/good.md", "helped_count": 3, "freshness_state": "fresh"},
    ]
    for row in rows:
        rt.db.upsert_knowledge_freshness(
            doc_path=row["doc_path"],
            freshness_tier="evolving",
            last_verified_at="2026-01-01",
            valid_until="2026-06-01",
            freshness_state=row["freshness_state"],
        )
    # `upsert_knowledge_freshness` keeps the ledger unique; feed the renderer a
    # duplicated projection to pin its own de-duplication.
    rt.db.get_knowledge_card_metrics = lambda limit=60: [dict(row) for row in rows]  # type: ignore[method-assign]

    card = render_core_card(rt.db)
    knowledge_section = card.split("## 3. 关键经验卡与时效提醒", 1)[1]
    assert "lessons/good.md" in knowledge_section
    assert knowledge_section.count("`lessons/good.md`") == 1
    for absent in (
        "lessons/archived.md",
        "lessons/superseded.md",
        "D:/elsewhere/absolute.md",
        "/var/elsewhere/absolute.md",
        "lessons/metrics.json",
    ):
        assert absent not in knowledge_section


def test_core_card_knowledge_section_caps_at_18(tmp_path: Path) -> None:
    rt = _runtime(tmp_path)
    rows = [
        {"doc_path": f"lessons/card-{index:02d}.md", "helped_count": index, "freshness_state": "fresh"}
        for index in range(25)
    ]
    rt.db.get_knowledge_card_metrics = lambda limit=60: [dict(row) for row in rows]  # type: ignore[method-assign]
    card = render_core_card(rt.db)
    knowledge_section = card.split("## 3. 关键经验卡与时效提醒", 1)[1]
    assert knowledge_section.count("- `lessons/card-") == 18


# ---------------------------------------------------------------- A3: knowledge paths


def test_normalize_knowledge_doc_path_contract() -> None:
    root = "D:/Knowledge"
    assert normalize_knowledge_doc_path(r"d:\knowledge\lessons\x.md", root) == "lessons/x.md"
    assert normalize_knowledge_doc_path("/kb/lessons/x.md", "/kb") == "lessons/x.md"
    assert normalize_knowledge_doc_path("./lessons/x.md") == "lessons/x.md"
    assert normalize_knowledge_doc_path(r"lessons\windows\path.md") == "lessons/windows/path.md"
    # Outside the root, still absolute, climbing out, empty, or not Markdown: no card.
    assert normalize_knowledge_doc_path("/other/lessons/x.md", "/kb") == ""
    assert normalize_knowledge_doc_path("D:/other/lessons/x.md", root) == ""
    assert normalize_knowledge_doc_path("lessons/../secrets.md", root) == ""
    assert normalize_knowledge_doc_path("") == ""
    assert normalize_knowledge_doc_path("lessons/metrics.json") == ""
    assert normalize_knowledge_doc_path("lessons/no-extension") == ""


def test_knowledge_repo_methods_ignore_absolute_and_non_markdown_paths(tmp_path: Path) -> None:
    rt = _runtime(tmp_path)
    _seed_index_row(rt, "lessons/ok.md")  # attribution creates a row only for an indexed document
    at = "2026-12-14T00:00:00+00:00"
    rt.db.record_knowledge_surfaces(["lessons/ok.md", "D:/elsewhere/bad.md", "lessons/bad.json", ""], at)
    rt.db.record_knowledge_usage(["lessons/ok.md", "D:/elsewhere/bad.md", "lessons/bad.json"], at)
    assert rt.db.refresh_knowledge_freshness(
        ["lessons/ok.md", "D:/elsewhere/bad.md", "lessons/bad.json"], "2026-12-14"
    ) == ["lessons/ok.md"]

    with rt.db.connect() as conn:
        paths = {
            row["doc_path"]
            for row in conn.execute("SELECT doc_path FROM knowledge_card_metrics").fetchall()
        }
    assert paths == {"lessons/ok.md"}


def test_record_outcome_normalizes_used_knowledge_paths_against_the_root(tmp_path: Path) -> None:
    rt = _runtime(tmp_path)
    root = rt.cfg.knowledge_root_path
    absolute = str(root / "lessons" / "absolute-card.md")
    json_path = str(root / "lessons" / "metrics.json")
    # Attribution creates ledger rows only for documents the full-text index holds.
    _seed_index_row(rt, "lessons/absolute-card.md")
    _seed_index_row(rt, "lessons/relative-card.md")
    record = rt.receipts.record_outcome(
        RecordOutcomeRequest(
            session_key="codex:path-normalize",
            client="codex",
            status=OutcomeStatus.UNVERIFIED,
            summary="路径归一化",
            used_knowledge_paths=[absolute, json_path, "lessons/relative-card.md"],
        )
    )
    assert record.used_knowledge_paths == ["lessons/absolute-card.md", "lessons/relative-card.md"]

    with rt.db.connect() as conn:
        paths = {
            row["doc_path"]
            for row in conn.execute("SELECT doc_path FROM knowledge_card_metrics").fetchall()
        }
    assert "lessons/absolute-card.md" in paths
    assert "lessons/relative-card.md" in paths
    assert all("\\" not in path and not path.lower().endswith(".json") for path in paths)


def test_live_growth_metrics_drop_stale_skill_count(tmp_path: Path) -> None:
    rt = _runtime(tmp_path)
    now = datetime.now(timezone.utc)
    rt.db.upsert_skill_asset(
        skill_name="fw-old", source_dir="skills/fw-old", description="", origin="flywheel_created"
    )
    rt.db.upsert_skill_asset(
        skill_name="flaky-skill", source_dir="skills/flaky-skill", description="", origin="manual"
    )
    with rt.db.connect() as conn:
        conn.execute(
            "UPDATE skill_assets SET created_at = ?, health_state = 'stale', invoke_count = 0 WHERE skill_name = 'fw-old'",
            ((now - timedelta(days=30)).isoformat(),),
        )
        conn.execute(
            "UPDATE skill_assets SET fail_count = 3, health_state = 'failing' WHERE skill_name = 'flaky-skill'"
        )

    live = rt.db.compute_live_growth_metrics()
    assert "stale_skill_count" not in live
    assert live["expired_card_count"] == 0
    with pytest.raises(TypeError):
        rt.db.compute_live_growth_metrics(stale_skill_days=10)


# ---------------------------------------------------------------- A4: dream consolidation


def test_dream_default_14_day_observation_sweep_and_read_only_preview(tmp_path: Path) -> None:
    rt = _runtime(tmp_path)
    now = datetime.now(timezone.utc)
    obs, _ = rt.db.upsert_mistake_observation(
        root_cause_key="twenty-day-old", severity_grade="yellow_caught", title="二十天前的低危单次错题"
    )
    with rt.db.connect() as conn:
        conn.execute(
            "UPDATE mistake_observations SET updated_at = ? WHERE obs_id = ?",
            ((now - timedelta(days=20)).isoformat(), obs["obs_id"]),
        )

    preview = preview_dream_consolidation(rt.cfg, rt.db, now_utc=now)
    assert [o["obs_id"] for o in preview["auto_archived_observations"]] == [obs["obs_id"]]
    assert rt.db.get_mistake_observation(obs["obs_id"])["status"] == "observing"

    result = run_dream_consolidation(rt.cfg, rt.db, now_utc=now)
    assert [o["obs_id"] for o in result["auto_archived_observations"]] == [obs["obs_id"]]
    assert rt.db.get_mistake_observation(obs["obs_id"])["status"] == "archived"


def test_dream_leaves_skill_assets_untouched_and_closes_retired_rule_dissents(tmp_path: Path) -> None:
    rt = _runtime(tmp_path)
    now = datetime.now(timezone.utc)

    # A flywheel Skill never invoked for 30 days and a legacy failing row: both freeze.
    rt.db.upsert_skill_asset(
        skill_name="fw-stale", source_dir="skills/fw-stale", description="", origin="flywheel_created"
    )
    _age_skill(rt, "fw-stale", days=30, now=now)
    rt.db.upsert_skill_asset(
        skill_name="failing-skill", source_dir="skills/failing-skill", description="", origin="manual"
    )
    with rt.db.connect() as conn:
        conn.execute(
            "UPDATE skill_assets SET invoke_count = 3, fail_count = 3, health_state = 'failing' "
            "WHERE skill_name = 'failing-skill'"
        )
    skills_before = {s["skill_name"]: s for s in rt.db.list_skill_assets()}

    # One retired rule with an open dissent, one active rule with its own.
    retired = rt.activation.register_rule(
        CreateRuleRequest(rule_id="rule-retired", title="已停用规则", triggers=["retired"], checklist=["check"])
    )
    rt.activation.transition_rule_status(retired.rule_id, RuleStatus.RETIRED, note="演示停用")
    retired_dissent = rt.db.add_dissent_record(
        target_type="rule", target_id=retired.rule_id, counter_claim="停用后仍有反例"
    )
    active = rt.activation.register_rule(
        CreateRuleRequest(rule_id="rule-active", title="仍生效规则", triggers=["active"], checklist=["check"])
    )
    active_dissent = rt.db.add_dissent_record(
        target_type="rule", target_id=active.rule_id, counter_claim="生效规则的反例"
    )

    preview = preview_dream_consolidation(rt.cfg, rt.db, now_utc=now)
    assert "skill_alerts" not in preview
    assert "skill_health_sync" not in preview
    assert not any(str(p).startswith("Skill 清理/检修建议") for p in preview["proposals"])
    assert [d["dissent_id"] for d in preview["closed_dissents"]] == [retired_dissent["dissent_id"]]
    # The preview writes nothing.
    assert rt.db.list_dissent_records(status="open", limit=10)

    result = run_dream_consolidation(rt.cfg, rt.db, now_utc=now)
    assert "skill_alerts" not in result
    assert "skill_health_sync" not in result
    assert not any(str(p).startswith("Skill 清理/检修建议") for p in result["proposals"])
    assert [d["dissent_id"] for d in result["closed_dissents"]] == [retired_dissent["dissent_id"]]

    # Skill usage monitoring is retired: dream never rewrites skill_assets.
    assert {s["skill_name"]: s for s in rt.db.list_skill_assets()} == skills_before
    statuses = {d["dissent_id"]: d["status"] for d in rt.db.list_dissent_records(limit=10)}
    assert statuses[retired_dissent["dissent_id"]] == "dismissed"
    assert statuses[active_dissent["dissent_id"]] == "open"
    events = rt.db.list_audit_events(entity_type="dissent_record", limit=10)
    assert any(e["event_type"] == "dissent_auto_dismissed_rule_retired" for e in events)
    completed = rt.db.list_audit_events(entity_type="dream_consolidation", limit=10)
    done = next(e for e in completed if e["event_type"] == "dream_completed")
    assert "skill_health_sync" not in (done.get("payload") or {})
    assert "skill_alerts" not in (done.get("payload") or {})
    assert "Skill" not in done["summary"]

    # The weekly snapshot keeps its legacy column (no migration) and stores 0, but the
    # dream result and every snapshot reader stop exposing it.
    assert result["snapshot"]["period_key"] == result["period_key"]
    assert "stale_skill_count" not in result["snapshot"]
    assert "stale_skill_count" not in rt.db.get_latest_metrics_snapshot()
    assert all("stale_skill_count" not in row for row in rt.db.list_metrics_snapshots())
    with rt.db.connect() as conn:
        stored = [
            row[0]
            for row in conn.execute("SELECT stale_skill_count FROM flywheel_metrics_snapshots").fetchall()
        ]
    assert stored == [0]


def test_retiring_a_rule_closes_its_open_dissents_immediately(tmp_path: Path) -> None:
    rt = _runtime(tmp_path)
    rule = rt.activation.register_rule(
        CreateRuleRequest(rule_id="rule-to-retire", title="待停用规则", triggers=["retire"], checklist=["check"])
    )
    dissent = rt.db.add_dissent_record(
        target_type="rule", target_id=rule.rule_id, counter_claim="停用前记录的反例"
    )
    rt.activation.transition_rule_status(rule.rule_id, RuleStatus.RETIRED, note="人工停用")
    updated = rt.db.list_dissent_records(target_id=rule.rule_id, limit=10)[0]
    assert updated["dissent_id"] == dissent["dissent_id"]
    assert updated["status"] == "dismissed"


def test_close_dissents_for_retired_rules_can_narrow_to_one_rule(tmp_path: Path) -> None:
    rt = _runtime(tmp_path)
    first = rt.activation.register_rule(
        CreateRuleRequest(rule_id="rule-retired-a", title="停用规则甲", triggers=["a"], checklist=["check"])
    )
    second = rt.activation.register_rule(
        CreateRuleRequest(rule_id="rule-retired-b", title="停用规则乙", triggers=["b"], checklist=["check"])
    )
    rt.activation.transition_rule_status(first.rule_id, RuleStatus.RETIRED, note="停用")
    rt.activation.transition_rule_status(second.rule_id, RuleStatus.RETIRED, note="停用")
    dissent_a = rt.db.add_dissent_record(
        target_type="rule", target_id=first.rule_id, counter_claim="甲的反例"
    )
    dissent_b = rt.db.add_dissent_record(
        target_type="rule", target_id=second.rule_id, counter_claim="乙的反例"
    )

    closed = rt.db.close_dissents_for_retired_rules(actor="dream", rule_id=first.rule_id)
    assert [d["dissent_id"] for d in closed] == [dissent_a["dissent_id"]]
    statuses = {d["dissent_id"]: d["status"] for d in rt.db.list_dissent_records(limit=10)}
    assert statuses[dissent_a["dissent_id"]] == "dismissed"
    assert statuses[dissent_b["dissent_id"]] == "open"


# ---------------------------------------------------------------- A4: read-only rule audit


def test_audit_rules_report_missing_fields_and_seven_day_hint(tmp_path: Path) -> None:
    rt = _runtime(tmp_path)
    now = datetime.now(timezone.utc)
    ten_days_ago = (now - timedelta(days=10)).isoformat()
    twenty_days_ago = (now - timedelta(days=20)).isoformat()

    rules = [
        RuleRecord(
            rule_id="rule-complete",
            title="三件套齐全的生效规则",
            triggers=["ok"],
            checklist=["check"],
            status=RuleStatus.VERIFIED_ACTIVE,
            why="防止回归",
            apply_when="修改时",
            sunset_condition="框架退役后",
        ),
        RuleRecord(
            rule_id="rule-missing-why",
            title="缺少为什么的规则",
            triggers=["why"],
            checklist=["check"],
            status=RuleStatus.VERIFIED_ACTIVE,
            apply_when="修改时",
            sunset_condition="框架退役后",
        ),
        RuleRecord(
            rule_id="rule-missing-all",
            title="三件套全缺的待改规则",
            triggers=["all"],
            checklist=["check"],
            status=RuleStatus.NEEDS_REVISION,
        ),
        RuleRecord(
            rule_id="rule-dormant-missing",
            title="休眠规则不参与三件套统计",
            triggers=["dormant"],
            checklist=["check"],
            status=RuleStatus.DORMANT,
        ),
        RuleRecord(
            rule_id="rule-trial-ten-days",
            title="试运行十天零命中",
            triggers=["trial"],
            checklist=["check"],
            status=RuleStatus.UNVERIFIED_ACTIVE,
            why="防止回归",
            apply_when="修改时",
            sunset_condition="框架退役后",
            hit_count=0,
            created_at=ten_days_ago,
            updated_at=ten_days_ago,
        ),
        RuleRecord(
            rule_id="rule-trial-twenty-days",
            title="试运行二十天零命中",
            triggers=["trial-long"],
            checklist=["check"],
            status=RuleStatus.UNVERIFIED_ACTIVE,
            why="防止回归",
            apply_when="修改时",
            sunset_condition="框架退役后",
            hit_count=0,
            created_at=twenty_days_ago,
            updated_at=twenty_days_ago,
        ),
    ]
    for rule in rules:
        rt.db.upsert_rule(rule)
    before = {r.rule_id: r.updated_at for r in rt.db.list_rules()}

    report = audit_rules_report(rules, rt.cfg, now_utc=now)

    by_id = {item["rule_id"]: item for item in report["items"]}
    assert by_id["rule-complete"]["missing_fields"] == []
    assert by_id["rule-missing-why"]["missing_fields"] == ["why"]
    assert by_id["rule-missing-all"]["missing_fields"] == ["why", "apply_when", "sunset_condition"]
    assert by_id["rule-dormant-missing"]["missing_fields"] == []
    assert report["incomplete_active_count"] == 2
    assert report["readonly"] is True

    trial_ten = by_id["rule-trial-ten-days"]
    assert trial_ten["action"] == "keep"
    assert any("试运行超过 7 天仍零命中" in reason for reason in trial_ten["reasons"])
    trial_twenty = by_id["rule-trial-twenty-days"]
    assert trial_twenty["action"] == "suggest_park"
    assert any("试运行超过 14 天零命中" in reason for reason in trial_twenty["reasons"])

    # The report writes nothing: every stored row keeps its timestamp.
    assert {r.rule_id: r.updated_at for r in rt.db.list_rules()} == before
