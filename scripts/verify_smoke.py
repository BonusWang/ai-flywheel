#!/usr/bin/env python
"""Deterministic runtime smoke and edge-case breakage test for AI Flywheel.

Starts the real artifacts — the CLI, the FastAPI ``serve`` process and the MCP stdio
server — against a temporary base-dir and a free port, then tries to break them with
empty, malformed, overlong and missing input, repeated idempotent calls, an
interruption and a fail-closed knowledge root. It never touches a running service
(the default port is skipped), the real database or a local configuration.

Every check prints ``[PASS]`` or ``[FAIL]`` with its own timing; the exit code is 0
only when all of them pass. Before any real check the script runs its own positive
controls: an unreachable port, a stub returning HTTP 500, a stub returning the wrong
shape or version and a non-JSON stub must all make the health probe fail, while a
valid stub must make it pass. A probe that cannot fail is not evidence.

Usage::

    python scripts/verify_smoke.py                   # positive controls + real smoke checks
    python scripts/verify_smoke.py --controls-only   # positive controls only
    python scripts/verify_smoke.py --python <interp> # explicit interpreter (or FLYWHEEL_PYTHON)

The interpreter defaults to the one running this script, then ``FLYWHEEL_PYTHON``.
No local path is hard-coded.
"""
from __future__ import annotations

import argparse
import json
import os
import queue
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Iterator

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import ai_flywheel  # noqa: E402
from ai_flywheel import __version__ as PACKAGE_VERSION  # noqa: E402

EXPECTED_TOOLS = frozenset(
    {
        "flywheel_register_session",
        "flywheel_ingest_session",
        "flywheel_session_intent",
        "flywheel_preflight_activate",
        "flywheel_report_signal",
        "flywheel_record_outcome",
        "flywheel_status",
    }
)
EXPECTED_RESOURCES = frozenset(
    {
        "flywheel://policies/active",
        "flywheel://rules/active",
        "flywheel://runs/latest",
        "flywheel://core-card",
    }
)
EXPECTED_DOCTOR_CHECKS = frozenset(
    {"config", "storage", "knowledge_sink", "skills", "runner", "safety_valves", "channels"}
)
DEFAULT_SERVICE_PORT = 8765
OVERLONG_YAML_CHARS = 300_000
YAML_LENGTH_LIMIT = 256_000


# ---------------------------------------------------------------- results


@dataclass
class Check:
    """One smoke check and what it observed."""

    name: str
    ok: bool
    summary: str
    details: list[str] = field(default_factory=list)
    elapsed: float = 0.0

    def render(self) -> str:
        mark = "PASS" if self.ok else "FAIL"
        lines = [f"[{mark}] {self.name} ({self.elapsed:.2f}s): {self.summary}"]
        lines.extend(f"       {detail}" for detail in self.details)
        return "\n".join(lines)


@dataclass(frozen=True)
class ControlRow:
    """One positive control: the checker must produce its expected verdict."""

    id: str
    ok: bool
    summary: str


class CheckFailure(Exception):
    """A check observed a behaviour that violates the contract."""

    def __init__(self, summary: str, details: list[str] | None = None) -> None:
        super().__init__(summary)
        self.summary = summary
        self.details = details or []


# ---------------------------------------------------------------- payload validators


def validate_health_payload(payload: Any, expected_version: str) -> list[str]:
    """Issues with a ``GET /health`` body; empty means healthy and the right shape."""
    if not isinstance(payload, dict):
        return ["health payload is not a JSON object"]
    issues: list[str] = []
    if payload.get("status") != "ok":
        issues.append(f"health status is {payload.get('status')!r}, expected 'ok'")
    if payload.get("version") != expected_version:
        issues.append(f"health version is {payload.get('version')!r}, expected {expected_version!r}")
    started_at = payload.get("started_at")
    if not isinstance(started_at, str) or not started_at.strip():
        issues.append("health payload has no non-empty started_at")
    return issues


def validate_doctor_report(report: Any, expected_version: str) -> list[str]:
    """Issues with a ``flywheel doctor --json`` report for a healthy default install."""
    if not isinstance(report, dict):
        return ["doctor report is not a JSON object"]
    issues: list[str] = []
    if report.get("ok") is not True:
        issues.append(f"doctor ok is {report.get('ok')!r}, expected true")
    if report.get("version") != expected_version:
        issues.append(f"doctor version is {report.get('version')!r}, expected {expected_version!r}")
    counts = report.get("counts")
    if not isinstance(counts, dict):
        issues.append("doctor report has no counts object")
    else:
        for key in ("PASS", "WARN", "FAIL"):
            value = counts.get(key)
            if not isinstance(value, int) or value < 0:
                issues.append(f"doctor counts[{key!r}] is not a non-negative integer")
        if isinstance(counts.get("FAIL"), int) and counts["FAIL"] != 0:
            issues.append(f"doctor reported {counts['FAIL']} failure(s)")
    checks = report.get("checks")
    if not isinstance(checks, list) or len(checks) < len(EXPECTED_DOCTOR_CHECKS):
        issues.append("doctor report has too few checks")
    else:
        names: set[str] = set()
        for index, check in enumerate(checks):
            if not isinstance(check, dict):
                issues.append(f"doctor check #{index} is not an object")
                continue
            for field_name in ("name", "status", "summary"):
                value = check.get(field_name)
                if not isinstance(value, str) or not value.strip():
                    issues.append(f"doctor check #{index} has no {field_name}")
            if check.get("status") not in {"PASS", "WARN", "FAIL"}:
                issues.append(f"doctor check #{index} has an unknown status")
            if not isinstance(check.get("detail"), str):
                issues.append(f"doctor check #{index} has no detail string")
            if isinstance(check.get("name"), str):
                names.add(check["name"])
        missing = EXPECTED_DOCTOR_CHECKS - names
        if missing:
            issues.append(f"doctor checks missing: {sorted(missing)}")
    return issues


def validate_mcp_initialize(message: Any, expected_version: str) -> list[str]:
    """Issues with an MCP ``initialize`` response."""
    if not isinstance(message, dict):
        return ["initialize response is not a JSON object"]
    if message.get("error"):
        return [f"initialize returned a JSON-RPC error: {message['error']}"]
    result = message.get("result")
    if not isinstance(result, dict):
        return ["initialize response has no result object"]
    issues: list[str] = []
    server = result.get("serverInfo")
    if not isinstance(server, dict):
        issues.append("initialize response has no serverInfo")
    else:
        if server.get("name") != "ai-flywheel":
            issues.append(f"server name is {server.get('name')!r}, expected 'ai-flywheel'")
        if server.get("version") != expected_version:
            issues.append(f"server version is {server.get('version')!r}, expected {expected_version!r}")
    capabilities = result.get("capabilities")
    if not isinstance(capabilities, dict):
        issues.append("initialize response has no capabilities")
    else:
        for capability in ("tools", "resources"):
            if capability not in capabilities:
                issues.append(f"initialize response lacks the {capability} capability")
    return issues


# ---------------------------------------------------------------- HTTP helpers


@dataclass
class HttpResponse:
    status: int | None
    text: str
    json: Any = None
    error: str = ""


def request_json(
    url: str,
    *,
    method: str = "GET",
    payload: Any = None,
    timeout: float = 10.0,
) -> HttpResponse:
    """One HTTP request; transport failures come back as ``error`` instead of raising."""
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = int(resp.status)
            text = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        status = int(exc.code)
        try:
            text = exc.read().decode("utf-8", errors="replace")
        except Exception:
            text = ""
    except Exception as exc:
        return HttpResponse(None, "", None, f"{type(exc).__name__}: {exc}")
    parsed: Any = None
    try:
        parsed = json.loads(text)
    except ValueError:
        parsed = None
    return HttpResponse(status, text, parsed)


def probe_health(base_url: str, expected_version: str, timeout: float = 2.0) -> tuple[bool, str]:
    """Probe ``GET /health``; returns ``(ok, detail)``. Any transport or shape problem fails."""
    resp = request_json(base_url.rstrip("/") + "/health", timeout=timeout)
    if resp.error:
        return False, f"unreachable: {resp.error}"
    if resp.status != 200:
        return False, f"HTTP {resp.status}: {resp.text[:200]}"
    issues = validate_health_payload(resp.json, expected_version)
    if issues:
        return False, "; ".join(issues)
    return True, f"version={resp.json['version']} started_at={resp.json['started_at']}"


# ---------------------------------------------------------------- stub server & positive controls


def _make_stub_handler(routes: dict[str, tuple[int, str, bytes]]) -> type[BaseHTTPRequestHandler]:
    class StubHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - stdlib hook name
            status, content_type, body = routes.get(
                self.path, (404, "application/json", b'{"detail":"not found"}')
            )
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            return

    return StubHandler


@contextmanager
def _stub_server(routes: dict[str, tuple[int, str, bytes]]) -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _make_stub_handler(routes))
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, name="verify-smoke-stub", daemon=True)
    thread.start()
    try:
        host, port = server.server_address[:2]
        yield f"http://{host}:{port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _closed_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _clean_doctor_report() -> dict[str, Any]:
    return {
        "ok": True,
        "version": PACKAGE_VERSION,
        "counts": {"PASS": len(EXPECTED_DOCTOR_CHECKS), "WARN": 0, "FAIL": 0},
        "checks": [
            {"name": name, "status": "PASS", "summary": "ok", "detail": "synthetic"}
            for name in sorted(EXPECTED_DOCTOR_CHECKS)
        ],
    }


def _clean_mcp_initialize() -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": 1,
        "result": {
            "protocolVersion": "2025-03-26",
            "serverInfo": {"name": "ai-flywheel", "version": PACKAGE_VERSION},
            "capabilities": {"tools": {}, "resources": {}},
        },
    }


def run_positive_controls(expected_version: str = PACKAGE_VERSION) -> list[ControlRow]:
    """Prove every probe can fail before trusting a passing smoke run."""
    rows: list[ControlRow] = []

    def record_probe(control_id: str, expected_ok: bool, probe: Callable[[], tuple[bool, str]]) -> None:
        try:
            observed_ok, detail = probe()
        except Exception as exc:  # a raised probe is itself a broken check
            rows.append(ControlRow(control_id, False, f"probe raised {type(exc).__name__}: {exc}"))
            return
        held = observed_ok is expected_ok
        rows.append(
            ControlRow(
                control_id,
                held,
                f"expected={'pass' if expected_ok else 'fail'}, "
                f"observed={'pass' if observed_ok else 'fail'}: {detail}",
            )
        )

    def record_validator(
        control_id: str,
        validator: Callable[[Any, str], list[str]],
        payload: Any,
        expected_ok: bool,
    ) -> None:
        issues = validator(payload, expected_version)
        observed_ok = not issues
        held = observed_ok is expected_ok
        detail = "; ".join(issues) if issues else "no issues"
        rows.append(
            ControlRow(
                control_id,
                held,
                f"expected={'pass' if expected_ok else 'fail'}, "
                f"observed={'pass' if observed_ok else 'fail'}: {detail}",
            )
        )

    valid_health = {
        "status": "ok",
        "version": expected_version,
        "lock": None,
        "started_at": "2026-01-01T00:00:00+08:00",
    }
    routes = {
        "/ok/health": (200, "application/json", json.dumps(valid_health).encode("utf-8")),
        "/http500/health": (500, "application/json", b'{"detail":"stub failure"}'),
        "/wrongshape/health": (200, "application/json", b'{"status":"ok"}'),
        "/wrongversion/health": (
            200,
            "application/json",
            json.dumps({**valid_health, "version": "0.0.0"}).encode("utf-8"),
        ),
        "/nonjson/health": (200, "text/plain", b"not json"),
    }
    with _stub_server(routes) as base_url:
        record_probe("health.valid.clean-control", True, lambda: probe_health(base_url + "/ok", expected_version))
        record_probe("health.http-500.must-fail", False, lambda: probe_health(base_url + "/http500", expected_version))
        record_probe(
            "health.wrong-shape.must-fail", False, lambda: probe_health(base_url + "/wrongshape", expected_version)
        )
        record_probe(
            "health.wrong-version.must-fail",
            False,
            lambda: probe_health(base_url + "/wrongversion", expected_version),
        )
        record_probe(
            "health.non-json.must-fail", False, lambda: probe_health(base_url + "/nonjson", expected_version)
        )
    closed_url = f"http://127.0.0.1:{_closed_port()}"
    record_probe(
        "health.unreachable.must-fail", False, lambda: probe_health(closed_url, expected_version, timeout=0.3)
    )

    record_validator("doctor.valid.clean-control", validate_doctor_report, _clean_doctor_report(), True)
    record_validator("doctor.wrong-shape.must-fail", validate_doctor_report, {"ok": True}, False)
    record_validator("mcp.initialize.valid.clean-control", validate_mcp_initialize, _clean_mcp_initialize(), True)
    wrong_mcp = _clean_mcp_initialize()
    wrong_mcp["result"]["serverInfo"]["name"] = "another-server"
    record_validator("mcp.initialize.wrong-server.must-fail", validate_mcp_initialize, wrong_mcp, False)
    return rows


# ---------------------------------------------------------------- subprocess helpers


def _child_env() -> dict[str, str]:
    """The environment for child processes: isolated from local flywheel configuration."""
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("FLYWHEEL_")}
    existing = env.get("PYTHONPATH", "")
    parts = [str(BACKEND_DIR)]
    if existing:
        parts.append(existing)
    env["PYTHONPATH"] = os.pathsep.join(parts)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return env


def cli_command(
    python_exe: str,
    base_dir: Path,
    args: list[str],
    *,
    config_path: Path | None = None,
) -> list[str]:
    command = [python_exe, "-m", "ai_flywheel.cli", "--base-dir", str(base_dir)]
    if config_path is not None:
        command.extend(["--config", str(config_path)])
    command.extend(args)
    return command


def run_cli(
    python_exe: str,
    base_dir: Path,
    args: list[str],
    *,
    config_path: Path | None = None,
    timeout: float = 60.0,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cli_command(python_exe, base_dir, args, config_path=config_path),
        cwd=str(REPO_ROOT),
        env=_child_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def _tail(text: str, max_lines: int = 8, max_chars: int = 1000) -> str:
    lines = [line for line in (text or "").strip().splitlines() if line.strip()]
    tail = "\n".join(lines[-max_lines:])
    return tail[-max_chars:]


def _read_tail(path: Path, max_lines: int = 8) -> str:
    try:
        return _tail(path.read_text(encoding="utf-8", errors="replace"), max_lines=max_lines)
    except OSError:
        return "(no log)"


def _files_under(base: Path) -> list[str]:
    return sorted(path.relative_to(base).as_posix() for path in base.rglob("*"))


def _free_port() -> int:
    while True:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            port = int(sock.getsockname()[1])
        if port != DEFAULT_SERVICE_PORT:
            return port


def _kill_process_tree(proc: subprocess.Popen[str]) -> bool:
    """Terminate ``proc`` and any child processes (a venv launcher can spawn the real server).

    Returns True when the process is no longer alive. Windows has no process-group kill on
    ``Popen`` without a job object, so it uses ``taskkill /T /F``; POSIX sends SIGTERM.
    """
    if proc.poll() is not None:
        return True
    if os.name == "nt":
        taskkill = shutil.which("taskkill") or "taskkill"
        try:
            subprocess.run(
                [taskkill, "/PID", str(proc.pid), "/T", "/F"],
                capture_output=True,
                text=True,
                timeout=15,
            )
        except Exception:
            pass
    else:
        try:
            proc.terminate()
        except Exception:
            pass
    try:
        proc.wait(timeout=10)
        return True
    except subprocess.TimeoutExpired:
        try:
            proc.kill()
            proc.wait(timeout=5)
        except Exception:
            pass
        return proc.poll() is not None
    except Exception:
        return proc.poll() is not None


def _stop_process(proc: subprocess.Popen[str] | None) -> None:
    if proc is None:
        return
    _kill_process_tree(proc)


def _sleep_briefly() -> None:
    time.sleep(0.1)


# ---------------------------------------------------------------- CLI checks


def _check_cli_doctor_fresh(python_exe: str) -> Check:
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="flywheel-smoke-cli-") as tmp:
        base = Path(tmp)
        before = _files_under(base)
        proc = run_cli(python_exe, base, ["doctor", "--json"])
        after = _files_under(base)
        output = (proc.stdout or "") + (proc.stderr or "")
        if proc.returncode != 0:
            return Check(
                "cli.doctor.fresh",
                False,
                f"doctor exited with code {proc.returncode} on a fresh base-dir",
                [_tail(output)],
                time.monotonic() - started,
            )
        try:
            report = json.loads(proc.stdout)
        except ValueError as exc:
            return Check(
                "cli.doctor.fresh",
                False,
                f"doctor output is not JSON: {exc}",
                [_tail(output)],
                time.monotonic() - started,
            )
        issues = validate_doctor_report(report, PACKAGE_VERSION)
        if issues:
            return Check(
                "cli.doctor.fresh", False, "doctor report violates shape", issues, time.monotonic() - started
            )
        if before != after:
            created = sorted(set(after) - set(before))
            return Check(
                "cli.doctor.fresh",
                False,
                f"doctor is not read-only: it created {created}",
                [],
                time.monotonic() - started,
            )
        counts = report["counts"]
        return Check(
            "cli.doctor.fresh",
            True,
            f"exit=0 ok=true PASS={counts['PASS']} WARN={counts['WARN']} FAIL=0; read-only (no files created)",
            [f"{len(report['checks'])} checks on a fresh temp base-dir with no flywheel.yaml"],
            time.monotonic() - started,
        )


def _check_cli_config_inputs(python_exe: str) -> Check:
    """An empty config is defaults; a malformed config fails cleanly; neither writes files."""
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="flywheel-smoke-config-") as tmp:
        base = Path(tmp)
        empty_path = base / "empty.yaml"
        empty_path.write_bytes(b"")
        before = _files_under(base)
        empty_proc = run_cli(python_exe, base, ["doctor", "--json"], config_path=empty_path)
        after_empty = _files_under(base)
        if after_empty != before:
            return Check(
                "cli.config.inputs",
                False,
                f"empty config check created files: {sorted(set(after_empty) - set(before))}",
                [_tail((empty_proc.stdout or "") + (empty_proc.stderr or ""))],
                time.monotonic() - started,
            )
        if empty_proc.returncode != 0:
            return Check(
                "cli.config.inputs",
                False,
                f"empty config file exited {empty_proc.returncode}",
                [_tail((empty_proc.stdout or "") + (empty_proc.stderr or ""))],
                time.monotonic() - started,
            )
        try:
            empty_report = json.loads(empty_proc.stdout)
        except ValueError as exc:
            return Check(
                "cli.config.inputs",
                False,
                f"empty config file produced non-JSON doctor output: {exc}",
                [_tail(empty_proc.stdout)],
                time.monotonic() - started,
            )
        empty_issues = validate_doctor_report(empty_report, PACKAGE_VERSION)
        if empty_issues:
            return Check(
                "cli.config.inputs", False, "empty config doctor report violates shape", empty_issues,
                time.monotonic() - started,
            )

        bad_path = base / "bad.yaml"
        bad_path.write_text("runner: [unclosed\n", encoding="utf-8")
        before_bad = _files_under(base)
        bad_proc = run_cli(python_exe, base, ["doctor", "--json"], config_path=bad_path)
        after_bad = _files_under(base)
        combined = (bad_proc.stdout or "") + (bad_proc.stderr or "")
        problems: list[str] = []
        if bad_proc.returncode != 1:
            problems.append(f"malformed config exited {bad_proc.returncode}, expected 1")
        if "cannot load configuration" not in combined:
            problems.append("malformed config gave no 'cannot load configuration' message")
        if "Traceback (most recent call last)" in combined:
            problems.append("malformed config leaked a Python traceback")
        if before_bad != after_bad:
            problems.append(f"malformed config check created files: {sorted(set(after_bad) - set(before_bad))}")
        if problems:
            return Check("cli.config.inputs", False, "config input edge failed", [*problems, _tail(combined)],
                         time.monotonic() - started)
        return Check(
            "cli.config.inputs",
            True,
            "empty config accepted as defaults (exit=0); malformed YAML rejected cleanly (exit=1, no traceback); no files created",
            [],
            time.monotonic() - started,
        )


def _check_cli_missing_knowledge_root(python_exe: str) -> Check:
    """A mounted Wiki root that does not exist must fail closed in doctor (exit 1)."""
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="flywheel-smoke-root-") as tmp:
        base = Path(tmp)
        (base / "flywheel.yaml").write_text(
            "knowledge_sink:\n"
            "  type: local_markdown_wiki\n"
            "  root: ./missing-wiki\n"
            "  wiki_gate_enabled: true\n"
            "  wiki_gate_require_scripts: true\n",
            encoding="utf-8",
        )
        before = _files_under(base)
        proc = run_cli(python_exe, base, ["doctor", "--json"])
        after = _files_under(base)
        output = (proc.stdout or "") + (proc.stderr or "")
        if proc.returncode != 1:
            return Check(
                "cli.knowledge-root.fail-closed",
                False,
                f"doctor exited {proc.returncode} with a missing mounted Wiki root, expected 1",
                [_tail(output)],
                time.monotonic() - started,
            )
        try:
            report = json.loads(proc.stdout)
        except ValueError as exc:
            return Check(
                "cli.knowledge-root.fail-closed",
                False,
                f"doctor output is not JSON: {exc}",
                [_tail(output)],
                time.monotonic() - started,
            )
        problems: list[str] = []
        if report.get("ok") is not False:
            problems.append("doctor ok is not false")
        sink = next(
            (check for check in report.get("checks", []) if check.get("name") == "knowledge_sink"), None
        )
        sink_status = sink.get("status") if isinstance(sink, dict) else None
        if not isinstance(sink, dict) or sink.get("status") != "FAIL":
            problems.append(f"knowledge_sink status is {sink_status!r}")
        detail = str(sink.get("detail", "")) if isinstance(sink, dict) else ""
        if "mounted root does not exist" not in detail:
            problems.append("knowledge_sink detail does not name the missing mounted root")
        if "fails closed" not in detail:
            problems.append("knowledge_sink detail does not state fail-closed")
        if (base / "missing-wiki").exists():
            problems.append("doctor created the missing knowledge root")
        if before != after:
            problems.append(f"doctor created files: {sorted(set(after) - set(before))}")
        if problems:
            return Check("cli.knowledge-root.fail-closed", False, "missing knowledge root did not fail closed",
                         [*problems, _tail(output)], time.monotonic() - started)
        return Check(
            "cli.knowledge-root.fail-closed",
            True,
            "exit=1, knowledge_sink FAIL ('mounted root does not exist', fails closed), root not created",
            [],
            time.monotonic() - started,
        )


# ---------------------------------------------------------------- MCP stdio check


class _McpStdioClient:
    """Minimal newline-delimited JSON-RPC client over a child's stdio."""

    def __init__(self, proc: subprocess.Popen[str]) -> None:
        self.proc = proc
        self.lines: queue.Queue[str | None] = queue.Queue()
        self.stderr_lines: list[str] = []
        self._pending: dict[Any, dict[str, Any]] = {}
        threading.Thread(target=self._read_stdout, name="verify-smoke-mcp-stdout", daemon=True).start()
        threading.Thread(target=self._read_stderr, name="verify-smoke-mcp-stderr", daemon=True).start()

    def _read_stdout(self) -> None:
        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            self.lines.put(line)
        self.lines.put(None)

    def _read_stderr(self) -> None:
        if self.proc.stderr is None:
            return
        for line in self.proc.stderr:
            self.stderr_lines.append(line.rstrip("\n"))

    def stderr_tail(self, max_lines: int = 8) -> str:
        return "\n".join(self.stderr_lines[-max_lines:])

    def send_raw(self, raw: str) -> None:
        assert self.proc.stdin is not None
        try:
            self.proc.stdin.write(raw + "\n")
            self.proc.stdin.flush()
        except OSError as exc:
            raise CheckFailure(f"cannot write to MCP stdio: {exc}", [self.stderr_tail()]) from exc

    def send(self, message: dict[str, Any]) -> None:
        self.send_raw(json.dumps(message, ensure_ascii=False))

    def request(self, request_id: int, method: str, params: dict[str, Any] | None = None, timeout: float = 15.0) -> dict[str, Any]:
        message: dict[str, Any] = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            message["params"] = params
        self.send(message)
        return self.wait_for(request_id, timeout=timeout, method=method)

    def wait_for(self, request_id: int, *, timeout: float = 15.0, method: str = "") -> dict[str, Any]:
        if request_id in self._pending:
            return self._pending.pop(request_id)
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise CheckFailure(
                    f"MCP {method or 'request'} id={request_id} timed out after {timeout:.0f}s",
                    [self.stderr_tail()],
                )
            try:
                line = self.lines.get(timeout=remaining)
            except queue.Empty:
                continue
            if line is None:
                raise CheckFailure(
                    f"MCP server closed stdout before answering {method or 'request'} id={request_id}",
                    [self.stderr_tail()],
                )
            if not line.strip():
                continue
            try:
                message = json.loads(line)
            except ValueError as exc:
                raise CheckFailure(f"MCP stdout carried non-JSON: {line[:200]}", [self.stderr_tail()]) from exc
            if not isinstance(message, dict):
                continue
            message_id = message.get("id")
            if message_id == request_id:
                return message
            if message_id is not None:
                self._pending[message_id] = message


def _tool_payload(response: dict[str, Any], label: str) -> dict[str, Any]:
    if response.get("error"):
        raise CheckFailure(f"{label} returned a JSON-RPC error: {response['error']}")
    result = response.get("result")
    if not isinstance(result, dict):
        raise CheckFailure(f"{label} response has no result object", [str(response)[:300]])
    if result.get("isError") is True:
        raise CheckFailure(f"{label} returned an error result", [str(result)[:300]])
    structured = result.get("structuredContent")
    if isinstance(structured, dict):
        return structured
    for item in result.get("content") or []:
        if isinstance(item, dict) and item.get("type") == "text":
            try:
                parsed = json.loads(item.get("text") or "")
            except ValueError:
                continue
            if isinstance(parsed, dict):
                return parsed
    raise CheckFailure(f"{label} response has no JSON payload", [str(result)[:300]])


def _check_mcp_stdio(python_exe: str, timeout: float = 15.0) -> Check:
    started = time.monotonic()
    tmp = tempfile.TemporaryDirectory(prefix="flywheel-smoke-mcp-")
    base = Path(tmp.name)
    proc: subprocess.Popen[str] | None = None
    try:
        proc = subprocess.Popen(
            cli_command(python_exe, base, ["mcp-stdio"]),
            cwd=str(REPO_ROOT),
            env=_child_env(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        client = _McpStdioClient(proc)

        init = client.request(
            1,
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "verify-smoke", "version": "1.0"},
            },
            timeout=timeout,
        )
        init_issues = validate_mcp_initialize(init, PACKAGE_VERSION)
        if init_issues:
            raise CheckFailure("MCP initialize handshake invalid", init_issues)
        client.send({"jsonrpc": "2.0", "method": "notifications/initialized"})

        tools_resp = client.request(2, "tools/list", timeout=timeout)
        if tools_resp.get("error"):
            raise CheckFailure(f"tools/list returned an error: {tools_resp['error']}")
        tools = tools_resp.get("result", {}).get("tools")
        if not isinstance(tools, list):
            raise CheckFailure("tools/list has no tools array", [str(tools_resp)[:300]])
        tool_names = {str(tool.get("name")) for tool in tools if isinstance(tool, dict)}
        if tool_names != EXPECTED_TOOLS:
            raise CheckFailure(
                f"tools/list returned {len(tool_names)} tool(s), expected {len(EXPECTED_TOOLS)}",
                [f"missing={sorted(EXPECTED_TOOLS - tool_names)} extra={sorted(tool_names - EXPECTED_TOOLS)}"],
            )

        resources_resp = client.request(3, "resources/list", timeout=timeout)
        if resources_resp.get("error"):
            raise CheckFailure(f"resources/list returned an error: {resources_resp['error']}")
        resources = resources_resp.get("result", {}).get("resources")
        if not isinstance(resources, list):
            raise CheckFailure("resources/list has no resources array", [str(resources_resp)[:300]])
        resource_uris = {str(item.get("uri")) for item in resources if isinstance(item, dict)}
        if resource_uris != EXPECTED_RESOURCES:
            raise CheckFailure(
                f"resources/list returned {len(resource_uris)} resource(s), expected {len(EXPECTED_RESOURCES)}",
                [f"missing={sorted(EXPECTED_RESOURCES - resource_uris)} extra={sorted(resource_uris - EXPECTED_RESOURCES)}"],
            )

        # Malformed input must not kill the server: the next request still answers.
        client.send_raw("not json")
        after_malformed = client.request(4, "tools/list", timeout=timeout)
        if after_malformed.get("error"):
            raise CheckFailure(f"tools/list after malformed input failed: {after_malformed['error']}")
        after_tools = after_malformed.get("result", {}).get("tools")
        if not isinstance(after_tools, list) or len(after_tools) != len(EXPECTED_TOOLS):
            raise CheckFailure("MCP server did not stay usable after a malformed JSON line")

        # Missing required arguments come back as a structured tool error, not a crash.
        bad_call = client.request(
            5,
            "tools/call",
            {"name": "flywheel_register_session", "arguments": {}},
            timeout=timeout,
        )
        bad_result = bad_call.get("result")
        if not isinstance(bad_result, dict) or bad_result.get("isError") is not True:
            raise CheckFailure("missing tool arguments did not return a structured tool error", [str(bad_call)[:300]])
        bad_text = json.dumps(bad_result, ensure_ascii=False).lower()
        if "required" not in bad_text and "validation" not in bad_text:
            raise CheckFailure("tool error for missing arguments did not name the missing fields", [bad_text[:300]])

        # Repeated register_session is idempotent: one session row, same key.
        register_args = {
            "client": "claude-code",
            "session_id": "smoke-1",
            "title": "Smoke",
            "project": "generic",
        }
        first = _tool_payload(
            client.request(
                6,
                "tools/call",
                {"name": "flywheel_register_session", "arguments": register_args},
                timeout=timeout,
            ),
            "register_session #1",
        )
        second = _tool_payload(
            client.request(
                7,
                "tools/call",
                {"name": "flywheel_register_session", "arguments": register_args},
                timeout=timeout,
            ),
            "register_session #2",
        )
        if first.get("status") != "registered" or second.get("status") != "registered":
            raise CheckFailure("register_session did not report registered for both calls", [str(first), str(second)])
        if first.get("session_key") != second.get("session_key"):
            raise CheckFailure("repeated register_session returned different session keys")
        if first.get("session_key") != "claude-code:smoke-1":
            raise CheckFailure(f"unexpected session_key {first.get('session_key')!r}")

        # EOF closes the server cleanly.
        assert proc.stdin is not None
        proc.stdin.close()
        try:
            exit_code = proc.wait(timeout=10)
        except subprocess.TimeoutExpired as exc:
            raise CheckFailure("MCP server did not exit after stdin closed", [client.stderr_tail()]) from exc
        if exit_code != 0:
            raise CheckFailure(f"MCP server exited with code {exit_code} after stdin closed", [client.stderr_tail()])

        db_path = base / "data" / "flywheel.db"
        if not db_path.is_file():
            raise CheckFailure("MCP server did not create the temp database")
        conn = sqlite3.connect(str(db_path))
        try:
            rows = conn.execute(
                "SELECT COUNT(*) FROM sessions WHERE session_key = ?", ("claude-code:smoke-1",)
            ).fetchone()
        finally:
            conn.close()
        if not rows or int(rows[0]) != 1:
            raise CheckFailure(
                f"repeated register_session left {rows[0] if rows else 'no'} session row(s), expected 1"
            )
        return Check(
            "mcp.stdio",
            True,
            "initialize ok; 7 tools + 4 resources; malformed JSON tolerated; missing args structured error; "
            "repeat register_session idempotent (1 row); clean EOF exit",
            [],
            time.monotonic() - started,
        )
    except CheckFailure as exc:
        return Check("mcp.stdio", False, exc.summary, exc.details, time.monotonic() - started)
    except Exception as exc:
        return Check("mcp.stdio", False, f"check raised {type(exc).__name__}: {exc}", [], time.monotonic() - started)
    finally:
        if proc is not None:
            if proc.poll() is None:
                try:
                    if proc.stdin is not None:
                        proc.stdin.close()
                except Exception:
                    pass
            _stop_process(proc)
            for stream in (proc.stdout, proc.stderr, proc.stdin):
                try:
                    if stream is not None:
                        stream.close()
                except Exception:
                    pass
        try:
            tmp.cleanup()
        except OSError:
            shutil.rmtree(base, ignore_errors=True)


# ---------------------------------------------------------------- serve checks


def _wait_for_health(
    proc: subprocess.Popen[str],
    base_url: str,
    expected_version: str,
    *,
    timeout: float,
) -> tuple[bool, str, str]:
    deadline = time.monotonic() + timeout
    last_detail = "not probed"
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return False, f"serve exited early with code {proc.returncode}", last_detail
        ok, detail = probe_health(base_url, expected_version, timeout=1.0)
        last_detail = detail
        if ok:
            return True, detail, last_detail
        _sleep_briefly()
    return False, f"health did not become ready within {timeout:.0f}s", last_detail


def _serve_query_guard(base_url: str) -> Check:
    started = time.monotonic()
    try:
        resp = request_json(base_url + "/api/site/overview?unknown_smoke=1")
        if resp.error:
            raise CheckFailure(f"request failed: {resp.error}")
        if resp.status != 422:
            raise CheckFailure(f"unknown query parameter returned HTTP {resp.status}, expected 422", [resp.text[:300]])
        body = resp.json
        detail = body.get("detail") if isinstance(body, dict) else None
        unknown = detail.get("unknown") if isinstance(detail, dict) else None
        if not isinstance(unknown, list) or "unknown_smoke" not in unknown:
            raise CheckFailure("422 body does not name the unknown query parameter", [resp.text[:300]])
        return Check("serve.query-guard", True, "unknown query parameter rejected with 422", [],
                     time.monotonic() - started)
    except CheckFailure as exc:
        return Check("serve.query-guard", False, exc.summary, exc.details, time.monotonic() - started)
    except Exception as exc:
        return Check("serve.query-guard", False, f"check raised {type(exc).__name__}: {exc}", [],
                     time.monotonic() - started)


def _serve_policy_preview_edges(base_url: str) -> Check:
    started = time.monotonic()
    url = base_url + "/api/site/policies/{}/preview"
    try:
        valid = request_json(url.format("hard_gates"), method="POST", payload={"raw_yaml": "enabled: true\n"})
        if valid.status != 200 or not isinstance(valid.json, dict):
            raise CheckFailure(f"valid policy preview returned HTTP {valid.status}", [valid.text[:300]])
        if valid.json.get("ok") is not True or not valid.json.get("preview_text"):
            raise CheckFailure("valid policy preview did not return ok=true with preview_text", [valid.text[:300]])

        empty = request_json(url.format("user_preferences"), method="POST", payload={"raw_yaml": ""})
        if empty.status != 200 or not isinstance(empty.json, dict):
            raise CheckFailure(f"empty policy preview returned HTTP {empty.status}", [empty.text[:300]])
        if empty.json.get("ok") is not True or empty.json.get("override_fields") != []:
            raise CheckFailure("empty policy YAML was not handled as a no-override preview", [empty.text[:300]])

        malformed = request_json(
            url.format("user_preferences"), method="POST", payload={"raw_yaml": "a: [unclosed"}
        )
        if malformed.status != 200 or not isinstance(malformed.json, dict):
            raise CheckFailure(f"malformed policy preview returned HTTP {malformed.status}", [malformed.text[:300]])
        if malformed.json.get("ok") is not False or not malformed.json.get("issues"):
            raise CheckFailure("malformed policy YAML did not return ok=false with issues", [malformed.text[:300]])

        missing = request_json(url.format("user_preferences"), method="POST", payload={})
        if missing.status != 422:
            raise CheckFailure(
                f"policy preview without raw_yaml returned HTTP {missing.status}, expected 422", [missing.text[:300]]
            )

        very_long = "address_as: " + ("x" * OVERLONG_YAML_CHARS) + "\n"
        long_started = time.monotonic()
        overlong = request_json(
            url.format("user_preferences"),
            method="POST",
            payload={"raw_yaml": very_long},
            timeout=15.0,
        )
        long_elapsed = time.monotonic() - long_started
        if overlong.error:
            raise CheckFailure(f"overlong policy preview request failed: {overlong.error}")
        if overlong.status != 200 or not isinstance(overlong.json, dict):
            raise CheckFailure(f"overlong policy preview returned HTTP {overlong.status}", [overlong.text[:300]])
        issues_text = json.dumps(overlong.json.get("issues") or [], ensure_ascii=False)
        if overlong.json.get("ok") is not False or str(YAML_LENGTH_LIMIT) not in issues_text:
            raise CheckFailure(
                "overlong policy YAML did not return a length-limit issue", [overlong.text[:300]]
            )
        return Check(
            "serve.policy-preview.edges",
            True,
            "valid/empty/malformed/missing-field/overlong policy YAML handled per contract",
            [f"overlong ({OVERLONG_YAML_CHARS} chars) rejected with a length-limit issue in {long_elapsed:.2f}s"],
            time.monotonic() - started,
        )
    except CheckFailure as exc:
        return Check("serve.policy-preview.edges", False, exc.summary, exc.details, time.monotonic() - started)
    except Exception as exc:
        return Check(
            "serve.policy-preview.edges", False, f"check raised {type(exc).__name__}: {exc}", [],
            time.monotonic() - started,
        )


def _session_count(base_url: str) -> int:
    resp = request_json(base_url + "/api/site/sessions")
    if resp.error:
        raise CheckFailure(f"GET /api/site/sessions failed: {resp.error}")
    if resp.status != 200 or not isinstance(resp.json, dict):
        raise CheckFailure(f"GET /api/site/sessions returned HTTP {resp.status}", [resp.text[:300]])
    sessions = resp.json.get("sessions")
    if not isinstance(sessions, list):
        raise CheckFailure("sessions response has no sessions array", [resp.text[:300]])
    return len(sessions)


def _serve_seed_repeat(base_url: str) -> Check:
    started = time.monotonic()
    try:
        first = request_json(base_url + "/api/site/seed", method="POST", timeout=20.0)
        if first.error or first.status != 200 or not isinstance(first.json, dict):
            raise CheckFailure(f"first seed failed: HTTP {first.status} {first.error} {first.text[:200]}".strip())
        if int(first.json.get("seeded") or 0) < 1:
            raise CheckFailure("first seed did not populate demo data", [first.text[:300]])
        count_after_first = _session_count(base_url)
        second = request_json(base_url + "/api/site/seed", method="POST", timeout=20.0)
        if second.error or second.status != 200 or not isinstance(second.json, dict):
            raise CheckFailure(f"second seed failed: HTTP {second.status} {second.error} {second.text[:200]}".strip())
        if second.json.get("seeded") != 0:
            raise CheckFailure("repeated seed was not idempotent", [second.text[:300]])
        count_after_second = _session_count(base_url)
        if count_after_second != count_after_first:
            raise CheckFailure(
                f"repeated seed changed session count: {count_after_first} -> {count_after_second}"
            )
        return Check(
            "serve.seed.repeat",
            True,
            f"POST /api/site/seed repeated: first seeded={first.json.get('seeded')}, second seeded=0, "
            f"sessions stable at {count_after_second}",
            [],
            time.monotonic() - started,
        )
    except CheckFailure as exc:
        return Check("serve.seed.repeat", False, exc.summary, exc.details, time.monotonic() - started)
    except Exception as exc:
        return Check("serve.seed.repeat", False, f"check raised {type(exc).__name__}: {exc}", [],
                     time.monotonic() - started)


def _serve_long_session_idempotent(base_url: str) -> Check:
    started = time.monotonic()
    try:
        body = {
            "client": "claude-code",
            "session_id": "smoke-long-1",
            "title": "x" * 20_000,
            "project": "generic",
        }
        before = _session_count(base_url)
        first = request_json(base_url + "/api/site/sessions", method="POST", payload=body, timeout=15.0)
        if first.error or first.status != 200 or not isinstance(first.json, dict):
            raise CheckFailure(f"overlong session registration failed: HTTP {first.status} {first.error}".strip())
        second = request_json(base_url + "/api/site/sessions", method="POST", payload=body, timeout=15.0)
        if second.error or second.status != 200 or not isinstance(second.json, dict):
            raise CheckFailure(f"repeated overlong session failed: HTTP {second.status} {second.error}".strip())
        first_session = first.json.get("session") or {}
        second_session = second.json.get("session") or {}
        if first_session.get("session_key") != "claude-code:smoke-long-1":
            raise CheckFailure(f"unexpected session_key {first_session.get('session_key')!r}")
        if first_session.get("session_key") != second_session.get("session_key"):
            raise CheckFailure("repeated session registration returned different session keys")
        after = _session_count(base_url)
        if after != before + 1:
            raise CheckFailure(f"repeated session registration added {after - before} row(s), expected 1")
        return Check(
            "serve.session.long-idempotent",
            True,
            "20k-char session registered twice: same session_key, exactly 1 row added",
            [],
            time.monotonic() - started,
        )
    except CheckFailure as exc:
        return Check("serve.session.long-idempotent", False, exc.summary, exc.details,
                     time.monotonic() - started)
    except Exception as exc:
        return Check("serve.session.long-idempotent", False, f"check raised {type(exc).__name__}: {exc}", [],
                     time.monotonic() - started)


def _serve_interrupt_cleanup(
    python_exe: str,
    base_url: str,
    port: int,
    proc: subprocess.Popen[str],
    base: Path,
) -> Check:
    started = time.monotonic()
    try:
        if not _kill_process_tree(proc):
            raise CheckFailure("serve process tree did not exit after interruption")
        if proc.poll() is None:
            raise CheckFailure("serve process is still alive after interruption")
        rc = proc.returncode

        deadline = time.monotonic() + 10.0
        port_open = True
        while time.monotonic() < deadline:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.settimeout(0.5)
                connect_code = sock.connect_ex(("127.0.0.1", port))
            if connect_code != 0:
                port_open = False
                break
            time.sleep(0.1)
        if port_open:
            raise CheckFailure(f"port {port} still accepting connections after interruption")

        db_path = base / "data" / "flywheel.db"
        if not db_path.is_file():
            raise CheckFailure("temp database is missing after serve termination")
        conn = sqlite3.connect(str(db_path))
        try:
            integrity = conn.execute("PRAGMA integrity_check").fetchone()
        finally:
            conn.close()
        if not integrity or str(integrity[0]).lower() != "ok":
            raise CheckFailure(f"sqlite integrity_check after termination: {integrity!r}")

        doctor_proc = run_cli(python_exe, base, ["doctor", "--json"])
        if doctor_proc.returncode != 0:
            raise CheckFailure(
                f"doctor after serve termination exited {doctor_proc.returncode}",
                [_tail((doctor_proc.stdout or "") + (doctor_proc.stderr or ""))],
            )
        try:
            report = json.loads(doctor_proc.stdout)
        except ValueError as exc:
            raise CheckFailure(f"doctor after termination output is not JSON: {exc}") from exc
        issues = validate_doctor_report(report, PACKAGE_VERSION)
        if issues:
            raise CheckFailure("doctor report after termination violates shape", issues)
        storage = next(
            (item for item in report.get("checks", []) if item.get("name") == "storage"), None
        )
        if not isinstance(storage, dict) or storage.get("status") != "PASS" or "sqlite ok" not in str(
            storage.get("detail", "")
        ):
            raise CheckFailure("storage check after termination is not healthy")
        return Check(
            "serve.interrupt.cleanup",
            True,
            f"interrupted process tree exited (code {rc}), port {port} closed, sqlite integrity_check=ok, doctor exit=0",
            [],
            time.monotonic() - started,
        )
    except CheckFailure as exc:
        return Check("serve.interrupt.cleanup", False, exc.summary, exc.details, time.monotonic() - started)
    except Exception as exc:
        return Check("serve.interrupt.cleanup", False, f"check raised {type(exc).__name__}: {exc}", [],
                     time.monotonic() - started)


def _run_serve_checks(python_exe: str) -> list[Check]:
    results: list[Check] = []
    tmp = tempfile.TemporaryDirectory(prefix="flywheel-smoke-serve-")
    base = Path(tmp.name)
    proc: subprocess.Popen[str] | None = None
    out_handle = None
    err_handle = None
    try:
        port = _free_port()
        out_path = base / "serve.stdout.log"
        err_path = base / "serve.stderr.log"
        out_handle = out_path.open("w", encoding="utf-8")
        err_handle = err_path.open("w", encoding="utf-8")
        command = cli_command(python_exe, base, ["serve", "--host", "127.0.0.1", "--port", str(port)])
        proc = subprocess.Popen(
            command,
            cwd=str(REPO_ROOT),
            env=_child_env(),
            stdout=out_handle,
            stderr=err_handle,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        base_url = f"http://127.0.0.1:{port}"
        health_started = time.monotonic()
        ready, detail, last_detail = _wait_for_health(proc, base_url, PACKAGE_VERSION, timeout=40.0)
        health_elapsed = time.monotonic() - health_started
        if not ready:
            err_handle.flush()
            results.append(
                Check(
                    "serve.health",
                    False,
                    f"serve did not become healthy: {detail}",
                    [f"last probe: {last_detail}", f"stderr tail: {_read_tail(err_path)}"],
                    health_elapsed,
                )
            )
            return results
        results.append(
            Check(
                "serve.health",
                True,
                f"GET /health ok ({detail})",
                [f"temp base-dir, free port {port}"],
                health_elapsed,
            )
        )
        results.append(_serve_query_guard(base_url))
        results.append(_serve_policy_preview_edges(base_url))
        results.append(_serve_seed_repeat(base_url))
        results.append(_serve_long_session_idempotent(base_url))
        results.append(_serve_interrupt_cleanup(python_exe, base_url, port, proc, base))
        return results
    except Exception as exc:
        results.append(Check("serve", False, f"serve checks raised {type(exc).__name__}: {exc}", [], 0.0))
        return results
    finally:
        _stop_process(proc)
        for handle in (out_handle, err_handle):
            try:
                if handle is not None:
                    handle.close()
            except Exception:
                pass
        try:
            tmp.cleanup()
        except OSError:
            pass


# ---------------------------------------------------------------- entry point


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the AI Flywheel runtime smoke verification.")
    parser.add_argument(
        "--python",
        default=os.environ.get("FLYWHEEL_PYTHON") or sys.executable,
        help="Python interpreter for the CLI / serve / MCP subprocesses (default: FLYWHEEL_PYTHON or this interpreter)",
    )
    parser.add_argument(
        "--controls-only",
        action="store_true",
        help="run only the positive controls that prove the checks can fail",
    )
    args = parser.parse_args(argv)
    python_exe = args.python

    print(f"AI Flywheel · runtime smoke verification · v{PACKAGE_VERSION}")
    print(f"python: {python_exe}")
    print(f"package: {Path(ai_flywheel.__file__).resolve()}")
    print("=" * 60)

    run_started = time.monotonic()
    control_started = time.monotonic()
    control_rows = run_positive_controls(PACKAGE_VERSION)
    controls_ok = all(row.ok for row in control_rows)
    controls_check = Check(
        "guardrails",
        controls_ok,
        f"{sum(1 for row in control_rows if row.ok)}/{len(control_rows)} positive control(s) held",
        [
            f"{'ok' if row.ok else 'FAIL'} {row.id}: {row.summary}"
            for row in control_rows
        ],
        time.monotonic() - control_started,
    )
    print(controls_check.render())

    if args.controls_only:
        print("=" * 60)
        if controls_ok:
            print(f"OK: {len(control_rows)} positive control(s) held in {time.monotonic() - run_started:.2f}s.")
            return 0
        print(f"FAILED: {sum(1 for row in control_rows if not row.ok)} positive control(s) did not hold.")
        return 1

    if not controls_ok:
        print("=" * 60)
        print("FAILED: positive controls did not hold; real smoke checks were not run.")
        return 1

    checks: list[Check] = [controls_check]

    def run_named(name: str, func: Callable[[str], Check]) -> None:
        started = time.monotonic()
        try:
            result = func(python_exe)
        except Exception as exc:
            result = Check(name, False, f"check raised {type(exc).__name__}: {exc}", [], time.monotonic() - started)
        checks.append(result)

    run_named("cli.doctor.fresh", _check_cli_doctor_fresh)
    run_named("cli.config.inputs", _check_cli_config_inputs)
    run_named("cli.knowledge-root.fail-closed", _check_cli_missing_knowledge_root)
    run_named("mcp.stdio", _check_mcp_stdio)
    try:
        serve_results = _run_serve_checks(python_exe)
    except Exception as exc:
        serve_results = [Check("serve", False, f"serve checks raised {type(exc).__name__}: {exc}", [], 0.0)]
    checks.extend(serve_results)

    print("=" * 60)
    for check in checks[1:]:
        print(check.render())
    print("=" * 60)
    failed = [check for check in checks if not check.ok]
    total_elapsed = time.monotonic() - run_started
    if failed:
        print(
            f"FAILED: {len(failed)}/{len(checks)} check(s) did not pass: "
            f"{', '.join(check.name for check in failed)} ({total_elapsed:.2f}s)"
        )
        return 1
    print(f"OK: {len(checks)} check(s) passed in {total_elapsed:.2f}s.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
