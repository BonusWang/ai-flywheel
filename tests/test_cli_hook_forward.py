"""The hook forwarder stays import-light, skips the full parser, and fails open in budget."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
import urllib.error

from ai_flywheel import cli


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


def test_hook_forward_enforces_a_hard_wall_clock_deadline(monkeypatch, capsys) -> None:
    release = threading.Event()

    def _block(*args, **kwargs):
        release.wait(timeout=2)
        raise urllib.error.URLError("deadline exceeded")

    monkeypatch.setattr(cli, "HOOK_FORWARD_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr("urllib.request.urlopen", _block)
    monkeypatch.setattr(sys, "stdin", type("_Stdin", (), {"read": staticmethod(lambda: '{"client": "codex"}')})())

    started = time.monotonic()
    assert cli.main(["hook-forward", "codex"]) == 0
    elapsed = time.monotonic() - started
    release.set()

    assert elapsed < 0.5
    assert capsys.readouterr().out == '{"continue": true}'
