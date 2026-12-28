"""Positive controls and payload validators behind ``scripts/verify_smoke.py``.

The runtime smoke script may only pass when its checks can also fail: an unreachable
port, a stub returning HTTP 500, a stub returning the wrong shape or version and a
non-JSON stub must all make the health probe fail, while a valid stub lets it pass.
These tests pin those controls, the payload validators and the isolation of child
processes without starting the real serve or MCP processes.
"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"


def _load_module(name: str, path: Path) -> Any:
    existing = sys.modules.get(name)
    if existing is not None:
        return existing
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


smoke = _load_module("flywheel_verify_smoke", SCRIPTS_DIR / "verify_smoke.py")


# ---------------------------------------------------------------- positive controls


def test_positive_controls_hold_and_include_failure_controls():
    rows = smoke.run_positive_controls(smoke.PACKAGE_VERSION)
    assert len(rows) >= 10
    assert all(row.ok for row in rows), [f"{row.id}: {row.summary}" for row in rows if not row.ok]
    ids = {row.id for row in rows}
    assert {
        "health.valid.clean-control",
        "health.unreachable.must-fail",
        "health.http-500.must-fail",
        "health.wrong-shape.must-fail",
        "health.wrong-version.must-fail",
        "health.non-json.must-fail",
        "doctor.valid.clean-control",
        "doctor.wrong-shape.must-fail",
        "mcp.initialize.valid.clean-control",
        "mcp.initialize.wrong-server.must-fail",
    } <= ids


def test_a_broken_positive_control_fails_the_controls_only_run(monkeypatch: pytest.MonkeyPatch, capsys):
    monkeypatch.setattr(
        smoke,
        "run_positive_controls",
        lambda expected_version: [smoke.ControlRow("health.fake", False, "expected=pass, observed=fail")],
    )
    assert smoke.main(["--controls-only"]) == 1
    output = capsys.readouterr().out
    assert "FAIL] guardrails" in output
    assert "FAILED" in output


def test_controls_only_run_exits_zero(capsys):
    assert smoke.main(["--controls-only"]) == 0
    output = capsys.readouterr().out
    assert "positive control(s) held" in output


# ---------------------------------------------------------------- payload validators


def test_health_payload_requires_status_version_and_started_at():
    good = {
        "status": "ok",
        "version": smoke.PACKAGE_VERSION,
        "started_at": "2026-01-01T00:00:00+08:00",
    }
    assert smoke.validate_health_payload(good, smoke.PACKAGE_VERSION) == []
    assert smoke.validate_health_payload([], smoke.PACKAGE_VERSION)
    assert smoke.validate_health_payload({**good, "status": "degraded"}, smoke.PACKAGE_VERSION)
    assert smoke.validate_health_payload({**good, "version": "0.0.0"}, smoke.PACKAGE_VERSION)
    assert smoke.validate_health_payload({**good, "started_at": ""}, smoke.PACKAGE_VERSION)
    assert smoke.validate_health_payload({**good, "started_at": None}, smoke.PACKAGE_VERSION)


def test_doctor_report_requires_a_full_healthy_shape():
    good = smoke._clean_doctor_report()
    assert smoke.validate_doctor_report(good, smoke.PACKAGE_VERSION) == []
    assert smoke.validate_doctor_report({"ok": True}, smoke.PACKAGE_VERSION)
    assert smoke.validate_doctor_report({**good, "ok": False}, smoke.PACKAGE_VERSION)
    assert smoke.validate_doctor_report({**good, "version": "0.0.0"}, smoke.PACKAGE_VERSION)
    assert smoke.validate_doctor_report({**good, "counts": {"PASS": 7, "WARN": 0, "FAIL": 1}}, smoke.PACKAGE_VERSION)
    without_storage = {
        **good,
        "checks": [check for check in good["checks"] if check["name"] != "storage"],
    }
    assert smoke.validate_doctor_report(without_storage, smoke.PACKAGE_VERSION)


def test_mcp_initialize_requires_server_identity_and_capabilities():
    good = smoke._clean_mcp_initialize()
    assert smoke.validate_mcp_initialize(good, smoke.PACKAGE_VERSION) == []
    wrong_name = json.loads(json.dumps(good))
    wrong_name["result"]["serverInfo"]["name"] = "another-server"
    assert smoke.validate_mcp_initialize(wrong_name, smoke.PACKAGE_VERSION)
    wrong_version = json.loads(json.dumps(good))
    wrong_version["result"]["serverInfo"]["version"] = "0.0.0"
    assert smoke.validate_mcp_initialize(wrong_version, smoke.PACKAGE_VERSION)
    missing_caps = json.loads(json.dumps(good))
    del missing_caps["result"]["capabilities"]["tools"]
    assert smoke.validate_mcp_initialize(missing_caps, smoke.PACKAGE_VERSION)
    assert smoke.validate_mcp_initialize({"jsonrpc": "2.0", "error": {"code": -1}}, smoke.PACKAGE_VERSION)


# ---------------------------------------------------------------- probe with stubs


def test_health_probe_passes_a_valid_stub_and_fails_bad_stubs():
    valid = {
        "status": "ok",
        "version": smoke.PACKAGE_VERSION,
        "started_at": "2026-01-01T00:00:00+08:00",
    }
    routes = {
        "/ok/health": (200, "application/json", json.dumps(valid).encode("utf-8")),
        "/http500/health": (500, "application/json", b'{"detail":"stub failure"}'),
        "/wrongshape/health": (200, "application/json", b'{"status":"ok"}'),
        "/wrongversion/health": (
            200,
            "application/json",
            json.dumps({**valid, "version": "0.0.0"}).encode("utf-8"),
        ),
        "/nonjson/health": (200, "text/plain", b"not json"),
    }
    with smoke._stub_server(routes) as base_url:
        assert smoke.probe_health(base_url + "/ok", smoke.PACKAGE_VERSION)[0] is True
        for mode in ("http500", "wrongshape", "wrongversion", "nonjson"):
            ok, detail = smoke.probe_health(base_url + "/" + mode, smoke.PACKAGE_VERSION)
            assert ok is False, f"{mode} must fail the health probe"
            assert detail


def test_health_probe_fails_when_no_service_is_listening():
    ok, detail = smoke.probe_health(f"http://127.0.0.1:{smoke._closed_port()}", smoke.PACKAGE_VERSION, timeout=0.3)
    assert ok is False
    assert detail


# ---------------------------------------------------------------- isolation helpers


def test_child_env_scrubs_local_flywheel_configuration(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("FLYWHEEL_CONFIG", "placeholder.yaml")
    monkeypatch.setenv("FLYWHEEL_WEBHOOK_SECRET", "placeholder")
    monkeypatch.setenv("FLYWHEEL_MODEL_EXECUTION_ENABLED", "true")
    env = smoke._child_env()
    assert not [key for key in env if key.upper().startswith("FLYWHEEL_")]
    python_path = env["PYTHONPATH"].split(os.pathsep)
    assert Path(python_path[0]).resolve() == (REPO_ROOT / "backend").resolve()
    assert env["PYTHONIOENCODING"] == "utf-8"


def test_cli_command_puts_global_options_before_the_subcommand(tmp_path: Path):
    command = smoke.cli_command(
        "python-placeholder", tmp_path, ["doctor", "--json"], config_path=tmp_path / "flywheel.yaml"
    )
    assert command[:4] == ["python-placeholder", "-m", "ai_flywheel.cli", "--base-dir"]
    subcommand_index = command.index("doctor")
    assert command.index("--config") < subcommand_index
    assert command.index("--base-dir") < subcommand_index
    assert command[subcommand_index:] == ["doctor", "--json"]


# ---------------------------------------------------------------- cli.config.inputs check


def _fake_config_input_cli(*, write_on_empty: str | None):
    """A `run_cli` stand-in for `_check_cli_config_inputs`: valid empty-config doctor, clean bad-YAML failure."""

    def run_cli(python_exe, base_dir, args, *, config_path=None, timeout=60.0):
        if Path(config_path).name == "empty.yaml":
            if write_on_empty is not None:
                (Path(base_dir) / write_on_empty).write_text("created", encoding="utf-8")
            return subprocess.CompletedProcess(
                args=args,
                returncode=0,
                stdout=json.dumps(smoke._clean_doctor_report()),
                stderr="",
            )
        return subprocess.CompletedProcess(
            args=args,
            returncode=1,
            stdout="",
            stderr="cannot load configuration: invalid YAML\n",
        )

    return run_cli


def test_cli_config_inputs_passes_when_doctor_writes_no_files(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(smoke, "run_cli", _fake_config_input_cli(write_on_empty=None))
    check = smoke._check_cli_config_inputs("python-placeholder")
    assert check.name == "cli.config.inputs"
    assert check.ok is True, check.summary
    assert "no files created" in check.summary


def test_cli_config_inputs_fails_when_empty_config_doctor_creates_a_file(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(smoke, "run_cli", _fake_config_input_cli(write_on_empty="doctor-created.db"))
    check = smoke._check_cli_config_inputs("python-placeholder")
    assert check.name == "cli.config.inputs"
    assert check.ok is False
    assert "empty config check created files:" in check.summary
    assert "doctor-created.db" in check.summary
