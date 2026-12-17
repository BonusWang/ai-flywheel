"""Config explain CLI, retired config/table cleanup, and public-export removal contract tests.

Covers:
1. ``flywheel config explain`` reports the value in force, where it came from, and
   never a credential;
2. a ``flywheel.yaml`` written before v1.0 (it still names ``git_closure``) loads and
   starts, and loses the retired keys at the next save;
3. ``retry_counters`` is in no new store and leaves an old one on the next start;
4. the unused public-snapshot showcase exports and their helpers are gone (while
   the standalone About page and ``/api/site/about`` remain available).
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from ai_flywheel import __version__, cli
from ai_flywheel.adapters.delivery import DeliveryAdapter
from ai_flywheel.app import create_app
from ai_flywheel.config import (
    EXPLAINED_KEYS,
    EXPLAINED_SECRET_KEYS,
    FlywheelConfig,
    _leaf_paths,
    load_config,
)
from ai_flywheel.core.policies import PolicyEngine
from ai_flywheel.core.publication import PublicationLayer
from ai_flywheel.models import WorkflowRunRecord
from ai_flywheel.runtime import FlywheelRuntime
from ai_flywheel.storage.db import FlywheelDB

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND = REPO_ROOT / "backend" / "ai_flywheel"
FRONTEND_SRC = REPO_ROOT / "frontend" / "src"

# Credentials that read as fixtures; none of them opens anything.
FAKE_API_KEY = "sk-dummy-not-a-real-key-000000"
FAKE_ASSIGNED_TOKEN = "dummy-not-a-real-token-value"
FAKE_WEBHOOK_SECRET = "dummy-not-a-real-webhook-secret"
FAKE_LOGIN_URL = "https://dummy-user:dummy-not-a-real-password@example.invalid/v1"

# What a flywheel.yaml written before v1.0 still holds: the Git closure block and its valve.
RETIRED_KEYS_YAML = (
    "delivery:\n"
    "  local_portal: false\n"
    "  git_closure:\n"
    "    enabled: true\n"
    "    remote: origin\n"
    "    branch: main\n"
    "safety_valves:\n"
    "  git_closure_enabled: true\n"
    "  auto_approve_writes: true\n"
)


def _my_environment_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """Drop whatever the shell sets, so a source is this test's or nobody's."""
    for name in list(os.environ):
        if name.startswith("FLYWHEEL_"):
            monkeypatch.delenv(name, raising=False)


def _explain(capsys, config_path: Path, *flags: str) -> tuple[int, str, str]:
    rc = cli.main(["--config", str(config_path), "config", "explain", *flags])
    captured = capsys.readouterr()
    return rc, captured.out, captured.err


def _write_config(tmp_path: Path, document: dict) -> Path:
    config_path = tmp_path / "flywheel.yaml"
    config_path.write_text(yaml.safe_dump(document), encoding="utf-8")
    return config_path


def _tables(db_path: Path) -> set[str]:
    with closing(sqlite3.connect(db_path)) as conn:
        return {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


# ---------------------------------------------------------------- 1. config explain


def test_config_explain_reports_the_value_in_force_and_where_it_came_from(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
):
    _my_environment_only(monkeypatch)
    config_path = _write_config(
        tmp_path,
        {
            "server": {"port": 8123},
            "workflow": {"approval_mode": "smart", "schedule_enabled": True},
            "safety_valves": {"workflow_enabled": False, "cli_execution_enabled": False},
            "runner": {
                "mode": "api",
                "api": {"base_url": "https://example.invalid/v1", "model": "example-model"},
            },
        },
    )
    monkeypatch.setenv("FLYWHEEL_WORKFLOW_ENABLED", "true")
    monkeypatch.setenv("FLYWHEEL_AUTO_APPROVE_WRITES", "1")
    monkeypatch.setenv("FLYWHEEL_WEBHOOK_SECRET", FAKE_WEBHOOK_SECRET)

    rc, out, _ = _explain(capsys, config_path, "--json")

    assert rc == 0
    report = json.loads(out)
    assert report["version"] == __version__
    assert report["config_path"] == str(config_path.resolve())
    assert report["base_dir"] == str(tmp_path.resolve())
    items = {item["key"]: item for item in report["items"]}
    assert list(items) == list(EXPLAINED_KEYS)
    assert {item["source"] for item in items.values()} == {"default", "yaml", "env"}
    expected = {
        "server.port": (8123, "yaml"),
        "workflow.approval_mode": ("smart", "yaml"),
        "workflow.schedule_enabled": (True, "yaml"),
        "runner.mode": ("api", "yaml"),
        "runner.api.base_url": ("https://example.invalid/v1", "yaml"),
        "runner.api.model": ("example-model", "yaml"),
        "workflow.daily_cron": ("0 20 * * *", "default"),
        "runner.api.review_model": ("", "default"),
        # The environment is applied after the file, so it wins over it.
        "safety_valves.workflow_enabled": (True, "env"),
        "safety_valves.auto_approve_writes": (True, "env"),
        # Left out of the file, the tri-state valve runs with the one next to it.
        "safety_valves.model_execution_enabled": (False, "yaml"),
        "delivery.webhook.secret": ("configured", "env"),
        "runner.api.api_key": ("empty", "default"),
    }
    assert {key: (items[key]["value"], items[key]["source"]) for key in expected} == expected


def test_the_tri_state_valve_is_reported_with_the_value_it_runs_with(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
):
    _my_environment_only(monkeypatch)
    valve_key = "safety_valves.model_execution_enabled"

    def valve(config_path: Path) -> tuple[object, str]:
        rc, out, _ = _explain(capsys, config_path, "--json")
        assert rc == 0
        item = next(item for item in json.loads(out)["items"] if item["key"] == valve_key)
        return item["value"], item["source"]

    no_file = tmp_path / "flywheel.yaml"
    # Unset with no file and no environment: the default of the valve it follows.
    assert valve(no_file) == (True, "default")
    # Unset with that valve set from the environment: its value, and its source.
    monkeypatch.setenv("FLYWHEEL_CLI_EXECUTION_ENABLED", "false")
    assert valve(no_file) == (False, "env")
    # Set itself, in the file: its own value, whatever the valve it follows says.
    assert valve(_write_config(tmp_path, {"safety_valves": {"model_execution_enabled": True}})) == (True, "yaml")


def test_config_explain_never_prints_a_credential(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys):
    _my_environment_only(monkeypatch)
    monkeypatch.setenv("FLYWHEEL_WEBHOOK_SECRET", FAKE_WEBHOOK_SECRET)
    config_path = _write_config(
        tmp_path,
        {
            "runner": {
                "mode": "cli",
                "api": {"api_key": FAKE_API_KEY, "base_url": FAKE_LOGIN_URL},
                "cli": {"command": f"my-runner --token={FAKE_ASSIGNED_TOKEN}"},
            },
        },
    )
    credentials = (FAKE_API_KEY, FAKE_ASSIGNED_TOKEN, FAKE_WEBHOOK_SECRET, "dummy-not-a-real-password")
    hidden = ("runner.api.api_key", "runner.cli.command", "runner.api.base_url", "delivery.webhook.secret")

    rc, out, _ = _explain(capsys, config_path, "--json")

    assert rc == 0
    assert not any(credential in out for credential in credentials), out
    items = {item["key"]: item for item in json.loads(out)["items"]}
    assert {key: items[key]["value"] for key in hidden} == dict.fromkeys(hidden, "configured")
    # A value that is no credential stays readable, and so does where each one came from.
    assert (items["runner.mode"]["value"], items["runner.mode"]["source"]) == ("cli", "yaml")
    assert (items["runner.cli.command"]["source"], items["delivery.webhook.secret"]["source"]) == ("yaml", "env")

    # The table says the same thing as the JSON.
    rc, out, _ = _explain(capsys, config_path)

    assert rc == 0
    assert not any(credential in out for credential in credentials), out
    rows = {line.split()[1]: line for line in out.splitlines()[4:]}
    assert list(rows) == list(EXPLAINED_KEYS)
    assert rows["runner.mode"].startswith("yaml") and rows["runner.mode"].endswith(" cli")
    assert rows["runner.api.api_key"].startswith("yaml") and rows["runner.api.api_key"].endswith(" configured")
    assert rows["delivery.webhook.secret"].startswith("env")


def test_config_explain_reads_the_file_and_opens_nothing_else(tmp_path: Path, capsys):
    config_path = _write_config(tmp_path, {"server": {"data_dir": "./state"}})

    rc, _, _ = _explain(capsys, config_path, "--json")

    assert rc == 0
    assert not (tmp_path / "state").exists()

    # In a fresh interpreter: the command does not even import the server stack.
    code = (
        "import json, sys\n"
        "from ai_flywheel import cli\n"
        "rc = cli.main(['--config', sys.argv[1], 'config', 'explain'])\n"
        "stack = ('ai_flywheel.runtime', 'ai_flywheel.storage.db', 'ai_flywheel.app')\n"
        "print(json.dumps({'rc': rc, 'loaded': sorted(name for name in stack if name in sys.modules)}))\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code, str(config_path)], capture_output=True, text=True, encoding="utf-8", check=True
    )
    assert json.loads(proc.stdout.strip().splitlines()[-1]) == {"rc": 0, "loaded": []}

    # A file that does not validate is reported without quoting the credential it holds.
    config_path.write_text(f"server:\n  port: {FAKE_API_KEY}\n", encoding="utf-8")

    rc, out, err = _explain(capsys, config_path, "--json")

    assert rc == 1
    assert out == "" and "cannot load configuration" in err
    assert FAKE_API_KEY not in err


def test_every_explained_key_is_a_leaf_of_the_configuration():
    leaves = _leaf_paths(FlywheelConfig().model_dump())
    assert set(EXPLAINED_KEYS) <= leaves
    assert EXPLAINED_SECRET_KEYS <= set(EXPLAINED_KEYS)


# ---------------------------------------------------------------- 2. the retired keys


def test_a_flywheel_yaml_with_the_retired_keys_still_loads_and_starts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    shutil.copytree(REPO_ROOT / "profile", tmp_path / "profile")
    config_path = tmp_path / "flywheel.yaml"
    config_path.write_text(RETIRED_KEYS_YAML, encoding="utf-8")
    monkeypatch.setenv("FLYWHEEL_GIT_CLOSURE_ENABLED", "true")

    cfg = load_config(config_path=config_path)

    assert "git_closure" not in cfg.delivery.model_dump()
    assert "git_closure_enabled" not in cfg.safety_valves.model_dump()
    # The keys next to the retired ones keep their meaning.
    assert cfg.delivery.local_portal is False
    assert cfg.safety_valves.auto_approve_writes is True

    rt = FlywheelRuntime.create(config_path=config_path, skip_fts_sync=True)
    with TestClient(create_app(runtime=rt, process_role="cli")) as client:
        assert client.get("/health").status_code == 200
    # A batch that asked for a Git closure delivers through the channels that are left.
    report = rt.delivery.deliver(WorkflowRunRecord(run_id="run-1", trigger="test"), [])
    assert report == {"local_portal": "SKIPPED", "webhook": "SKIPPED", "feishu_cli": "SKIPPED"}

    # The next save — here the one the settings page makes — drops the retired keys.
    rt.update_runtime_config({"workflow": {"approval_mode": "smart"}})

    saved = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    assert set(saved["delivery"]) == {"local_portal", "webhook", "feishu_cli"}
    assert "git_closure_enabled" not in saved["safety_valves"]
    assert load_config(config_path=config_path).workflow.approval_mode == "smart"


def test_the_example_configuration_loads_and_names_no_retired_key():
    loaded = yaml.safe_load((REPO_ROOT / "flywheel.yaml.example").read_text(encoding="utf-8"))
    FlywheelConfig.model_validate(loaded)
    assert "git_closure" not in loaded["delivery"]
    assert "git_closure_enabled" not in loaded["safety_valves"]


# ---------------------------------------------------------------- 3. the dead table


def test_retry_counters_is_in_no_new_store_and_leaves_an_old_one(tmp_path: Path):
    fresh = tmp_path / "fresh.db"
    FlywheelDB(fresh)
    assert "retry_counters" not in _tables(fresh)

    old = tmp_path / "old" / "flywheel.db"
    FlywheelDB(old)
    # What a store written before the counter moved into memory still holds: the table
    # of the old schema, and a count an older build kept there.
    with closing(sqlite3.connect(old)) as conn:
        conn.execute(
            "CREATE TABLE retry_counters (counter_key TEXT PRIMARY KEY, count INTEGER NOT NULL DEFAULT 0,"
            " updated_at TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT '2026-11-01T00:00:00+08:00')"
        )
        conn.execute("INSERT INTO retry_counters (counter_key, count, updated_at) VALUES ('codex:s:t', 3, 'x')")
        conn.commit()
    assert "retry_counters" in _tables(old)

    FlywheelDB(old)
    assert "retry_counters" not in _tables(old)
    FlywheelDB(old)  # idempotent: the next start finds nothing to drop
    assert "retry_counters" not in _tables(old)

    assert not hasattr(FlywheelDB, "bump_retry_counter")
    assert "retry_counters" not in (REPO_ROOT / "docs" / "schema.sql").read_text(encoding="utf-8")


# ---------------------------------------------------------------- 4. the showcase


def test_the_showcase_exports_and_dead_helpers_are_gone(capsys):
    from ai_flywheel.core import publication as pub_mod

    for owner, name in (
        (PublicationLayer, "export_public_snapshot"),
        (PolicyEngine, "list_public_default_policies"),
        (PolicyEngine, "migrate_legacy_overrides"),
        (PolicyEngine, "update_policy"),
        (DeliveryAdapter, "_git_closure"),
        (DeliveryAdapter, "_publish_commit"),
        (pub_mod, "public_rule"),
        (pub_mod, "public_run"),
        (pub_mod, "public_retro"),
    ):
        assert not hasattr(owner, name), name

    with pytest.raises(SystemExit):
        cli.main(["export-public"])
    assert "invalid choice: 'export-public'" in capsys.readouterr().err

    routes = (BACKEND / "routes" / "overview.py").read_text(encoding="utf-8")
    for path in ("/api/v1/about", "/api/v1/public-snapshot", "/api/v1/overview", "/api/site/settings"):
        assert path not in routes

    site_yaml = yaml.safe_load((REPO_ROOT / "profile" / "site.yaml").read_text(encoding="utf-8"))
    assert "loop_steps" not in site_yaml

    # Backend `/api/site/about` stays available for compatibility while the retired
    # standalone `AboutPage.tsx` and `FlywheelRiver.tsx` surfaces are removed in the
    # 4-space console (with `/about` redirecting cleanly to `/`).
    assert hasattr(PublicationLayer, "get_about_payload")
    assert "/api/site/about" in routes
    assert not (FRONTEND_SRC / "pages" / "AboutPage.tsx").exists()
    assert not (FRONTEND_SRC / "components" / "FlywheelRiver.tsx").exists()
    app = (FRONTEND_SRC / "App.tsx").read_text(encoding="utf-8").replace("\r\n", "\n")
    assert "clean === '/about'" in app
    assert "page: 'home'" in app
