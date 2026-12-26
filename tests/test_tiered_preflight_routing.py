"""Tests for 3-tier preflight intent routing (fast / execution / deep) and noise gating."""
from __future__ import annotations

import shutil
from pathlib import Path

from ai_flywheel.config import FlywheelConfig
from ai_flywheel.models import CreateRuleRequest, PreflightRequest
from ai_flywheel.runtime import FlywheelRuntime

REPO_ROOT = Path(__file__).resolve().parent.parent


def _tiered_runtime(tmp_path: Path) -> FlywheelRuntime:
    shutil.copytree(REPO_ROOT / "profile", tmp_path / "profile")
    override = tmp_path / "override"
    (override / "policies").mkdir(parents=True)
    (override / "policies" / "anti_laziness.yaml").write_text(
        """
policy_id: "anti_laziness"
version: "3.2.0"
enabled: true
fast:
  enabled: true
  tag: "[反偷懒·轻量]"
  rules:
    - "严守范围锁：标注留空/跳过的字段严禁探测；优先单脚本一次提取"
baseline:
  enabled: true
  tag: "[反偷懒·基线]"
  rules:
    - "先读权威源与现有实现"
    - "严格区分 real / test / static / unknown"
execution:
  enabled: true
  tag: "[反偷懒·执行]"
  trigger_keywords:
    - "修改"
    - "修复"
    - "排查"
    - "fix"
    - "mcp"
  rules:
    - "改动前明确验收标准并以真实行为验真"
deep:
  enabled: true
  tag: "[反偷懒·深审]"
  trigger_keywords:
    - "数据库写入"
    - "回滚"
    - "architecture"
  rules:
    - "高风险变更前核对授权与独立回滚路径"
""".strip()
        + "\n",
        encoding="utf-8",
    )
    skills_dir = tmp_path / "skills"
    (skills_dir / "db-inspector").mkdir(parents=True)
    (skills_dir / "db-inspector" / "SKILL.md").write_text(
        "---\nname: db-inspector\ndescription: \"Run bounded readonly SQL queries via AI agent shell\"\n---\n# body\n",
        encoding="utf-8",
    )
    (skills_dir / "wiki-writer").mkdir(parents=True)
    (skills_dir / "wiki-writer" / "SKILL.md").write_text(
        "---\nname: wiki-writer\ndescription: \"Controlled knowledge base write workflow for agent\"\n---\n# body\n",
        encoding="utf-8",
    )
    kb = tmp_path / "kb"
    (kb / "lessons").mkdir(parents=True)
    (kb / "lessons" / "db-migration.md").write_text(
        "---\ntitle: 数据库写入迁移与回滚检查\ndescription: 数据库写入边界与回滚规范\ntags:\n  - database\n  - rollback\nproject_id: generic\n---\n# 数据库写入迁移与回滚检查\n\n涉及数据库写入与表结构迁移前必须核对回滚脚本。\n",
        encoding="utf-8",
    )

    cfg = FlywheelConfig(base_dir=tmp_path)
    cfg.profile.override_dir = str(override)
    cfg.capabilities.skills_dirs = [str(skills_dir)]
    cfg.knowledge_sink.root = str(kb)
    cfg.knowledge_sink.wiki_gate_enabled = False
    rt = FlywheelRuntime(cfg)
    rt.knowledge.sync_fts_index()
    return rt


def test_tiered_mode_classification_and_ascii_word_boundaries(tmp_path: Path) -> None:
    rt = _tiered_runtime(tmp_path)
    # Plain read-only query / table export -> fast
    assert rt.policies.determine_anti_laziness_mode("输出一个Excel清单，日志列留空，带服务名与副本数") == "fast"
    # ASCII word-boundary guard: mcp_prefix / prefix must NOT trigger mcp / fix
    assert rt.policies.determine_anti_laziness_mode("查一下 site.yaml 的 mcp_prefix 和 prefix 是什么") == "fast"
    # Explicit action word -> execution
    assert rt.policies.determine_anti_laziness_mode("修复登录接口超时问题") == "execution"
    assert rt.policies.determine_anti_laziness_mode("please fix mcp timeout") == "execution"
    # High-risk deep cue -> deep
    assert rt.policies.determine_anti_laziness_mode("核对数据库写入边界并制定回滚方案") == "deep"
    assert rt.policies.determine_anti_laziness_mode("review the architecture tradeoff") == "deep"


def test_fast_tier_suppresses_speculative_skills_and_wiki_noise(tmp_path: Path) -> None:
    rt = _tiered_runtime(tmp_path)
    resp = rt.activation.preflight_activate(
        PreflightRequest(
            task="确认，开始执行。执行完毕后派独立agent进行验证复测验收",
            project="demo",
            client="codex",
            session_id="sess-fast-1",
        )
    )
    assert resp.anti_laziness_mode == "fast"
    assert "[反偷懒·轻量]" in resp.compact_context
    assert "[思考判断]" not in resp.compact_context
    assert "[协作红线]" not in resp.compact_context
    assert resp.suggested_skills == []
    assert resp.knowledge_hits == []
    assert "[推荐 Skill]" not in resp.compact_context
    assert "[关联知识指针]" not in resp.compact_context


def test_fast_tier_still_surfaces_explicit_skill_and_explicit_wiki_request(tmp_path: Path) -> None:
    rt = _tiered_runtime(tmp_path)
    resp = rt.activation.preflight_activate(
        PreflightRequest(
            task="用 db-inspector 查一下知识库里关于数据库写入回滚的记录",
            project="demo",
            client="codex",
            session_id="sess-fast-explicit",
        )
    )
    # "数据库写入" triggers deep; test an explicit skill in fast mode directly
    resp_fast = rt.activation.preflight_activate(
        PreflightRequest(
            task="请按 db-inspector 说明看下表格列名",
            project="demo",
            client="codex",
            session_id="sess-fast-skill",
        )
    )
    assert resp_fast.anti_laziness_mode == "fast"
    assert [s["name"] for s in resp_fast.suggested_skills] == ["db-inspector"]
    assert resp.anti_laziness_mode == "deep"
    assert "[反偷懒·深审]" in resp.compact_context
    assert "[协作红线]" in resp.compact_context


def test_continuation_upgrades_cleanly_and_never_downgrades_prefs(tmp_path: Path) -> None:
    rt = _tiered_runtime(tmp_path)
    # Turn 1: fast
    t1 = rt.activation.preflight_activate(
        PreflightRequest(task="导出一个服务清单表，日志留空", project="demo", client="codex", session_id="sess-up")
    )
    assert t1.anti_laziness_mode == "fast"
    assert "[反偷懒·轻量]" in t1.compact_context
    assert "[协作红线]" not in t1.compact_context

    # Turn 2: short follow-up -> stays silent on policy/prefs/skills/wiki
    t2 = rt.activation.preflight_activate(
        PreflightRequest(task="不用采集日志，该列跳过", project="demo", client="codex", session_id="sess-up")
    )
    assert t2.anti_laziness_mode == "fast"
    assert t2.compact_context == ""

    # Turn 3: escalates to execution -> injects baseline + execution + full prefs (including redlines)
    t3 = rt.activation.preflight_activate(
        PreflightRequest(task="请排查并修改配置解析逻辑", project="demo", client="codex", session_id="sess-up")
    )
    assert t3.anti_laziness_mode == "execution"
    assert "[反偷懒·基线]" in t3.compact_context
    assert "[反偷懒·执行]" in t3.compact_context
    assert "[协作红线]" in t3.compact_context

    # Turn 4: escalates to deep -> injects only deep tier, does not repeat baseline/execution/prefs
    t4 = rt.activation.preflight_activate(
        PreflightRequest(task="核对数据库写入回滚方案", project="demo", client="codex", session_id="sess-up")
    )
    assert t4.anti_laziness_mode == "deep"
    assert "[反偷懒·深审]" in t4.compact_context
    assert "[反偷懒·基线]" not in t4.compact_context
    assert "[反偷懒·执行]" not in t4.compact_context
    assert "[协作红线]" not in t4.compact_context

    # Turn 5: casual follow-up after deep -> must NOT downgrade-re-emit fast preferences
    t5 = rt.activation.preflight_activate(
        PreflightRequest(task="好的继续", project="demo", client="codex", session_id="sess-up")
    )
    assert t5.compact_context == ""


def test_rule_bound_skill_still_surfaces_in_fast_mode(tmp_path: Path) -> None:
    rt = _tiered_runtime(tmp_path)
    rt.activation.register_rule(
        CreateRuleRequest(
            title="导出特殊报表前先查表头口径",
            domain="reporting",
            projects=["demo"],
            triggers=["特殊报表"],
            checklist=["核对页面表头"],
            applicable_skills=["db-inspector"],
        )
    )
    resp = rt.activation.preflight_activate(
        PreflightRequest(task="帮我导出特殊报表清单", project="demo", client="codex", session_id="sess-rule")
    )
    assert resp.anti_laziness_mode == "fast"
    assert len(resp.matched_rules) == 1
    assert [s["name"] for s in resp.suggested_skills] == ["db-inspector"]


def test_cjk_skill_triggers_negative_stripping_and_english_noise_guard(tmp_path: Path) -> None:
    rt = _tiered_runtime(tmp_path)
    # This test pins the description-token scoring rules of the legacy dispatcher;
    # lean_context.enabled=False keeps that behaviour.
    rt.cfg.lean_context.enabled = False
    skills_dir = Path(rt.cfg.capabilities.skills_dirs[0])
    (skills_dir / "deploy-checker").mkdir(parents=True)
    (skills_dir / "deploy-checker" / "SKILL.md").write_text(
        "---\n"
        "name: deploy-checker\n"
        'description: "核对服务发布镜像版本与部署后冒烟。触发：镜像部署/环境发布/版本核对/冒烟。不触发：纯代码重构、翻译、闲聊。"\n'
        "---\n# body\n",
        encoding="utf-8",
    )
    (skills_dir / "restate-prompt").mkdir(parents=True)
    (skills_dir / "restate-prompt" / "SKILL.md").write_text(
        "---\n"
        "name: restate-prompt\n"
        'description: "Use when the user asks you to restate their request in your own words to confirm understanding before acting. Do not use for routine coding."\n'
        "---\n# body\n",
        encoding="utf-8",
    )
    (skills_dir / "doc-authoring").mkdir(parents=True)
    (skills_dir / "doc-authoring" / "SKILL.md").write_text(
        "---\n"
        "name: doc-authoring\n"
        'description: "Writing agent instructions. 触发：SKILL.md/AGENTS.md/CLAUDE.md/渐进披露。不触发：普通周报、代码注释。"\n'
        "---\n# body\n",
        encoding="utf-8",
    )

    # 1. Chinese 2-char & explicit trigger clause hits in execution mode
    hits = rt.activation.suggest_skills("帮我排查一下这次镜像部署的环境发布版本核对情况", [], mode="execution")
    assert [s["name"] for s in hits][:1] == ["deploy-checker"]

    # 2. Negative clause terms ("翻译", "重构", "闲聊") MUST NOT trigger deploy-checker
    neg_hits = rt.activation.suggest_skills("帮我把这段文本翻译成英文并顺便做个代码重构", [], mode="execution")
    assert "deploy-checker" not in [s["name"] for s in neg_hits]

    # 3. Generic English words ("request", "confirm", "understanding", "before", "own", "words")
    # MUST NOT trigger restate-prompt
    en_noise = rt.activation.suggest_skills(
        "Please confirm your understanding of the user request and check your own words before starting",
        [],
        mode="baseline",
    )
    assert "restate-prompt" not in [s["name"] for s in en_noise]

    # 4. Dotted high-signal filenames trigger doc-authoring, while generic doc writing does not
    doc_hit = rt.activation.suggest_skills("帮我重构这份 SKILL.md 和 AGENTS.md", [], mode="execution")
    assert [s["name"] for s in doc_hit][:1] == ["doc-authoring"]
    doc_noise = rt.activation.suggest_skills(
        "When creating and editing markdown documents for weekly release notes",
        [],
        mode="execution",
    )
    assert "doc-authoring" not in [s["name"] for s in doc_noise]


def test_tiered_fast_and_deep_fields_editable_and_previewable_via_yaml(tmp_path: Path) -> None:
    rt = _tiered_runtime(tmp_path)
    draft_yaml = (
        "fast:\n"
        "  rules:\n"
        "    - 轻量规则覆盖\n"
        "deep:\n"
        "  trigger_keywords:\n"
        "    - 架构大改\n"
        "  rules:\n"
        "    - 深审规则覆盖\n"
    )
    preview = rt.policies.preview_policy_yaml("anti_laziness", draft_yaml)
    assert preview["ok"] is True
    assert preview["override_fields"] == ["deep.rules", "deep.trigger_keywords", "fast.rules"]
    assert "轻量规则覆盖" in preview["preview_modes"]["fast"]
    assert "深审规则覆盖" in preview["preview_modes"]["deep"]

    rt.policies.update_policy_yaml("anti_laziness", draft_yaml)
    assert rt.policies.determine_anti_laziness_mode("这次要做架构大改") == "deep"
    assert "轻量规则覆盖" in rt.policies.render_anti_laziness_card("fast")
    assert "深审规则覆盖" in rt.policies.render_anti_laziness_card("deep")


def test_fast_tier_surfaces_knowledge_for_structured_project_lookup_but_not_chatter(tmp_path: Path) -> None:
    rt = _tiered_runtime(tmp_path)
    kb = Path(rt.cfg.knowledge_sink.root)
    (kb / "lessons" / "queue-gate.md").write_text(
        "---\n"
        "title: batch_queue 三级闸门与死信状态机\n"
        "description: batch_queue 表的任务状态流转与 WorkerHandler 重试边界\n"
        "tags:\n"
        "  - queue\n"
        "project_id: generic\n"
        "---\n"
        "# batch_queue 三级闸门与死信状态机\n\n"
        "任务108 涉及 batch_queue 与 WorkerHandler 重试口径。\n",
        encoding="utf-8",
    )
    rt.knowledge.sync_fts_index()

    # 1. Bare identifier + issue-id query under a concrete project stays in fast mode
    #    (lightweight policy card, no speculative skills) but DOES retrieve FTS5 pointers.
    lookup = rt.activation.preflight_activate(
        PreflightRequest(
            task="任务108 batch_queue WorkerHandler 重试状态",
            project="demo",
            client="codex",
            session_id="sess-fast-lookup",
        )
    )
    assert lookup.anti_laziness_mode == "fast"
    assert "[反偷懒·轻量]" in lookup.compact_context
    assert "[协作红线]" not in lookup.compact_context
    assert lookup.suggested_skills == []
    assert any("queue-gate.md" in h["doc_path"] for h in lookup.knowledge_hits)
    assert "[关联知识指针]" in lookup.compact_context

    # 1b. CJK-adjacent ASCII identifiers without spaces (e.g. 查下batch_queue状态) still match.
    cjk_adj = rt.activation.preflight_activate(
        PreflightRequest(
            task="看下batch_queue的WorkerHandler死信状态",
            project="demo",
            client="codex",
            session_id="sess-fast-cjk-adj",
        )
    )
    assert cjk_adj.anti_laziness_mode == "fast"
    assert any("queue-gate.md" in h["doc_path"] for h in cjk_adj.knowledge_hits)

    # 2. Same query with project="generic" and no explicit knowledge cue stays silent.
    generic = rt.activation.preflight_activate(
        PreflightRequest(
            task="batch_queue WorkerHandler 重试状态",
            project="generic",
            client="codex",
            session_id="sess-fast-generic",
        )
    )
    assert generic.anti_laziness_mode == "fast"
    assert generic.knowledge_hits == []

    # 3. Conversational chatter without identifiers under a concrete project stays silent.
    chatter = rt.activation.preflight_activate(
        PreflightRequest(
            task="好的，帮我把这段说明整理得更通顺一些",
            project="demo",
            client="codex",
            session_id="sess-fast-chatter",
        )
    )
    assert chatter.anti_laziness_mode == "fast"
    assert chatter.knowledge_hits == []
    assert "[关联知识指针]" not in chatter.compact_context
