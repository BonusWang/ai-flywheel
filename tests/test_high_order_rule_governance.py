"""High-order rule governance, pstack gates, parked blind-test auto-pruning,
read-only `flywheel audit-rules`, and `preflight_receipts` session index tests."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
import yaml

from ai_flywheel.adapters.runners import (
    OpenAICompatibleRunner,
    _build_p02_prompt,
    _build_p03_prompt,
    is_single_project_rule_projects,
    normalize_rule_payload,
)
from ai_flywheel.adapters.runners.prompts import split_prompt_for_prefix_cache
from ai_flywheel.cli import main as cli_main
from ai_flywheel.config import FlywheelConfig, GovernanceConfig
from ai_flywheel.core.core_card import render_core_card
from ai_flywheel.core.dream import (
    audit_rules_readonly,
    preview_dream_consolidation,
    run_dream_consolidation,
)
from ai_flywheel.mcp_server import build_mcp_server
from ai_flywheel.models import (
    CheckResult,
    CreateRuleRequest,
    OutcomeCheck,
    OutcomeOrigin,
    OutcomeStatus,
    PlannedWrite,
    PreflightRequest,
    RecordOutcomeRequest,
    RegisterSessionRequest,
    RuleRecord,
    RuleStatus,
    SessionRecord,
    VerificationKind,
)
from ai_flywheel.runtime import FlywheelRuntime
from ai_flywheel.storage.clock import FakeClock
from ai_flywheel.storage.db import FlywheelDB

REPO_ROOT = Path(__file__).resolve().parent.parent


def _make_runtime(
    tmp_path: Path,
    *,
    api: bool = False,
    max_active_rules: int = 15,
    park_after_days: int = 60,
    park_retire_days: int = 14,
    block_single_project_rules: bool = True,
    clock: FakeClock | None = None,
) -> FlywheelRuntime:
    cfg = FlywheelConfig(base_dir=tmp_path)
    cfg.server.data_dir = str(tmp_path / "data")
    cfg.knowledge_sink.type = "builtin_kb"
    cfg.knowledge_sink.root = str(tmp_path / "kb")
    cfg.knowledge_sink.wiki_gate_enabled = False
    cfg.workflow.approval_mode = "auto"
    cfg.safety_valves.auto_approve_writes = True
    cfg.governance.max_active_rules = max_active_rules
    cfg.governance.park_after_days = park_after_days
    cfg.governance.park_retire_days = park_retire_days
    cfg.governance.block_single_project_rules = block_single_project_rules
    if api:
        cfg.runner.mode = "api"
        cfg.runner.api.base_url = "http://mock-gateway.local/v1"
        cfg.runner.api.api_key = "placeholder-key"
        cfg.runner.api.model = "test-model"
    rt = FlywheelRuntime(cfg, skip_fts_sync=True, clock=clock)
    return rt


def _register_session(rt: FlywheelRuntime, session_id: str = "s-stage2") -> str:
    sess = rt.register_session(
        RegisterSessionRequest(
            client="codex",
            session_id=session_id,
            title="接口超时与规则治理验证",
            project="demo-app",
            content="User: 排查缓存更新并发冲突\nAssistant: 确认先核对锁与入参校验再提交。",
        )
    )
    return sess.session_key


class _FakeModel:
    def __init__(self, review: dict[str, Any], plan: dict[str, Any]) -> None:
        self.review_json = json.dumps(review, ensure_ascii=False)
        self.plan_json = json.dumps(plan, ensure_ascii=False)
        self.prompts: list[str] = []

    def __call__(self, prompt: str, system_prompt: str) -> str:
        self.prompts.append(prompt)
        return self.review_json if prompt.startswith("You are the P02 Review Worker") else self.plan_json


def _sample_review(session_key: str, *, root_cause_key: str = "missing-null-guard") -> dict[str, Any]:
    return {
        "findings": [
            {
                "session_key": session_key,
                "client": "codex",
                "project": "demo-app",
                "title": "外部接口入参校验复盘",
                "worthy": True,
                "category": "project",
                "facts": ["空入参触发下游异常"],
                "anomalies": ["未校验直接调用下游"],
                "tags": ["入参校验"],
                "suggest_rule": True,
            }
        ],
        "mistakes": [
            {
                "root_cause_key": root_cause_key,
                "severity_grade": "red_silent",
                "title": "未校验入参直接覆盖写库",
                "phenomenon": "空参数覆盖写入导致数据丢失",
                "truth": "写库前必须断言必填主键非空",
                "thinking_root_cause": "默认上游已清洗参数而跳过写前校验",
                "caught_by": "user",
                "session_key": session_key,
            }
        ],
        "dissents": [],
        "rule_evaluations": [],
        "repeated_workflows": [],
    }


def _planned_rule_item(
    session_key: str,
    *,
    title: str = "写库前先校验必填主键非空",
    projects: list[str] | None = None,
    root_cause_key: str = "missing-null-guard",
    supersedes_rule_id: str | None = None,
    why: str = "防止空主键覆盖写入造成不可逆数据破坏",
    apply_when: str = "构造写库或批量更新语句前",
    sunset_condition: str = "ORM 层全面启用非空主键硬约束后可评估退场",
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "title": title,
        "domain": "engineering",
        "projects": projects if projects is not None else ["generic"],
        "triggers": ["写库", "主键", "入参校验"],
        "checklist": ["写库前必须断言必填主键非空"],
        "forbidden_routes": ["默认上游已清洗而跳过写前校验"],
        "root_cause_key": root_cause_key,
        "why": why,
        "apply_when": apply_when,
        "sunset_condition": sunset_condition,
    }
    if supersedes_rule_id:
        payload["supersedes_rule_id"] = supersedes_rule_id
    return {
        "target_kind": "flywheel_rule",
        "relative_path": None,
        "action": "register_rule",
        "title": title,
        "summary": title,
        "source_session_keys": [session_key],
        "rule_payload": payload,
    }


# ---------------------------------------------------------------- 1. Schema, persistence & rendering


def test_rule_pstack_fields_persist_and_render_in_preflight_and_core_card(tmp_path: Path):
    rt = _make_runtime(tmp_path)
    saved = rt.activation.register_rule(
        CreateRuleRequest(
            rule_id="rule-pstack-demo",
            title="数据库迁移前必须校验幂等列存在性",
            domain="data",
            projects=["generic"],
            triggers=["迁移", "migration", "alter"],
            checklist=["使用 PRAGMA table_info 检查后再执行 ALTER TABLE"],
            forbidden_routes=["在迁移脚本里直接裸写不可重入 ALTER TABLE"],
            why="防止重复启动服务时因重复加列导致启动崩溃",
            apply_when="修改 SQLite 表结构或新增索引时",
            sunset_condition="切换到声明式迁移引擎后可退场",
        )
    )
    loaded = rt.db.get_rule("rule-pstack-demo")
    assert loaded is not None
    assert loaded.why == "防止重复启动服务时因重复加列导致启动崩溃"
    assert loaded.apply_when == "修改 SQLite 表结构或新增索引时"
    assert loaded.sunset_condition == "切换到声明式迁移引擎后可退场"
    assert loaded.parked_at is None
    assert saved.rule_id == loaded.rule_id

    # Preflight compact context surfaces apply_when and why concisely
    pf = rt.activation.preflight_activate(
        PreflightRequest(
            task="准备执行一次 SQLite 迁移 migration 新增列",
            project="generic",
            client="codex",
            session_id="s-render",
            turn_id="t-1",
        )
    )
    assert any(r.rule_id == "rule-pstack-demo" for r in pf.matched_rules)
    assert "适用征兆: 修改 SQLite 表结构或新增索引时" in pf.compact_context
    assert "防止故障: 防止重复启动服务时因重复加列导致启动崩溃" in pf.compact_context

    # Core card renders concise apply_when / why cues while respecting line/byte caps
    card = render_core_card(rt.db)
    assert "征兆:修改 SQLite 表结构或新增索引时" in card
    assert "防:防止重复启动服务时因重复加列导致启动崩溃" in card


def test_outcome_rule_attributions_persist_and_mcp_keeps_7_tools(tmp_path: Path):
    rt = _make_runtime(tmp_path)
    rule = rt.activation.register_rule(
        CreateRuleRequest(
            rule_id="rule-attr-01",
            title="修改接口前先运行回归测试",
            triggers=["接口", "回归"],
            checklist=["运行 pytest 验证"],
            origin_session_key="codex:s-origin",
        )
    )
    rec = rt.receipts.record_outcome(
        RecordOutcomeRequest(
            session_key="codex:s-use",
            client="codex",
            session_id="s-use",
            status=OutcomeStatus.SUCCESS,
            summary="按规则先跑了回归测试",
            checks=[
                OutcomeCheck(
                    name="pytest",
                    result=CheckResult.PASS,
                    kind=VerificationKind.TEST,
                    evidence=["1 passed"],
                    rule_id=rule.rule_id,
                )
            ],
            applied_rule_ids=[rule.rule_id],
            rule_attributions=[
                {
                    "rule_id": rule.rule_id,
                    "decision_change": "提前跑回归测试发现了字段默认值遗漏",
                }
            ],
        )
    )
    assert rec.rule_attributions == [
        {"rule_id": rule.rule_id, "decision_change": "提前跑回归测试发现了字段默认值遗漏"}
    ]
    persisted = rt.db.list_outcomes(limit=5)
    assert persisted[0].rule_attributions == rec.rule_attributions

    # MCP server retains exact 7 tools and accepts optional rule_attributions
    mcp = build_mcp_server(rt)
    tool_names = sorted(mcp._tool_manager._tools.keys())
    assert len(tool_names) == 7
    assert "flywheel_record_outcome" in tool_names
    tool = mcp._tool_manager._tools["flywheel_record_outcome"]
    assert "rule_attributions" in tool.parameters.get("properties", {})


def test_idempotent_migration_and_preflight_client_session_index(tmp_path: Path):
    db_path = tmp_path / "legacy.db"
    # Simulate an older DB missing the new columns and index
    db = FlywheelDB(db_path)
    with db.connect() as conn:
        indexes = {
            row["name"]
            for row in conn.execute("PRAGMA index_list(preflight_receipts)").fetchall()
        }
        assert "idx_preflight_client_session" in indexes
        rule_cols = {row["name"] for row in conn.execute("PRAGMA table_info(rules)").fetchall()}
        assert {"why", "sunset_condition", "apply_when", "parked_at"}.issubset(rule_cols)
        outcome_cols = {row["name"] for row in conn.execute("PRAGMA table_info(outcomes)").fetchall()}
        assert "rule_attributions_json" in outcome_cols

        # EXPLAIN QUERY PLAN uses the new composite index for session receipt lookups
        plan_rows = conn.execute(
            "EXPLAIN QUERY PLAN SELECT receipt_id FROM preflight_receipts "
            "WHERE client = ? AND session_id = ? ORDER BY created_at DESC LIMIT 1",
            ("codex", "s-1"),
        ).fetchall()
        plan_text = " ".join(str(r["detail"]) for r in plan_rows)
        assert "idx_preflight_client_session" in plan_text

    # Re-opening DB runs migrations idempotently without error
    db2 = FlywheelDB(db_path)
    assert db2.list_rules() == []


def test_legacy_db_without_stage2_columns_migrates_idempotently(tmp_path: Path):
    """A pre-Stage-2 DB lacking the 4 rule columns, outcome attributions, and preflight index converges on open."""
    db_path = tmp_path / "pre_stage2.db"
    # Bootstrap a DB, then recreate `rules` / `outcomes` without the Stage 2 columns and drop the new index.
    db = FlywheelDB(db_path)
    db.upsert_rule(
        RuleRecord(
            rule_id="rule-legacy-01",
            title="历史存量规则",
            projects=["generic"],
            triggers=["历史"],
            checklist=["核对历史字段"],
        )
    )
    with sqlite3.connect(db_path) as conn:
        conn.execute("DROP INDEX IF EXISTS idx_preflight_client_session")
        conn.execute("ALTER TABLE rules DROP COLUMN why")
        conn.execute("ALTER TABLE rules DROP COLUMN sunset_condition")
        conn.execute("ALTER TABLE rules DROP COLUMN apply_when")
        conn.execute("ALTER TABLE rules DROP COLUMN parked_at")
        conn.execute("ALTER TABLE outcomes DROP COLUMN rule_attributions_json")
        conn.commit()

    reopened = FlywheelDB(db_path)
    with reopened.connect() as conn:
        rule_cols = {row["name"] for row in conn.execute("PRAGMA table_info(rules)").fetchall()}
        assert {"why", "sunset_condition", "apply_when", "parked_at"}.issubset(rule_cols)
        outcome_cols = {row["name"] for row in conn.execute("PRAGMA table_info(outcomes)").fetchall()}
        assert "rule_attributions_json" in outcome_cols
        indexes = {
            row["name"]
            for row in conn.execute("PRAGMA index_list(preflight_receipts)").fetchall()
        }
        assert "idx_preflight_client_session" in indexes
    legacy = reopened.get_rule("rule-legacy-01")
    assert legacy is not None
    assert legacy.title == "历史存量规则"
    assert (legacy.why, legacy.apply_when, legacy.sunset_condition, legacy.parked_at) == ("", "", "", None)


def test_parked_rule_restores_via_failed_check_signal_and_batch_cap_counts_intra_batch_rules(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    # 1) Failed check referencing a parked rule_id (not in applied_rule_ids) restores via mark_rule_recurrence
    rt = _make_runtime(tmp_path, api=True, max_active_rules=2)
    rt.activation.register_rule(
        CreateRuleRequest(
            rule_id="rule-park-sig",
            title="导出公开快照前必须过脱敏白名单",
            projects=["generic"],
            triggers=["公开快照", "脱敏"],
            checklist=["确认仅走白名单投影"],
        )
    )
    rt.activation.transition_rule_status("rule-park-sig", RuleStatus.PARKED, note="盲测停放")
    rt.receipts.record_outcome(
        RecordOutcomeRequest(
            session_key="codex:s-sig-recur",
            client="codex",
            session_id="s-sig-recur",
            status=OutcomeStatus.FAILED,
            summary="盲测期复发未走白名单",
            checks=[
                OutcomeCheck(
                    name="公开快照白名单检查",
                    result=CheckResult.FAIL,
                    kind=VerificationKind.REAL,
                    evidence=["检测到原始标题泄露"],
                    rule_id="rule-park-sig",
                )
            ],
            applied_rule_ids=[],
        )
    )
    restored = rt.db.get_rule("rule-park-sig")
    assert restored is not None
    assert restored.status == RuleStatus.VERIFIED_ACTIVE
    assert restored.parked_at is None
    assert any(
        e["event_type"] == "rule_restored_from_parked"
        for e in rt.db.list_audit_events(entity_type="rule", entity_id="rule-park-sig", limit=10)
    )

    # 2) With 1 active rule and max_active_rules=2, a single P03 batch proposing 2 new rules keeps 1 and blocks the 2nd
    sk = _register_session(rt, "s-intra-cap")
    review = _sample_review(sk, root_cause_key="rc-intra-1")
    review["mistakes"].append(
        {
            **review["mistakes"][0],
            "root_cause_key": "rc-intra-2",
            "title": "批量导入未校验编码",
        }
    )
    model = _FakeModel(
        review,
        {
            "planned_writes": [
                _planned_rule_item(sk, title="批内第一条新规则", root_cause_key="rc-intra-1"),
                _planned_rule_item(sk, title="批内第二条超限规则", root_cause_key="rc-intra-2"),
            ]
        },
    )
    monkeypatch.setattr(OpenAICompatibleRunner, "_call_chat_completion", model)
    run = rt.orchestrator.start_run(trigger="test", phase="daily", session_keys=[sk])
    assert run.status.value == "PASS", run.error
    kept_rules = [w for w in run.planned_writes if w.target_kind == "flywheel_rule"]
    assert len(kept_rules) == 1
    assert kept_rules[0].title == "批内第一条新规则"
    assert len(rt.db.list_active_rules()) == 2
    assert any(
        e["event_type"] == "active_rule_cap_reached"
        for e in rt.db.list_audit_events(entity_type="workflow_run", entity_id=run.run_id, limit=20)
    )


# ---------------------------------------------------------------- 2. Prompts, cap & single-project gate


def test_prompts_tighten_red_silent_and_require_survival_and_pstack_fields():
    sess = SessionRecord(
        session_key="codex:s-prompt",
        client="codex",
        session_id="s-prompt",
        title="排查任务",
    )
    p02 = _build_p02_prompt([(sess, "User: test\nAssistant: ok")], [], [], "daily")
    assert "不可逆数据破坏" in p02
    assert "密钥/隐私泄露" in p02
    assert "无证据伪造交付" in p02
    assert split_prompt_for_prefix_cache(p02) is not None

    p03 = _build_p03_prompt(
        {"findings": [{"title": "测试"}], "eligible_promotions": [{"root_cause_key": "k"}]},
        [],
        [],
        max_write_set=8,
        default_doc_prefix="lessons/",
        phase="daily",
    )
    assert "6-MONTH SURVIVAL TEST" in p03
    assert "STRUCTURE-FIRST PRINCIPLE" in p03
    assert "structural_backlog" in p03
    assert '"why"' in p03 and '"apply_when"' in p03 and '"sunset_condition"' in p03
    assert "supersedes_rule_id" in p03
    assert split_prompt_for_prefix_cache(p03) is not None

    # normalize_rule_payload preserves pstack fields and supersedes_rule_id
    pw = PlannedWrite(
        target_kind="flywheel_rule",
        action="register_rule",
        title="示例规则",
        summary="示例摘要",
        rule_payload={
            "title": "示例规则",
            "projects": ["generic"],
            "triggers": ["并发"],
            "checklist": ["先加锁再写库"],
            "why": "防并发覆盖",
            "apply_when": "多线程写库时",
            "sunset_condition": "改用单写者队列后",
            "supersedes_rule_id": "rule-old-1",
        },
    )
    norm = normalize_rule_payload(pw)
    assert norm["why"] == "防并发覆盖"
    assert norm["apply_when"] == "多线程写库时"
    assert norm["sunset_condition"] == "改用单写者队列后"
    assert norm["supersedes_rule_id"] == "rule-old-1"


def test_active_rule_cap_blocks_new_rule_but_allows_supersedes_merge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    rt = _make_runtime(tmp_path, api=True, max_active_rules=15)
    # Seed 15 active rules (reaching the default cap of 15) plus 2 inactive rules (must not count)
    for i in range(15):
        rt.activation.register_rule(
            CreateRuleRequest(
                rule_id=f"rule-cap-{i:02d}",
                title=f"现行跨项目规则 {i:02d}",
                projects=["generic"],
                triggers=[f"kw-{i:02d}"],
                checklist=[f"检查项 {i:02d}"],
            )
        )
    rt.db.upsert_rule(
        RuleRecord(
            rule_id="rule-parked-extra",
            title="停放中的规则",
            status=RuleStatus.PARKED,
            triggers=["extra"],
            checklist=["check"],
        )
    )

    session_key = _register_session(rt, "s-cap-block")
    # 1) New rule WITHOUT supersedes_rule_id is deterministically blocked at P03
    model_block = _FakeModel(
        _sample_review(session_key, root_cause_key="cap-blocked-key"),
        {
            "planned_writes": [
                _planned_rule_item(
                    session_key,
                    title="未指定替代的新规则",
                    projects=["generic"],
                    root_cause_key="cap-blocked-key",
                )
            ],
            "structural_backlog": [
                {"title": "强制 LF 换行", "mechanism": "lint", "reason": "可用 .gitattributes/ruff 拦住"}
            ],
        },
    )
    monkeypatch.setattr(OpenAICompatibleRunner, "_call_chat_completion", model_block)
    run_blocked = rt.orchestrator.start_run(trigger="test", phase="daily", session_keys=[session_key])
    assert run_blocked.status.value == "PASS", run_blocked.error
    assert [w for w in run_blocked.planned_writes if w.target_kind == "flywheel_rule"] == []
    events = rt.db.list_audit_events(entity_type="workflow_run", entity_id=run_blocked.run_id, limit=30)
    assert any(e["event_type"] == "active_rule_cap_reached" for e in events)
    p03 = next(n for n in run_blocked.nodes if n.node_id == "P03_ROUTE_PLAN")
    assert len(p03.payload["cap_blocked_rules"]) == 1
    assert len(p03.payload["structural_backlog"]) == 1
    # Active count stays 15
    assert len(rt.db.list_active_rules()) == 15

    # 2) New rule WITH supersedes_rule_id passes the cap gate and replaces rule-cap-00
    session_key2 = _register_session(rt, "s-cap-merge")
    model_merge = _FakeModel(
        _sample_review(session_key2, root_cause_key="cap-merge-key"),
        {
            "planned_writes": [
                _planned_rule_item(
                    session_key2,
                    title="合并升格后的跨项目规则",
                    projects=["generic"],
                    root_cause_key="cap-merge-key",
                    supersedes_rule_id="rule-cap-00",
                )
            ]
        },
    )
    monkeypatch.setattr(OpenAICompatibleRunner, "_call_chat_completion", model_merge)
    run_merged = rt.orchestrator.start_run(trigger="test", phase="daily", session_keys=[session_key2])
    assert run_merged.status.value == "PASS", run_merged.error
    assert len([w for w in run_merged.planned_writes if w.target_kind == "flywheel_rule"]) == 1
    old_rule = rt.db.get_rule("rule-cap-00")
    assert old_rule is not None and old_rule.status == RuleStatus.RETIRED
    # Active rule count remains <= 15 after superseding replacement
    assert len(rt.db.list_active_rules()) == 15
    created = [r for r in rt.db.list_active_rules() if r.supersedes_rule_id == "rule-cap-00"]
    assert len(created) == 1
    assert created[0].why == "防止空主键覆盖写入造成不可逆数据破坏"
    assert created[0].apply_when == "构造写库或批量更新语句前"
    assert created[0].sunset_condition == "ORM 层全面启用非空主键硬约束后可评估退场"


def test_single_project_rule_blocked_and_audited_in_p03(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    assert is_single_project_rule_projects(["demo-app"]) == "demo-app"
    assert is_single_project_rule_projects(["generic"]) is None
    assert is_single_project_rule_projects(["demo-app", "generic"]) is None
    assert is_single_project_rule_projects(["demo-app", "billing-svc"]) is None

    rt = _make_runtime(tmp_path, api=True, block_single_project_rules=True)
    session_key = _register_session(rt, "s-single-proj")
    model = _FakeModel(
        _sample_review(session_key, root_cause_key="single-proj-rc"),
        {
            "planned_writes": [
                _planned_rule_item(
                    session_key,
                    title="仅限 demo-app 的特定配置规则",
                    projects=["demo-app"],
                    root_cause_key="single-proj-rc",
                )
            ]
        },
    )
    monkeypatch.setattr(OpenAICompatibleRunner, "_call_chat_completion", model)
    run = rt.orchestrator.start_run(trigger="test", phase="daily", session_keys=[session_key])
    assert run.status.value == "PASS", run.error
    assert [w for w in run.planned_writes if w.target_kind == "flywheel_rule"] == []
    assert rt.db.list_rules() == []
    events = rt.db.list_audit_events(entity_type="workflow_run", entity_id=run.run_id, limit=30)
    demote_events = [e for e in events if e["event_type"] == "single_project_rule_demoted"]
    assert len(demote_events) == 1
    assert demote_events[0]["payload"]["project"] == "demo-app"


# ---------------------------------------------------------------- 3. Parked isolation & auto-restore


def test_parked_rule_excluded_from_preflight_and_restored_on_outcome_or_p02_recurrence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    rt = _make_runtime(tmp_path, api=True)
    rt.activation.register_rule(
        CreateRuleRequest(
            rule_id="rule-park-outcome",
            title="写库前必须先核对事务隔离级别",
            projects=["generic"],
            triggers=["事务", "写库", "隔离级别"],
            checklist=["写库前确认事务隔离级别"],
            forbidden_routes=["忽略隔离级别直接批量更新"],
            origin_session_key="codex:s-origin-1",
        )
    )
    rt.activation.transition_rule_status("rule-park-outcome", RuleStatus.PARKED, note="盲测停放")
    parked = rt.db.get_rule("rule-park-outcome")
    assert parked is not None and parked.status == RuleStatus.PARKED and parked.parked_at

    # 1) Blind-test isolation: parked rule is absent from list_active_rules, match_rules, preflight, core card
    assert all(r.rule_id != "rule-park-outcome" for r in rt.db.list_active_rules())
    assert rt.activation.match_rules("写库前排查事务隔离级别问题", project="generic") == []
    pf = rt.activation.preflight_activate(
        PreflightRequest(
            task="写库前排查事务隔离级别问题",
            project="generic",
            client="codex",
            session_id="s-blind-1",
        )
    )
    assert pf.matched_rules == []
    assert "rule-park-outcome" not in pf.compact_context
    card = render_core_card(rt.db)
    assert "rule-park-outcome" not in card
    assert "1 条停放观察" in card

    # 2) Recurrence via record_outcome restores parked -> verified_active and clears parked_at
    outcome = rt.receipts.record_outcome(
        RecordOutcomeRequest(
            session_key="codex:s-blind-1",
            client="codex",
            session_id="s-blind-1",
            status=OutcomeStatus.FAILED,
            summary="盲测期间事务隔离级别问题复发",
            checks=[
                OutcomeCheck(
                    name="事务隔离检查",
                    result=CheckResult.FAIL,
                    kind=VerificationKind.REAL,
                    evidence=["脏读复现"],
                    rule_id="rule-park-outcome",
                    note="盲测期间复发",
                )
            ],
            applied_rule_ids=["rule-park-outcome"],
        )
    )
    assert any(e.get("action") == "restored_from_parked" for e in outcome.revalidation_effects)
    restored = rt.db.get_rule("rule-park-outcome")
    assert restored is not None
    assert restored.status == RuleStatus.VERIFIED_ACTIVE
    assert restored.parked_at is None
    assert restored.recurrence_count == 1
    rule_events = rt.db.list_audit_events(entity_type="rule", entity_id="rule-park-outcome", limit=10)
    assert any(e["event_type"] == "rule_restored_from_parked" for e in rule_events)

    # 3) Recurrence via P02 rule_evaluations (blind-test violation) restores parked -> verified_active in P04
    rt.activation.register_rule(
        CreateRuleRequest(
            rule_id="rule-park-p02",
            title="修改生产开关前必须双人复核",
            projects=["generic"],
            triggers=["开关", "复核"],
            checklist=["改开关前双人复核"],
            forbidden_routes=["单人直接切换生产开关"],
            origin_session_key="codex:s-origin-2",
        )
    )
    rt.activation.transition_rule_status("rule-park-p02", RuleStatus.PARKED, note="盲测停放")
    sk = _register_session(rt, "s-blind-p02")
    review_with_violation = {
        "findings": [
            {
                "session_key": sk,
                "client": "codex",
                "project": "demo-app",
                "title": "开关切换事故复盘",
                "worthy": True,
                "category": "project",
                "facts": ["单人直接改了开关"],
                "anomalies": ["未双人复核"],
                "tags": ["开关"],
                "suggest_rule": False,
            }
        ],
        "mistakes": [],
        "dissents": [],
        "rule_evaluations": [
            {
                "rule_id": "rule-park-p02",
                "session_key": sk,
                "verdict": "violated",
                "evidence": "会话中未复核直接修改开关导致回滚",
            }
        ],
        "repeated_workflows": [],
    }
    monkeypatch.setattr(
        OpenAICompatibleRunner,
        "_call_chat_completion",
        _FakeModel(review_with_violation, {"planned_writes": []}),
    )
    run = rt.orchestrator.start_run(trigger="test", phase="daily", session_keys=[sk])
    assert run.status.value == "PASS", run.error
    restored_p02 = rt.db.get_rule("rule-park-p02")
    assert restored_p02 is not None
    assert restored_p02.status == RuleStatus.VERIFIED_ACTIVE
    assert restored_p02.parked_at is None
    p02_events = rt.db.list_audit_events(entity_type="rule", entity_id="rule-park-p02", limit=10)
    assert any(e["event_type"] == "rule_restored_from_parked" for e in p02_events)


# ---------------------------------------------------------------- 4. Dream 60d->parked->14d->retired & Tier 2


def test_dream_two_stage_park_retire_and_tier2_candidates(tmp_path: Path):
    t0 = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
    clock = FakeClock(t0)
    rt = _make_runtime(tmp_path, park_after_days=60, park_retire_days=14, clock=clock)

    old_70d = (t0 - timedelta(days=70)).isoformat()
    recent_5d = (t0 - timedelta(days=5)).isoformat()

    # Rule A: verified_active, 70d old, no recent hit, no recurrence -> should park at t0, then retire at t0 + 15d
    rt.db.upsert_rule(
        RuleRecord(
            rule_id="rule-stale-verified",
            title="长期无命中且无复发的旧经验",
            projects=["generic"],
            triggers=["旧协议", "兼容"],
            checklist=["核对旧协议字段"],
            status=RuleStatus.VERIFIED_ACTIVE,
            hit_count=2,
            last_hit_at=old_70d,
            recurrence_count=0,
            created_at=old_70d,
            updated_at=old_70d,
        )
    )
    # Rule B: verified_active, 70d old, BUT recently hit 5d ago -> must stay verified_active
    rt.db.upsert_rule(
        RuleRecord(
            rule_id="rule-recent-hit",
            title="近期有命中的活跃跨项目规则",
            projects=["generic"],
            triggers=["排障", "链路"],
            checklist=["先抓上游全链路日志再定位根因"],
            status=RuleStatus.VERIFIED_ACTIVE,
            hit_count=5,
            last_hit_at=recent_5d,
            recurrence_count=0,
            created_at=old_70d,
            updated_at=recent_5d,
        )
    )
    # Rule C: single-project rule -> Tier 2 demote_to_card_candidates
    rt.db.upsert_rule(
        RuleRecord(
            rule_id="rule-single-proj",
            title="结账模块字段映射核对",
            projects=["checkout-svc"],
            triggers=["结账", "映射"],
            checklist=["核对 checkout 字段口径"],
            status=RuleStatus.VERIFIED_ACTIVE,
            last_hit_at=recent_5d,
            created_at=recent_5d,
            updated_at=recent_5d,
        )
    )
    # Rule D: mechanizable rule -> Tier 2 graduate_to_code_candidates
    rt.db.upsert_rule(
        RuleRecord(
            rule_id="rule-code-grad",
            title="提交前必须通过 ruff lint 与 CRLF 换行符检查",
            projects=["generic"],
            triggers=["lint", "ruff", "crlf"],
            checklist=["运行 ruff 检查并保证所有文件为 LF 换行符"],
            forbidden_routes=["跳过 pre-commit hook 直接提交 CRLF 文件"],
            status=RuleStatus.VERIFIED_ACTIVE,
            last_hit_at=recent_5d,
            created_at=recent_5d,
            updated_at=recent_5d,
        )
    )

    # Preview is read-only and predicts Tier 1 + Tier 2 accurately
    preview = preview_dream_consolidation(rt.cfg, rt.db, now_utc=t0)
    assert [r["rule_id"] for r in preview["auto_parked_rules"]] == ["rule-stale-verified"]
    assert preview["auto_retired_parked_rules"] == []
    assert [c["rule_id"] for c in preview["demote_to_card_candidates"]] == ["rule-single-proj"]
    assert [c["rule_id"] for c in preview["graduate_to_code_candidates"]] == ["rule-code-grad"]
    assert rt.db.get_rule("rule-stale-verified").status == RuleStatus.VERIFIED_ACTIVE  # zero writes

    # Stage 1 Dream at t0: verified_active (>60d) -> parked
    res1 = run_dream_consolidation(rt.cfg, rt.db, run_id="dream-stage1", now_utc=t0)
    assert [r["rule_id"] for r in res1["auto_parked_rules"]] == ["rule-stale-verified"]
    assert res1["auto_retired_parked_rules"] == []
    assert [c["rule_id"] for c in res1["demote_to_card_candidates"]] == ["rule-single-proj"]
    assert [c["rule_id"] for c in res1["graduate_to_code_candidates"]] == ["rule-code-grad"]

    after_park = rt.db.get_rule("rule-stale-verified")
    assert after_park is not None
    assert after_park.status == RuleStatus.PARKED
    assert after_park.parked_at == t0.isoformat()
    assert rt.db.get_rule("rule-recent-hit").status == RuleStatus.VERIFIED_ACTIVE
    park_audits = rt.db.list_audit_events(entity_type="rule", entity_id="rule-stale-verified", limit=10)
    assert any(e["event_type"] == "auto_parked" for e in park_audits)

    # Stage 2 Dream at t0 + 15 days (> 14d): parked -> retired
    t1 = t0 + timedelta(days=15)
    clock.advance(15 * 86400)
    res2 = run_dream_consolidation(rt.cfg, rt.db, run_id="dream-stage2", now_utc=t1)
    assert [r["rule_id"] for r in res2["auto_retired_parked_rules"]] == ["rule-stale-verified"]
    after_retire = rt.db.get_rule("rule-stale-verified")
    assert after_retire is not None
    assert after_retire.status == RuleStatus.RETIRED
    assert after_retire.effective_to == t1.isoformat()
    retire_audits = rt.db.list_audit_events(entity_type="rule", entity_id="rule-stale-verified", limit=10)
    assert any(e["event_type"] == "auto_retired_from_parked" for e in retire_audits)


# ---------------------------------------------------------------- 5. Read-only CLI `audit-rules`


def test_cli_audit_rules_json_and_zero_db_writes(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    # 1) Non-existent DB: audit-rules must NOT create the database or data directory
    empty_dir = tmp_path / "empty-env"
    empty_dir.mkdir()
    rc_empty = cli_main(["--base-dir", str(empty_dir), "audit-rules", "--json"])
    assert rc_empty == 0
    empty_out = json.loads(capsys.readouterr().out)
    assert empty_out["readonly"] is True
    assert empty_out["total_rules"] == 0
    assert empty_out["db_exists"] is False
    assert not (empty_dir / "data").exists()

    # 2) Populated DB covering all 5 evaluation buckets: keep / merge / demote_to_card / suggest_park / graduate_to_code
    rt = _make_runtime(tmp_path)
    now = datetime.now(timezone.utc)
    old_80d = (now - timedelta(days=80)).isoformat()
    recent_2d = (now - timedelta(days=2)).isoformat()

    rt.db.upsert_rule(
        RuleRecord(
            rule_id="rule-keep",
            title="设计接口前先对齐调用方边界与回滚方案",
            projects=["generic"],
            triggers=["接口设计", "边界对齐"],
            checklist=["与调用方确认超时与回滚策略"],
            status=RuleStatus.VERIFIED_ACTIVE,
            last_hit_at=recent_2d,
            created_at=recent_2d,
            updated_at=recent_2d,
        )
    )
    rt.db.upsert_rule(
        RuleRecord(
            rule_id="rule-merge-a",
            title="发布前核对灰度比例与监控指标",
            projects=["generic"],
            triggers=["发布", "灰度", "监控"],
            checklist=["发布前核对灰度比例"],
            status=RuleStatus.VERIFIED_ACTIVE,
            last_hit_at=recent_2d,
            created_at=recent_2d,
            updated_at=recent_2d,
        )
    )
    rt.db.upsert_rule(
        RuleRecord(
            rule_id="rule-merge-b",
            title="灰度发布前检查核心监控告警",
            projects=["generic"],
            triggers=["发布", "灰度", "监控"],
            checklist=["检查告警阈值"],
            status=RuleStatus.VERIFIED_ACTIVE,
            last_hit_at=recent_2d,
            created_at=recent_2d,
            updated_at=recent_2d,
        )
    )
    rt.db.upsert_rule(
        RuleRecord(
            rule_id="rule-demote",
            title="支付对账单口径校验",
            projects=["pay-reconcile"],
            triggers=["对账", "账单"],
            checklist=["核对账单字段"],
            status=RuleStatus.VERIFIED_ACTIVE,
            last_hit_at=recent_2d,
            created_at=recent_2d,
            updated_at=recent_2d,
        )
    )
    rt.db.upsert_rule(
        RuleRecord(
            rule_id="rule-park-me",
            title="历史迁移脚本清理提醒",
            projects=["generic"],
            triggers=["历史迁移"],
            checklist=["核对清理日志"],
            status=RuleStatus.VERIFIED_ACTIVE,
            last_hit_at=old_80d,
            created_at=old_80d,
            updated_at=old_80d,
        )
    )
    rt.db.upsert_rule(
        RuleRecord(
            rule_id="rule-graduate",
            title="禁止提交前遗漏 pytest 与 eslint 静态检查",
            projects=["generic"],
            triggers=["pytest", "eslint"],
            checklist=["运行 pytest 和 eslint"],
            status=RuleStatus.VERIFIED_ACTIVE,
            last_hit_at=recent_2d,
            created_at=recent_2d,
            updated_at=recent_2d,
        )
    )

    # Record DB file bytes + WAL state before invoking CLI
    db_file = rt.cfg.db_path
    with sqlite3.connect(db_file) as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    before_sha = hashlib.sha256(db_file.read_bytes()).hexdigest()

    rc = cli_main(["--base-dir", str(tmp_path), "audit-rules", "--json"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    after_sha = hashlib.sha256(db_file.read_bytes()).hexdigest()
    assert after_sha == before_sha, "flywheel audit-rules must not modify the SQLite file"

    actions_by_id = {item["rule_id"]: item["action"] for item in payload["items"]}
    assert actions_by_id["rule-keep"] == "keep"
    assert actions_by_id["rule-merge-a"] == "merge"
    assert actions_by_id["rule-merge-b"] == "merge"
    assert actions_by_id["rule-demote"] == "demote_to_card"
    assert actions_by_id["rule-park-me"] == "suggest_park"
    assert actions_by_id["rule-graduate"] == "graduate_to_code"
    assert payload["counts"]["keep"] == 1
    assert payload["counts"]["merge"] == 2
    assert payload["counts"]["demote_to_card"] == 1
    assert payload["counts"]["suggest_park"] == 1
    assert payload["counts"]["graduate_to_code"] == 1

    # Non-JSON table mode renders cleanly in Chinese
    rc_table = cli_main(["--base-dir", str(tmp_path), "audit-rules"])
    assert rc_table == 0
    table_text = capsys.readouterr().out
    assert "只读评估" in table_text
    assert "降级为项目卡" in table_text
    assert "建议停放" in table_text
    assert "建议毕业进代码" in table_text
    assert audit_rules_readonly(rt.cfg)["total_rules"] == 6


def test_governance_example_config_and_cross_layer_parked_status():
    example_raw = yaml.safe_load((REPO_ROOT / "flywheel.yaml.example").read_text(encoding="utf-8"))
    parsed = FlywheelConfig.model_validate(example_raw)
    defaults = GovernanceConfig()
    assert parsed.governance.max_active_rules == defaults.max_active_rules == 15
    assert parsed.governance.park_after_days == defaults.park_after_days == 60
    assert parsed.governance.park_retire_days == defaults.park_retire_days == 14
    assert parsed.governance.block_single_project_rules is defaults.block_single_project_rules is True
    assert "stale_skill_days" not in GovernanceConfig.model_fields
    assert "stale_skill_days" not in example_raw["governance"]

    types_ts = (REPO_ROOT / "frontend" / "src" / "types.ts").read_text(encoding="utf-8")
    # `RuleStatus` is generated from the backend models; types.ts re-exports it.
    generated_ts = (REPO_ROOT / "frontend" / "src" / "generated" / "contract-enums.ts").read_text(encoding="utf-8")
    labels_ts = (REPO_ROOT / "frontend" / "src" / "lib" / "labels.ts").read_text(encoding="utf-8")
    assert "RuleStatus" in types_ts
    assert "'parked'" in generated_ts
    assert "parked: '停放观察'" in labels_ts
