"""The hook forwarder stays import-light, skips the full parser, and fails open in budget."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
from pathlib import Path

import yaml
from fastapi.testclient import TestClient

from ai_flywheel import cli
from ai_flywheel.app import create_app
from ai_flywheel.config import FlywheelConfig
from ai_flywheel.runtime import FlywheelRuntime

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_importing_the_cli_does_not_load_the_server_stack() -> None:
    code = (
        "import json, sys\n"
        "import ai_flywheel.cli\n"
        "heavy = sorted(name for name in (\n"
        "    'uvicorn', 'fastapi', 'ai_flywheel.app', 'ai_flywheel.runtime',\n"
        "    'ai_flywheel.mcp_server', 'ai_flywheel.config',\n"
        ") if name in sys.modules)\n"
        "print(json.dumps(heavy))\n"
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert json.loads(proc.stdout) == []


def test_hook_forward_fast_path_skips_the_full_parser() -> None:
    code = (
        "import sys, types, urllib.request\n"
        "class _Resp:\n"
        "    def read(self):\n"
        "        return b'{\"forwarded\": true}'\n"
        "    def __enter__(self):\n"
        "        return self\n"
        "    def __exit__(self, *exc):\n"
        "        return False\n"
        "urllib.request.urlopen = lambda req, timeout=None: _Resp()\n"
        "sys.stdin = types.SimpleNamespace(read=lambda: '{}')\n"
        "import ai_flywheel.cli as cli\n"
        "rc = cli.main(['--base-dir', 'unused', 'hook-forward', 'codex'])\n"
        "assert 'ai_flywheel.core.onboarding' not in sys.modules, 'the full parser was built'\n"
        "assert 'uvicorn' not in sys.modules, 'the server stack was imported'\n"
        "raise SystemExit(rc)\n"
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr


def test_hook_forward_timeout_stays_below_the_client_hook_budget() -> None:
    assert 0 < cli.HOOK_FORWARD_TIMEOUT_SECONDS < 4.0


def test_hook_forward_forwards_with_the_configured_timeout(monkeypatch, capsys) -> None:
    seen: dict[str, object] = {}

    class _Resp:
        def read(self) -> bytes:
            return b'{"forwarded": true}'

        def __enter__(self):
            return self

        def __exit__(self, *exc) -> bool:
            return False

    def _urlopen(req, timeout=None):
        seen["url"] = req.full_url
        seen["timeout"] = timeout
        return _Resp()

    monkeypatch.setattr("urllib.request.urlopen", _urlopen)
    monkeypatch.setattr(sys, "stdin", type("_Stdin", (), {"read": staticmethod(lambda: '{"client": "codex"}')})())
    assert cli.main(["--base-dir", "unused", "hook-forward", "codex", "--url", "http://127.0.0.1:9"]) == 0
    assert capsys.readouterr().out == '{"forwarded": true}'
    assert seen["url"] == "http://127.0.0.1:9/api/hooks/codex"
    assert seen["timeout"] == cli.HOOK_FORWARD_TIMEOUT_SECONDS


def test_hook_forward_fails_open_when_the_server_is_unreachable(monkeypatch, capsys) -> None:
    def _raise(*args, **kwargs):
        raise urllib.error.URLError("server down")

    monkeypatch.setattr("urllib.request.urlopen", _raise)
    monkeypatch.setattr(sys, "stdin", type("_Stdin", (), {"read": staticmethod(lambda: '{"client": "codex"}')})())
    assert cli.main(["hook-forward", "codex"]) == 0
    assert capsys.readouterr().out == '{"continue": true}'


def test_hook_forward_enforces_hard_wall_clock_deadline(monkeypatch, capsys) -> None:
    release = threading.Event()

    def _hang(*args, **kwargs):
        release.wait(timeout=5.0)
        raise urllib.error.URLError("hung")

    monkeypatch.setattr(cli, "HOOK_FORWARD_TIMEOUT_SECONDS", 0.15)
    monkeypatch.setattr("urllib.request.urlopen", _hang)
    monkeypatch.setattr(sys, "stdin", type("_Stdin", (), {"read": staticmethod(lambda: '{"client": "codex"}')})())
    t0 = time.monotonic()
    try:
        assert cli.main(["hook-forward", "codex"]) == 0
    finally:
        release.set()
    elapsed = time.monotonic() - t0
    assert capsys.readouterr().out == '{"continue": true}'
    assert elapsed < 1.0


def test_pre_tool_use_uses_in_memory_retry_counter_without_sqlite_writes(tmp_path: Path) -> None:
    shutil.copytree(REPO_ROOT / "profile", tmp_path / "profile")
    rt = FlywheelRuntime(FlywheelConfig(base_dir=tmp_path))
    payload = {
        "hook_event_name": "PreToolUse",
        "session_id": "s-hot",
        "turn_id": "t-1",
        "tool_name": "Bash",
        "tool_input": {"command": "pytest tests/test_cli_hook_forward.py"},
    }
    r1 = rt.hooks.handle("codex", payload)
    r2 = rt.hooks.handle("codex", payload)
    r3 = rt.hooks.handle("codex", payload)
    assert r1["continue"] is True and "hookSpecificOutput" not in r1
    assert r2["continue"] is True and "hookSpecificOutput" not in r2
    assert r3["continue"] is True
    assert "死循环保护" in r3["hookSpecificOutput"]["additionalContext"]
    assert rt.hooks.retry_counter_size() == 1
    # The counter has no SQLite table at all any more: one written by an older build is
    # dropped on open, so the hot path has nothing it could write to.
    with rt.db.connect() as conn:
        tables = conn.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' AND name = 'retry_counters'"
        ).fetchone()[0]
        assert int(tables) == 0


def test_receive_thin_hook_offloads_to_threadpool(tmp_path: Path, monkeypatch) -> None:
    shutil.copytree(REPO_ROOT / "profile", tmp_path / "profile")
    rt = FlywheelRuntime(FlywheelConfig(base_dir=tmp_path))
    app = create_app(rt)
    seen: dict[str, int] = {}

    orig_handle = rt.hooks.handle

    def _spy(client: str, payload: dict):
        seen["worker_tid"] = threading.get_ident()
        return orig_handle(client, payload)

    monkeypatch.setattr(rt.hooks, "handle", _spy)
    loop_tid: dict[str, int] = {}

    @app.middleware("http")
    async def _capture_loop_tid(request, call_next):
        loop_tid["tid"] = threading.get_ident()
        return await call_next(request)

    with TestClient(app) as client:
        resp = client.post(
            "/api/hooks/codex",
            json={
                "hook_event_name": "PreToolUse",
                "session_id": "s-async",
                "turn_id": "t-1",
                "tool_name": "Bash",
                "tool_input": {"command": "echo ok"},
            },
        )
    assert resp.status_code == 200
    assert resp.json()["continue"] is True
    assert "worker_tid" in seen and "tid" in loop_tid
    assert seen["worker_tid"] != loop_tid["tid"]


def test_policy_engine_caches_yaml_until_file_changes_and_invalidates_ui_overrides(
    tmp_path: Path, monkeypatch
) -> None:
    shutil.copytree(REPO_ROOT / "profile", tmp_path / "profile")
    rt = FlywheelRuntime(FlywheelConfig(base_dir=tmp_path))
    parse_calls = 0
    orig_load = yaml.safe_load

    def _counting_load(text):
        nonlocal parse_calls
        parse_calls += 1
        return orig_load(text)

    monkeypatch.setattr(yaml, "safe_load", _counting_load)
    g1 = rt.policies.get_hard_gates()
    first_count = parse_calls
    assert first_count > 0
    g2 = rt.policies.get_hard_gates()
    assert parse_calls == first_count
    assert g2 == g1

    # Modifying a YAML file invalidates its cache entry immediately
    hg_path = tmp_path / "profile" / "policies" / "hard_gates.yaml"
    hg_path.write_text(hg_path.read_text(encoding="utf-8") + "\n# cache-bust\n", encoding="utf-8")
    rt.policies.get_hard_gates()
    assert parse_calls == first_count + 1

    # UI overrides invalidate immediately on update/reset
    updated = rt.policies.update_policy_yaml("hard_gates", "retry_breaker:\n  alert_at_attempt: 5\n")
    assert updated["retry_breaker"]["alert_at_attempt"] == 5
    assert rt.policies.get_hard_gates()["retry_breaker"]["alert_at_attempt"] == 5
    rt.policies.reset_policy("hard_gates")
    assert rt.policies.get_hard_gates()["retry_breaker"]["alert_at_attempt"] != 5


def test_hook_forward_fails_open_on_invalid_json_or_non_object_response(monkeypatch, capsys) -> None:
    for bad_body in (b"not-json", b"", b"[1, 2, 3]", b'{"continue":tr'):
        class _BadResp:
            def __init__(self, payload: bytes = bad_body) -> None:
                self._payload = payload

            def read(self) -> bytes:
                return self._payload

            def __enter__(self):
                return self

            def __exit__(self, *exc) -> bool:
                return False

        monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=None: _BadResp())
        monkeypatch.setattr(sys, "stdin", type("_Stdin", (), {"read": staticmethod(lambda: "{}")})())
        assert cli.main(["hook-forward", "codex"]) == 0
        assert capsys.readouterr().out == '{"continue": true}'


def test_hook_forward_fails_open_when_stdin_read_raises(monkeypatch, capsys) -> None:
    class _BrokenStdin:
        def read(self) -> str:
            raise UnicodeDecodeError("gbk", b"\xff", 0, 1, "bad byte")

    class _OkResp:
        def read(self) -> bytes:
            return b'{"continue": true}'

        def __enter__(self):
            return self

        def __exit__(self, *exc) -> bool:
            return False

    monkeypatch.setattr(sys, "stdin", _BrokenStdin())
    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=None: _OkResp())
    assert cli.main(["hook-forward", "codex"]) == 0
    assert capsys.readouterr().out == '{"continue": true}'


def test_hook_forward_respects_explicit_timeout_override(monkeypatch, capsys) -> None:
    seen: dict[str, object] = {}

    class _Resp:
        def read(self) -> bytes:
            return b'{"continue": true}'

        def __enter__(self):
            return self

        def __exit__(self, *exc) -> bool:
            return False

    def _urlopen(req, timeout=None):
        seen["timeout"] = timeout
        return _Resp()

    monkeypatch.setattr("urllib.request.urlopen", _urlopen)
    monkeypatch.setattr(sys, "stdin", type("_Stdin", (), {"read": staticmethod(lambda: "{}")})())
    assert cli.main(["hook-forward", "codex", "--timeout", "0.8"]) == 0
    assert capsys.readouterr().out == '{"continue": true}'
    assert seen["timeout"] == 0.8

    # Lower bound clamp protects against invalid zero/negative budgets
    assert cli.main(["hook-forward", "codex", "--timeout", "0.01"]) == 0
    assert capsys.readouterr().out == '{"continue": true}'
    assert seen["timeout"] == 0.2
