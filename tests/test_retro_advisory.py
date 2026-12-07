"""Tests for hook noise filtering, normalized retro grouping, and evidence-graded advisory."""
from __future__ import annotations

import shutil
from pathlib import Path

from fastapi.testclient import TestClient

from ai_flywheel.app import create_app
from ai_flywheel.config import FlywheelConfig
from ai_flywheel.core.retro_advisory import (
    advise_retro_item,
    build_retro_group_key,
    is_benign_tool,
    is_text_edit_tool,
    normalize_retro_summary,
)
from ai_flywheel.models import ReportSignalRequest, RetroItem, SignalKind
from ai_flywheel.runtime import FlywheelRuntime

REPO_ROOT = Path(__file__).resolve().parent.parent


def _runtime(tmp_path: Path) -> FlywheelRuntime:
    shutil.copytree(REPO_ROOT / "profile", tmp_path / "profile")
    cfg = FlywheelConfig(base_dir=tmp_path)
    return FlywheelRuntime(cfg)


def test_retry_loop_normalization_merges_attempt_3_and_attempt_4():
    item_a = RetroItem(
        retro_id="r1",
        session_key="claude-code:s1",
        client="claude-code",
        kind=SignalKind.RETRY_LOOP,
        severity="warning",
        summary="同一工具 `mcp_ccd_turn__update_plan` 相同输入在本轮已连续尝试 3 次，触发反偷懒死循环保护。",
        tool_name="mcp_ccd_turn__update_plan",
        detail={"attempt": 3},
    )
    item_b = RetroItem(
        retro_id="r2",
        session_key="claude-code:s2",
        client="claude-code",
        kind=SignalKind.RETRY_LOOP,
        severity="warning",
        summary="同一工具 `mcp_ccd_turn__update_plan` 相同输入在本轮已连续尝试 4 次，触发反偷懒死循环保护。",
        tool_name="mcp_ccd_turn__update_plan",
        detail={"attempt": 4},
    )
    assert build_retro_group_key(item_a) == build_retro_group_key(item_b) == "retry_loop::mcp_ccd_turn__update_plan"
    assert normalize_retro_summary(item_a.summary) == normalize_retro_summary(item_b.summary)


def test_advisory_classifies_noise_vs_high_risk_and_grades_by_signal_kind():
    """The advisory reads the signal kind and its evidence fields, never a summary keyword."""
    plan_loop = RetroItem(
        retro_id="r1",
        session_key="claude-code:s1",
        client="claude-code",
        kind=SignalKind.RETRY_LOOP,
        severity="warning",
        summary="同一工具 `mcp_ccd_turn__update_plan` 相同输入在本轮已连续尝试 4 次",
        tool_name="mcp_ccd_turn__update_plan",
        detail={"attempt": 4},
    )
    edit_sql = RetroItem(
        retro_id="r2",
        session_key="claude-code:s1",
        client="claude-code",
        kind=SignalKind.HIGH_RISK_TOOL,
        severity="high",
        summary="检测到高危命令模式 `DELETE FROM`（工具: Edit）",
        tool_name="Edit",
        detail={"pattern": "DELETE FROM"},
    )
    bash_rm = RetroItem(
        retro_id="r3",
        session_key="claude-code:s1",
        client="claude-code",
        kind=SignalKind.HIGH_RISK_TOOL,
        severity="high",
        summary="检测到高危命令模式 `rm -rf`（工具: Bash）",
        tool_name="Bash",
        detail={"pattern": "rm -rf"},
    )
    fact_fix = RetroItem(
        retro_id="r4",
        session_key="generic:s1",
        client="generic",
        kind=SignalKind.CUSTOM,
        severity="warning",
        summary="更正先前一条未经验证的断言，经实测证据推翻",
    )

    adv_plan = advise_retro_item(plan_loop)
    assert adv_plan["verdict"] == "ignore"
    assert adv_plan["attempt"] == 4

    adv_edit = advise_retro_item(edit_sql)
    assert adv_edit["verdict"] == "ignore"
    assert "编辑误报" in adv_edit["verdict_label"]

    adv_bash = advise_retro_item(bash_rm)
    assert adv_bash["verdict"] == "review"

    # A custom clue whose summary merely contains evidence words is a prompt to look, not a
    # finding: it is never graded high-value, and no red line is linked to it.
    adv_fact = advise_retro_item(fact_fix)
    assert adv_fact["verdict"] == "review"
    assert "人工核对" in adv_fact["verdict_label"]
    assert adv_fact["matched_preference"] == ""

    # An explicit missing-evidence signal is the finding itself.
    missing = RetroItem(
        retro_id="r5",
        session_key="generic:s1",
        client="generic",
        kind=SignalKind.MISSING_EVIDENCE,
        severity="high",
        summary="请列出证据字段名供参考",
    )
    assert advise_retro_item(missing)["verdict"] == "keep"

    # A recurrence that names no rule and carries no evidence field cannot be checked yet.
    bare_recurrence = RetroItem(
        retro_id="r6",
        session_key="generic:s1",
        client="generic",
        kind=SignalKind.RULE_RECURRENCE,
        severity="high",
        summary="同一个坑又踩了一次",
    )
    assert advise_retro_item(bare_recurrence)["verdict"] == "review"
    assert advise_retro_item(bare_recurrence.model_copy(update={"rule_id": "rule-demo"}))["verdict"] == "keep"


def test_pre_tool_hook_suppresses_benign_tools_and_text_edit_high_risk(tmp_path: Path):
    rt = _runtime(tmp_path)

    # 1. Benign MCP plan/list tools never trigger retry_loop even after 5 identical calls
    for _ in range(5):
        res = rt.hooks.handle(
            "claude-code",
            {
                "hook_event_name": "PreToolUse",
                "session_id": "s1",
                "turn_id": "t1",
                "tool_name": "mcp_ccd_turn__update_plan",
                "tool_input": {"steps": ["a", "b"]},
            },
        )
        assert "hookSpecificOutput" not in res
    assert is_benign_tool("mcp_ccd_session_mgmt__list_sessions")
    assert is_text_edit_tool("Edit")

    # 2. Edit tool containing SQL text DELETE FROM does NOT fire high_risk_tool
    edit_res = rt.hooks.handle(
        "claude-code",
        {
            "hook_event_name": "PreToolUse",
            "session_id": "s1",
            "turn_id": "t1",
            "tool_name": "Edit",
            "tool_input": {"old_string": "SELECT 1", "new_string": "DELETE FROM temp_items WHERE id = 1"},
        },
    )
    assert "hookSpecificOutput" not in edit_res
    assert rt.db.list_retro_items() == []

    # 3. Genuine Bash DELETE FROM DOES fire high_risk_tool
    bash_res = rt.hooks.handle(
        "claude-code",
        {
            "hook_event_name": "PreToolUse",
            "session_id": "s1",
            "turn_id": "t1",
            "tool_name": "Bash",
            "tool_input": {"command": "psql -c 'DELETE FROM orders'"},
        },
    )
    assert "hookSpecificOutput" in bash_res
    assert len(rt.db.list_retro_items()) == 1


def test_site_retro_endpoint_attaches_profile_advisory(tmp_path: Path):
    rt = _runtime(tmp_path)
    rt.receipts.report_signal(
        ReportSignalRequest(
            client="claude-code",
            session_id="s1",
            kind=SignalKind.RETRY_LOOP,
            severity="warning",
            summary="同一工具 `Bash` 相同输入在本轮已连续尝试 3 次",
            tool_name="Bash",
            detail={"attempt": 3},
        )
    )
    with TestClient(create_app(runtime=rt, process_role="cli")) as client:
        resp = client.get("/api/site/retro")
        assert resp.status_code == 200
        items = resp.json()["items"]
        assert len(items) == 1
        adv = items[0]["advisory"]
        assert adv["group_key"] == "retry_loop::bash"
        assert adv["verdict"] == "review"
        assert adv["attempt"] == 3
        # No keyword match against the personal red lines: a clue carries no field that
        # could confirm which preference applies, so the association stays empty.
        assert adv["matched_preference"] == ""


def test_retry_loop_attempts_in_same_turn_deduplicate_to_single_retro_item(tmp_path: Path):
    """Attempts 3, 4, 5 of the same Bash command in one turn still warn the client, but create only 1 retro row."""
    rt = _runtime(tmp_path)
    warnings_seen = 0
    for _ in range(5):
        res = rt.hooks.handle(
            "codex",
            {
                "hook_event_name": "PreToolUse",
                "session_id": "s-dedupe",
                "turn_id": "t-dedupe",
                "tool_name": "Bash",
                "tool_input": {"command": "pytest tests/test_missing.py"},
            },
        )
        if "hookSpecificOutput" in res:
            warnings_seen += 1
    assert warnings_seen == 3  # attempts 3, 4, 5 all warn the agent
    items = rt.db.list_retro_items()
    assert len(items) == 1
    assert items[0].kind == SignalKind.RETRY_LOOP
    assert items[0].tool_name == "Bash"


def test_benign_orchestration_tools_exempt_from_retry_loop(tmp_path: Path):
    """Goal-tracking, agent-wait, and tool-discovery tools must not trip retry_loop alerts."""
    rt = _runtime(tmp_path)
    for tool_name in ("update_goal", "multi_agent_v1wait_agent", "ListAgents", "ToolSearch"):
        assert is_benign_tool(tool_name)
        for _ in range(4):
            res = rt.hooks.handle(
                "codex",
                {
                    "hook_event_name": "PreToolUse",
                    "session_id": "s-benign",
                    "turn_id": f"t-{tool_name}",
                    "tool_name": tool_name,
                    "tool_input": {"id": "same"},
                },
            )
            assert "hookSpecificOutput" not in res
    assert rt.db.list_retro_items() == []
