#!/usr/bin/env python
"""Self-contained isolated verification harness for AI Flywheel.

Subcommands:
    launch   --run-id <id> [--port 0] [--seed] --evidence-dir <dir>
    doctor   --state <instance.json>
    drive    --state <instance.json> --feature <name|all>
    cleanup  --state <instance.json>

Never touches the user's shared port 8765 or repo-local ./data/.
Kills only the exact PID tree launched by this run and preserves proof artifacts.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

REPO_ROOT = Path(__file__).resolve().parents[4]
if str(REPO_ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "backend"))

from ai_flywheel import __version__


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        proc = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        return f'"{pid}"' in (proc.stdout or "")
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _kill_pid_tree(pid: int) -> None:
    if pid <= 0 or not _pid_alive(pid):
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    else:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            return
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and _pid_alive(pid):
            time.sleep(0.1)
        if _pid_alive(pid):
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def _load_state(state_path: Path) -> dict[str, Any]:
    return json.loads(state_path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------- launch


def cmd_launch(args: argparse.Namespace) -> int:
    run_id = args.run_id.strip()
    if not run_id:
        print("ERROR: --run-id must be non-empty", file=sys.stderr)
        return 2

    port = int(args.port) if args.port else _free_port()
    base_dir = Path(tempfile.mkdtemp(prefix=f"ai-flywheel-verify-{run_id}-")).resolve()
    evidence_dir = Path(args.evidence_dir).resolve()
    evidence_dir.mkdir(parents=True, exist_ok=True)

    shutil.copytree(REPO_ROOT / "profile", base_dir / "profile")
    cfg_text = (
        f"server:\n"
        f"  host: '127.0.0.1'\n"
        f"  port: {port}\n"
        f"  data_dir: './data'\n"
        f"knowledge_sink:\n"
        f"  type: 'builtin_kb'\n"
        f"  root: './data/knowledge'\n"
        f"  wiki_gate_enabled: false\n"
        f"workflow:\n"
        f"  schedule_enabled: false\n"
        f"  approval_mode: 'always'\n"
        f"runner:\n"
        f"  mode: 'dry_run'\n"
        f"safety_valves:\n"
        f"  auto_approve_writes: false\n"
    )
    (base_dir / "flywheel.yaml").write_text(cfg_text, encoding="utf-8", newline="\n")

    log_path = evidence_dir / "server.log"
    cmd = [
        sys.executable,
        "-m",
        "ai_flywheel.cli",
        "--base-dir",
        str(base_dir),
        "serve",
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
    ]
    if args.seed:
        cmd.append("--seed")

    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO_ROOT / "backend")
    env["PYTHONUTF8"] = "1"
    log_fh = log_path.open("w", encoding="utf-8")
    kwargs: dict[str, Any] = {
        "cwd": str(REPO_ROOT),
        "stdout": log_fh,
        "stderr": subprocess.STDOUT,
        "env": env,
    }
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP

    proc = subprocess.Popen(cmd, **kwargs)
    log_fh.close()

    url = f"http://127.0.0.1:{port}"
    core_card = base_dir / "data" / "FLYWHEEL-CORE.md"
    deadline = time.monotonic() + float(args.timeout)
    health_payload: dict[str, Any] | None = None

    while time.monotonic() < deadline:
        if proc.poll() is not None:
            print(f"ERROR: server exited early with code {proc.returncode}; see {log_path}", file=sys.stderr)
            shutil.rmtree(base_dir, ignore_errors=True)
            return 1
        try:
            resp = httpx.get(f"{url}/health", timeout=1.5)
            if resp.status_code == 200 and core_card.is_file():
                health_payload = resp.json()
                break
        except httpx.HTTPError:
            pass
        time.sleep(0.3)

    if health_payload is None:
        _kill_pid_tree(proc.pid)
        shutil.rmtree(base_dir, ignore_errors=True)
        print(f"ERROR: server did not reach ready state within {args.timeout}s; see {log_path}", file=sys.stderr)
        return 1

    state = {
        "run_id": run_id,
        "pid": proc.pid,
        "port": port,
        "url": url,
        "base_dir": str(base_dir),
        "evidence_dir": str(evidence_dir),
        "server_log": str(log_path),
        "version": health_payload.get("version"),
        "started_at": health_payload.get("started_at"),
        "launched_at_utc": _utc_now(),
    }
    state_path = evidence_dir / "instance.json"
    _write_json(state_path, state)
    print(json.dumps(state, ensure_ascii=False, indent=2))
    return 0


# ---------------------------------------------------------------- doctor


def cmd_doctor(args: argparse.Namespace) -> int:
    state = _load_state(Path(args.state))
    url = state["url"]
    pid = int(state["pid"])
    base_dir = Path(state["base_dir"])
    checks: list[dict[str, Any]] = []

    alive = _pid_alive(pid)
    checks.append({"check": "pid_alive", "ok": alive, "pid": pid})

    health_ok = False
    version_ok = False
    health_body: Any = None
    try:
        r = httpx.get(f"{url}/health", timeout=3.0)
        health_body = r.json() if r.status_code == 200 else r.text
        health_ok = r.status_code == 200 and isinstance(health_body, dict) and health_body.get("status") == "ok"
        version_ok = health_ok and health_body.get("version") == __version__
    except Exception as exc:
        health_body = str(exc)
    checks.append({"check": "health_200", "ok": health_ok, "detail": health_body})
    checks.append({"check": "version_parity", "ok": version_ok, "expected": __version__})

    core_card_ok = (base_dir / "data" / "FLYWHEEL-CORE.md").is_file()
    checks.append({"check": "core_card_present", "ok": core_card_ok})

    retired_v1 = httpx.get(f"{url}/api/v1/overview", timeout=3.0).status_code == 404 if health_ok else False
    retired_settings = httpx.get(f"{url}/api/site/settings", timeout=3.0).status_code == 404 if health_ok else False
    checks.append({"check": "retired_routes_404", "ok": retired_v1 and retired_settings})

    spa_ok = False
    if health_ok:
        r_spa = httpx.get(f"{url}/", timeout=3.0)
        spa_ok = r_spa.status_code == 200 and "<html" in r_spa.text.lower()
    checks.append({"check": "spa_served", "ok": spa_ok})

    all_ok = all(item["ok"] for item in checks)
    report = {"ok": all_ok, "url": url, "checked_at_utc": _utc_now(), "checks": checks}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if all_ok else 1


# ---------------------------------------------------------------- feature drivers


def _drive_policy_yaml_editor(client: httpx.Client, state: dict[str, Any]) -> dict[str, Any]:
    base_dir = Path(state["base_dir"])
    steps: list[dict[str, Any]] = []

    r_list = client.get("/api/site/policies")
    assert r_list.status_code == 200
    policies = r_list.json()["policies"]
    assert "anti_laziness" in policies
    steps.append({"step": "list_policies", "status": r_list.status_code, "keys": sorted(policies.keys())})

    # Preview valid override with block scalar and confirm zero disk write
    yaml_override = "enabled: true\nbaseline:\n  rules:\n    - |\n      Verify every claim with real execution evidence.\n"
    r_prev = client.post("/api/site/policies/anti_laziness/preview", json={"raw_yaml": yaml_override})
    assert r_prev.status_code == 200 and r_prev.json()["ok"] is True
    override_file = base_dir / "data" / "policies" / "anti_laziness.yaml"
    assert not override_file.exists(), "preview must never write disk"
    steps.append({"step": "preview_valid_readonly", "status": r_prev.status_code, "ok": True, "disk_absent": True})

    # Preview duplicate YAML key -> rejected (ok=False)
    dup_yaml = "enabled: true\nenabled: false\n"
    r_dup = client.post("/api/site/policies/anti_laziness/preview", json={"raw_yaml": dup_yaml})
    assert r_dup.status_code == 200 and r_dup.json()["ok"] is False
    steps.append({"step": "preview_duplicate_key_rejected", "status": r_dup.status_code, "ok": False})

    # Save override via PUT, read back disk bytes (LF-only) and GET
    r_put = client.put("/api/site/policies/anti_laziness", json={"raw_yaml": yaml_override})
    assert r_put.status_code == 200
    assert override_file.is_file()
    raw_bytes = override_file.read_bytes()
    assert b"\r\n" not in raw_bytes
    r_get2 = client.get("/api/site/policies")
    assert r_get2.json()["policies"]["anti_laziness"]["_has_ui_override"] is True
    steps.append({"step": "save_and_readback", "status": r_put.status_code, "lf_only": True})

    # Reset via DELETE and verify file removed
    r_del = client.delete("/api/site/policies/anti_laziness")
    assert r_del.status_code == 200
    assert not override_file.exists()
    steps.append({"step": "delete_reset_cleanup", "status": r_del.status_code, "file_removed": True})

    return {"feature_id": "policy-yaml-editor", "entry_point": "/api/site/policies/*", "ok": True, "steps": steps}


def _drive_outcome_evidence_gate(client: httpx.Client, state: dict[str, Any]) -> dict[str, Any]:
    steps: list[dict[str, Any]] = []

    # 1. Reject empty-evidence real+pass
    r_bad = client.post(
        "/api/site/outcomes",
        json={
            "session_key": "codex:verify-gate-bad",
            "client": "codex",
            "status": "success",
            "summary": "missing evidence should fail",
            "checks": [{"name": "smoke", "result": "pass", "kind": "real", "evidence": []}],
        },
    )
    assert r_bad.status_code == 422
    steps.append({"step": "reject_empty_real_evidence", "status": r_bad.status_code})

    # 2. Accept valid real+pass with used_knowledge_paths and confirm SQLite round-trip
    doc_path = "lessons/2026-12-16-verify-smoke.md"
    r_ok = client.post(
        "/api/site/outcomes",
        json={
            "session_key": "codex:verify-gate-ok",
            "client": "codex",
            "status": "success",
            "summary": "verified with real proof",
            "checks": [{"name": "verify_harness", "result": "pass", "kind": "real", "evidence": ["HTTP 201"], "note": "isolated run"}],
            "used_knowledge_paths": [doc_path],
        },
    )
    assert r_ok.status_code == 201
    oid = r_ok.json()["outcome_id"]
    r_list = client.get("/api/site/outcomes?limit=20")
    assert r_list.status_code == 200
    found = next((o for o in r_list.json()["outcomes"] if o["outcome_id"] == oid), None)
    assert found is not None and found["used_knowledge_paths"] == [doc_path]
    steps.append({"step": "accept_and_roundtrip_used_knowledge_paths", "status": r_ok.status_code, "outcome_id": oid})

    return {"feature_id": "outcome-evidence-gate", "entry_point": "/api/site/outcomes", "ok": True, "steps": steps}


def _drive_distill_queue_and_runs(client: httpx.Client, state: dict[str, Any]) -> dict[str, Any]:
    steps: list[dict[str, Any]] = []

    # Register manual session -> lands in distill_queue
    r_reg = client.post(
        "/api/site/sessions",
        json={
            "client": "antigravity",
            "session_id": "verify-q-001",
            "title": "Verify queue ingress and dry-run batch",
            "project": "verify-demo",
            "summary": "Verify session lands in distill_queue and runs through P00-P07.",
            "content": "User: verify pipeline.\nAssistant: confirmed isolated queue admission and dry-run batch.",
            "tags": ["manual"],
        },
    )
    assert r_reg.status_code == 200
    steps.append({"step": "register_manual_session", "status": r_reg.status_code})

    r_q = client.get("/api/site/queue")
    assert r_q.status_code == 200
    items = r_q.json()["items"]
    queued = [i for i in items if i["session_key"] == "antigravity:verify-q-001"]
    assert queued, "manual session must appear in distill_queue"
    steps.append({"step": "verify_queue_inventory", "status": r_q.status_code, "matched": len(queued)})

    # Trigger dry-run P00-P07 batch synchronously
    r_run = client.post(
        "/api/site/runs",
        json={"phase": "daily", "session_keys": ["antigravity:verify-q-001"], "async_mode": False},
    )
    assert r_run.status_code in (200, 201)
    run_id = r_run.json()["run"]["run_id"]
    run_status = r_run.json()["run"]["status"]
    r_events = client.get(f"/api/site/runs/{run_id}/events")
    assert r_events.status_code == 200
    steps.append({"step": "run_dry_batch_and_read_events", "run_id": run_id, "run_status": run_status, "events": len(r_events.json().get("events", []))})

    # If paused for approval, cleanly reject to verify CANCELLED terminal contract
    if run_status == "AWAITING_APPROVAL":
        r_rej = client.post(f"/api/site/runs/{run_id}/reject", json={"reason": "verify harness cleanup"})
        assert r_rej.status_code == 200 and r_rej.json()["run"]["status"] == "CANCELLED"
        steps.append({"step": "reject_awaiting_run_cancelled", "status": r_rej.status_code})

    return {"feature_id": "distill-queue-and-runs", "entry_point": "/api/site/queue + /api/site/runs", "ok": True, "steps": steps}


def _drive_rule_governance_and_audit(client: httpx.Client, state: dict[str, Any]) -> dict[str, Any]:
    base_dir = Path(state["base_dir"])
    steps: list[dict[str, Any]] = []

    r_audit = client.get("/api/site/rules/audit")
    assert r_audit.status_code == 200
    audit_data = r_audit.json()
    assert "max_active_rules" in audit_data and "active_rules" in audit_data
    steps.append({"step": "http_rules_audit", "status": r_audit.status_code, "active_rules": audit_data["active_rules"]})

    # CLI parity: flywheel audit-rules --json
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO_ROOT / "backend")
    proc = subprocess.run(
        [sys.executable, "-m", "ai_flywheel.cli", "--base-dir", str(base_dir), "audit-rules", "--json"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
    )
    assert proc.returncode == 0, proc.stderr
    cli_audit = json.loads(proc.stdout)
    assert cli_audit["active_rules"] == audit_data["active_rules"]
    steps.append({"step": "cli_audit_rules_parity", "returncode": proc.returncode, "active_rules": cli_audit["active_rules"]})

    # Park + unpark one seeded active rule and confirm state transitions
    r_rules = client.get("/api/site/rules")
    assert r_rules.status_code == 200
    active_rule = next((r for r in r_rules.json()["rules"] if r["status"] in ("verified_active", "unverified_active")), None)
    assert active_rule is not None, "seeded DB must contain an active rule"
    rid = active_rule["rule_id"]

    r_park = client.post(f"/api/site/rules/{rid}/park", json={"reason": "verify harness park"})
    assert r_park.status_code == 200 and r_park.json()["rule"]["status"] == "parked"
    r_unpark = client.post(f"/api/site/rules/{rid}/unpark", json={"reason": "verify harness restore"})
    assert r_unpark.status_code == 200 and r_unpark.json()["rule"]["status"] in ("verified_active", "unverified_active")
    steps.append({"step": "park_and_unpark_roundtrip", "rule_id": rid, "restored_status": r_unpark.json()["rule"]["status"]})

    return {"feature_id": "rule-governance-and-audit", "entry_point": "/api/site/rules/* + CLI audit-rules", "ok": True, "steps": steps}


def _drive_console_navigation_and_dicts(client: httpx.Client, state: dict[str, Any]) -> dict[str, Any]:
    steps: list[dict[str, Any]] = []

    r_dicts = client.get("/api/site/dicts")
    assert r_dicts.status_code == 200
    dicts_payload = r_dicts.json()
    assert dicts_payload["total"] >= 57
    rule_codes = {item["code"] for item in dicts_payload["dicts"]["rule_status"]}
    client_codes = {item["code"] for item in dicts_payload["dicts"]["client_type"]}
    assert "parked" in rule_codes
    assert "antigravity" in client_codes
    steps.append({"step": "dicts_catalog", "status": r_dicts.status_code, "total": dicts_payload["total"]})

    r_about = client.get("/api/site/about")
    assert r_about.status_code == 200
    about_payload = r_about.json()
    assert len(about_payload["mcp_tools"]) == 7
    steps.append({"step": "about_payload", "status": r_about.status_code, "mcp_tools": len(about_payload["mcp_tools"])})

    for route in ("/", "/runs", "/automations", "/rules", "/settings", "/about"):
        r_page = client.get(route)
        assert r_page.status_code == 200 and "<html" in r_page.text.lower()
    steps.append({"step": "spa_all_6_routes_200", "routes": 6})

    return {"feature_id": "console-navigation-and-dicts", "entry_point": "5+1 SPA routes + /api/site/dicts + /api/site/about", "ok": True, "steps": steps}


DRIVERS = {
    "policy-yaml-editor": _drive_policy_yaml_editor,
    "outcome-evidence-gate": _drive_outcome_evidence_gate,
    "distill-queue-and-runs": _drive_distill_queue_and_runs,
    "rule-governance-and-audit": _drive_rule_governance_and_audit,
    "console-navigation-and-dicts": _drive_console_navigation_and_dicts,
}


def cmd_drive(args: argparse.Namespace) -> int:
    state = _load_state(Path(args.state))
    evidence_dir = Path(state["evidence_dir"])
    selected = list(DRIVERS.keys()) if args.feature == "all" else [args.feature]
    for name in selected:
        if name not in DRIVERS:
            print(f"ERROR: unknown feature '{name}'. Choices: {', '.join(DRIVERS)}, all", file=sys.stderr)
            return 2

    results: list[dict[str, Any]] = []
    with httpx.Client(base_url=state["url"], timeout=10.0) as client:
        for name in selected:
            proof = DRIVERS[name](client, state)
            proof["url"] = state["url"]
            proof["version"] = state["version"]
            proof["verified_at_utc"] = _utc_now()
            _write_json(evidence_dir / name / "proof.json", proof)
            results.append(proof)

    summary = {"ok": all(r["ok"] for r in results), "run_id": state["run_id"], "results": results}
    _write_json(evidence_dir / "summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary["ok"] else 1


# ---------------------------------------------------------------- cleanup


def cmd_cleanup(args: argparse.Namespace) -> int:
    state_path = Path(args.state)
    state = _load_state(state_path)
    pid = int(state["pid"])
    base_dir = Path(state["base_dir"])
    evidence_dir = Path(state["evidence_dir"])

    _kill_pid_tree(pid)
    # Wait briefly for file handles (SQLite WAL) on Windows to release before rmtree
    for _ in range(10):
        if not base_dir.exists():
            break
        shutil.rmtree(base_dir, ignore_errors=True)
        if not base_dir.exists():
            break
        time.sleep(0.2)

    result = {
        "cleaned": True,
        "pid_stopped": not _pid_alive(pid),
        "base_dir_removed": not base_dir.exists(),
        "evidence_preserved": evidence_dir.is_dir(),
        "evidence_dir": str(evidence_dir),
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["pid_stopped"] and result["evidence_preserved"] else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Isolated end-to-end verification harness for AI Flywheel.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_launch = sub.add_parser("launch", help="Launch an isolated disposable serve instance.")
    p_launch.add_argument("--run-id", required=True)
    p_launch.add_argument("--port", type=int, default=0)
    p_launch.add_argument("--seed", action="store_true")
    p_launch.add_argument("--timeout", type=float, default=25.0)
    p_launch.add_argument("--evidence-dir", required=True)

    p_doc = sub.add_parser("doctor", help="Check that the launched instance is healthy and ready.")
    p_doc.add_argument("--state", required=True)

    p_drv = sub.add_parser("drive", help="Execute mapped feature verification and capture proof JSON.")
    p_drv.add_argument("--state", required=True)
    p_drv.add_argument("--feature", required=True)

    p_cln = sub.add_parser("cleanup", help="Stop only this run's PID and delete its temp dir while preserving evidence.")
    p_cln.add_argument("--state", required=True)

    args = parser.parse_args(argv)
    if args.cmd == "launch":
        return cmd_launch(args)
    if args.cmd == "doctor":
        return cmd_doctor(args)
    if args.cmd == "drive":
        return cmd_drive(args)
    if args.cmd == "cleanup":
        return cmd_cleanup(args)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
