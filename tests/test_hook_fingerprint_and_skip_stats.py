from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from ai_flywheel.app import create_app
from ai_flywheel.runtime import FlywheelRuntime


def _pre_tool(
    rt: FlywheelRuntime,
    tool_input: Any,
    *,
    tool_name: str = "Bash",
    session: str = "s1",
    turn: str = "t1",
    client: str = "claude-code",
) -> dict[str, Any]:
    return rt.hooks.handle(
        client,
        {
            "hook_event_name": "PreToolUse",
            "session_id": session,
            "turn_id": turn,
            "tool_name": tool_name,
            "tool_input": tool_input,
        },
    )


def _warnings(resp: dict[str, Any]) -> str:
    output = resp.get("hookSpecificOutput") or {}
    return str(output.get("additionalContext") or "")


def test_same_long_prefix_different_commands_never_false_alarm(make_runtime) -> None:
    rt = make_runtime()
    prefix = "python -m pytest " + ("a" * 520)
    for index in range(13):
        resp = _pre_tool(rt, {"command": f"{prefix} --case-{index}"})
        assert resp == {"continue": True}
    assert rt.hooks.retry_counter_size() == 13
    stats = rt.hooks.skip_stats()
    assert stats["retry_alerts"] == 0
    assert rt.db.list_retro_items() == []


def test_true_triple_alerts_once_and_new_turn_recounts(make_runtime) -> None:
    rt = make_runtime()
    payload = {"command": "pytest tests/test_a.py --slow"}
    first = _pre_tool(rt, payload, turn="t1")
    second = _pre_tool(rt, payload, turn="t1")
    third = _pre_tool(rt, payload, turn="t1")
    fourth = _pre_tool(rt, payload, turn="t1")
    fifth = _pre_tool(rt, payload, turn="t1")
    assert "死循环保护" not in _warnings(first)
    assert "死循环保护" not in _warnings(second)
    assert "死循环保护" in _warnings(third)
    assert "死循环保护" not in _warnings(fourth)
    assert "死循环保护" not in _warnings(fifth)
    stats = rt.hooks.skip_stats()
    assert stats["retry_alerts"] == 1
    assert stats["retry_alert_deduped"] == 2
    retry_items = [i for i in rt.db.list_retro_items() if i.kind.value == "retry_loop"]
    assert len(retry_items) == 1

    # A new turn starts a fresh counter and may alert once again.
    for _ in range(2):
        assert "死循环保护" not in _warnings(_pre_tool(rt, payload, turn="t2"))
    assert "死循环保护" in _warnings(_pre_tool(rt, payload, turn="t2"))
    assert rt.hooks.skip_stats()["retry_alerts"] == 2


def test_high_risk_observation_is_protected_on_repeats(make_runtime) -> None:
    rt = make_runtime()
    risky = {"command": "rm -rf ./dist"}
    for attempt in range(1, 5):
        text = _warnings(_pre_tool(rt, risky, turn="t-risk"))
        assert "高危观察" in text
        if attempt < 3:
            assert "死循环保护" not in text
        elif attempt == 3:
            assert "死循环保护" in text
        else:
            assert "死循环保护" not in text
    kinds = {item.kind.value for item in rt.db.list_retro_items()}
    assert {"high_risk_tool", "retry_loop"}.issubset(kinds)


def test_skip_reasons_are_counted_and_queryable(make_runtime, monkeypatch) -> None:
    rt = make_runtime()
    # bypass workspace
    rt.hooks.handle(
        "codex",
        {"hook_event_name": "Stop", "cwd": ".orca/bots/x", "session_id": "b1"},
    )
    # readonly tool
    _pre_tool(rt, "a.py", tool_name="Read")
    # empty prompt
    rt.hooks.handle("codex", {"hook_event_name": "UserPromptSubmit", "session_id": "s2", "prompt": "  "})
    # subagent
    rt.hooks.handle(
        "codex",
        {
            "hook_event_name": "UserPromptSubmit",
            "session_id": "sub1",
            "prompt": "do work",
            "is_subagent": True,
        },
    )
    # hard gates disabled
    monkeypatch.setattr(
        rt.policies, "get_hard_gates", lambda: {"enabled": False}
    )
    _pre_tool(rt, {"command": "pytest"}, turn="t-off")
    monkeypatch.undo()
    # benign / readonly command
    _pre_tool(rt, {"command": "git status"}, tool_name="Bash", turn="t-ro")
    _pre_tool(rt, {"command": "pytest"}, tool_name="TodoWrite", turn="t-benign")

    # antigravity duplicate prompt within one user turn
    payload = {
        "hookEventName": "PreInvocation",
        "conversationId": "agy-1",
        "cwd": str(Path.cwd()),
        "lastUserInput": "inspect the hook path",
        "invocationNum": 1,
    }
    rt.hooks.handle("antigravity", payload)
    rt.hooks.handle("antigravity", {**payload, "invocationNum": 2})

    stats = rt.hooks.skip_stats()
    reasons = stats["skip_reasons"]
    assert reasons["bypass_workspace"] == 1
    assert reasons["readonly_tool"] == 1
    assert reasons["empty_prompt"] == 1
    assert reasons["subagent"] == 1
    assert reasons["hard_gates_disabled"] == 1
    assert reasons["readonly_command"] == 1
    assert reasons["benign_tool"] == 1
    assert reasons["duplicate_prompt"] == 1

    app = create_app(runtime=rt)
    with TestClient(app) as client:
        resp = client.get("/api/site/overview")
        assert resp.status_code == 200
        body = resp.json()["hook_stats"]
        assert body["skip_reasons"]["bypass_workspace"] == 1
        assert "retry_alerts" in body


def test_prompt_scopes_retry_without_turn_id(make_runtime):
    rt = make_runtime()
    for _ in range(2):
        rt.hooks.handle("codex", {
            "session_id": "s1", "prompt": "verify", "hook_event_name": "UserPromptSubmit",
        })
        for attempt in range(3):
            data = {"b": 1, "a": 2} if attempt == 1 else {"a": 2, "b": 1}
            warning = _warnings(_pre_tool(rt, data, client="codex", turn=""))
            assert ("死循环保护" in warning) == (attempt == 2)


def test_compact_scope_guidance_is_main_only(make_runtime):
    rt = make_runtime()
    payload = {"session_id": "c1", "hook_event_name": "SessionStart", "source": "compact"}
    assert "授权边界" in _warnings(rt.hooks.handle("codex", payload))
    assert not _warnings(rt.hooks.handle("codex", {**payload, "session_id": "c2", "is_subagent": True}))


def test_pre_invocation_scopes_tools_without_user_input(make_runtime):
    rt = make_runtime()
    for prompt in ("inspect one", "inspect two", "inspect one"):
        rt.hooks.handle("antigravity", {
            "conversationId": "retry", "hookEventName": "PreInvocation", "lastUserInput": prompt,
        })
        for _ in range(2):
            rt.hooks.handle("antigravity", {
                "conversationId": "retry", "hookEventName": "PreToolUse",
                "toolCall": {"name": "run_command", "args": {"CommandLine": "pytest"}},
            })
    assert rt.hooks.skip_stats()["retry_alerts"] == 0
