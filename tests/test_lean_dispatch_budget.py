"""Lean preflight dispatch, merged policy block and layered context budget (feat-lean-context-loading).

All project names, Skills, rules and knowledge cards are neutral placeholders under
``tmp_path``; no real Wiki, database or model endpoint is touched.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import sqlite3
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

from ai_flywheel.models import CreateRuleRequest, PreflightRequest
from ai_flywheel.runtime import FlywheelRuntime
from ai_flywheel.storage.fs_store import canonical_hash

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"


def _receipt_payload(rt: FlywheelRuntime, receipt_id: str) -> dict[str, Any]:
    (path,) = (Path(rt.cfg.receipts_dir) / "preflight").glob(f"{receipt_id}-*.json")
    return json.loads(path.read_text(encoding="utf-8"))["payload"]


def _seed_index_rows(rt: FlywheelRuntime, paths: list[str]) -> None:
    """Put the documents in ``knowledge_fts``: the retrieval hits the tests stub come from the
    index, and exposure is recorded only for a document the full-text index holds."""
    with rt.db.connect() as conn:
        for doc_path in paths:
            conn.execute(
                "INSERT INTO knowledge_fts (doc_path, title_index, description_index, body_index, tags_index, body) "
                "VALUES (?, '', '', '', '', '')",
                (doc_path,),
            )


def _add_skill(rt: FlywheelRuntime, name: str, description: str) -> None:
    target = Path(rt.cfg.capabilities.skills_dirs[0]) / name
    target.mkdir(parents=True, exist_ok=True)
    (target / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: \"{description}\"\n---\n# body\n",
        encoding="utf-8",
    )


def _write_override(
    tmp_path: Path,
    *,
    anti_rules: dict[str, list[str]] | None = None,
    prefs: dict[str, Any] | None = None,
) -> Path:
    override = tmp_path / "override"
    policies = override / "policies"
    policies.mkdir(parents=True, exist_ok=True)
    anti = anti_rules or {
        "fast": ["轻量核心行"],
        "baseline": ["基线核心行"],
        "execution": ["执行核心行"],
    }
    (policies / "anti_laziness.yaml").write_text(
        "\n".join(
            [
                'policy_id: "anti_laziness"',
                'version: "3.2.0"',
                "enabled: true",
                "fast:",
                "  enabled: true",
                '  tag: "[反偷懒·轻量]"',
                "  rules:",
                *[f"    - \"{line}\"" for line in anti.get("fast", [])],
                "baseline:",
                "  enabled: true",
                '  tag: "[反偷懒·基线]"',
                "  rules:",
                *[f"    - \"{line}\"" for line in anti.get("baseline", [])],
                "execution:",
                "  enabled: true",
                '  tag: "[反偷懒·执行]"',
                "  trigger_keywords:",
                "    - \"修复\"",
                "  rules:",
                *[f"    - \"{line}\"" for line in anti.get("execution", [])],
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    prefs_doc = prefs or {
        "address_as": "Dev",
        "expression_style": ["偏好细节甲"],
        "thinking_framework": ["思考细节乙"],
        "non_negotiables": ["红线核心丙"],
    }
    lines = [
        'policy_id: "user_preferences"',
        'version: "1.0.0"',
        "enabled: true",
        f"address_as: \"{prefs_doc.get('address_as', 'Dev')}\"",
        "expression_style:",
        *[f"  - \"{item}\"" for item in prefs_doc.get("expression_style", [])],
        "thinking_framework:",
        *[f"  - \"{item}\"" for item in prefs_doc.get("thinking_framework", [])],
        "non_negotiables:",
        *[f"  - \"{item}\"" for item in prefs_doc.get("non_negotiables", [])],
    ]
    (policies / "user_preferences.yaml").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return override


def _register_rule(
    rt: FlywheelRuntime,
    rule_id: str,
    *,
    projects: list[str],
    triggers: list[str],
    title: str | None = None,
    checklist: list[str] | None = None,
    applicable_skills: list[str] | None = None,
) -> str:
    rule = rt.activation.register_rule(
        CreateRuleRequest(
            rule_id=rule_id,
            title=title or f"{rule_id} 标题",
            projects=projects,
            triggers=triggers,
            checklist=checklist or ["核对步骤一"],
            forbidden_routes=["跳过核对"],
            applicable_skills=list(applicable_skills or []),
        )
    )
    return rule.rule_id


def _fake_knowledge_hits(monkeypatch: pytest.MonkeyPatch, rt: FlywheelRuntime, paths: list[str]) -> None:
    hits = [{"doc_path": path, "score": -float(index)} for index, path in enumerate(paths)]

    def _search(query: str, **kwargs: Any) -> list[dict[str, Any]]:
        return [dict(hit) for hit in hits]

    monkeypatch.setattr(rt.db, "search_knowledge_fts", _search)


# ---------------------------------------------------------------- Skill 打分 (task 10)


def test_skill_description_only_is_not_eligible_when_enabled_and_disabled_keeps_legacy(
    make_runtime,
) -> None:
    rt = make_runtime()
    _add_skill(
        rt,
        "deploy-checker",
        "核对服务发布镜像版本。触发：镜像部署/环境发布/版本核对/冒烟/回滚/备份",
    )
    task = "帮我核对镜像部署的环境发布版本核对与冒烟回滚备份"
    # Enabled: description tokens only rank, they never qualify a Skill.
    assert rt.activation.suggest_skills(task, [], mode="execution") == []
    # Disabled: the legacy description scoring still qualifies it in execution mode.
    rt.cfg.lean_context.enabled = False
    legacy = rt.activation.suggest_skills(task, [], mode="execution")
    assert [skill["name"] for skill in legacy] == ["deploy-checker"]


def test_skill_primary_hits_order_and_cap_apply_in_every_mode(make_runtime) -> None:
    rt = make_runtime()
    rt.cfg.lean_context.skill_max_per_turn = 3
    # Five Skills whose names all appear in the task: every one has a primary hit.
    for name in ("alpha-skill", "beta-skill", "gamma-skill", "delta-skill", "epsilon-skill"):
        _add_skill(rt, name, "通用说明")
    _add_skill(rt, "rule-bound-skill", "仅被规则绑定")
    task = "请处理 alpha-skill beta-skill gamma-skill delta-skill epsilon-skill 的相关工作"
    rule = _register_rule(
        rt,
        "rule-skill-bind",
        projects=["proj-a"],
        triggers=["通用说明", "请处理"],
        title="绑定技能规则",
        applicable_skills=["rule-bound-skill"],
    )
    matched = rt.activation.match_rules(task, "proj-a")
    assert [r.rule_id for r in matched] == [rule]
    # Rule-bound hit qualifies even when the name never appears in the task.

    for mode in ("fast", "execution", "baseline"):
        hits = rt.activation.suggest_skills(task, matched, mode=mode)
        assert len(hits) == 3
        names = [skill["name"] for skill in hits]
        assert "rule-bound-skill" in names
        assert names == [skill["name"] for skill in sorted(hits, key=lambda s: s["score"], reverse=True)]

    # The receipt records how many Skills were scored, not only how many were suggested.
    resp = rt.activation.preflight_activate(
        PreflightRequest(task=task, project="proj-a", client="codex", session_id="s-skills", mode="fast")
    )
    payload = _receipt_payload(rt, resp.receipt_id)
    assert payload["skills_considered"] == len(rt.activation.probe_local_skills()) == 6
    assert len(resp.suggested_skills) == 3


# ---------------------------------------------------------------- 规则匹配 (task 11)


def test_project_scoped_rule_ranks_before_generic_and_generic_needs_min_hits(make_runtime) -> None:
    rt = make_runtime()
    _register_rule(rt, "rule-generic-one", projects=["generic"], triggers=["缓存"], title="缓存通用规则")
    _register_rule(rt, "rule-scoped", projects=["proj-a"], triggers=["缓存"], title="项目缓存规则")
    task = "排查缓存失效问题"
    resp = rt.activation.preflight_activate(
        PreflightRequest(task=task, project="proj-a", client="codex", session_id="s-rule-1")
    )
    # One trigger on a generic rule is below the default threshold of 2 signals.
    assert [r.rule_id for r in resp.matched_rules] == ["rule-scoped"]
    assert _receipt_payload(rt, resp.receipt_id)["rules_generic_excluded"] == 1

    # Two signals on the generic rule qualify it, but the project-scoped rule still ranks first
    # even though the generic rule scores higher.
    _register_rule(rt, "rule-generic-two", projects=["generic"], triggers=["缓存", "排查"], title="缓存排查通用规则")
    matched = rt.activation.match_rules(task, "proj-a")
    assert [r.rule_id for r in matched] == ["rule-scoped", "rule-generic-two"]

    # The threshold is configurable and disabled mode keeps the legacy scoring only.
    rt.cfg.lean_context.rule_generic_min_hits = 1
    ids = [r.rule_id for r in rt.activation.match_rules(task, "proj-a")]
    assert ids[0] == "rule-scoped" and "rule-generic-one" in ids
    rt.cfg.lean_context.enabled = False
    disabled_ids = [r.rule_id for r in rt.activation.match_rules(task, "proj-a")]
    assert disabled_ids[0] == "rule-generic-two" and "rule-generic-one" in disabled_ids


def test_rule_cap_stays_five(make_runtime) -> None:
    rt = make_runtime()
    for index in range(7):
        _register_rule(
            rt,
            f"rule-scoped-{index}",
            projects=["proj-a"],
            triggers=["缓存", "排查"],
            title=f"规则{index}",
        )
    assert len(rt.activation.match_rules("排查缓存问题", "proj-a")) == 5


# ---------------------------------------------------------------- 策略块 (task 12)


def test_merged_policy_block_single_title_hash_and_unchanged_response_fields(make_runtime) -> None:
    rt = make_runtime()
    request = PreflightRequest(task="分析一下这个方案", project="proj-a", client="codex", session_id="s-block", turn_id="t-1")
    first = rt.activation.preflight_activate(request)

    assert first.compact_context.startswith("[协作策略]\n")
    assert first.compact_context.count("[协作策略]") == 1
    for section in ("[反偷懒·基线]", "[协作对象]", "[表达偏好]", "[思考判断]", "[协作红线]"):
        assert section in first.compact_context
    # Response fields keep their legacy meaning and content.
    assert first.policy_card == rt.policies.render_anti_laziness_card("baseline")
    assert first.user_preferences_card == rt.policies.render_user_preferences_card(mode="baseline")
    assert first.policy_card in first.compact_context
    assert first.user_preferences_card in first.compact_context

    payload = _receipt_payload(rt, first.receipt_id)
    expected_prefs_hash = canonical_hash({"user_preferences_card": first.user_preferences_card})[:16]
    assert payload["user_preferences_hash"] == expected_prefs_hash
    assert payload["policy_block_hash"]
    assert payload["policy_block_hash"] != expected_prefs_hash

    # Unchanged continuation: block is not repeated, hash still describes the full block.
    second = rt.activation.preflight_activate(request.model_copy(update={"turn_id": "t-2", "task": "继续"}))
    assert second.compact_context == ""
    assert _receipt_payload(rt, second.receipt_id)["policy_block_hash"] == payload["policy_block_hash"]

    # A different mode renders a different full block, so its hash changes as well.
    deep = rt.activation.preflight_activate(
        request.model_copy(update={"turn_id": "t-3", "session_id": "s-block-2", "task": "修复并深审架构"})
    )
    assert _receipt_payload(rt, deep.receipt_id)["policy_block_hash"] != payload["policy_block_hash"]
    assert deep.compact_context.count("[协作策略]") == 1


def test_disabled_switch_renders_the_legacy_two_cards(make_runtime) -> None:
    rt = make_runtime(configure=lambda cfg: setattr(cfg.lean_context, "enabled", False))
    resp = rt.activation.preflight_activate(
        PreflightRequest(task="分析一下这个方案", project="proj-a", client="codex", session_id="s-old-cards")
    )
    assert "[协作策略]" not in resp.compact_context
    assert resp.compact_context.startswith(resp.policy_card)
    assert resp.user_preferences_card in resp.compact_context


# ---------------------------------------------------------------- 分层预算 (task 13)


def test_layered_budget_trims_in_fixed_order_and_counts_the_receipt(
    make_runtime, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    override = _write_override(
        tmp_path,
        prefs={
            "address_as": "Dev",
            "expression_style": ["表达偏好" + "详" * 220],
            "thinking_framework": ["思考判断" + "细" * 240],
            "non_negotiables": ["红线内容不可裁剪"],
        },
    )

    def _configure(cfg) -> None:
        cfg.lean_context.context_budget.total_chars = 600
        cfg.lean_context.context_budget.policy_chars = 5000
        cfg.lean_context.context_budget.rules_chars = 5000
        cfg.lean_context.context_budget.skills_chars = 5000
        cfg.lean_context.context_budget.knowledge_chars = 5000
        cfg.lean_context.context_budget.reminder_chars = 200

    rt = make_runtime(override_dir=override, configure=_configure)
    _fake_knowledge_hits(monkeypatch, rt, ["lessons/k-one.md", "lessons/k-two.md", "lessons/k-three.md"])
    for name, desc in (
        ("alpha-skill", "技能描述甲" + "长" * 80),
        ("beta-skill", "技能描述乙" + "长" * 80),
        ("gamma-skill", "技能描述丙" + "长" * 80),
    ):
        _add_skill(rt, name, desc)
    _register_rule(
        rt,
        "rule-top",
        projects=["proj-a"],
        triggers=["修复", "缓存", "连接池"],
        title="最高分规则",
        checklist=["核对第一项" + "查" * 60, "核对第二项" + "查" * 60, "核对第三项" + "查" * 60],
    )
    _register_rule(rt, "rule-mid", projects=["proj-a"], triggers=["缓存", "连接池"], title="中等规则")
    _register_rule(rt, "rule-low", projects=["proj-a"], triggers=["连接池"], title="最低规则")

    resp = rt.activation.preflight_activate(
        PreflightRequest(
            task="修复缓存与连接池并核对 alpha-skill beta-skill gamma-skill",
            project="proj-a",
            client="codex",
            session_id="s-budget",
            mode="execution",
        )
    )
    payload = _receipt_payload(rt, resp.receipt_id)
    budget = payload["context_budget"]

    assert budget["total_chars"] == 600
    assert budget["used_chars"] == len(resp.compact_context)
    assert budget["estimated"] is True
    assert budget["estimated_tokens"] == budget["used_chars"] // 4
    assert budget["over_budget_core"] is False
    assert budget["used_chars"] <= budget["total_chars"]
    assert set(budget["blocks"]) == {"policy", "rules", "skills", "knowledge", "reminder"}
    assert sum(1 for value in budget["blocks"].values() if value > 0) >= 3
    assert isinstance(payload["elapsed_ms"], (int, float)) and payload["elapsed_ms"] >= 0

    trimmed = budget["trimmed"]
    assert trimmed
    # The fixed trim order: knowledge pointers from lowest relevance, then Skill descriptions,
    # then rules, then preference detail sections, then non-core policy lines.
    def _category(item: str) -> str:
        return item.split(":", 1)[0]

    category_rank = {"knowledge": 0, "skills": 1, "rules": 2, "policy": 3}
    ranks = [category_rank[_category(item)] for item in trimmed]
    assert ranks == sorted(ranks)
    # Knowledge pointers are dropped from lowest relevance first.
    knowledge_trimmed = [item for item in trimmed if item.startswith("knowledge:")]
    assert knowledge_trimmed[:2] == ["knowledge:lessons/k-three.md", "knowledge:lessons/k-two.md"]
    # Never-trimmed core survives: red line, anti-laziness core line and closing reminder.
    assert "[协作红线]" in resp.compact_context
    assert "红线内容不可裁剪" in resp.compact_context
    assert "执行核心行" in resp.compact_context
    assert resp.compact_context.splitlines()[-1].startswith("[收尾提醒]")
    # At least the top-scored rule is kept; the lowest-scored one is the one trimmed.
    assert "最高分规则" in resp.compact_context
    assert "最低规则" not in resp.compact_context
    if "rules:rule-low" in trimmed:
        assert trimmed.index("rules:rule-low") < len(trimmed)


def test_over_budget_core_outputs_all_core_and_sets_the_flag(
    make_runtime, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    override = _write_override(
        tmp_path,
        anti_rules={"fast": ["轻量核心行"], "baseline": ["基线核心行"], "execution": ["执行核心行" + "核" * 700]},
        prefs={
            "address_as": "Dev",
            "expression_style": ["偏好细节甲"],
            "thinking_framework": ["思考细节乙"],
            "non_negotiables": ["红线核心丙" + "线" * 100],
        },
    )

    def _configure(cfg) -> None:
        cfg.lean_context.context_budget.total_chars = 600
        cfg.lean_context.context_budget.policy_chars = 5000
        cfg.lean_context.context_budget.rules_chars = 5000
        cfg.lean_context.context_budget.skills_chars = 5000
        cfg.lean_context.context_budget.knowledge_chars = 5000
        cfg.lean_context.context_budget.reminder_chars = 200

    rt = make_runtime(override_dir=override, configure=_configure)
    _fake_knowledge_hits(monkeypatch, rt, ["lessons/k-one.md"])
    _register_rule(rt, "rule-core", projects=["proj-a"], triggers=["修复", "缓存"], title="核心规则")

    resp = rt.activation.preflight_activate(
        PreflightRequest(
            task="修复缓存问题",
            project="proj-a",
            client="codex",
            session_id="s-over-core",
            mode="execution",
        )
    )
    budget = _receipt_payload(rt, resp.receipt_id)["context_budget"]
    assert budget["over_budget_core"] is True
    assert budget["used_chars"] > budget["total_chars"]
    assert budget["used_chars"] == len(resp.compact_context)
    # Every core line is still present in full.
    assert "执行核心行" + "核" * 700 in resp.compact_context
    assert "红线核心丙" + "线" * 100 in resp.compact_context
    assert resp.compact_context.splitlines()[-1].startswith("[收尾提醒]")
    # Trimmable content was still removed while trying to reach the total budget.
    assert budget["trimmed"]
    assert "knowledge:lessons/k-one.md" in budget["trimmed"]


def test_layer_cap_trims_inside_the_layer_before_the_total_budget(make_runtime) -> None:
    rt = make_runtime()
    for name, desc in (
        ("alpha-skill", "描述甲" + "长" * 200),
        ("beta-skill", "描述乙" + "长" * 200),
    ):
        _add_skill(rt, name, desc)
    rt.cfg.lean_context.context_budget.skills_chars = 60
    rt.cfg.lean_context.context_budget.total_chars = 2400
    resp = rt.activation.preflight_activate(
        PreflightRequest(
            task="请处理 alpha-skill beta-skill 的说明",
            project="proj-a",
            client="codex",
            session_id="s-skill-cap",
            mode="baseline",
        )
    )
    budget = _receipt_payload(rt, resp.receipt_id)["context_budget"]
    assert budget["blocks"]["skills"] <= 60
    assert "alpha-skill" in resp.compact_context and "beta-skill" in resp.compact_context
    assert "描述甲" not in resp.compact_context and "描述乙" not in resp.compact_context
    assert "skills:beta-skill:description" in budget["trimmed"]
    assert "skills:alpha-skill:description" in budget["trimmed"]


def test_disabled_switch_records_budget_without_trimming(
    make_runtime, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _configure(cfg) -> None:
        cfg.lean_context.enabled = False
        cfg.lean_context.context_budget.total_chars = 600

    rt = make_runtime(configure=_configure)
    _fake_knowledge_hits(monkeypatch, rt, ["lessons/k-one.md", "lessons/k-two.md", "lessons/k-three.md"])
    _add_skill(rt, "alpha-skill", "一段不会出现在旧模式里的描述")
    _register_rule(
        rt,
        "rule-old",
        projects=["proj-a"],
        triggers=["修复", "缓存"],
        title="旧模式规则",
        checklist=["核对第一项" + "查" * 60, "核对第二项" + "查" * 60, "核对第三项" + "查" * 60],
    )
    resp = rt.activation.preflight_activate(
        PreflightRequest(
            task="修复缓存并核对 alpha-skill",
            project="proj-a",
            client="codex",
            session_id="s-old-budget",
            mode="execution",
        )
    )
    payload = _receipt_payload(rt, resp.receipt_id)
    budget = payload["context_budget"]
    assert "[协作策略]" not in resp.compact_context
    assert "[推荐 Skill] alpha-skill" in resp.compact_context
    assert "[关联知识指针]" in resp.compact_context
    assert budget["trimmed"] == []
    assert budget["over_budget_core"] is False
    assert budget["used_chars"] == len(resp.compact_context)
    assert budget["used_chars"] > budget["total_chars"]
    assert set(budget["blocks"]) == {"policy", "rules", "skills", "knowledge", "reminder"}
    assert budget["blocks"]["knowledge"] > 0
    assert payload["elapsed_ms"] >= 0
    assert payload["policy_block_hash"]
    assert payload["skills_considered"] >= 1
    assert payload["rules_generic_excluded"] == 0


# ---------------------------------------------------------------- 裁剪后的注入记账 (review round 1)


def test_fully_trimmed_knowledge_pointers_are_not_recorded_surfaced_or_deduped(
    make_runtime, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _configure(cfg) -> None:
        cfg.lean_context.context_budget.knowledge_chars = 5
        cfg.lean_context.context_budget.total_chars = 4000
        cfg.lean_context.context_budget.policy_chars = 4000
        cfg.lean_context.context_budget.rules_chars = 4000
        cfg.lean_context.context_budget.skills_chars = 4000

    rt = make_runtime(configure=_configure)
    paths = ["lessons/k-one.md", "lessons/k-two.md", "lessons/k-three.md", "lessons/k-four.md"]
    hits = [{"doc_path": path, "score": -float(index)} for index, path in enumerate(paths)]

    def _search(query: str, **kwargs: Any) -> list[dict[str, Any]]:
        excluded = set(kwargs.get("exclude_paths") or set())
        return [dict(hit) for hit in hits if hit["doc_path"] not in excluded]

    monkeypatch.setattr(rt.db, "search_knowledge_fts", _search)
    _seed_index_rows(rt, paths)
    request = PreflightRequest(
        task="排查缓存失效与连接池打满导致接口超时报错的根因并核对重试配置的验收方式",
        project="proj-a",
        client="codex",
        session_id="s-trim-k",
        turn_id="t-1",
        mode="baseline",
    )
    first = rt.activation.preflight_activate(request)
    payload = _receipt_payload(rt, first.receipt_id)

    assert "[关联知识指针]" not in first.compact_context
    assert payload["context_budget"]["blocks"]["knowledge"] == 0
    assert payload["context_budget"]["trimmed"] == [
        "knowledge:lessons/k-four.md",
        "knowledge:lessons/k-three.md",
        "knowledge:lessons/k-two.md",
        "knowledge:lessons/k-one.md",
    ]
    # The response keeps retrieval semantics: all four hits came back from retrieval.
    assert [hit["doc_path"] for hit in first.knowledge_hits] == paths
    # Receipt, exposure accounting and the session's "already shown" state only record
    # what was actually injected.
    assert payload["knowledge_pointers"] == []
    assert payload["knowledge_shadow"] == []
    assert payload["knowledge_scope"]["retrieved"] == 4
    assert payload["knowledge_scope"]["returned"] == 0
    with rt.db.connect() as conn:
        surfaces = {
            row["doc_path"]: row["surface_count"]
            for row in conn.execute("SELECT doc_path, surface_count FROM knowledge_card_metrics")
        }
    assert surfaces == {}
    assert rt.db.get_session_preflight_state("codex:s-trim-k").already_surfaced == set()

    # With room in the budget the trimmed pointers are injected on the next turn.
    rt.cfg.lean_context.context_budget.knowledge_chars = 4000
    second = rt.activation.preflight_activate(request.model_copy(update={"turn_id": "t-2"}))
    payload2 = _receipt_payload(rt, second.receipt_id)
    assert [hit["doc_path"] for hit in second.knowledge_hits] == paths
    assert "[关联知识指针]" in second.compact_context
    assert payload2["knowledge_pointers"] == paths
    assert payload2["knowledge_scope"]["retrieved"] == 4
    assert payload2["knowledge_scope"]["returned"] == 4
    with rt.db.connect() as conn:
        surfaces2 = {
            row["doc_path"]: row["surface_count"]
            for row in conn.execute("SELECT doc_path, surface_count FROM knowledge_card_metrics")
        }
    assert surfaces2 == {path: 1 for path in paths}
    assert rt.db.get_session_preflight_state("codex:s-trim-k").already_surfaced == set(paths)


def test_partially_trimmed_knowledge_records_only_the_kept_pointers(
    make_runtime, monkeypatch: pytest.MonkeyPatch
) -> None:
    rt = make_runtime()
    paths = ["lessons/k-one.md", "lessons/k-two.md", "lessons/k-three.md", "lessons/k-four.md"]
    hits = [{"doc_path": path, "score": -float(index)} for index, path in enumerate(paths)]

    def _search(query: str, **kwargs: Any) -> list[dict[str, Any]]:
        excluded = set(kwargs.get("exclude_paths") or set())
        return [dict(hit) for hit in hits if hit["doc_path"] not in excluded]

    monkeypatch.setattr(rt.db, "search_knowledge_fts", _search)
    _seed_index_rows(rt, paths)
    # "[关联知识指针] " + the two shortest paths fits in 50 characters; the third does not.
    rt.cfg.lean_context.context_budget.knowledge_chars = 50
    request = PreflightRequest(
        task="排查缓存失效与连接池打满导致接口超时报错的根因并核对重试配置的验收方式",
        project="proj-a",
        client="codex",
        session_id="s-trim-k-part",
        turn_id="t-1",
        mode="baseline",
    )
    first = rt.activation.preflight_activate(request)
    payload = _receipt_payload(rt, first.receipt_id)

    assert payload["knowledge_pointers"] == ["lessons/k-one.md", "lessons/k-two.md"]
    assert payload["knowledge_scope"]["retrieved"] == 4
    assert payload["knowledge_scope"]["returned"] == 2
    assert payload["context_budget"]["trimmed"] == [
        "knowledge:lessons/k-four.md",
        "knowledge:lessons/k-three.md",
    ]
    assert "lessons/k-one.md" in first.compact_context and "lessons/k-two.md" in first.compact_context
    assert "lessons/k-three.md" not in first.compact_context
    assert rt.db.get_session_preflight_state("codex:s-trim-k-part").already_surfaced == {
        "lessons/k-one.md",
        "lessons/k-two.md",
    }
    with rt.db.connect() as conn:
        surfaces = {
            row["doc_path"]: row["surface_count"]
            for row in conn.execute("SELECT doc_path, surface_count FROM knowledge_card_metrics")
        }
    assert surfaces == {"lessons/k-one.md": 1, "lessons/k-two.md": 1}

    # Next turn only the trimmed pointers come back; the injected ones stay excluded.
    rt.cfg.lean_context.context_budget.knowledge_chars = 4000
    second = rt.activation.preflight_activate(request.model_copy(update={"turn_id": "t-2"}))
    payload2 = _receipt_payload(rt, second.receipt_id)
    assert [hit["doc_path"] for hit in second.knowledge_hits] == [
        "lessons/k-three.md",
        "lessons/k-four.md",
    ]
    assert payload2["knowledge_pointers"] == ["lessons/k-three.md", "lessons/k-four.md"]
    assert payload2["knowledge_scope"]["retrieved"] == 2
    assert payload2["knowledge_scope"]["returned"] == 2


def test_trimmed_rule_is_left_out_of_injected_rules_and_can_be_injected_again(make_runtime) -> None:
    def _configure(cfg) -> None:
        cfg.lean_context.context_budget.rules_chars = 120
        cfg.lean_context.context_budget.total_chars = 20000
        cfg.lean_context.context_budget.policy_chars = 5000

    rt = make_runtime(configure=_configure)
    long_check = "核对第一项" + "查" * 60
    _register_rule(
        rt,
        "rule-top",
        projects=["proj-a"],
        triggers=["修复", "缓存", "连接池"],
        title="最高分规则",
        checklist=[long_check],
    )
    _register_rule(rt, "rule-low", projects=["proj-a"], triggers=["缓存", "连接池"], title="最低分规则")
    request = PreflightRequest(
        task="修复缓存与连接池问题",
        project="proj-a",
        client="codex",
        session_id="s-trim-r",
        turn_id="t-1",
        mode="execution",
    )
    first = rt.activation.preflight_activate(request)
    payload = _receipt_payload(rt, first.receipt_id)

    assert "rules:rule-low" in payload["context_budget"]["trimmed"]
    assert "最高分规则" in first.compact_context and "最低分规则" not in first.compact_context
    # matched_rule_ids keeps its "matched rules" meaning; injected_rules holds only the rule
    # that survived the budget, with the checks and routes exactly as rendered.
    assert payload["matched_rule_ids"] == ["rule-top", "rule-low"]
    assert [rule.rule_id for rule in first.matched_rules] == ["rule-top", "rule-low"]
    assert list(payload["injected_rules"]) == ["rule-top"]
    shown = payload["injected_rules"]["rule-top"]
    assert shown["shown_checks"] == [long_check]
    assert shown["shown_forbidden_routes"] == ["跳过核对"]
    assert "必查: " + long_check in first.compact_context
    assert "禁用路线: 跳过核对" in first.compact_context
    # A trimmed rule is not "already shown": the next turn can inject it again.
    assert rt.db.get_session_preflight_state("codex:s-trim-r").prior_rule_ids == {"rule-top"}

    rt.cfg.lean_context.context_budget.rules_chars = 5000
    second = rt.activation.preflight_activate(request.model_copy(update={"turn_id": "t-2"}))
    payload2 = _receipt_payload(rt, second.receipt_id)
    assert "最低分规则" in second.compact_context
    assert payload2["matched_rule_ids"] == ["rule-top", "rule-low"]
    assert list(payload2["injected_rules"]) == ["rule-low"]
    shown2 = payload2["injected_rules"]["rule-low"]
    assert shown2["shown_checks"] == ["核对步骤一"]
    assert "必查: 核对步骤一" in second.compact_context


def test_skill_description_trimming_keeps_receipt_and_context_consistent(make_runtime) -> None:
    rt = make_runtime()
    for name, desc in (("alpha-skill", "描述甲" + "长" * 200), ("beta-skill", "描述乙" + "长" * 200)):
        _add_skill(rt, name, desc)
    rt.cfg.lean_context.context_budget.skills_chars = 60
    rt.cfg.lean_context.context_budget.total_chars = 2400
    resp = rt.activation.preflight_activate(
        PreflightRequest(
            task="请处理 alpha-skill beta-skill 的说明",
            project="proj-a",
            client="codex",
            session_id="s-skill-receipt",
            mode="baseline",
        )
    )
    payload = _receipt_payload(rt, resp.receipt_id)
    names = [skill["name"] for skill in resp.suggested_skills]
    assert names == ["alpha-skill", "beta-skill"]
    assert payload["suggested_skills"] == names
    # Only descriptions are trimmed; the names the response and the receipt list are exactly
    # the ones the compact context still renders.
    skill_line = next(line for line in resp.compact_context.splitlines() if line.startswith("[推荐 Skill]"))
    assert skill_line == "[推荐 Skill] " + ", ".join(names)
    assert payload["context_budget"]["blocks"]["skills"] == len(skill_line)
    assert "skills:beta-skill:description" in payload["context_budget"]["trimmed"]
    assert "skills:alpha-skill:description" in payload["context_budget"]["trimmed"]


# ---------------------------------------------------------------- policy_block_hash 续轮去重 (review round 1)


def _policy_yaml(data: dict[str, Any]) -> str:
    return yaml.safe_dump(data, allow_unicode=True, sort_keys=False)


def _anti_policy_doc(*baseline_rules: str) -> str:
    return _policy_yaml(
        {
            "policy_id": "anti_laziness",
            "version": "3.2.0",
            "enabled": True,
            "baseline": {"enabled": True, "tag": "[反偷懒·基线]", "rules": list(baseline_rules)},
        }
    )


def _prefs_policy_doc(address_as: str) -> str:
    return _policy_yaml(
        {
            "policy_id": "user_preferences",
            "version": "1.0.0",
            "enabled": True,
            "address_as": address_as,
            "expression_style": ["偏好细节甲"],
            "thinking_framework": ["思考细节乙"],
            "non_negotiables": ["红线核心丙"],
        }
    )


def test_changed_policy_section_is_re_emitted_once_then_deduped_again(make_runtime, tmp_path: Path) -> None:
    rt = make_runtime(override_dir=_write_override(tmp_path))
    request = PreflightRequest(
        task="分析一下这个方案",
        project="proj-a",
        client="codex",
        session_id="s-policy-hash",
        turn_id="t-1",
        mode="baseline",
    )
    first = rt.activation.preflight_activate(request)
    first_payload = _receipt_payload(rt, first.receipt_id)
    assert "基线核心行" in first.compact_context
    assert "[协作对象]" in first.compact_context
    assert first_payload["policy_card_hash"]

    rt.policies.update_policy_yaml("anti_laziness", _anti_policy_doc("基线核心行（已修改）"))
    second = rt.activation.preflight_activate(request.model_copy(update={"turn_id": "t-2"}))
    second_payload = _receipt_payload(rt, second.receipt_id)
    assert second_payload["policy_block_hash"] != first_payload["policy_block_hash"]
    assert second.compact_context.startswith("[协作策略]\n")
    assert "[反偷懒·基线]" in second.compact_context
    assert "基线核心行（已修改）" in second.compact_context
    # The preferences did not change: only the changed policy section is re-sent.
    assert "[协作对象]" not in second.compact_context
    assert "[协作红线]" not in second.compact_context

    # Nothing changed any more: the block is deduped again.
    third = rt.activation.preflight_activate(request.model_copy(update={"turn_id": "t-3"}))
    assert third.compact_context == ""

    # Without a session id there is no continuation: the full block goes out every time.
    anonymous = request.model_copy(update={"session_id": "", "turn_id": "t-8"})
    for _ in range(2):
        resp = rt.activation.preflight_activate(anonymous)
        assert resp.compact_context.startswith("[协作策略]\n")
        assert "基线核心行（已修改）" in resp.compact_context
        assert "[协作对象]" in resp.compact_context


def test_changed_preferences_send_only_the_preferences_section(make_runtime, tmp_path: Path) -> None:
    rt = make_runtime(override_dir=_write_override(tmp_path))
    request = PreflightRequest(
        task="分析一下这个方案",
        project="proj-a",
        client="codex",
        session_id="s-prefs-hash",
        turn_id="t-1",
        mode="baseline",
    )
    first = rt.activation.preflight_activate(request)
    first_payload = _receipt_payload(rt, first.receipt_id)
    assert "基线核心行" in first.compact_context

    rt.policies.update_policy_yaml("user_preferences", _prefs_policy_doc("Dev2"))
    second = rt.activation.preflight_activate(request.model_copy(update={"turn_id": "t-2"}))
    second_payload = _receipt_payload(rt, second.receipt_id)
    assert second_payload["policy_block_hash"] != first_payload["policy_block_hash"]
    # The existing preferences hash contract is kept.
    assert second_payload["user_preferences_hash"] != first_payload["user_preferences_hash"]
    assert second_payload["policy_card_hash"] == first_payload["policy_card_hash"]
    assert "[协作策略]" in second.compact_context
    assert "[协作对象] 称呼：Dev2" in second.compact_context
    # The unchanged anti-laziness section is not repeated.
    assert "[反偷懒·基线]" not in second.compact_context
    assert "基线核心行" not in second.compact_context

    third = rt.activation.preflight_activate(request.model_copy(update={"turn_id": "t-3"}))
    assert third.compact_context == ""

    # Both sections changed in the same gap: the whole block goes out again.
    both_request = request.model_copy(update={"session_id": "s-prefs-hash-both", "turn_id": "t-1"})
    base = rt.activation.preflight_activate(both_request)
    assert "基线核心行" in base.compact_context and "称呼：Dev2" in base.compact_context
    rt.policies.update_policy_yaml("anti_laziness", _anti_policy_doc("基线核心行（再改）"))
    rt.policies.update_policy_yaml("user_preferences", _prefs_policy_doc("Dev3"))
    both = rt.activation.preflight_activate(both_request.model_copy(update={"turn_id": "t-2"}))
    assert both.compact_context.startswith("[协作策略]\n")
    assert "[反偷懒·基线]" in both.compact_context and "基线核心行（再改）" in both.compact_context
    assert "[协作对象] 称呼：Dev3" in both.compact_context
    assert "[协作红线]" in both.compact_context

    both_again = rt.activation.preflight_activate(both_request.model_copy(update={"turn_id": "t-3"}))
    assert both_again.compact_context == ""


def test_receipt_without_policy_block_hash_shows_the_full_block_once(make_runtime) -> None:
    rt = make_runtime()
    # A receipt written before `policy_block_hash` existed: the session's block hash is unknown,
    # while its preferences hash matches the current card.
    prefs_card = rt.policies.render_user_preferences_card(mode="baseline")
    rt.db.save_preflight_receipt(
        receipt_id="pf-legacy-no-block-hash",
        receipt_hash="legacy-hash",
        client="codex",
        session_id="s-legacy-hash",
        turn_id="t-0",
        project="proj-a",
        task_fingerprint="legacy-fp",
        anti_laziness_mode="baseline",
        matched_rule_ids=[],
        payload={
            "user_preferences_hash": canonical_hash({"user_preferences_card": prefs_card})[:16],
            "knowledge_pointers": [],
        },
    )
    assert rt.db.get_session_preflight_state("codex:s-legacy-hash").policy_block_hash_known is False

    request = PreflightRequest(
        task="分析一下这个方案",
        project="proj-a",
        client="codex",
        session_id="s-legacy-hash",
        turn_id="t-1",
        mode="baseline",
    )
    first = rt.activation.preflight_activate(request)
    assert first.compact_context.startswith("[协作策略]\n")
    assert "[反偷懒·基线]" in first.compact_context
    assert "[协作对象]" in first.compact_context
    assert _receipt_payload(rt, first.receipt_id)["policy_block_hash"]
    state = rt.db.get_session_preflight_state("codex:s-legacy-hash")
    assert state.policy_block_hash_known is True

    # The receipt written above carries the hash: the next unchanged turn is deduped.
    second = rt.activation.preflight_activate(request.model_copy(update={"turn_id": "t-2"}))
    assert second.compact_context == ""


def test_disabled_switch_keeps_the_legacy_dedupe_when_the_policy_changes(make_runtime, tmp_path: Path) -> None:
    rt = make_runtime(
        override_dir=_write_override(tmp_path),
        configure=lambda cfg: setattr(cfg.lean_context, "enabled", False),
    )
    request = PreflightRequest(
        task="分析一下这个方案",
        project="proj-a",
        client="codex",
        session_id="s-off-hash",
        turn_id="t-1",
        mode="baseline",
    )
    first = rt.activation.preflight_activate(request)
    assert "[协作策略]" not in first.compact_context
    assert "基线核心行" in first.compact_context and "[协作对象]" in first.compact_context
    first_payload = _receipt_payload(rt, first.receipt_id)

    rt.policies.update_policy_yaml("anti_laziness", _anti_policy_doc("基线核心行（已修改）"))
    second = rt.activation.preflight_activate(request.model_copy(update={"turn_id": "t-2"}))
    second_payload = _receipt_payload(rt, second.receipt_id)
    # The block hash changes, but with the switch off the legacy mode-coverage dedupe decides
    # (the same behaviour as before this change): a covered mode is not re-emitted.
    assert second_payload["policy_block_hash"] != first_payload["policy_block_hash"]
    assert second.compact_context == ""

    # A fresh session with the switch off still gets both cards as two separate blocks.
    other = rt.activation.preflight_activate(request.model_copy(update={"session_id": "s-off-hash-other"}))
    assert "[协作策略]" not in other.compact_context
    assert "基线核心行（已修改）" in other.compact_context
    assert "[协作对象]" in other.compact_context


# ---------------------------------------------------------------- measure script (review round 1)


def _load_measure_module() -> Any:
    name = "flywheel_measure_context_budget"
    existing = sys.modules.get(name)
    if existing is not None:
        return existing
    spec = importlib.util.spec_from_file_location(name, SCRIPTS_DIR / "measure_context_budget.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


measure_module = _load_measure_module()


def _write_kb_doc(root: Path, rel: str, project_id: str | None, title: str, body: str) -> None:
    lines = ["---", f"title: {title}", f"description: {title} 的说明"]
    if project_id is not None:
        lines.append(f"project_id: {project_id}")
    lines += ["---", "", f"# {title}", "", body, ""]
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(lines), encoding="utf-8", newline="\n")


def test_measure_script_auto_selects_the_largest_named_project_and_prints_placeholders(
    make_runtime,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    for key in [key for key in os.environ if key.startswith("FLYWHEEL_")]:
        monkeypatch.delenv(key, raising=False)
    kb = tmp_path / "kb"
    technical = (
        "排查 SQLite 数据库写锁竞争、迁移脚本失败、接口超时、连接池上限与重试配置；"
        "检查路由计划与回滚逻辑；核对 FTS5 索引增量同步漏掉新卡片。"
    )
    _write_kb_doc(kb, "projects/proj-hidden-alpha/one.md", "proj-hidden-alpha", "SQLite 写锁竞争与迁移脚本失败", technical)
    _write_kb_doc(kb, "projects/proj-hidden-alpha/two.md", "proj-hidden-alpha", "接口超时与连接池上限", technical)
    _write_kb_doc(kb, "projects/proj-hidden-beta/one.md", "proj-hidden-beta", "路由计划与回滚逻辑", technical)
    _write_kb_doc(kb, "topics/generic.md", "generic", "FTS5 索引增量同步", technical)
    rt = make_runtime(tmp_path / "run", knowledge_root=kb, skills_dir=False)
    rt.knowledge.sync_fts_index()
    db_path = rt.cfg.db_path
    assert db_path.is_file()
    config_path = tmp_path / "run" / "flywheel.yaml"
    config_path.write_text(
        "server:\n  data_dir: ./data\nlean_context:\n  context_budget:\n    knowledge_chars: 50\n",
        encoding="utf-8",
    )

    copied = tmp_path / "copy.db"
    measure_module._copy_db_readonly(db_path, copied)
    project, label = measure_module._auto_project(copied)
    assert project == "proj-hidden-alpha"
    assert label.startswith("project#1") and "proj-hidden-alpha" not in label

    # Placeholder numbering for trimmed items: paths and rule ids are replaced, Skill names
    # and policy section labels are kept.
    assert measure_module._placeholder_trimmed_items(
        [
            "knowledge:lessons/a.md",
            "skills:alpha-skill:description",
            "rules:rule-x",
            "knowledge:lessons/b.md",
            "knowledge:lessons/a.md",
            "policy:[表达偏好]",
        ]
    ) == [
        "knowledge#1",
        "skills:alpha-skill:description",
        "rules#1",
        "knowledge#2",
        "knowledge#3",
        "policy:[表达偏好]",
    ]

    before_hash = hashlib.sha256(db_path.read_bytes()).hexdigest()
    assert measure_module.main(["--config", str(config_path), "--limit", "10"]) == 0
    out = capsys.readouterr().out
    assert "项目: project#1 (auto: the named project with the most documents)" in out
    assert "运行库: <runtime-db>" in out
    assert "knowledge#1" in out
    assert "== 开关关闭 off (lean_context.enabled=false) ==" in out
    assert "== 开关开启 on (lean_context.enabled=true) ==" in out
    for secret in (
        "proj-hidden-alpha",
        "proj-hidden-beta",
        "projects/",
        "topics/",
        "one.md",
        "two.md",
        str(tmp_path),
        "flywheel.db",
    ):
        assert secret not in out, secret
    # Read-only: the source database is byte-identical and no surface counter was written.
    assert hashlib.sha256(db_path.read_bytes()).hexdigest() == before_hash
    with rt.db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM knowledge_card_metrics").fetchone()[0] == 0

    # An explicit --project is used as given and printed as given.
    assert (
        measure_module.main(
            ["--config", str(config_path), "--limit", "1", "--project", "proj-hidden-beta"]
        )
        == 0
    )
    out_explicit = capsys.readouterr().out
    assert "项目: proj-hidden-beta" in out_explicit
    assert "运行库: <runtime-db>" in out_explicit

    # A database with no named project falls back to generic.
    empty_db = tmp_path / "empty-copy.db"
    measure_module._copy_db_readonly(db_path, empty_db)
    conn = sqlite3.connect(str(empty_db))
    with conn:
        conn.execute("DELETE FROM knowledge_fts WHERE TRIM(COALESCE(project_id, '')) NOT IN ('', 'generic')")
    conn.close()
    project_empty, label_empty = measure_module._auto_project(empty_db)
    assert project_empty == "generic"
    assert label_empty.startswith("generic") and "proj-hidden" not in label_empty
