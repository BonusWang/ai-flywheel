"""Antigravity (AGY) Hook 协议适配、按轮去重、延迟告警与嵌套目录扫盘闭环回归。"""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
import urllib.error
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from ai_flywheel import cli
from ai_flywheel.app import create_app
from ai_flywheel.config import FlywheelConfig, ScanSourceConfig
from ai_flywheel.core.connect_templates import build_client_connect_guides
from ai_flywheel.models import QueueStatus, RunStatus, SessionStatus
from ai_flywheel.runtime import FlywheelRuntime

REPO_ROOT = Path(__file__).resolve().parents[1]
AGY_CONV_ID = "8b2e4d10-9a7c-4f1e-b3d2-6c5a4e3f2a10"


def _runtime(tmp_path: Path) -> FlywheelRuntime:
    shutil.copytree(REPO_ROOT / "profile", tmp_path / "profile")
    skills = tmp_path / "skills"
    skills.mkdir()
    cfg = FlywheelConfig(base_dir=tmp_path)
    cfg.capabilities.skills_dirs = [str(skills)]
    cfg.sessions.triage.min_chars = 20
    cfg.sessions.triage.gray_workspace_min_chars = 40
    return FlywheelRuntime(cfg, skip_fts_sync=True)


def _write_agy_transcript(path: Path, steps: list[dict[str, Any]], *, age_seconds: int = 3600) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(step, ensure_ascii=False) + "\n" for step in steps),
        encoding="utf-8",
        newline="\n",
    )
    mtime = int(time.time()) - age_seconds
    os.utime(path, (mtime, mtime))
    return path


def _sample_steps(first_ask: str = "排查构建超时并定位根因，给出修复与回归方案。") -> list[dict[str, Any]]:
    return [
        {
            "step_index": 0,
            "type": "USER_INPUT",
            "source": "USER_EXPLICIT",
            "status": "DONE",
            "content": f"<USER_REQUEST>{first_ask}</USER_REQUEST>",
        },
        {
            "step_index": 1,
            "type": "PLANNER_RESPONSE",
            "source": "MODEL",
            "status": "DONE",
            "content": "已定位连接池与锁竞争根因，修复后回归测试全部通过。",
        },
        {
            "step_index": 2,
            "type": "USER_INPUT",
            "source": "USER_EXPLICIT",
            "status": "DONE",
            "content": "<USER_REQUEST>补充压测对比并记录经验卡。</USER_REQUEST>",
        },
        {
            "step_index": 3,
            "type": "PLANNER_RESPONSE",
            "source": "MODEL",
            "status": "DONE",
            "content": "已补充压测结果与经验卡。",
        },
    ]


def test_antigravity_pre_invocation_dedupes_within_turn_and_re_activates_on_new_prompt(
    tmp_path: Path,
) -> None:
    rt = _runtime(tmp_path)
    app = create_app(rt)
    workspace = str(tmp_path / "projects" / "demo-app")
    scratch = str(tmp_path / "orca" / "chat-scratch" / "abc123")

    first_payload = {
        "hookEventName": "PreInvocation",
        "conversationId": AGY_CONV_ID,
        "workspacePaths": [scratch, workspace],
        "cwd": workspace,
        "lastUserInput": (
            "<USER_REQUEST>检查构建超时根因</USER_REQUEST>"
            "<ADDITIONAL_METADATA>The current local time is: 2026-01-01T10:00:00Z</ADDITIONAL_METADATA>"
        ),
        "invocationNum": 1,
    }
    second_same_turn = {
        **first_payload,
        "lastUserInput": (
            "<USER_REQUEST>检查构建超时根因</USER_REQUEST>"
            "<ADDITIONAL_METADATA>The current local time is: 2026-01-01T10:00:05Z</ADDITIONAL_METADATA>"
        ),
        "invocationNum": 2,
    }
    next_turn = {
        **first_payload,
        "lastUserInput": "<USER_REQUEST>补充回归测试并验证</USER_REQUEST>",
        "invocationNum": 3,
    }

    with TestClient(app) as client:
        r1 = client.post("/api/hooks/antigravity", json=first_payload)
        r2 = client.post("/api/hooks/antigravity", json=second_same_turn)
        r3 = client.post("/api/hooks/antigravity", json=next_turn)

    assert r1.status_code == 200
    body1 = r1.json()
    assert "injectSteps" in body1
    msg1 = body1["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert f"session=antigravity:{AGY_CONV_ID}" in msg1
    assert "receipt=" in msg1

    # Same user turn: no duplicate injection and no second receipt
    assert r2.status_code == 200
    assert r2.json() == {}

    # New user turn: injects a fresh preflight receipt
    assert r3.status_code == 200
    body3 = r3.json()
    assert "injectSteps" in body3
    msg3 = body3["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert msg3 != msg1

    with rt.db.connect() as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM preflight_receipts WHERE client = 'antigravity' AND session_id = ?",
            (AGY_CONV_ID,),
        ).fetchone()[0]
    assert int(count) == 2


def test_antigravity_pre_tool_use_observes_commandline_and_defers_warning_to_pre_invocation(
    tmp_path: Path,
) -> None:
    rt = _runtime(tmp_path)
    prompt_payload = {
        "hookEventName": "PreInvocation",
        "conversationId": AGY_CONV_ID,
        "cwd": str(tmp_path / "projects" / "demo-app"),
        "lastUserInput": "清理并重跑单测",
        "invocationNum": 1,
    }
    # Activate initial prompt
    first_pre = rt.hooks.handle("antigravity", prompt_payload)
    assert "injectSteps" in first_pre

    # Read-only CommandLine should never trip retry loop even after 3 identical calls
    readonly_tool = {
        "hookEventName": "PreToolUse",
        "conversationId": AGY_CONV_ID,
        "lastUserInput": "清理并重跑单测",
        "toolCall": {
            "id": "call-ro",
            "name": "run_command",
            "args": {"CommandLine": "git status"},
        },
    }
    for _ in range(4):
        assert rt.hooks.handle("antigravity", readonly_tool) == {}
    assert rt.hooks.handle("antigravity", {**prompt_payload, "invocationNum": 2}) == {}

    # High-risk command returns {} (never overrides permission decision) and queues warning
    risky_tool = {
        "hookEventName": "PreToolUse",
        "conversationId": AGY_CONV_ID,
        "lastUserInput": "清理并重跑单测",
        "toolCall": {
            "id": "call-risky",
            "name": "run_command",
            "args": {"CommandLine": "rm -rf ./dist"},
        },
    }
    res_risky = rt.hooks.handle("antigravity", risky_tool)
    assert res_risky == {}
    assert "decision" not in res_risky

    # Next PreInvocation in the same turn surfaces the warning via injectSteps
    next_pre = rt.hooks.handle("antigravity", {**prompt_payload, "invocationNum": 3})
    assert "injectSteps" in next_pre
    warn_text = next_pre["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "高危观察" in warn_text
    assert "rm -rf" in warn_text

    # Consumed once; subsequent PreInvocation in same turn stays silent
    assert rt.hooks.handle("antigravity", {**prompt_payload, "invocationNum": 4}) == {}

    # Retry-loop breaker triggers at attempt 3 and surfaces on next PreInvocation
    mutating_tool = {
        "hookEventName": "PreToolUse",
        "conversationId": AGY_CONV_ID,
        "lastUserInput": "清理并重跑单测",
        "toolCall": {
            "id": "call-mut",
            "name": "run_command",
            "args": {"CommandLine": "pytest tests/test_demo.py"},
        },
    }
    assert rt.hooks.handle("antigravity", mutating_tool) == {}
    assert rt.hooks.handle("antigravity", mutating_tool) == {}
    assert rt.hooks.handle("antigravity", mutating_tool) == {}
    retry_pre = rt.hooks.handle("antigravity", {**prompt_payload, "invocationNum": 5})
    assert "injectSteps" in retry_pre
    assert "死循环保护" in retry_pre["injectSteps"][0]["systemMessage"]["systemMessage"]

    retros = rt.db.list_retro_items()
    kinds = {item.kind.value for item in retros if item.session_key == f"antigravity:{AGY_CONV_ID}"}
    assert {"high_risk_tool", "retry_loop"}.issubset(kinds)


def test_agy_hook_nested_scan_and_regrowth(
    tmp_path: Path,
) -> None:
    """Hook 先登记 + 嵌套 <root>/<hash>/brain/<uuid>/... 扫盘 + 消费后续聊增量入队。"""
    rt = _runtime(tmp_path)
    orca_root = tmp_path / "s"
    transcript = (
        orca_root
        / "h1"
        / "brain"
        / AGY_CONV_ID
        / ".system_generated"
        / "logs"
        / "transcript.jsonl"
    )
    workspace = str(tmp_path / "projects" / "demo-service")
    scratch = str(tmp_path / "host" / "chat-scratch" / "h1")
    key = f"antigravity:{AGY_CONV_ID}"

    # 1. SessionStart hook registers the session before transcript is written/quiet
    start_res = rt.hooks.handle(
        "antigravity",
        {
            "hookEventName": "SessionStart",
            "conversationId": AGY_CONV_ID,
            "workspacePaths": [scratch, workspace],
            "transcriptPath": str(transcript),
        },
    )
    assert start_res == {}
    sess = rt.db.get_session(key)
    assert sess is not None
    assert sess.workspace == workspace
    assert sess.project == "demo-service"
    assert sess.metadata.get("last_hook_event") == "SessionStart"

    # 2. Conversation finishes and goes quiet; Stop hook returns {"decision": ""}
    _write_agy_transcript(transcript, _sample_steps(), age_seconds=7200)
    stop_res = rt.hooks.handle(
        "antigravity",
        {
            "hookEventName": "Stop",
            "conversationId": AGY_CONV_ID,
            "cwd": workspace,
            "transcriptPath": str(transcript),
            "terminationReason": "NO_TOOL_CALL",
        },
    )
    assert stop_res == {"decision": ""}

    # 3. P00 scan discovers nested Orca path, backfills readable title & sets scan marks
    rt.cfg.sessions.scan_sources = [
        ScanSourceConfig(
            client="antigravity",
            path=str(orca_root),
            glob="*/brain/*/.system_generated/logs/transcript.jsonl",
        )
    ]
    scan1 = rt.sessions.reconcile_scan_sources()
    assert (scan1["scanned"], scan1["skipped_active"]) == (1, 0)
    sess_after_scan = rt.db.get_session(key)
    assert sess_after_scan is not None
    assert sess_after_scan.title.startswith("排查构建超时")
    assert "scanned_mtime" in sess_after_scan.metadata
    assert "scanned_size" in sess_after_scan.metadata

    # Late Stop hook while still pending must NOT wipe scan marks
    rt.hooks.handle(
        "antigravity",
        {
            "hookEventName": "Stop",
            "conversationId": AGY_CONV_ID,
            "cwd": workspace,
            "transcriptPath": str(transcript),
        },
    )
    sess_after_late_stop = rt.db.get_session(key)
    assert sess_after_late_stop is not None
    assert "scanned_mtime" in sess_after_late_stop.metadata
    assert "scanned_size" in sess_after_late_stop.metadata

    # 4. First bridge + batch consumes revision 1
    rt.sessions.sweep_pending_triage()
    assert rt.queue.bridge_pending_sessions_to_queue() == 1
    (rev1,) = rt.db.list_session_queue_items(key)
    assert rev1.revision == 1
    run = rt.orchestrator.start_run(trigger="test", queue_ids=[rev1.queue_id], auto_approve_override=True)
    assert run.status == RunStatus.PASS, run.error
    assert rt.db.get_session(key).status is SessionStatus.PROCESSED

    # 5. User continues chatting in the same AGY session, then it goes quiet again
    grown_steps = [
        *_sample_steps(),
        {
            "step_index": 4,
            "type": "USER_INPUT",
            "source": "USER_EXPLICIT",
            "status": "DONE",
            "content": "<USER_REQUEST>续聊：再验证一次上线后的回滚预案。</USER_REQUEST>",
        },
        {
            "step_index": 5,
            "type": "PLANNER_RESPONSE",
            "source": "MODEL",
            "status": "DONE",
            "content": "回滚预案已验证完成，补充进验收清单。",
        },
    ]
    _write_agy_transcript(transcript, grown_steps, age_seconds=3600)
    scan2 = rt.sessions.reconcile_scan_sources()
    assert (scan2["scanned"], scan2["regrown"]) == (1, 1)
    assert rt.queue.bridge_pending_sessions_to_queue() == 1
    revs = rt.db.list_session_queue_items(key)
    assert [(item.revision, item.status) for item in revs] == [
        (2, QueueStatus.QUEUED),
        (1, QueueStatus.PROCESSED),
    ]
    rev2_text = rt.queue.load_queue_item_text(revs[0])
    assert "回滚预案" in rev2_text


def test_hook_forward_cli_fails_open_with_antigravity_contract(monkeypatch, capsys) -> None:
    def _raise(*args, **kwargs):
        raise urllib.error.URLError("server down")

    monkeypatch.setattr("urllib.request.urlopen", _raise)

    # PreInvocation fail-open -> {}
    monkeypatch.setattr(
        sys,
        "stdin",
        type("_Stdin", (), {"read": staticmethod(lambda: '{"hookEventName":"PreInvocation"}')})(),
    )
    assert cli.main(["hook-forward", "antigravity"]) == 0
    assert capsys.readouterr().out == "{}"

    # Stop fail-open -> {"decision": ""}
    monkeypatch.setattr(
        sys,
        "stdin",
        type("_Stdin", (), {"read": staticmethod(lambda: '{"hookEventName":"Stop"}')})(),
    )
    assert cli.main(["hook-forward", "antigravity"]) == 0
    assert capsys.readouterr().out == '{"decision": ""}'

    # PreToolUse fail-open -> empty stdout (0 bytes; {} is parsed as deny by Antigravity)
    monkeypatch.setattr(
        sys,
        "stdin",
        type("_Stdin", (), {"read": staticmethod(lambda: '{"hookEventName":"PreToolUse"}')})(),
    )
    assert cli.main(["hook-forward", "antigravity"]) == 0
    assert capsys.readouterr().out == ""


def test_connect_guides_include_antigravity_template(tmp_path: Path) -> None:
    cfg = FlywheelConfig(base_dir=tmp_path)
    guides = build_client_connect_guides(cfg)
    by_id = {c["id"]: c for c in guides["clients"]}
    assert "antigravity" in by_id
    hooks_cfg = json.loads(by_id["antigravity"]["hook_config"])
    assert "ai-flywheel" in hooks_cfg
    assert set(hooks_cfg["ai-flywheel"].keys()) == {"SessionStart", "PreInvocation", "Stop"}

    codex_hooks = json.loads(by_id["codex"]["hook_config"])["hooks"]
    pre_tool_entry = codex_hooks["PreToolUse"][0]["hooks"][0]
    assert "--timeout 0.8" in pre_tool_entry["command"]
    assert pre_tool_entry["timeout"] == 8


def test_background_bot_and_internal_workspaces_bypass_all_hooks(tmp_path: Path) -> None:
    """Tier 1 bypass: scheduled bots & Codex internal helper workspaces skip everything."""
    rt = _runtime(tmp_path)
    bypass_cases = [
        ("codex", "s-bot-1", r"C:\Users\demo\.orca\bots\workspace-cleanup"),
        ("codex", "s-mem-1", r"C:\Users\demo\.codex\memories_v2"),
        ("codex", "s-app-1", r"C:\Program Files\WindowsApps\OpenAI.Codex_1.0\app"),
        ("antigravity", "s-agy-bot", "/home/demo/.orca/bots/wiki-bot"),
    ]
    for client, sid, ws in bypass_cases:
        if client == "antigravity":
            assert rt.hooks.handle(client, {"hookEventName": "SessionStart", "conversationId": sid, "cwd": ws}) == {}
            assert rt.hooks.handle(
                client,
                {"hookEventName": "PreInvocation", "conversationId": sid, "cwd": ws, "lastUserInput": "扫描清理工作区"},
            ) == {}
            assert rt.hooks.handle(client, {"hookEventName": "Stop", "conversationId": sid, "cwd": ws}) == {"decision": ""}
        else:
            assert rt.hooks.handle(client, {"hook_event_name": "SessionStart", "session_id": sid, "cwd": ws}) == {
                "continue": True
            }
            assert rt.hooks.handle(
                client,
                {"hook_event_name": "UserPromptSubmit", "session_id": sid, "cwd": ws, "prompt": "定时巡检"},
            ) == {"continue": True}
            # Even a high-risk command inside a bypassed workspace triggers no retro signal
            assert rt.hooks.handle(
                client,
                {
                    "hook_event_name": "PreToolUse",
                    "session_id": sid,
                    "cwd": ws,
                    "tool_name": "Bash",
                    "tool_input": {"command": "rm -rf ./tmp"},
                },
            ) == {"continue": True}
            assert rt.db.get_session(f"{client}:{sid}") is None

    with rt.db.connect() as conn:
        pf_count = conn.execute("SELECT COUNT(*) FROM preflight_receipts").fetchone()[0]
    assert int(pf_count) == 0
    assert rt.db.list_retro_items() == []


def test_subagent_and_dispatched_worker_degrade_prompt_and_lifecycle_but_keep_pre_tool_guard(
    tmp_path: Path,
) -> None:
    """Tier 2 degrade: subagents skip preflight/registration while keeping in-memory PreToolUse guard."""
    rt = _runtime(tmp_path)
    rt.cfg.sessions.triage.exclude_content_prefixes = ["只做审核，不修改任何文件"]
    ws = str(tmp_path / "projects" / "demo-app")

    # 1. Claude Code subagent (isSidechain=True)
    r_cc = rt.hooks.handle(
        "claude-code",
        {
            "hook_event_name": "UserPromptSubmit",
            "session_id": "cc-sub-1",
            "cwd": ws,
            "isSidechain": True,
            "prompt": "审查这次变更的测试覆盖度",
        },
    )
    assert r_cc == {"continue": True}
    assert rt.hooks.handle(
        "claude-code",
        {"hook_event_name": "SessionEnd", "session_id": "cc-sub-1", "cwd": ws},
    ) == {"continue": True}
    assert rt.db.get_session("claude-code:cc-sub-1") is None

    # 2. Codex worker dispatched with exclude_content_prefixes
    r_cx = rt.hooks.handle(
        "codex",
        {
            "hook_event_name": "UserPromptSubmit",
            "session_id": "cx-sub-1",
            "cwd": ws,
            "prompt": "只做审核，不修改任何文件：检查 PR 风险",
        },
    )
    assert r_cx == {"continue": True}
    # Cached as subagent -> subsequent Stop skips session registration
    assert rt.hooks.handle(
        "codex",
        {"hook_event_name": "Stop", "session_id": "cx-sub-1", "cwd": ws},
    ) == {"continue": True}
    assert rt.db.get_session("codex:cx-sub-1") is None

    # PreToolUse on the subagent STILL guards against high-risk commands
    r_guard = rt.hooks.handle(
        "codex",
        {
            "hook_event_name": "PreToolUse",
            "session_id": "cx-sub-1",
            "turn_id": "t-1",
            "cwd": ws,
            "tool_name": "Bash",
            "tool_input": {"command": "rm -rf ./build"},
        },
    )
    assert r_guard["continue"] is True
    assert "高危观察" in r_guard["hookSpecificOutput"]["additionalContext"]

    # 3. Antigravity worker dispatched with Orca Task ID + Dispatch ID
    r_agy = rt.hooks.handle(
        "antigravity",
        {
            "hookEventName": "PreInvocation",
            "conversationId": "agy-sub-1",
            "cwd": ws,
            "lastUserInput": "Task ID: t-101\nDispatch ID: d-202\nReview the diff and report back.",
        },
    )
    assert r_agy == {}
    assert rt.hooks.handle(
        "antigravity",
        {"hookEventName": "Stop", "conversationId": "agy-sub-1", "cwd": ws},
    ) == {"decision": ""}
    assert rt.db.get_session("antigravity:agy-sub-1") is None

    with rt.db.connect() as conn:
        pf_count = conn.execute("SELECT COUNT(*) FROM preflight_receipts").fetchone()[0]
    assert int(pf_count) == 0
