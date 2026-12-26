"""治理卫生、增量预检激活、误报防线、分歧校验与 Wiki 卡片保真契约测试。

覆盖以下七项能力的单元与集成回归：

1. 规则晋升的触发短语是完整短语，不是定长切片；转入错题观察池的根因描述不带界面导流文案。
2. 会话级 `preflight_activate` 增量注入：续轮不再重复偏好卡、策略卡与已展开过的规则。
3. `hard_gates` 误报：浏览器只读/轮询工具不算死循环；只有命令执行类工具才能触发高危观察。
4. P02 对会话命中过的先例规则给出回溯判定（只读候选），P04 结算；`green_minor` 不自动入池。
5. 分歧落库前校验规则存在；同一目标的开放分歧按声明去重。
6. 工作区→项目映射配置化（私有映射放外部 override 目录）；派单子会话按内容前缀排除。
7. Wiki 卡片保真适配：T5 经验卡保真（代码块/表格/整段保留）、T5b 轻记卡、事故卡编号与同会话防重。

模型回复、会话、项目名与路径全部是脱敏占位（`alpha-app` / `demo-service`）；知识库、收据与
数据库都落在临时目录，不触碰任何真实 Wiki，也不发出任何真实模型请求。
"""
from __future__ import annotations

import json
import shutil
import textwrap
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml

from ai_flywheel.adapters.runners import (
    P02_MAX_SESSIONS,
    REVIEW_SOURCE_HEURISTIC,
    DryRunHeuristicRunner,
    OpenAICompatibleRunner,
    PlanDiagnostics,
    PlanOutcome,
    _build_p02_prompt,
    _build_p03_prompt,
)
from ai_flywheel.adapters.runners.normalizers import normalize_rule_evaluations
from ai_flywheel.plugins.wiki_schema import (
    T5_SECTIONS,
    T5_V5_SECTIONS,
    T5B_SECTIONS,
    UNROUTED_REASON_LABEL,
    UNROUTED_REASON_TEXT,
    _CARD_BODY_MAPPERS,
    split_frontmatter,
)
from ai_flywheel.config import FlywheelConfig, SessionTriageConfig, load_config
from ai_flywheel.core import orchestrator as orchestrator_mod
from ai_flywheel.core.activation import RULE_TITLE_PREFIX, derive_phrase_triggers
from ai_flywheel.core.hooks import ThinHookProcessor
from ai_flywheel.core.pipeline.stage_pre_approval import _accepts_keyword_argument
from ai_flywheel.core.retro_advisory import (
    advise_retro_item,
    is_benign_tool,
    is_command_tool,
    is_text_edit_tool,
)
from ai_flywheel.core.triage import resolve_workspace_project, triage_session
from ai_flywheel.models import (
    CreateRuleRequest,
    PreflightRequest,
    RegisterSessionRequest,
    ReportSignalRequest,
    RetroItem,
    RuleStatus,
    RunStatus,
    SessionRecord,
    SignalKind,
    WorkflowRunRecord,
)
from ai_flywheel.runtime import FlywheelRuntime

REPO_ROOT = Path(__file__).resolve().parents[1]

RULE_ID = "rule-cache-check"
SESSION_KEY = "codex:s-1"


# ---------------------------------------------------------------- shared fixtures


def _runtime(tmp_path: Path, *, api: bool = False) -> FlywheelRuntime:
    """A runtime on the bundled default profile; ``api`` selects a model runner that is never called."""
    shutil.copytree(REPO_ROOT / "profile", tmp_path / "profile")
    skills = tmp_path / "skills"
    skills.mkdir()
    cfg = FlywheelConfig(base_dir=tmp_path)
    cfg.capabilities.skills_dirs = [str(skills)]
    if api:
        cfg.runner.mode = "api"
        cfg.runner.api.base_url = "http://127.0.0.1:9999/v1"
        cfg.runner.api.model = "mock-model"
    return FlywheelRuntime(cfg)


def _preflight(
    rt: FlywheelRuntime,
    task: str,
    *,
    client: str = "claude-code",
    session_id: str = "s-1",
    mode: str | None = None,
):
    return rt.activation.preflight_activate(
        PreflightRequest(task=task, project="demo", client=client, session_id=session_id, mode=mode)
    )


def _receipt_payload(rt: FlywheelRuntime, receipt_id: str) -> dict[str, Any]:
    """What the immutable receipt of one preflight carries."""
    (path,) = (Path(rt.cfg.receipts_dir) / "preflight").glob(f"{receipt_id}-*.json")
    return json.loads(path.read_text(encoding="utf-8"))["payload"]


def _node(run: WorkflowRunRecord, node_id: str) -> dict[str, Any]:
    node = next(n for n in run.nodes if n.node_id == node_id)
    return {"status": node.status.value, "summary": node.summary, "payload": node.payload}


def _run_event_types(rt: FlywheelRuntime, run_id: str) -> list[str]:
    return [
        event["event_type"]
        for event in rt.db.list_audit_events(entity_type="workflow_run", entity_id=run_id, limit=100)
    ]


# ---------------------------------------------------------------- 1. rule promotion hygiene


def test_trigger_phrases_are_whole_phrases_never_fixed_width_slices():
    title = "回执抵达服务端但未注入模型上下文导致重复写入"

    assert derive_phrase_triggers(title) == ["回执抵达服务端", "注入模型上下文", "重复写入"]
    # What a fixed-width slice of a Chinese sentence used to produce: fragments that cut words in half.
    for fragment in ("回执抵达服务", "端但未注入模", "型上下文导致", "重复写入导致"):
        assert fragment not in derive_phrase_triggers(title)


def test_trigger_phrases_keep_latin_tokens_and_drop_noise():
    assert derive_phrase_triggers("API 超时-重试策略 v2 的排查") == ["重试策略", "api", "超时", "v2", "排查"]
    # Connectors alone, pure digits and over-long fragments are not triggers; nothing is sliced to fit.
    assert derive_phrase_triggers("的与和或及被把将未不须导致引发禁止必须但而却") == []
    assert derive_phrase_triggers("2026-11-25 的复盘") == ["复盘"]
    assert derive_phrase_triggers("这是一个明显超过十二个字符上限的长长长长长长长长句子") == ["长长长长长长长长句子"]
    # The same phrase twice is one trigger; the longest, most specific phrases win the five places.
    assert derive_phrase_triggers("缓存失效-缓存失效") == ["缓存失效"]
    six = "缓存穿透-缓存击穿-缓存雪崩-缓存污染-缓存预热-缓存淘汰"
    assert derive_phrase_triggers(six) == ["缓存穿透", "缓存击穿", "缓存雪崩", "缓存污染", "缓存预热"]
    assert derive_phrase_triggers(six, limit=2) == ["缓存穿透", "缓存击穿"]
    # The rule-title prefix is not part of any trigger, however often it was repeated.
    assert derive_phrase_triggers("避坑规则：避坑规则：缓存失效") == ["缓存失效"]


def test_promoting_an_observation_builds_a_rule_with_clean_title_and_triggers(tmp_path: Path):
    rt = _runtime(tmp_path)
    title = "回执抵达服务端但未注入模型上下文导致重复写入"
    obs, _ = rt.db.upsert_mistake_observation(
        root_cause_key="receipt-not-injected",
        title=f"{RULE_TITLE_PREFIX}{title}",
        severity_grade="red_silent",
        phenomenon="同一回执被写入两次",
        truth="回执写入前确认已注入上下文",
        thinking_root_cause="把写入成功当成注入成功",
        session_key=SESSION_KEY,
    )

    updated, rule = rt.activation.promote_observation(obs["obs_id"], actor="test")

    assert rule.title == f"{RULE_TITLE_PREFIX}{title}"
    assert rule.title.count(RULE_TITLE_PREFIX) == 1
    assert rule.triggers == ["回执抵达服务端", "注入模型上下文", "重复写入"]
    assert rule.status is RuleStatus.UNVERIFIED_ACTIVE
    assert (updated["status"], updated["promoted_rule_id"]) == ("promoted", rule.rule_id)
    assert rt.activation.promote_observation("obs-does-not-exist") is None


def test_a_title_with_nothing_usable_falls_back_to_one_generic_trigger(tmp_path: Path):
    rt = _runtime(tmp_path)
    obs, _ = rt.db.upsert_mistake_observation(
        root_cause_key="nothing-usable",
        title="的与和或及被把将未不须",
        severity_grade="yellow_caught",
        truth="执行前核对目标配置项已加载",
        thinking_root_cause="跳过配置加载校验直接继续",
        session_key=SESSION_KEY,
    )

    _updated, rule = rt.activation.promote_observation(obs["obs_id"], actor="test")

    assert rule.triggers == ["review"]


def test_a_promoted_retro_clue_records_an_objective_root_cause_to_investigate(tmp_path: Path):
    rt = _runtime(tmp_path)
    summary = "更正先前一条未经验证的断言，经实测证据推翻"
    rt.receipts.report_signal(
        ReportSignalRequest(
            client="codex",
            session_id="s-1",
            kind=SignalKind.MISSING_EVIDENCE,
            severity="high",
            summary=summary,
            tool_name="Bash",
        )
    )
    (item,) = rt.db.list_retro_items()

    result = rt.governance.promote_retro_items([item.retro_id])

    obs = result["observation"]
    assert obs["thinking_root_cause"] == f"根因待查：missing_evidence 线索「{summary}」尚未定位到具体根因"
    for ui_copy in ("可点击", "转入错题观察池", "保持待处理", "建议"):
        assert ui_copy not in obs["thinking_root_cause"]
    # The call to action stays where it belongs: the advisory shown next to the clue.
    assert "转入错题观察池" in advise_retro_item(item)["reason"]


# ---------------------------------------------------------------- 2. session-level incremental injection


def test_the_injection_mode_never_depends_on_the_length_of_the_task(tmp_path: Path):
    rt = _runtime(tmp_path)
    long_question = "请帮我梳理一下这段文字的逻辑结构，看看有没有表达上的问题，需要逐段说明。" * 3
    assert len(long_question) >= 80

    assert rt.policies.determine_anti_laziness_mode(long_question) == "baseline"
    assert rt.policies.determine_anti_laziness_mode("修复登录超时") == "execution"
    assert rt.policies.determine_anti_laziness_mode("fix the login timeout") == "execution"
    assert rt.policies.determine_anti_laziness_mode("") == "baseline"
    # An explicit request wins over the keywords, in both directions.
    assert rt.policies.determine_anti_laziness_mode(long_question, "execution") == "execution"
    assert rt.policies.determine_anti_laziness_mode("修复登录超时", "baseline") == "baseline"


def _register_two_rules(rt: FlywheelRuntime) -> None:
    rt.activation.register_rule(
        CreateRuleRequest(
            rule_id="rule-cache",
            title="缓存失效键必须核对",
            projects=["demo"],
            triggers=["缓存"],
            checklist=["核对失效键"],
        )
    )
    rt.activation.register_rule(
        CreateRuleRequest(
            rule_id="rule-pool",
            title="连接池上限必须核对",
            projects=["demo"],
            triggers=["连接池"],
            checklist=["核对上限"],
        )
    )


def test_a_continuation_turn_injects_only_what_the_session_has_not_seen(tmp_path: Path):
    rt = _runtime(tmp_path)
    _register_two_rules(rt)

    first = _preflight(rt, "排查缓存异常")
    assert first.anti_laziness_mode == "baseline"
    assert "[反偷懒·基线]" in first.compact_context
    assert "[协作对象]" in first.compact_context
    assert "缓存失效键必须核对" in first.compact_context
    assert _receipt_payload(rt, first.receipt_id)["policy_deduped"] is False

    second = _preflight(rt, "排查缓存异常并核对连接池")
    assert second.anti_laziness_mode == "baseline"
    assert "[反偷懒·基线]" not in second.compact_context
    assert "[协作对象]" not in second.compact_context
    # The rule expanded in the first turn is not expanded again; the newly hit one is.
    assert "缓存失效键必须核对" not in second.compact_context
    assert "连接池上限必须核对" in second.compact_context
    assert _receipt_payload(rt, second.receipt_id)["policy_deduped"] is True
    # The structured response still carries the full cards, and both matched rules.
    assert "[反偷懒·基线]" in second.policy_card
    assert "[协作对象]" in second.user_preferences_card
    assert {rule.rule_id for rule in second.matched_rules} == {"rule-cache", "rule-pool"}

    # First upgrade from baseline to execution: only the execution card is added.
    third = _preflight(rt, "修复缓存异常并核对连接池")
    assert third.anti_laziness_mode == "execution"
    assert "[反偷懒·执行]" in third.compact_context
    assert "[反偷懒·基线]" not in third.compact_context
    assert "[协作对象]" not in third.compact_context

    fourth = _preflight(rt, "修复连接池配置")
    assert fourth.anti_laziness_mode == "execution"
    assert "[反偷懒·执行]" not in fourth.compact_context
    assert fourth.compact_context == ""

    history = rt.db.list_session_preflight_history("claude-code:s-1")
    assert [entry["anti_laziness_mode"] for entry in history] == ["baseline", "baseline", "execution", "execution"]
    assert history[0]["matched_rule_ids"] == ["rule-cache"]
    assert history[1]["matched_rule_ids"] == ["rule-cache", "rule-pool"]


def test_without_a_session_id_every_turn_gets_the_full_cards(tmp_path: Path):
    rt = _runtime(tmp_path)

    for _ in range(2):
        response = _preflight(rt, "排查缓存异常", session_id="")
        assert "[反偷懒·基线]" in response.compact_context
        assert "[协作对象]" in response.compact_context
        assert _receipt_payload(rt, response.receipt_id)["policy_deduped"] is False

    # A different session is a different conversation: it starts from the full cards too.
    other = _preflight(rt, "排查缓存异常", session_id="s-2")
    assert "[反偷懒·基线]" in other.compact_context
    assert "[协作对象]" in other.compact_context
    assert _receipt_payload(rt, other.receipt_id)["policy_deduped"] is False


def test_the_preflight_history_is_read_per_session_and_never_guesses(tmp_path: Path):
    rt = _runtime(tmp_path)
    _register_two_rules(rt)
    _preflight(rt, "排查缓存异常")
    _preflight(rt, "排查缓存异常并核对连接池", session_id="s-2")

    assert rt.db.list_session_preflight_history("") == []
    assert rt.db.list_session_preflight_history("no-colon") == []
    assert rt.db.list_session_preflight_history("claude-code:unknown") == []
    assert [entry["receipt_id"] for entry in rt.db.list_session_preflight_history("claude-code:s-1")] == [
        rt.db.list_session_preflight_history("claude-code:s-1")[0]["receipt_id"]
    ]

    matched = rt.db.list_preflight_matched_rule_ids(["claude-code:s-1", "claude-code:s-2", "claude-code:none", "bad"])
    assert matched == {"claude-code:s-1": ["rule-cache"], "claude-code:s-2": ["rule-cache", "rule-pool"]}
    assert rt.db.list_preflight_matched_rule_ids([]) == {}


# ---------------------------------------------------------------- 3. hard-gate false positives

BROWSER_TOOLS = (
    "browser_snapshot",
    "browser_evaluate",
    "browser_wait_for",
    "browser_take_screenshot",
    "navigate_page",
    "list_pages",
    "take_snapshot",
    "take_screenshot",
    "wait_for",
    "get_page",
    "list_console_messages",
    "list_network_requests",
)


@pytest.mark.parametrize("tool", BROWSER_TOOLS)
def test_browser_observation_and_polling_tools_are_benign(tool: str):
    assert is_benign_tool(tool)
    assert is_benign_tool(f"mcp__playwright__{tool}")
    assert is_benign_tool(tool.upper())


def test_only_a_command_tool_can_raise_a_high_risk_signal():
    for tool in ("Bash", "bash", "exec_command", "run_command", "PowerShell", "pwsh", "cmd", "shell", "terminal", "kubectl", "dbx", "sql"):
        assert is_command_tool(tool), tool
    for tool in ("mcp__db__run_command", "mcp__ops__execute_sql", "kubectl_delete"):
        assert is_command_tool(tool), tool  # a substring of a command tool's name is enough
    # Text editors and plain-text tools carry the text without executing it.
    for tool in ("Edit", "Write", "MultiEdit", "write_file", "NotebookEdit", "StructuredOutput", "structuredoutput"):
        assert not is_command_tool(tool), tool
        assert not is_command_tool(tool, ["bash", "sql"]), tool
    # Tools that execute nothing the gate knows of are not command tools either.
    for tool in ("", "mcp__notes__append_note", "mcp__playwright__browser_click", "Agent", "Task"):
        assert not is_command_tool(tool), tool
    # A configured list replaces the built-in one; an empty or missing list keeps the defaults.
    assert is_command_tool("docker_run", ["docker"]) is True
    assert is_command_tool("Bash", ["docker"]) is False
    assert is_command_tool("Bash", []) is True
    assert is_command_tool("Bash", None) is True
    assert is_text_edit_tool("Edit") and not is_text_edit_tool("Bash")


def _retro(kind: SignalKind, tool: str, pattern: str) -> RetroItem:
    return RetroItem(
        retro_id=f"r-{tool}",
        session_key="claude-code:s1",
        client="claude-code",
        kind=kind,
        severity="high" if kind is SignalKind.HIGH_RISK_TOOL else "warning",
        summary=f"检测到高危命令模式 `{pattern}`（工具: {tool}）" if kind is SignalKind.HIGH_RISK_TOOL else f"同一工具 `{tool}` 相同输入在本轮已连续尝试 4 次",
        tool_name=tool,
        detail={"pattern": pattern} if kind is SignalKind.HIGH_RISK_TOOL else {"attempt": 4},
    )


def test_the_advisory_dismisses_a_high_risk_hit_on_a_tool_that_executes_nothing():
    editor = advise_retro_item(_retro(SignalKind.HIGH_RISK_TOOL, "Edit", "DELETE FROM"))
    assert (editor["verdict"], editor["recommended_action"]) == ("ignore", "dismissed")
    assert "编辑误报" in editor["verdict_label"]

    plain_text = advise_retro_item(_retro(SignalKind.HIGH_RISK_TOOL, "StructuredOutput", "rm -rf"))
    assert (plain_text["verdict"], plain_text["recommended_action"]) == ("ignore", "dismissed")
    assert "非执行工具误报" in plain_text["verdict_label"]

    unknown = advise_retro_item(_retro(SignalKind.HIGH_RISK_TOOL, "mcp__notes__append_note", "DROP TABLE"))
    assert unknown["verdict"] == "ignore"

    # A real command tool still asks for a boundary check, and the configured patterns decide.
    command = advise_retro_item(_retro(SignalKind.HIGH_RISK_TOOL, "Bash", "rm -rf"))
    assert (command["verdict"], command["recommended_action"]) == ("review", "resolved")
    assert advise_retro_item(_retro(SignalKind.HIGH_RISK_TOOL, "Bash", "rm -rf"), hard_gates={"command_tool_patterns": ["docker"]})["verdict"] == "ignore"

    for tool in BROWSER_TOOLS:
        loop = advise_retro_item(_retro(SignalKind.RETRY_LOOP, tool, ""))
        assert (loop["verdict"], loop["recommended_action"]) == ("ignore", "dismissed"), tool


def test_the_default_hard_gates_carry_the_browser_and_command_lists(tmp_path: Path):
    rt = _runtime(tmp_path)
    gates = rt.policies.get_hard_gates()

    ignore_tools = {str(name).lower() for name in gates["retry_breaker"]["ignore_tools"]}
    assert set(BROWSER_TOOLS) <= ignore_tools
    assert "structuredoutput" in ignore_tools
    command_patterns = {str(name).lower() for name in gates["command_tool_patterns"]}
    assert {"bash", "exec_command", "run_command", "powershell", "cmd", "shell", "terminal", "kubectl", "dbx", "sql"} <= command_patterns
    assert "rm -rf" in gates["high_risk_patterns"] and "DELETE FROM" in gates["high_risk_patterns"]


def _pre_tool(rt: FlywheelRuntime, tool: str, tool_input: dict[str, Any], *, turn: str = "t1"):
    return rt.hooks.handle(
        "claude-code",
        {"hook_event_name": "PreToolUse", "session_id": "s1", "turn_id": turn, "tool_name": tool, "tool_input": tool_input},
    )


def test_polling_a_browser_and_writing_risky_text_never_raises_a_signal(tmp_path: Path):
    rt = _runtime(tmp_path)

    for tool in BROWSER_TOOLS:
        for _ in range(5):
            assert "hookSpecificOutput" not in _pre_tool(rt, tool, {"page": "same"}, turn=f"t-{tool}")
    for tool, payload in (
        ("StructuredOutput", {"result": "rm -rf build/ && DELETE FROM orders"}),
        ("Edit", {"old_string": "SELECT 1", "new_string": "DELETE FROM orders WHERE id = 1"}),
        ("mcp__notes__append_note", {"text": "DROP TABLE orders; git push --force"}),
    ):
        assert "hookSpecificOutput" not in _pre_tool(rt, tool, payload), tool
    assert rt.db.list_retro_items() == []

    # The same text through a shell is an executed high-risk command.
    warned = _pre_tool(rt, "Bash", {"command": "rm -rf build/"})
    assert "高危观察" in json.dumps(warned, ensure_ascii=False)
    (item,) = rt.db.list_retro_items()
    assert (item.kind, item.tool_name, item.detail["pattern"]) == (SignalKind.HIGH_RISK_TOOL, "Bash", "rm -rf")
    assert advise_retro_item(item, hard_gates=rt.policies.get_hard_gates())["verdict"] == "review"


def test_a_hook_payload_takes_its_project_from_the_configured_mapping(tmp_path: Path):
    rt = _runtime(tmp_path)
    rt.cfg.sessions.triage.workspace_project_rules = [{"project": "alpha-app", "patterns": ["demo-service"]}]

    assert rt.hooks._resolve_project({"cwd": "D:\\WORK\\Demo-Service\\api"}) == "alpha-app"
    assert rt.hooks._resolve_project({"project": "declared-app", "cwd": "D:\\work\\demo-service"}) == "declared-app"
    assert rt.hooks._resolve_project({"project": "generic", "cwd": "D:\\work\\demo-service"}) == "alpha-app"
    assert rt.hooks._resolve_project({"cwd": "D:\\work\\other-repo"}) == "other-repo"
    assert rt.hooks._resolve_project({}) == "generic"


# ---------------------------------------------------------------- 4. P02 rule verdicts, settled by P04


def _register_session(rt: FlywheelRuntime, session_id: str = "s-1") -> None:
    rt.register_session(
        RegisterSessionRequest(
            client="codex",
            session_id=session_id,
            title="缓存失效排查",
            project="demo",
            summary="记录缓存失效的根因",
            content="用户：缓存失效了。助手：先核对失效键，再看连接池。",
        )
    )


def _register_rule(
    rt: FlywheelRuntime,
    *,
    rule_id: str = RULE_ID,
    triggers: tuple[str, ...] = ("缓存",),
    origin_session_key: str | None = None,
):
    return rt.activation.register_rule(
        CreateRuleRequest(
            rule_id=rule_id,
            title="缓存失效键必须核对",
            domain="engineering",
            projects=["demo"],
            triggers=list(triggers),
            checklist=["核对失效键"],
            forbidden_routes=["跳过失效键核对"],
            origin_session_key=origin_session_key,
        )
    )


def _finding(session_key: str) -> dict[str, Any]:
    return {
        "session_key": session_key,
        "client": "codex",
        "project": "demo",
        "title": "缓存失效排查",
        "worthy": True,
        "category": "project",
        "skip_reason": "",
        "facts": ["失效键没有核对导致脏读"],
        "anomalies": [],
        "tags": ["demo"],
        "suggest_rule": False,
        "skill_route": {"hit": False, "action": "none", "target_skill": "", "reason": "单次任务"},
    }


def _mistake(key: str, grade: str) -> dict[str, Any]:
    return {
        "root_cause_key": key,
        "severity_grade": grade,
        "title": "参数校验缺失",
        "phenomenon": "入参为空时报错",
        "truth": "先校验入参再调用",
        "thinking_root_cause": "沿用了未经验证的假设",
        "caught_by": "self",
        "session_key": SESSION_KEY,
    }


def _dissent(target_id: str, *, target_type: str = "rule") -> dict[str, Any]:
    return {
        "target_type": target_type,
        "target_id": target_id,
        "counter_claim": "只读本地内存缓存不适用该失效键检查",
        "condition_scope": "project=demo",
        "evidence_pointer": SESSION_KEY,
        "session_key": SESSION_KEY,
    }


def _review(*, rule_evaluations=(), mistakes=(), dissents=(), session_key: str = SESSION_KEY) -> dict[str, Any]:
    return {
        "findings": [_finding(session_key)],
        "mistakes": list(mistakes),
        "dissents": list(dissents),
        "rule_evaluations": list(rule_evaluations),
        "repeated_workflows": [],
    }


def _planned_rule(session_key: str = SESSION_KEY) -> dict[str, Any]:
    """A rule registration: a sensitive write, so the batch waits for a human before P04."""
    return {
        "target_kind": "flywheel_rule",
        "relative_path": None,
        "action": "register_rule",
        "summary": "调用外部接口前先校验入参",
        "source_session_keys": [session_key],
        "rule_payload": {
            "title": "调用外部接口前先校验入参",
            "domain": "engineering",
            "projects": ["generic"],
            "triggers": ["入参", "参数校验"],
            "checklist": ["调用前校验入参非空"],
            "forbidden_routes": ["跳过校验直接调用"],
            "root_cause_key": "missing-null-guard",
        },
    }


class _FakeModel:
    """Stands in for the model gateway: P02 gets the canned review, P03 the canned plan."""

    def __init__(self, review: dict[str, Any], planned_writes: list[dict[str, Any]] | tuple = ()) -> None:
        self.review_json = json.dumps(review, ensure_ascii=False)
        self.plan_json = json.dumps({"planned_writes": list(planned_writes)}, ensure_ascii=False)
        self.prompts: list[str] = []

    def __call__(self, prompt: str, system_prompt: str) -> str:
        self.prompts.append(prompt)
        return self.review_json if prompt.startswith("You are the P02 Review Worker") else self.plan_json

    @property
    def p02_prompts(self) -> list[str]:
        return [prompt for prompt in self.prompts if prompt.startswith("You are the P02 Review Worker")]


def _rule_event_types(rt: FlywheelRuntime, rule_id: str = RULE_ID) -> list[str]:
    return [event["event_type"] for event in rt.db.list_audit_events(entity_type="rule", entity_id=rule_id, limit=20)]


def test_p02_judges_the_rules_a_session_was_shown_and_p04_settles_the_verdict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    rt = _runtime(tmp_path, api=True)
    _register_session(rt)
    _register_rule(rt, origin_session_key="codex:s-origin")
    _preflight(rt, "排查缓存异常", client="codex", session_id="s-1")
    evaluation = {"rule_id": RULE_ID, "session_key": SESSION_KEY, "verdict": "passed", "evidence": "会话先核对了失效键"}
    model = _FakeModel(
        _review(
            rule_evaluations=[evaluation],
            mistakes=[_mistake("missing-null-guard", "red_silent"), _mistake("typo-fixed-on-the-spot", "green_minor")],
            dissents=[
                _dissent(RULE_ID),
                _dissent("rule-does-not-exist"),
                _dissent("lessons/demo.md", target_type="knowledge_doc"),
            ],
        ),
        [_planned_rule()],
    )
    monkeypatch.setattr(OpenAICompatibleRunner, "_call_chat_completion", model)

    run = rt.orchestrator.start_run(trigger="test", phase="daily", session_keys=[SESSION_KEY])

    assert run.status == RunStatus.AWAITING_APPROVAL
    p02 = _node(run, "P02_REVIEW")
    assert p02["status"] == "PASS"
    assert p02["payload"]["preflight_rule_ids"] == [RULE_ID]
    assert p02["payload"]["rule_evaluations"] == [evaluation]
    assert p02["payload"]["candidate_rule_evaluation_count"] == 1
    assert "规则回溯 1 条" in p02["summary"]
    (p02_prompt,) = model.p02_prompts
    assert "PREFLIGHT RULE CHECK" in p02_prompt and RULE_ID in p02_prompt
    # Read-only until the batch is approved: no rule change, no observation, no dissent.
    rule = rt.db.get_rule(RULE_ID)
    assert (rule.status, rule.natural_pass_count) == (RuleStatus.UNVERIFIED_ACTIVE, 0)
    assert rt.db.list_mistake_observations() == []
    assert rt.db.list_dissent_records() == []

    done = rt.orchestrator.approve_and_resume(run.run_id, source="test")

    assert done.status == RunStatus.PASS, done.error
    rule = rt.db.get_rule(RULE_ID)
    assert (rule.status, rule.natural_pass_count) == (RuleStatus.VERIFIED_ACTIVE, 1)
    assert rule.revalidation_history[-1]["event"] == "p02_review_pass"
    p04 = _node(done, "P04_WRITE_VERIFY")
    assert p04["payload"]["rule_evaluation_effects"] == [
        {
            "rule_id": RULE_ID,
            "action": "promoted",
            "from": "unverified_active",
            "to": "verified_active",
            "session_key": SESSION_KEY,
        }
    ]
    assert _rule_event_types(rt) == ["rule_p02_review_pass"]
    # A one-off minor slip corrected on the spot never enters the pool; a dissent about a rule
    # that does not exist is reported, never stored as an orphan row.
    assert [obs["root_cause_key"] for obs in rt.db.list_mistake_observations()] == ["missing-null-guard"]
    assert p04["payload"]["green_minor_skipped"] == 1
    assert p04["payload"]["orphan_dissent_targets"] == ["rule-does-not-exist"]
    assert p04["payload"]["persisted_dissent_count"] == 2
    assert sorted(record["target_id"] for record in rt.db.list_dissent_records()) == sorted([RULE_ID, "lessons/demo.md"])
    assert "review_green_minor_skipped" in _run_event_types(rt, done.run_id)
    assert "dissent_target_missing" in _run_event_types(rt, done.run_id)


def test_a_violated_rule_is_downgraded_to_needs_revision(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    rt = _runtime(tmp_path, api=True)
    _register_session(rt)
    _register_rule(rt)
    _preflight(rt, "排查缓存异常", client="codex", session_id="s-1")
    model = _FakeModel(
        _review(
            rule_evaluations=[
                {"rule_id": RULE_ID, "session_key": SESSION_KEY, "verdict": "violated", "evidence": "会话跳过了失效键核对"}
            ]
        )
    )
    monkeypatch.setattr(OpenAICompatibleRunner, "_call_chat_completion", model)

    run = rt.orchestrator.start_run(
        trigger="test", phase="daily", session_keys=[SESSION_KEY], auto_approve_override=True
    )

    assert run.status == RunStatus.PASS, run.error
    rule = rt.db.get_rule(RULE_ID)
    assert (rule.status, rule.recurrence_count, rule.natural_pass_count) == (RuleStatus.NEEDS_REVISION, 1, 0)
    last = rule.revalidation_history[-1]
    assert (last["event"], last["session_key"]) == ("signal_recurrence", SESSION_KEY)
    assert last["reason"] == "p02_review_violation: 会话跳过了失效键核对"
    p04 = _node(run, "P04_WRITE_VERIFY")
    assert p04["payload"]["rule_evaluation_effects"] == [
        {
            "rule_id": RULE_ID,
            "action": "downgraded_on_violation",
            "from": "unverified_active",
            "to": "needs_revision",
            "session_key": SESSION_KEY,
        }
    ]
    assert _rule_event_types(rt) == ["rule_p02_review_violation"]


def _settle(
    rt: FlywheelRuntime,
    evaluations: list[dict[str, Any]],
    *,
    run_id: str = "run-unit",
    offered: tuple[str, ...] = (RULE_ID,),
    offered_sessions: dict[str, list[str]] | None = None,
    legacy_without_sessions: bool = False,
    admitted: tuple[str, ...] = (SESSION_KEY, "codex:s-2"),
    taken_out: tuple[str, ...] = (),
) -> list[dict[str, Any]]:
    """Settle candidate verdicts against a batch that admitted ``admitted``."""
    run = WorkflowRunRecord(run_id=run_id, admitted_sessions=list(admitted))
    payload: dict[str, Any] = {
        "preflight_rule_ids": list(offered),
        "rule_evaluations": list(evaluations),
    }
    if not legacy_without_sessions:
        from ai_flywheel.core.activation import rule_content_version

        sess_map = (
            offered_sessions
            if offered_sessions is not None
            else {rid: list(admitted) for rid in offered}
        )
        payload["preflight_rule_sessions"] = sess_map
        versions: dict[str, dict[str, str]] = {}
        for rid, sks in sess_map.items():
            rule_obj = rt.db.get_rule(rid)
            if rule_obj is not None:
                ver = rule_content_version(rule_obj)
                versions[rid] = {sk: ver for sk in sks}
        payload["preflight_rule_versions"] = versions
    return rt.orchestrator._settle_rule_evaluations(run, payload, set(taken_out))


def _passed(session_key: str, evidence: str = "核对了失效键") -> dict[str, Any]:
    return {"rule_id": RULE_ID, "session_key": session_key, "verdict": "passed", "evidence": evidence}


def test_only_a_verdict_that_counts_changes_a_rule(tmp_path: Path):
    rt = _runtime(tmp_path, api=True)
    _register_rule(rt, origin_session_key="codex:s-origin")

    for evaluations in (
        [{**_passed(SESSION_KEY), "rule_id": "rule-not-offered"}],  # P02 was never asked about it
        [_passed("codex:not-admitted")],  # not a session of this batch
        [_passed(SESSION_KEY, "")],  # a pass without evidence
        [{**_passed(SESSION_KEY), "verdict": "not_applicable"}],
        [_passed("codex:s-origin")],  # the rule's own origin session cannot promote it
        ["not an object", 42, None],
    ):
        assert _settle(rt, evaluations) == []
        rule = rt.db.get_rule(RULE_ID)
        assert (rule.status, rule.natural_pass_count) == (RuleStatus.UNVERIFIED_ACTIVE, 0)
    assert _settle(rt, [_passed(SESSION_KEY)], taken_out=[SESSION_KEY]) == []
    assert _rule_event_types(rt) == []

    # One violation in the batch wins over any pass in it.
    effects = _settle(rt, [_passed(SESSION_KEY), {**_passed(SESSION_KEY), "verdict": "violated", "evidence": "跳过了"}])
    assert effects == [
        {
            "rule_id": RULE_ID,
            "action": "downgraded_on_violation",
            "from": "unverified_active",
            "to": "needs_revision",
            "session_key": SESSION_KEY,
        }
    ]
    rule = rt.db.get_rule(RULE_ID)
    assert (rule.status, rule.recurrence_count, rule.natural_pass_count) == (RuleStatus.NEEDS_REVISION, 1, 0)


def test_a_pass_advances_a_rule_once_per_batch(tmp_path: Path):
    rt = _runtime(tmp_path, api=True)
    _register_rule(rt)

    first = _settle(rt, [_passed(SESSION_KEY), _passed("codex:s-2")], run_id="run-1")
    assert first == [
        {
            "rule_id": RULE_ID,
            "action": "promoted",
            "from": "unverified_active",
            "to": "verified_active",
            "session_key": SESSION_KEY,
        }
    ]
    assert (rt.db.get_rule(RULE_ID).status, rt.db.get_rule(RULE_ID).natural_pass_count) == (RuleStatus.VERIFIED_ACTIVE, 1)

    # Replaying the exact same run_id is idempotent and does not increment again.
    replay = _settle(rt, [_passed(SESSION_KEY)], run_id="run-1")
    assert replay == [{"rule_id": RULE_ID, "action": "skipped_already_settled"}]
    assert rt.db.get_rule(RULE_ID).natural_pass_count == 1

    second = _settle(rt, [_passed("codex:s-2")], run_id="run-2")
    assert second == [
        {
            "rule_id": RULE_ID,
            "action": "confirmed",
            "from": "verified_active",
            "to": "verified_active",
            "session_key": "codex:s-2",
        }
    ]
    assert rt.db.get_rule(RULE_ID).natural_pass_count == 2

    # A rule that left the active set while the batch waited for approval is reported and left alone.
    rt.activation.transition_rule_status(RULE_ID, RuleStatus.DORMANT)
    assert _settle(rt, [_passed(SESSION_KEY)], run_id="run-3") == [{"rule_id": RULE_ID, "action": "skipped_inactive", "status": "dormant"}]
    assert rt.db.get_rule(RULE_ID).natural_pass_count == 2
    assert _settle(rt, [{**_passed(SESSION_KEY), "rule_id": "rule-gone"}], run_id="run-4", offered=("rule-gone",)) == [
        {"rule_id": "rule-gone", "action": "skipped_missing"}
    ]


def test_a_runner_written_before_the_rule_check_is_called_as_it_was(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    rt = _runtime(tmp_path, api=True)
    _register_session(rt)
    _register_rule(rt)
    _preflight(rt, "排查缓存异常", client="codex", session_id="s-1")
    calls: list[dict[str, Any]] = []

    class _OldRunner:
        """A stub from before the rule check existed: it takes neither the rules nor ``**kwargs``."""

        def review_sessions(self, sessions, open_retros, *, existing_skills=None, phase="daily"):
            calls.append({"sessions": [session.session_key for session, _ in sessions], "phase": phase})
            return {"findings": [_finding(SESSION_KEY)], "mistakes": [], "dissents": [], "repeated_workflows": []}

        def plan_writes_detailed(self, *args: Any, **kwargs: Any) -> PlanOutcome:
            return PlanOutcome([], PlanDiagnostics(source=REVIEW_SOURCE_HEURISTIC))

    monkeypatch.setattr(orchestrator_mod, "build_runner", lambda cfg, fs_store: _OldRunner())

    run = rt.orchestrator.start_run(
        trigger="test", phase="daily", session_keys=[SESSION_KEY], auto_approve_override=True
    )

    assert run.status == RunStatus.PASS, run.error
    assert calls == [{"sessions": [SESSION_KEY], "phase": "daily"}]
    p02 = _node(run, "P02_REVIEW")
    assert p02["payload"]["preflight_rule_ids"] == [RULE_ID]
    assert p02["payload"]["rule_evaluations"] == []
    rule = rt.db.get_rule(RULE_ID)
    assert (rule.status, rule.natural_pass_count) == (RuleStatus.UNVERIFIED_ACTIVE, 0)


def test_a_keyword_is_offered_only_to_a_callable_that_takes_it():
    def plain(a, b):
        return None

    def named(a, *, preflight_rules=None):
        return None

    def kwargs_only(a, **kwargs):
        return None

    assert _accepts_keyword_argument(plain, "preflight_rules") is False
    assert _accepts_keyword_argument(named, "preflight_rules") is True
    assert _accepts_keyword_argument(kwargs_only, "preflight_rules") is True
    assert _accepts_keyword_argument(42, "preflight_rules") is False


def test_the_rule_check_block_exists_only_when_rules_were_offered():
    record = SessionRecord(session_key=SESSION_KEY, client="codex", session_id="s-1", title="缓存失效排查", project="demo")
    sessions = [(record, "用户：缓存失效了。助手：先核对失效键。")]
    offered = [
        {
            "rule_id": RULE_ID,
            "title": "缓存失效键必须核对",
            "checklist": ["核对失效键"],
            "forbidden_routes": ["跳过失效键核对"],
            "session_keys": [SESSION_KEY],
        }
    ]

    without = _build_p02_prompt(sessions, [], None, "daily")
    empty = _build_p02_prompt(sessions, [], None, "daily", preflight_rules=[])
    assert without == empty
    assert "PREFLIGHT RULE CHECK" not in without
    assert "rule_evaluations" not in without
    assert "preflight_rules" not in without
    # Whatever else changed, a one-off slip corrected on the spot is never a mistake observation.
    assert "do NOT emit 'green_minor'" in without

    with_rules = _build_p02_prompt(sessions, [], None, "daily", preflight_rules=offered)
    assert "PREFLIGHT RULE CHECK" in with_rules
    assert "Never invent a rule_id that is not listed" in with_rules
    contract = with_rules.split("Return STRICT JSON ONLY:\n", 1)[1].split("\n\n", 1)[0]
    assert (
        '"rule_evaluations":[{"rule_id":"...","session_key":"...","verdict":"passed|violated|not_applicable",'
        '"evidence":"..."}]'
    ) in contract
    payload = json.loads(with_rules.rsplit("\n\n", 1)[1])
    assert payload["preflight_rules"] == offered
    # An entry without a rule id is dropped: there would be no id to hand back.
    assert json.loads(_build_p02_prompt(sessions, [], None, "daily", preflight_rules=[{"title": "无编号"}]).rsplit("\n\n", 1)[1]) == json.loads(without.rsplit("\n\n", 1)[1])


def test_rule_evaluations_are_normalized_into_the_one_shape_p04_settles():
    raw = [
        {"rule_id": RULE_ID, "session_key": SESSION_KEY, "verdict": " PASSED ", "evidence": " 核对了失效键 "},
        {"rule_id": RULE_ID, "session_key": SESSION_KEY, "verdict": "violated", "evidence": "同一对规则的第二条"},
        {"rule_id": RULE_ID, "session_key": "codex:s-2", "verdict": "unknown", "evidence": "x"},
        {"rule_id": "", "session_key": "codex:s-2", "verdict": "passed", "evidence": "x"},
        {"rule_id": RULE_ID, "session_key": "", "verdict": "passed", "evidence": "x"},
        "not an object",
        None,
        42,
        {
            "rule_id": RULE_ID,
            "session_key": "codex:s-2",
            "verdict": "not_applicable",
            "evidence": "<private>内部备注</private>数据库密码：Hk9-Qp31x",
        },
    ]

    normalized = normalize_rule_evaluations(raw)

    assert [(e["rule_id"], e["session_key"], e["verdict"]) for e in normalized] == [
        (RULE_ID, SESSION_KEY, "passed"),
        (RULE_ID, "codex:s-2", "not_applicable"),
    ]
    assert normalized[0]["evidence"] == "核对了失效键"
    assert "Hk9-Qp31x" not in normalized[1]["evidence"] and "内部备注" not in normalized[1]["evidence"]
    assert normalize_rule_evaluations(normalized) == normalized
    for unusable in (None, {}, "rule_evaluations", 7, []):
        assert normalize_rule_evaluations(unusable) == []


def test_the_local_reviewer_accepts_the_rule_check_and_reports_no_verdict():
    record = SessionRecord(session_key=SESSION_KEY, client="codex", session_id="s-1", title="缓存失效排查", project="demo")

    result = DryRunHeuristicRunner().review_sessions(
        [(record, "用户：缓存失效了。助手：先核对失效键。")],
        [],
        preflight_rules=[{"rule_id": RULE_ID, "title": "t", "checklist": [], "forbidden_routes": [], "session_keys": [SESSION_KEY]}],
    )

    assert result["rule_evaluations"] == []
    assert result["review_source"] == REVIEW_SOURCE_HEURISTIC


def test_only_the_active_rules_the_reviewed_sessions_were_shown_are_offered(tmp_path: Path):
    rt = _runtime(tmp_path, api=True)
    _register_session(rt, "s-1")
    _register_session(rt, "s-2")
    _register_session(rt, "s-3")
    _register_rule(rt, rule_id="rule-active")
    _register_rule(rt, rule_id="rule-retired", triggers=("连接池",))
    _preflight(rt, "排查缓存和连接池", client="codex", session_id="s-1")
    _preflight(rt, "排查缓存", client="codex", session_id="s-2")
    rt.activation.transition_rule_status("rule-retired", RuleStatus.RETIRED)
    admitted = [(rt.db.get_session(f"codex:s-{n}"), "对话") for n in (1, 2, 3)]

    offered = rt.orchestrator._preflight_rules_for_review(admitted)

    assert offered == [
        {
            "rule_id": "rule-active",
            "title": "缓存失效键必须核对",
            "checklist": ["核对失效键"],
            "forbidden_routes": ["跳过失效键核对"],
            "session_keys": [SESSION_KEY, "codex:s-2"],
        }
    ]
    # A session without a receipt contributes nothing.
    assert rt.orchestrator._preflight_rules_for_review(admitted[2:]) == []
    assert P02_MAX_SESSIONS >= 3


# ---------------------------------------------------------------- 5. dissent target check and dedupe


def test_an_open_dissent_is_recorded_once_however_it_is_repeated(tmp_path: Path):
    rt = _runtime(tmp_path)
    claim = "只读本地内存缓存不适用该失效键检查"

    first = rt.db.add_dissent_record(
        target_type="rule",
        target_id=RULE_ID,
        counter_claim=claim,
        condition_scope="project=demo",
        evidence_pointer=SESSION_KEY,
        session_key=SESSION_KEY,
    )
    again = rt.db.add_dissent_record(target_type="rule", target_id=RULE_ID, counter_claim=claim)
    assert again["dissent_id"] == first["dissent_id"]
    assert (again["counter_claim"], again["condition_scope"], again["evidence_pointer"]) == (claim, "project=demo", SESSION_KEY)

    # Whitespace, case and trailing punctuation are not a new claim; the stored claim is never rewritten.
    spaced = rt.db.add_dissent_record(
        target_type="rule", target_id=RULE_ID, counter_claim=" 只读本地内存缓存 不适用该失效键检查！", evidence_pointer="codex:s-2"
    )
    assert spaced["dissent_id"] == first["dissent_id"]
    assert spaced["counter_claim"] == claim
    assert spaced["evidence_pointer"] == "codex:s-2"
    assert len(rt.db.list_dissent_records()) == 1

    # Distinct wording (polarity / numbers / conditions) must NEVER be fuzzy-merged.
    other_claim = rt.db.add_dissent_record(target_type="rule", target_id=RULE_ID, counter_claim="写入订单前必须核对库存")
    other_target = rt.db.add_dissent_record(target_type="rule", target_id="rule-other", counter_claim=claim)
    other_kind = rt.db.add_dissent_record(target_type="knowledge_doc", target_id="lessons/demo.md", counter_claim=claim)
    assert len({other_claim["dissent_id"], other_target["dissent_id"], other_kind["dissent_id"], first["dissent_id"]}) == 4
    assert len(rt.db.list_dissent_records()) == 4

    # Once the record is closed, the same claim may be raised again as a new dissent.
    rt.db.update_dissent_status(first["dissent_id"], "dismissed")
    reopened = rt.db.add_dissent_record(target_type="rule", target_id=RULE_ID, counter_claim=claim)
    assert reopened["dissent_id"] != first["dissent_id"]
    assert len(rt.db.list_dissent_records()) == 5


def test_opposite_polarity_condition_and_number_dissents_never_merge(tmp_path: Path):
    rt = _runtime(tmp_path)

    pos = rt.db.add_dissent_record(target_id=RULE_ID, counter_claim="Cache invalidation is required for this service.")
    neg = rt.db.add_dissent_record(target_id=RULE_ID, counter_claim="Cache invalidation is NOT required for this service.")
    num1 = rt.db.add_dissent_record(target_id=RULE_ID, counter_claim="Retry cap must stay at 2 for demo service")
    num2 = rt.db.add_dissent_record(target_id=RULE_ID, counter_claim="Retry cap must stay at 5 for demo service")
    cond = rt.db.add_dissent_record(target_id=RULE_ID, counter_claim="Cache invalidation is required only in staging.")

    ids = {pos["dissent_id"], neg["dissent_id"], num1["dissent_id"], num2["dissent_id"], cond["dissent_id"]}
    assert len(ids) == 5
    assert len(rt.db.list_dissent_records()) == 5


def test_the_repository_stores_what_it_is_given_and_the_pipeline_checks_the_target(tmp_path: Path):
    """The repository method does not read the rules table; P04 is where an invented rule id is refused."""
    rt = _runtime(tmp_path)

    stored = rt.db.add_dissent_record(target_type="rule", target_id="rule-does-not-exist", counter_claim="反例")

    assert stored["target_id"] == "rule-does-not-exist"
    assert len(rt.db.list_dissent_records()) == 1


# ---------------------------------------------------------------- 6. workspace → project mapping, delegated dispatch triage

MAPPING = [
    {"project": "alpha-app", "patterns": ["demo-service", "alpha-sdk"]},
    {"project": "beta-app", "patterns": ["demo-service-legacy"]},
]


def test_a_workspace_is_mapped_to_its_project_by_the_configured_rules():
    assert resolve_workspace_project("D:\\work\\demo-service\\api", MAPPING) == "alpha-app"
    assert resolve_workspace_project("D:/WORK/DEMO-SERVICE/api", MAPPING) == "alpha-app"
    assert resolve_workspace_project("D:\\work\\alpha-sdk", MAPPING) == "alpha-app"
    assert resolve_workspace_project("D:\\work\\demo-service-v2\\api", MAPPING) == "alpha-app"  # a substring is enough
    # The first rule that matches wins: the order of the rules is the precedence.
    ordered = [{"project": "first-app", "patterns": ["shared"]}, {"project": "second-app", "patterns": ["shared", "demo-service"]}]
    assert resolve_workspace_project("D:\\work\\demo-service\\shared", ordered) == "first-app"
    # Nothing matches, nothing configured, nothing to read: the caller keeps what it had.
    assert resolve_workspace_project("D:\\work\\other-repo", MAPPING) == ""
    assert resolve_workspace_project("", MAPPING) == ""
    assert resolve_workspace_project("D:\\work\\demo-service", []) == ""
    assert resolve_workspace_project("D:\\work\\demo-service", None) == ""
    broken = [
        {"patterns": ["demo-service"]},
        "not-a-rule",
        {"project": "  ", "patterns": ["demo-service"]},
        {"project": "gamma-app", "patterns": "demo-service"},
        {"project": "delta-app", "patterns": ["", None, "  "]},
    ]
    assert resolve_workspace_project("D:\\work\\demo-service", broken) == ""


def _write_config(tmp_path: Path, override: Path, mappings: str | None) -> Path:
    if mappings is not None:
        override.mkdir(parents=True, exist_ok=True)
        (override / "project_mappings.yaml").write_text(mappings, encoding="utf-8")
    config = tmp_path / "flywheel.yaml"
    config.write_text(
        yaml.safe_dump(
            {
                "profile": {"override_dir": str(override)},
                "sessions": {
                    "triage": {
                        "workspace_project_rules": [{"project": "configured-app", "patterns": ["configured"]}],
                        "exclude_content_prefixes": ["[configured-dispatch]"],
                    }
                },
            },
            allow_unicode=True,
        ),
        encoding="utf-8",
    )
    return config


def test_private_project_mappings_are_loaded_from_the_external_override_dir(tmp_path: Path):
    override = tmp_path / "override"
    config = _write_config(
        tmp_path,
        override,
        yaml.safe_dump(
            {
                "workspace_project_rules": [{"project": "alpha-app", "patterns": ["demo-service"]}, "not-a-rule"],
                "exclude_content_prefixes": ["[oil-delegate runtime context]", "[configured-dispatch]", "  "],
                "something_else": {"ignored": True},
            },
            allow_unicode=True,
        ),
    )

    cfg = load_config(config)

    # The configured rules come first, the external ones after; a non-mapping entry is dropped.
    assert cfg.sessions.triage.workspace_project_rules == [
        {"project": "configured-app", "patterns": ["configured"]},
        {"project": "alpha-app", "patterns": ["demo-service"]},
    ]
    assert cfg.sessions.triage.exclude_content_prefixes == ["[configured-dispatch]", "[oil-delegate runtime context]"]
    assert cfg.override_profile_path == override
    # Nothing of the private mapping is written back into the repository's own configuration file.
    assert "alpha-app" not in config.read_text(encoding="utf-8")


def test_a_missing_or_broken_mapping_file_changes_nothing(tmp_path: Path):
    override = tmp_path / "override"
    override.mkdir()
    config = _write_config(tmp_path, override, None)
    configured = [{"project": "configured-app", "patterns": ["configured"]}]

    for content in (None, "workspace_project_rules: [unclosed", "- just\n- a list\n", ""):
        if content is not None:
            (override / "project_mappings.yaml").write_text(content, encoding="utf-8")
        cfg = load_config(config)
        assert cfg.sessions.triage.workspace_project_rules == configured, content
        assert cfg.sessions.triage.exclude_content_prefixes == ["[configured-dispatch]"], content

    plain = tmp_path / "plain.yaml"
    plain.write_text(yaml.safe_dump({"sessions": {"triage": {"exclude_content_prefixes": ["[x]"]}}}), encoding="utf-8")
    cfg = load_config(plain)
    assert cfg.sessions.triage.workspace_project_rules == []
    assert cfg.sessions.triage.exclude_content_prefixes == ["[x]"]


DISPATCH_PREFIX = "[oil-delegate runtime context]"
DISPATCH_TEXT = (
    f"[user] {DISPATCH_PREFIX}\nWorkspace: D:\\work\\demo-service\nMode: read\n"
    + "只读审计：逐项核对实现与规格是否一致，不要修改任何文件。\n" * 24
    + "[assistant] 已完成审计，结论如下。\n[user] 继续。\n[assistant] 好。"
)


def _triage_session(text: str, cfg: SessionTriageConfig, **session_fields: Any) -> dict[str, Any]:
    session = SessionRecord(
        session_key="claude-code:s-1",
        client="claude-code",
        session_id="s-1",
        workspace="D:\\github\\demo-service",
        **session_fields,
    )
    return triage_session(session, text, cfg)


def test_a_delegated_review_dispatch_never_enters_the_queue():
    cfg = SessionTriageConfig(exclude_content_prefixes=[DISPATCH_PREFIX])

    by_message = _triage_session(DISPATCH_TEXT, cfg)
    assert by_message["admit"] is False
    assert (by_message["tier"], by_message["reason"], by_message["reason_code"]) == (
        "skipped",
        "subagent_delegated_prefix",
        "SUBAGENT_FRAGMENT",
    )
    assert by_message["workspace"] == "D:\\github\\demo-service"

    # The title is checked as well, and a parent link does not turn a dispatch into a conversation.
    by_title = _triage_session("[user] 请开始。\n[assistant] 好的。", cfg, title=f"{DISPATCH_PREFIX} 只读审计")
    assert (by_title["admit"], by_title["reason_code"]) == (False, "SUBAGENT_FRAGMENT")
    attached = _triage_session(DISPATCH_TEXT, cfg, metadata={"parent_session_key": "claude-code:parent"})
    assert (attached["admit"], attached["reason"]) == (False, "subagent_delegated_prefix")

    # An ordinary conversation is admitted, and so is one the user submitted on purpose.
    ordinary = _triage_session("[user] 帮我排查接口超时。\n[assistant] 先看日志。\n" + "补充说明。" * 200, cfg)
    assert ordinary["admit"] is True
    explicit = _triage_session(DISPATCH_TEXT, cfg, metadata={"explicit_ingest": True})
    assert (explicit["admit"], explicit["tier"]) == (True, "explicit")

    # Without a configured prefix the same conversation is judged exactly as before.
    without = _triage_session(DISPATCH_TEXT, SessionTriageConfig())
    assert (without["admit"], without["tier"]) == (True, "project_or_knowledge")


# ---------------------------------------------------------------- 7. Wiki card adapters v2

SCHEMA = textwrap.dedent(
    """\
    ---
    title: Test Wiki Schema
    description: Minimal contract for the card adapter tests
    type: protocol
    created: 2026-01-01
    updated: 2026-01-01
    status: active
    authority: test
    load_policy: always
    core_contract:
      version: "2.1"
      core_files:
        - .wiki-schema.md
        - index-索引.md
      required_fields: [title, description, type, created, updated]
    partition_contract:
      version: "1.0"
      partitions:
        projects:
          root: wiki-知识库/projects-项目
        topics:
          root: wiki-知识库/topics-主题
        incidents:
          root: wiki-知识库/incidents-事故台账
    content_contract:
      schema_id: test-content-contract
      version: "1.4.1"
      legacy_type_aliases: {}
      scope_profiles:
        formal_active:
          partition_ids: [projects, topics]
      page_types:
        project-practice-index:
          partition: projects
          required_fields: [title, description, type, project_id, created, updated, status]
          path_pattern: "^[^/]+/实战笔记/笔记索引\\\\.md$"
          allowed_status: [active, deprecated, archived]
        project-practice-note:
          partition: projects
          required_fields: [title, description, type, project_id, record_id, event_date, load_policy, default_load, created, updated, status]
          path_pattern: "^[^/]+/实战笔记/([^/]+|(原文|提炼)/.+)\\\\.md$"
          allowed_status: [active, deprecated, archived]
        project-practice-lite:
          partition: projects
          required_fields: [title, description, type, project_id, record_id, load_policy, default_load, created, updated, status]
          path_pattern: "^[^/]+/实战笔记/[^/]+\\\\.md$"
          allowed_status: [active, deprecated, archived]
        topic:
          partition: topics
          required_fields: [title, description, type, tags, sources, confidence, created, updated, status]
          file_pattern: "^[^/]+\\\\.md$"
          allowed_status: [active]
        incident:
          partition: incidents
          required_fields: [severity]
          path_pattern: "^ai-incidents/[^/]+\\\\.md$"
          allowed_status: [active, resolved, archived]
          load_policy: on_demand
    ---

    # Test Wiki Schema
    """
)
PROJECTS = "wiki-知识库/projects-项目"
INCIDENT_ROOT = "wiki-知识库/incidents-事故台账"
LEDGER = f"{INCIDENT_ROOT}/ai-incidents"
PROJECT_DIR = "alpha-app-Alpha应用"
PROJECT_ID = "alpha-app"
INCIDENT_TITLE = "静默改错测试库配置"
INCIDENT_SUMMARY = "助手改错了测试库配置且未告知；改配置前先确认环境，改完回读。"
INCIDENT_ROUTE = {"page_type": "incident", "project": None, "reason": "一次协作事故"}
INCIDENT_SESSION = "claude-code:alpha-1"
INCIDENT_DRAFT = textwrap.dedent(
    """\
    ---
    severity: high
    ---

    # 静默改错测试库配置

    ## 定性

    严重：助手改错了测试库配置且未告知，属静默失误。

    ## 事实核验

    - 核对：配置文件第 12 行被改成另一套库的地址。
    - 核验：变更记录里没有这次修改。

    ## 根因

    助手把两套环境的配置文件名记混了，改完也没有回读。

    ## 治本规则

    改任何配置前先确认目标环境，改完回读实际生效值并告知。

    ## 证据指针

    - 会话记录：见本次会话。
    """
)
LONG_FACT = "这一条事实很长，" * 30 + "结尾保留。"
NOTE_DRAFT = textwrap.dedent(
    f"""\
    ---
    title: 连接池超时排查
    tags: [连接池, 超时, demo-service]
    适用触发: 接口联调出现超时
    ---

    # 连接池超时排查

    > 背景与结论：连接池上限过小导致超时；先把上限与队列长度对齐。

    ## 好流程

    1. 先核对连接池上限与队列长度。

    ```bash
    kubectl get deploy demo-service -o yaml | grep -A3 resources
    ```

    ## 错误示范

    - 直接把超时时间调大掩盖排队。

    ## 关键事项

    | 配置项 | 建议值 | 说明 |
    | --- | --- | --- |
    | max_pool_size | 50 | 压测下排队消失 |

    - {LONG_FACT}

    ## 适用前提

    - 仅适用于同步 HTTP 调用。

    ## 证据指针

    - 会话记录：见本次会话。
    """
)
LITE_DRAFT = textwrap.dedent(
    """\
    ---
    title: 只读副本延迟
    tags: [数据库]
    ---

    # 只读副本延迟

    ## 结论

    - 只读副本延迟通常在 5 秒内，报表任务要等同步完成。

    ## 适用范围

    - 仅适用于只读副本。

    ## 来源

    - 会话记录：见本次会话。
    """
)


def _wiki_runtime(tmp_path: Path, *, prefixes: tuple[str, ...] = ("wiki-知识库",)) -> FlywheelRuntime:
    """A mounted Wiki on the test contract: practice cards, a lite card and an incident ledger."""
    wiki = tmp_path / "wiki"
    (wiki / PROJECTS).mkdir(parents=True)
    (wiki / "wiki-知识库" / "topics-主题").mkdir(parents=True)
    (wiki / INCIDENT_ROOT).mkdir(parents=True)
    (wiki / ".wiki-schema.md").write_text(SCHEMA, encoding="utf-8")
    practice = wiki / PROJECTS / PROJECT_DIR / "实战笔记"
    practice.mkdir(parents=True)
    (practice / "笔记索引.md").write_text(
        "---\n"
        + yaml.safe_dump(
            {
                "title": f"{PROJECT_ID} 索引",
                "description": f"{PROJECT_ID} 实战经验卡索引",
                "type": "project-practice-index",
                "project_id": PROJECT_ID,
                "created": "2026-11-23",
                "updated": "2026-11-23",
                "status": "active",
            },
            allow_unicode=True,
            sort_keys=False,
        )
        + f"---\n\n# {PROJECT_ID} 索引\n",
        encoding="utf-8",
    )
    cfg = FlywheelConfig(base_dir=tmp_path)
    cfg.knowledge_sink.type = "local_markdown_wiki"
    cfg.knowledge_sink.root = str(wiki)
    cfg.knowledge_sink.allowed_write_prefixes = list(prefixes)
    cfg.knowledge_sink.wiki_gate_require_scripts = False
    return FlywheelRuntime(cfg)


def _page_parts(page: str) -> tuple[dict[str, Any], str]:
    """``(frontmatter, body)`` of a page; the blank line that separates them is not part of the body."""
    fm_text, body = split_frontmatter(page)
    return yaml.safe_load(fm_text) or {}, body.lstrip("\n")


def _h2(body: str) -> list[str]:
    return [line[3:].strip() for line in body.splitlines() if line.startswith("## ")]


def _card(
    rt: FlywheelRuntime,
    draft: str,
    *,
    page_type: str = "project-practice-note",
    title: str = "连接池超时排查",
    summary: str = "连接池上限过小导致超时；先把上限与队列长度对齐。",
) -> tuple[str, str, dict[str, Any], str]:
    """The page a draft of ``page_type`` becomes: ``(relative path, markdown, frontmatter, body)``."""
    rel, md = rt.knowledge.wiki_gate.normalize_planned_document(
        f"{PROJECTS}/draft.md",
        title,
        summary,
        draft,
        source_sessions=[SESSION_KEY],
        wiki_route={"page_type": page_type, "project": PROJECT_ID, "reason": "跨任务可复用的做法"},
    )
    assert rel is not None and md is not None
    fm, body = _page_parts(md)
    return rel, md, fm, body


def test_a_practice_card_keeps_the_draft_whole_code_tables_and_all(tmp_path: Path):
    rt = _wiki_runtime(tmp_path)

    rel, md, fm, body = _card(rt, NOTE_DRAFT)

    assert rel.startswith(f"{PROJECTS}/{PROJECT_DIR}/实战笔记/")
    assert _h2(body) == T5_V5_SECTIONS
    assert body.startswith("# 连接池超时排查\n\n> 适用触发：接口联调出现超时\n> 一句话结论：连接池上限过小导致超时；先把上限与队列长度对齐。\n")
    # The code block and the table sit where the draft put them, line for line.
    assert "```bash\nkubectl get deploy demo-service -o yaml | grep -A3 resources\n```" in body
    for line in ("| 配置项 | 建议值 | 说明 |", "| --- | --- | --- |", "| max_pool_size | 50 | 压测下排队消失 |"):
        assert line in body
    # A long fact is kept whole: nothing is cut at a fixed width, and no fact is dropped.
    assert LONG_FACT in body
    assert len(LONG_FACT) > 180
    assert "1. 先核对连接池上限与队列长度。" in body
    assert "- 直接把超时时间调大掩盖排队。" in body
    assert "- 仅适用于同步 HTTP 调用。" in body
    assert "### 适用前提" in body and "\n## 适用前提" not in body
    assert "\n## 好流程" not in body and "### 好流程" in body
    assert f"- `ai-flywheel session: {SESSION_KEY}`" in body
    # The old v4 blockquotes and the machine filler are gone.
    assert "> 背景与结论：" not in body and "> 分流判定：" not in body
    for filler in ("本次会话未记录", "复测验证", "后续在同类真实任务中", "跳过前置核查"):
        assert filler not in body
    # The draft's own tags are the card's tags; the description is the plan's summary.
    assert fm["tags"] == ["连接池", "超时", "demo-service"]
    assert fm["description"] == "连接池上限过小导致超时；先把上限与队列长度对齐。"
    assert fm["type"] == "project-practice-note"
    assert "\r" not in md and md.endswith("\n")
    assert rt.knowledge.wiki_gate.validate_document(rel, md).ok


def test_a_practice_card_never_invents_what_the_draft_did_not_say(tmp_path: Path):
    rt = _wiki_runtime(tmp_path)
    draft = NOTE_DRAFT.replace("适用触发: 接口联调出现超时\n", "").replace("## 错误示范\n\n- 直接把超时时间调大掩盖排队。\n\n", "")

    _rel, _md, fm, body = _card(rt, draft, summary="沉淀来自 codex:s-1 的协作经验卡")

    # No trigger stated, none written; no red line recorded, one word says so.
    assert "适用触发" not in body
    assert body.splitlines()[2] == "> 一句话结论：连接池上限过小导致超时；先把上限与队列长度对齐。"
    assert "## 避坑红线\n\n- 无\n" in body
    # A generic stub summary never reaches the card: the draft's own conclusion is used.
    assert fm["description"] == "连接池上限过小导致超时；先把上限与队列长度对齐。"
    # An older draft's routing verdict stays as plain text, not as a v4 blockquote.
    with_verdict = _card(rt, draft + "\n> 分流判定：沉淀为经验卡\n", summary="")[3]
    assert "分流判定：沉淀为经验卡" in with_verdict
    assert "> 分流判定：" not in with_verdict
    # A draft with no tags at all is tagged with the project, the one word that means something.
    assert _card(rt, NOTE_DRAFT.replace("tags: [连接池, 超时, demo-service]", ""))[2]["tags"] == [PROJECT_ID]


def test_the_lite_card_is_a_three_line_point_within_twenty_lines(tmp_path: Path):
    rt = _wiki_runtime(tmp_path)

    rel, md, fm, body = _card(rt, LITE_DRAFT, page_type="project-practice-lite", title="只读副本延迟", summary="报表任务要等只读副本同步完成。")

    assert _h2(body) == T5B_SECTIONS
    assert body.splitlines()[0] == "# 只读副本延迟"
    assert body.splitlines()[2] == "## 结论"
    assert "- 只读副本延迟通常在 5 秒内，报表任务要等同步完成。" in body
    assert "- 仅适用于只读副本。" in body
    assert f"- `ai-flywheel session: {SESSION_KEY}`" in body
    assert "> 背景与结论：" not in body and "分流判定" not in body and "适用触发" not in body
    assert len(body.splitlines()) <= 20
    assert fm["type"] == "project-practice-lite"
    assert fm["tags"] == ["数据库"]
    assert rt.knowledge.wiki_gate.validate_document(rel, md).ok
    assert set(_CARD_BODY_MAPPERS) == {"project-practice-note", "project-practice-lite"}
    # A draft that says nothing usable still yields a card: the summary is the conclusion.
    bare = _card(rt, "# 只读副本延迟\n", page_type="project-practice-lite", title="只读副本延迟", summary="报表任务要等只读副本同步完成。")[3]
    assert "## 结论\n\n- 报表任务要等只读副本同步完成。" in bare
    assert "## 适用范围\n\n- 无" in bare


def test_both_card_types_are_offered_and_routed_by_declaration(tmp_path: Path):
    rt = _wiki_runtime(tmp_path)
    gate = rt.knowledge.wiki_gate
    candidates = gate.routing_candidates()

    assert candidates.page_types[:2] == ["project-practice-note", "project-practice-lite"]
    assert candidates.routable and candidates.incident_offered
    for page_type in ("project-practice-note", "project-practice-lite"):
        decision = gate.evaluate_route(
            relative_path=f"{PROJECTS}/draft.md",
            title="连接池超时排查",
            summary="连接池上限过小导致超时。",
            content=NOTE_DRAFT if page_type == "project-practice-note" else LITE_DRAFT,
            wiki_route={"page_type": page_type, "project": PROJECT_ID, "reason": "跨任务可复用的做法"},
            source_sessions=[SESSION_KEY],
        )
        assert (decision.routed, decision.source, decision.page_type, decision.project["project_id"]) == (
            True,
            "declared",
            page_type,
            PROJECT_ID,
        ), decision.detail
    # Without a declaration the evidence fallback picks the first offered card type.
    fallback = gate.evaluate_route(
        relative_path=f"{PROJECTS}/draft.md",
        title="连接池超时排查",
        summary="连接池上限过小导致超时。",
        content=NOTE_DRAFT,
        source_workspaces=[f"D:\\work\\{PROJECT_ID}"],
        source_sessions=[SESSION_KEY],
    )
    assert (fallback.routed, fallback.source, fallback.page_type) == (True, "evidence", "project-practice-note")


def test_the_plan_prompt_raises_the_bar_for_a_card_of_its_own(tmp_path: Path):
    rt = _wiki_runtime(tmp_path)
    candidates = rt.knowledge.wiki_gate.routing_candidates()

    prompt = _build_p03_prompt({"findings": []}, [], None, 8, "lessons", "daily", routing_candidates=candidates)

    for needle in (
        "CARD THRESHOLD",
        "MUST NOT become a card of its own",
        '"project-practice-lite" (a lite card, within 20 lines)',
        'Use "project-practice-note" only for a deep practice that will be reused across tasks',
        "within 80 lines",
        "puts the next free number in front of a name that carries none",
    ):
        assert needle in prompt, needle
    # A Wiki with nothing routable keeps the prompt it had.
    assert "CARD THRESHOLD" not in _build_p03_prompt({"findings": []}, [], None, 8, "lessons", "daily")


def _practice_frontmatter(page_type: str) -> dict[str, Any]:
    return {
        "title": "连接池超时排查",
        "description": "连接池上限过小导致超时。",
        "type": page_type,
        "project_id": PROJECT_ID,
        "record_id": "2026-11-25-pool-timeout",
        "event_date": "2026-11-25",
        "load_policy": "on_demand",
        "default_load": False,
        "created": "2026-11-25",
        "updated": "2026-11-25",
        "status": "active",
    }


def _check(rt: FlywheelRuntime, page_type: str, body: str):
    content = "---\n" + yaml.safe_dump(_practice_frontmatter(page_type), allow_unicode=True, sort_keys=False) + "---\n\n" + body
    return rt.knowledge.wiki_gate.validate_document(f"{PROJECTS}/{PROJECT_DIR}/实战笔记/2026-11-25-card.md", content)


def _errors(result) -> list[str]:
    return [issue["code"] for issue in result.issues if issue["severity"] == "error"]


def test_the_contract_check_accepts_both_card_shapes_and_refuses_a_mix(tmp_path: Path):
    rt = _wiki_runtime(tmp_path)
    v4 = (
        "# 连接池超时排查\n\n> 背景与结论：连接池上限过小导致超时。\n\n"
        "## 好流程\n- 核对上限。\n\n## 错误示范\n- 无\n\n## 关键事项\n- 上限 50。\n\n"
        "## 遗留与待办\n- 无\n\n## 证据指针\n- 会话记录。\n\n> 分流判定：沉淀为经验卡\n"
    )
    v5 = (
        "# 连接池超时排查\n\n> 适用触发：接口联调出现超时\n> 一句话结论：连接池上限过小导致超时。\n\n"
        "## 可执行做法\n- 核对上限。\n\n## 避坑红线\n- 无\n\n## 关键事实与边界\n- 上限 50。\n\n## 证据指针\n- 会话记录。\n"
    )
    assert T5_SECTIONS == ["好流程", "错误示范", "关键事项", "遗留与待办", "证据指针"]
    assert T5_V5_SECTIONS == ["可执行做法", "避坑红线", "关键事实与边界", "证据指针"]
    assert T5B_SECTIONS == ["结论", "适用范围", "来源"]

    assert _check(rt, "project-practice-note", v4).ok
    assert _check(rt, "project-practice-note", v5).ok
    # v5 keeps its shape: no v4 blockquote on either end.
    assert _errors(_check(rt, "project-practice-note", v5.replace("> 一句话结论：连接池上限过小导致超时。\n", "> 一句话结论：连接池上限过小导致超时。\n> 背景与结论：连接池上限过小导致超时。\n"))) == ["T5_V5_BACKGROUND_PRESENT"]
    # The v4 blockquote in place of the v5 summary is both a missing head and a v4 line.
    assert _errors(_check(rt, "project-practice-note", v5.replace("> 适用触发：接口联调出现超时\n", "> 背景与结论：连接池上限过小导致超时。\n"))) == ["T5_V5_HEAD_MISSING", "T5_V5_BACKGROUND_PRESENT"]
    assert _errors(_check(rt, "project-practice-note", v5 + "\n> 分流判定：沉淀为经验卡\n")) == ["T5_V5_TAIL_PRESENT"]
    assert _errors(_check(rt, "project-practice-note", v5.replace("> 适用触发：接口联调出现超时\n> 一句话结论：连接池上限过小导致超时。\n\n", ""))) == ["T5_V5_HEAD_MISSING"]
    # v5 requires non-empty '> 一句话结论：' in the leading blockquote block right after H1.
    assert _errors(_check(rt, "project-practice-note", v5.replace("> 一句话结论：连接池上限过小导致超时。\n", ""))) == ["T5_V5_HEAD_MISSING"]
    assert _errors(_check(rt, "project-practice-note", v5.replace("> 一句话结论：连接池上限过小导致超时。\n", "> 一句话结论：\n"))) == ["T5_V5_HEAD_MISSING"]
    assert _errors(_check(rt, "project-practice-note", v5.replace("> 一句话结论：连接池上限过小导致超时。\n", "普通段落。\n\n> 一句话结论：连接池上限过小导致超时。\n"))) == ["T5_V5_HEAD_MISSING"]
    assert _errors(_check(rt, "project-practice-note", v5.replace("> 一句话结论：连接池上限过小导致超时。\n", "```text\nsample\n```\n> 一句话结论：连接池上限过小导致超时。\n"))) == ["T5_V5_HEAD_MISSING"]
    assert _errors(_check(rt, "project-practice-note", v5.replace("> 适用触发：接口联调出现超时\n> 一句话结论：连接池上限过小导致超时。\n", "> 一句话结论：连接池上限过小导致超时。\n> 适用触发：\n"))) == ["T5_V5_HEAD_MISSING"]
    assert _check(rt, "project-practice-note", v5.replace("> 适用触发：接口联调出现超时\n", "")).ok
    # v4 keeps its shape too, and a card that is neither is refused by name.
    assert _errors(_check(rt, "project-practice-note", v4.replace("> 背景与结论：连接池上限过小导致超时。\n\n", ""))) == ["T5_HEAD_MISSING"]
    assert _errors(_check(rt, "project-practice-note", v4.replace("\n> 分流判定：沉淀为经验卡\n", ""))) == ["T5_TAIL_MISSING"]
    assert _errors(_check(rt, "project-practice-note", v5.replace("## 避坑红线", "## 错误示范"))) == ["T5_SECTIONS"]
    # The line budgets are hard limits: 80 for a note, 20 for a lite card.
    assert _errors(_check(rt, "project-practice-note", v5 + "- 补充。\n" * 80)) == ["BODY_TOO_LONG"]
    lite = "# 只读副本延迟\n\n## 结论\n- 延迟在 5 秒内。\n\n## 适用范围\n- 只读副本。\n\n## 来源\n- 会话记录。\n"
    assert _check(rt, "project-practice-lite", lite).ok
    assert _errors(_check(rt, "project-practice-lite", lite + "- 补充。\n" * 15)) == ["BODY_TOO_LONG"]
    assert _errors(_check(rt, "project-practice-lite", lite.replace("## 结论\n", "## 结论\n> 背景与结论：延迟在 5 秒内。\n"))) == ["T5B_BACKGROUND_PRESENT"]
    assert _errors(_check(rt, "project-practice-lite", lite.replace("## 结论", "> 背景与结论：延迟在 5 秒内。\n\n## 结论"))) == ["T5B_HEAD_MISSING", "T5B_BACKGROUND_PRESENT"]
    assert _errors(_check(rt, "project-practice-lite", lite + "\n> 分流判定：沉淀为轻记卡\n")) == ["T5B_TAIL_PRESENT"]


def _day(offset: int) -> str:
    """The Shanghai date ``offset`` days from today."""
    from ai_flywheel.core.time_utils import shanghai_today_ymd

    return (date.fromisoformat(shanghai_today_ymd()) + timedelta(days=offset)).isoformat()


def _file_name(day: str | None = None, slug: str = "demo-incident") -> str:
    return f"{day if day is not None else _day(-1)}-{slug}.md"


def _incident_route(rt: FlywheelRuntime, **overrides: Any):
    params: dict[str, Any] = {
        "relative_path": f"{LEDGER}/{_file_name()}",
        "title": INCIDENT_TITLE,
        "summary": INCIDENT_SUMMARY,
        "content": INCIDENT_DRAFT,
        "wiki_route": dict(INCIDENT_ROUTE),
        "action": "create",
        "allow_evidence_fallback": False,
        "source_sessions": [INCIDENT_SESSION],
    }
    params.update(overrides)
    return rt.knowledge.wiki_gate.evaluate_route(**params)


def test_an_unnumbered_incident_card_takes_the_next_free_ledger_number(tmp_path: Path):
    rt = _wiki_runtime(tmp_path)
    ledger = rt.knowledge.root / LEDGER
    ledger.mkdir()
    for name in ("001-2026-11-01-旧事故.md", "007-2026-11-20-另一事故.md", "notes.md", "12-两位数.md", "README.md"):
        (ledger / name).write_text("---\nstatus: active\n---\n", encoding="utf-8")

    decision = _incident_route(rt)

    assert decision.routed is True
    assert decision.resolved_path == f"{LEDGER}/008-{_file_name()}"
    normalized = rt.knowledge.wiki_gate.normalize_planned_document(
        f"{LEDGER}/{_file_name()}",
        INCIDENT_TITLE,
        INCIDENT_SUMMARY,
        INCIDENT_DRAFT,
        source_sessions=[INCIDENT_SESSION],
        route=decision,
        action="create",
    )
    assert normalized == (decision.resolved_path, decision.page)
    assert rt.knowledge.wiki_gate.validate_document(decision.resolved_path, decision.page).ok

    # A name that already carries a number is left alone.
    numbered = _incident_route(rt, relative_path=f"{LEDGER}/012-{_file_name(slug='numbered-incident')}")
    assert (numbered.routed, numbered.resolved_path) == (True, "")
    # The path a plan was approved with is the path it lands on when renumbering is off.
    kept = _incident_route(rt, allow_renumber=False)
    assert (kept.routed, kept.resolved_path) == (True, "")
    # A number the planner named is never taken over by a page that exists.
    taken = _incident_route(rt, relative_path=f"{LEDGER}/007-2026-11-20-另一事故.md")
    assert (taken.routed, taken.reason_code) == (False, "incident_target_exists")


def test_a_ledger_that_does_not_exist_yet_numbers_nothing(tmp_path: Path):
    rt = _wiki_runtime(tmp_path)
    assert not (rt.knowledge.root / LEDGER).exists()
    assert rt.knowledge.wiki_gate.list_ledger_documents(LEDGER) is None

    decision = _incident_route(rt)

    assert (decision.routed, decision.resolved_path) == (True, "")
    assert sorted(path.name for path in (rt.knowledge.root / INCIDENT_ROOT).iterdir()) == []


def test_a_session_never_gets_a_second_active_incident_card(tmp_path: Path):
    rt = _wiki_runtime(tmp_path)
    ledger = rt.knowledge.root / LEDGER
    ledger.mkdir()

    first = _incident_route(rt)
    assert first.routed is True
    card = rt.knowledge.root / first.resolved_path
    card.write_text(first.page, encoding="utf-8")

    second = _incident_route(rt, relative_path=f"{LEDGER}/{_file_name(slug='second-incident')}")
    assert second.routed is False
    assert second.reason_code == "incident_duplicate_session"
    assert second.detail == f"{UNROUTED_REASON_TEXT['incident_duplicate_session']}：{first.resolved_path}"
    assert second.resolved_path == "" and second.page == ""
    assert UNROUTED_REASON_LABEL["incident_duplicate_session"] == "同会话事故卡已存在"
    # The guard is not a renumbering side effect: it holds on the P04 re-check too.
    assert _incident_route(rt, relative_path=f"{LEDGER}/{_file_name(slug='second-incident')}", allow_renumber=False).reason_code == "incident_duplicate_session"

    # Another session is another incident; so is the same session once its card is no longer active.
    other = _incident_route(rt, relative_path=f"{LEDGER}/{_file_name(slug='other-session')}", source_sessions=["claude-code:alpha-2"])
    assert (other.routed, other.resolved_path) == (True, f"{LEDGER}/002-{_file_name(slug='other-session')}")
    (rt.knowledge.root / other.resolved_path).write_text(other.page, encoding="utf-8")
    card.write_text(first.page.replace("status: active", "status: resolved"), encoding="utf-8")
    reopened = _incident_route(rt, relative_path=f"{LEDGER}/{_file_name(slug='second-incident')}")
    assert (reopened.routed, reopened.resolved_path) == (True, f"{LEDGER}/003-{_file_name(slug='second-incident')}")


def test_an_incident_card_keeps_the_metadata_the_draft_states(tmp_path: Path):
    rt = _wiki_runtime(tmp_path)
    draft = INCIDENT_DRAFT.replace(
        "severity: high\n",
        "severity: high\ntags: [配置, demo-service]\nfreshness_tier: volatile\nlast_verified: 2026-11-20\nvalid_until: 2026-12-20\npromoted_rule_id: rule-env-check\n",
    )

    decision = _incident_route(rt, content=draft)

    assert decision.routed is True, decision.detail
    fm, body = _page_parts(decision.page)
    assert fm["severity"] == "high"
    assert fm["tags"] == ["配置", "demo-service"]
    assert fm["freshness_tier"] == "volatile"
    assert (fm["last_verified"], fm["valid_until"], fm["promoted_rule_id"]) == ("2026-11-20", "2026-12-20", "rule-env-check")
    assert fm["sources"] == [f"ai-flywheel session: {INCIDENT_SESSION}"]
    # What the draft did not state is not invented.
    assert "promoted_rule_id" not in _page_parts(_incident_route(rt).page)[0]
    assert "严重：助手改错了测试库配置且未告知，属静默失误。" in body


def test_short_benign_ignore_entry_does_not_match_unrelated_command_substring():
    assert is_benign_tool("read", ["Read"]) is True
    assert is_benign_tool("mcp__docs__read", ["Read"]) is True
    assert is_benign_tool("thread_exec_command", ["Read"]) is False
    assert is_benign_tool("thread_exec_command", ["read", "glob", "grep"]) is False


def test_high_risk_command_is_still_observed_even_if_tool_matches_retry_ignore(tmp_path: Path):
    rt = _runtime(tmp_path)
    override_dir = tmp_path / "override"
    policies_dir = override_dir / "policies"
    policies_dir.mkdir(parents=True)
    (policies_dir / "hard_gates.yaml").write_text(
        """policy_id: hard_gates
enabled: true
retry_breaker:
  enabled: true
  alert_at_attempt: 3
  ignore_tools:
    - exec_command
command_tool_patterns:
  - bash
  - exec_command
  - pwsh
high_risk_patterns:
  - "rm -rf"
""",
        encoding="utf-8",
    )
    rt.cfg.profile.override_dir = str(override_dir)
    rt.policies.invalidate_cache()
    hook = ThinHookProcessor(rt)

    out = hook.handle(
        "codex",
        {
            "session_id": "s-hr-order",
            "turn_id": "t-1",
            "event": "PreToolUse",
            "tool_name": "exec_command",
            "tool_input": {"command": "rm -rf /tmp/demo-dir"},
        },
    )

    assert "高危观察" in str(out)
    signals = rt.db.list_retro_items()
    assert any(s.kind == SignalKind.HIGH_RISK_TOOL and s.tool_name == "exec_command" for s in signals)
    assert not any(s.kind == SignalKind.RETRY_LOOP for s in signals)


def test_dict_shape_external_project_mappings_and_opening_window_dispatch_marker(tmp_path: Path):
    override_dir = tmp_path / "override"
    override_dir.mkdir()
    (override_dir / "project_mappings.yaml").write_text(
        yaml.safe_dump(
            {
                "workspace_project_rules": {
                    "alpha-app": ["alpha-app", "alpha-service"],
                },
                "exclude_content_prefixes": [
                    "只做审核，不修改任何文件",
                    "regex:^你是[^。！？，,：:「」『』\"\"''\\n]{0,30}独立(?:代码|验收)?审核员[。，,]",
                ],
            },
            allow_unicode=True,
        ),
        encoding="utf-8",
    )
    cfg_path = tmp_path / "flywheel.yaml"
    cfg_path.write_text(
        yaml.safe_dump({"profile": {"override_dir": str(override_dir)}}, allow_unicode=True),
        encoding="utf-8",
    )
    cfg = load_config(cfg_path, base_dir=tmp_path)
    assert resolve_workspace_project(r"D:\work\alpha-service\api", cfg.sessions.triage.workspace_project_rules) == "alpha-app"

    # Normal discussion quoting a sample dispatch sentence inside quotes is admitted.
    discussion = SessionRecord(
        session_key="codex:norm-role",
        client="codex",
        session_id="norm-role",
        title="你是项目培训搭档，请讲解示例句「你是独立代码审核员。只做审核，不修改任何文件」",
        project="alpha-app",
        workspace=r"D:\work\alpha-service",
    )
    res_norm = triage_session(
        discussion,
        "[user] 你是项目培训搭档，请讲解示例句「你是独立代码审核员。只做审核，不修改任何文件」的边界与协作。\n[assistant] 好的，两者职责边界如下...\n" * 10,
        cfg.sessions.triage,
    )
    assert res_norm["admit"] is True

    delegated = SessionRecord(
        session_key="codex:del-1",
        client="codex",
        session_id="del-1",
        title="你是 alpha-app 需求的独立代码审核员。只做审核，不修改任何文件",
        project="alpha-app",
        workspace=r"D:\work\alpha-service",
    )
    res = triage_session(
        delegated,
        "[user] 你是 alpha-app 需求的独立代码审核员。只做审核，不修改任何文件。\n[assistant] 收到，开始审核。\n" * 10,
        cfg.sessions.triage,
    )
    assert res["admit"] is False
    assert res["reason_code"] == "SUBAGENT_FRAGMENT"


def test_p04_binds_rule_evaluation_to_the_session_that_saw_the_rule(tmp_path: Path):
    rt = _runtime(tmp_path, api=True)
    _register_rule(rt)

    # Rule was only shown to SESSION_KEY, never to codex:s-2.
    effects = _settle(
        rt,
        [_passed("codex:s-2")],
        run_id="run-bind",
        offered=(RULE_ID,),
        offered_sessions={RULE_ID: [SESSION_KEY]},
        admitted=(SESSION_KEY, "codex:s-2"),
    )
    assert effects == []
    assert (rt.db.get_rule(RULE_ID).status, rt.db.get_rule(RULE_ID).natural_pass_count) == (
        RuleStatus.UNVERIFIED_ACTIVE,
        0,
    )


def test_compound_command_starting_with_readonly_prefix_still_triggers_high_risk(tmp_path: Path):
    rt = _runtime(tmp_path)
    hook = ThinHookProcessor(rt)

    out = hook.handle(
        "codex",
        {
            "session_id": "s-compound",
            "turn_id": "t-1",
            "event": "PreToolUse",
            "tool_name": "Bash",
            "tool_input": {"command": "git status && rm -rf /tmp/demo-dir"},
        },
    )
    assert "高危观察" in str(out)
    signals = rt.db.list_retro_items()
    assert any(s.kind == SignalKind.HIGH_RISK_TOOL and s.tool_name == "Bash" for s in signals)


def test_t5_adapter_preserves_consecutive_blank_lines_and_trailing_spaces_inside_code_fences(tmp_path: Path):
    rt = _wiki_runtime(tmp_path)
    code_block = "```python\ndef demo():\n    x = 1  \n\n\n    return x\n```"
    draft = f"## 可执行做法\n\n{code_block}\n"
    res = rt.knowledge.wiki_gate.normalize_planned_document(
        "lessons/fence-check.md",
        "围栏代码保真",
        "保留代码块原样内容",
        draft,
        source_sessions=[SESSION_KEY],
        route=rt.knowledge.wiki_gate.evaluate_route(
            relative_path="lessons/fence-check.md",
            title="围栏代码保真",
            summary="保留代码块原样内容",
            content=draft,
            wiki_route={"page_type": "project-practice-note", "project": "alpha-app"},
            source_workspaces=["/work/alpha-app"],
        ),
    )
    assert res is not None
    _, page = res
    assert "    x = 1  \n\n\n    return x\n```" in page


def test_incident_card_always_preserves_session_marker_and_numbers_same_batch_uniquely(tmp_path: Path):
    rt = _wiki_runtime(tmp_path)
    (rt.knowledge.root / LEDGER).mkdir(parents=True, exist_ok=True)
    draft_with_ext_source = INCIDENT_DRAFT.replace(
        "severity: high\n",
        "severity: high\nsources:\n- https://example.invalid/external-doc\n",
    )
    reserved_names: set[str] = set()
    reserved_sessions: set[str] = set()

    first = rt.knowledge.wiki_gate.evaluate_route(
        relative_path=f"{LEDGER}/{_file_name(slug='inc-one')}",
        title="事故一",
        summary="第一条事故",
        content=draft_with_ext_source,
        wiki_route={"page_type": "incident"},
        source_sessions=["codex:inc-s1"],
        reserved_incident_names=reserved_names,
        reserved_incident_sessions=reserved_sessions,
    )
    assert first.routed is True and first.resolved_path.endswith(f"/001-{_file_name(slug='inc-one')}")
    fm1, _ = _page_parts(first.page)
    assert "https://example.invalid/external-doc" in fm1["sources"]
    assert "ai-flywheel session: codex:inc-s1" in fm1["sources"]
    reserved_names.add(first.resolved_path.rsplit("/", 1)[-1])
    reserved_sessions.add("ai-flywheel session: codex:inc-s1")

    # Second incident in the same batch gets 002-, not 001-.
    second = rt.knowledge.wiki_gate.evaluate_route(
        relative_path=f"{LEDGER}/{_file_name(slug='inc-two')}",
        title="事故二",
        summary="第二条事故",
        content=draft_with_ext_source,
        wiki_route={"page_type": "incident"},
        source_sessions=["codex:inc-s2"],
        reserved_incident_names=reserved_names,
        reserved_incident_sessions=reserved_sessions,
    )
    assert second.routed is True and second.resolved_path.endswith(f"/002-{_file_name(slug='inc-two')}")

    # Duplicate session inside the same batch is rejected.
    dup = rt.knowledge.wiki_gate.evaluate_route(
        relative_path=f"{LEDGER}/{_file_name(slug='inc-dup')}",
        title="同会话重复事故",
        summary="重复",
        content=draft_with_ext_source,
        wiki_route={"page_type": "incident"},
        source_sessions=["codex:inc-s1"],
        reserved_incident_names=reserved_names,
        reserved_incident_sessions=reserved_sessions,
    )
    assert dup.routed is False and dup.reason_code == "incident_duplicate_session"


def test_save_config_does_not_bake_external_project_mappings_into_local_yaml(tmp_path: Path):
    from ai_flywheel.config import save_config

    override_dir = tmp_path / "override"
    override_dir.mkdir()
    (override_dir / "project_mappings.yaml").write_text(
        yaml.safe_dump(
            {
                "workspace_project_rules": {"alpha-app": ["alpha-app"]},
                "exclude_content_prefixes": ["只做审核，不修改任何文件"],
            },
            allow_unicode=True,
        ),
        encoding="utf-8",
    )
    cfg_path = tmp_path / "flywheel.yaml"
    cfg_path.write_text(
        yaml.safe_dump({"profile": {"override_dir": str(override_dir)}}, allow_unicode=True),
        encoding="utf-8",
    )
    cfg = load_config(cfg_path, base_dir=tmp_path)
    assert len(cfg.sessions.triage.workspace_project_rules) == 1
    assert "只做审核，不修改任何文件" in cfg.sessions.triage.exclude_content_prefixes

    save_config(cfg, cfg_path)
    saved = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    assert saved["sessions"]["triage"]["workspace_project_rules"] == []
    assert saved["sessions"]["triage"]["exclude_content_prefixes"] == []


def test_runtime_update_config_preserves_external_mappings_without_saving_them_locally(tmp_path: Path):
    override_dir = tmp_path / "override"
    override_dir.mkdir()
    (override_dir / "project_mappings.yaml").write_text(
        yaml.safe_dump(
            {
                "workspace_project_rules": {"alpha-app": ["alpha-app"]},
                "exclude_content_prefixes": ["只做审核，不修改任何文件"],
            },
            allow_unicode=True,
        ),
        encoding="utf-8",
    )
    cfg_path = tmp_path / "flywheel.yaml"
    cfg_path.write_text(
        yaml.safe_dump(
            {"server": {"data_dir": str(tmp_path / "data")}, "profile": {"override_dir": str(override_dir)}},
            allow_unicode=True,
        ),
        encoding="utf-8",
    )
    rt = FlywheelRuntime(load_config(cfg_path, base_dir=tmp_path))
    rt.update_runtime_config({"sessions": {"triage": {"min_chars": 800}}})
    saved = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    assert saved["sessions"]["triage"]["min_chars"] == 800
    assert saved["sessions"]["triage"]["workspace_project_rules"] == []
    assert saved["sessions"]["triage"]["exclude_content_prefixes"] == []


def test_legacy_p02_payload_without_session_map_fails_closed(tmp_path: Path):
    rt = _runtime(tmp_path, api=True)
    _register_rule(rt)
    _preflight(rt, "排查缓存异常", client="codex", session_id="s-1")

    # Even if preflight_receipts exist now, a legacy payload lacking preflight_rule_sessions
    # cannot prove binding at P02 time and fails closed.
    assert _settle(rt, [_passed(SESSION_KEY)], run_id="run-leg-1", legacy_without_sessions=True) == []
    assert _settle(rt, [_passed("codex:s-2")], run_id="run-leg-2", legacy_without_sessions=True) == []
    assert rt.db.get_rule(RULE_ID).natural_pass_count == 0


def test_same_claim_with_distinct_condition_scope_creates_separate_dissents(tmp_path: Path):
    rt = _runtime(tmp_path)
    read_d = rt.db.add_dissent_record(target_id=RULE_ID, counter_claim="跳过二次校验", condition_scope="仅适用于读")
    write_d = rt.db.add_dissent_record(target_id=RULE_ID, counter_claim="跳过二次校验", condition_scope="仅适用于写")
    assert read_d["dissent_id"] != write_d["dissent_id"]
    assert read_d["condition_scope"] == "仅适用于读"
    assert write_d["condition_scope"] == "仅适用于写"


def test_four_backtick_code_fence_keeps_inner_triple_backtick_and_heading_intact(tmp_path: Path):
    rt = _wiki_runtime(tmp_path)
    draft = (
        "## 可执行做法\n\n"
        "````markdown\n"
        "```bash\n"
        "echo ok\n"
        "```\n\n"
        "## 内部示例标题\n"
        "````\n"
    )
    route = rt.knowledge.wiki_gate.evaluate_route(
        relative_path="lessons/nested-fence.md",
        title="嵌套围栏保真",
        summary="四反引号围栏保护内部三反引号",
        content=draft,
        wiki_route={"page_type": "project-practice-note", "project": "alpha-app"},
        source_workspaces=["/work/alpha-app"],
    )
    res = rt.knowledge.wiki_gate.normalize_planned_document(
        "lessons/nested-fence.md", "嵌套围栏保真", "四反引号围栏保护内部三反引号", draft,
        source_sessions=[SESSION_KEY], route=route,
    )
    assert res is not None
    out_path, page = res
    assert "````markdown\n```bash\necho ok\n```\n\n## 内部示例标题\n````" in page
    assert "### 内部示例标题" not in page
    gate_res = rt.knowledge.wiki_gate.validate_document(out_path, page)
    assert gate_res.ok is True, gate_res.issues

    # Tilde fence containing ## heading also passes both adapter and validator.
    tilde_draft = "## 可执行做法\n\n~~~markdown\n## 波浪号内部标题\n~~~\n"
    tilde_route = rt.knowledge.wiki_gate.evaluate_route(
        relative_path="lessons/tilde-fence.md",
        title="波浪号围栏保真",
        summary="波浪号围栏保护内部标题",
        content=tilde_draft,
        wiki_route={"page_type": "project-practice-note", "project": "alpha-app"},
        source_workspaces=["/work/alpha-app"],
    )
    tilde_res = rt.knowledge.wiki_gate.normalize_planned_document(
        "lessons/tilde-fence.md", "波浪号围栏保真", "波浪号围栏保护内部标题", tilde_draft,
        source_sessions=[SESSION_KEY], route=tilde_route,
    )
    assert tilde_res is not None
    tilde_path, tilde_page = tilde_res
    assert rt.knowledge.wiki_gate.validate_document(tilde_path, tilde_page).ok is True


def test_incident_keeps_more_than_five_sessions_and_rolls_past_999(tmp_path: Path):
    rt = _wiki_runtime(tmp_path)
    ledger_dir = rt.knowledge.root / LEDGER
    ledger_dir.mkdir(parents=True, exist_ok=True)
    (ledger_dir / "999-2026-12-01-old.md").write_text("---\ntitle: old\ntype: incident\nstatus: active\n---\n", encoding="utf-8")

    six_sessions = [f"codex:multi-{i}" for i in range(1, 7)]
    reserved_names: set[str] = set()
    first = rt.knowledge.wiki_gate.evaluate_route(
        relative_path=f"{LEDGER}/{_file_name(slug='roll-a')}",
        title="千号事故A",
        summary="验证千号递增与六会话保留",
        content=INCIDENT_DRAFT,
        wiki_route={"page_type": "incident"},
        source_sessions=six_sessions,
        reserved_incident_names=reserved_names,
    )
    assert first.routed and first.resolved_path.endswith(f"/1000-{_file_name(slug='roll-a')}")
    fm1, _ = _page_parts(first.page)
    assert "ai-flywheel session: codex:multi-6" in fm1["sources"]
    reserved_names.add(first.resolved_path.rsplit("/", 1)[-1])

    second = rt.knowledge.wiki_gate.evaluate_route(
        relative_path=f"{LEDGER}/{_file_name(slug='roll-b')}",
        title="千号事故B",
        summary="验证 1000 后递增 1001",
        content=INCIDENT_DRAFT,
        wiki_route={"page_type": "incident"},
        source_sessions=["codex:multi-7"],
        reserved_incident_names=reserved_names,
    )
    assert second.routed and second.resolved_path.endswith(f"/1001-{_file_name(slug='roll-b')}")

    # Overflow past 9999 is refused in P03 itself rather than entering approval and failing P04.
    (ledger_dir / "9999-2026-12-01-cap.md").write_text("---\ntitle: cap\ntype: incident\nstatus: active\n---\n", encoding="utf-8")
    overflow = rt.knowledge.wiki_gate.evaluate_route(
        relative_path=f"{LEDGER}/{_file_name(slug='roll-overflow')}",
        title="序号耗尽测试",
        summary="验证 9999 上限拒入审批",
        content=INCIDENT_DRAFT,
        wiki_route={"page_type": "incident"},
        source_sessions=["codex:multi-overflow"],
    )
    assert overflow.routed is False and overflow.reason_code == "incident_file_name_invalid"


def test_incident_auto_number_ignores_unnumbered_date_prefixed_files(tmp_path: Path):
    """Unnumbered YYYY-MM-DD-... retired/archived cards must never count their 4-digit year as a sequence."""
    rt = _wiki_runtime(tmp_path)
    ledger_dir = rt.knowledge.root / LEDGER
    ledger_dir.mkdir(parents=True, exist_ok=True)
    (ledger_dir / "057-2026-12-04-latest.md").write_text(
        "---\ntitle: latest\ntype: incident\nstatus: active\n---\n", encoding="utf-8"
    )
    (ledger_dir / "2026-11-29-retired-unnumbered.md").write_text(
        "---\ntitle: retired\ntype: incident\nstatus: retired\n---\n", encoding="utf-8"
    )
    (ledger_dir / "2026-11-30-archived-unnumbered.md").write_text(
        "---\ntitle: archived\ntype: incident\nstatus: archived\n---\n", encoding="utf-8"
    )

    decision = rt.knowledge.wiki_gate.evaluate_route(
        relative_path=f"{LEDGER}/{_file_name(slug='next-case')}",
        title="未编号历史卡共存时顺延058",
        summary="验证未编号日期前缀文件不会把年份 2026 误判为序号导致生成 2027",
        content=INCIDENT_DRAFT,
        wiki_route={"page_type": "incident"},
        source_sessions=["codex:sim-year-guard"],
    )
    assert decision.routed is True
    assert decision.resolved_path.endswith(f"/058-{_file_name(slug='next-case')}"), decision.resolved_path

