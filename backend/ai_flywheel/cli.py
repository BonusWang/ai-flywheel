from __future__ import annotations

import argparse
import json
import sys
import threading
import time
import urllib.error
import urllib.request

HOOK_FORWARD_TIMEOUT_SECONDS = 2.5


def _hook_forward_index(argv: list[str]) -> int | None:
    index = 0
    while index < len(argv):
        token = argv[index]
        if token in {"--config", "--base-dir"}:
            index += 2
            continue
        if token.startswith("--config=") or token.startswith("--base-dir="):
            index += 1
            continue
        break
    if index < len(argv) and argv[index] == "hook-forward":
        return index
    return None


def _read_stdin_utf8() -> str:
    try:
        buf = getattr(sys.stdin, "buffer", None)
        if buf is not None:
            return buf.read().decode("utf-8", errors="replace")
        return sys.stdin.read()
    except Exception:
        return "{}"


def _extract_hook_event(raw_stdin: str) -> str:
    try:
        payload = json.loads(raw_stdin) if raw_stdin.strip() else {}
    except Exception:
        return ""
    if not isinstance(payload, dict):
        return ""
    return str(
        payload.get("hookEventName")
        or payload.get("hook_event_name")
        or payload.get("event")
        or ""
    )


def _hook_fail_open_body(client: str, event: str) -> str:
    """Client-compliant fail-open JSON response when the flywheel server is unreachable.

    Antigravity ``PreToolUse`` treats ``{}`` (missing ``decision``) as ``deny``;
    empty stdout (0 bytes) is required to leave the client's permission policy untouched.
    """
    if str(client or "").strip().lower() == "antigravity":
        if event == "PreToolUse":
            return ""
        return '{"decision": ""}' if event == "Stop" else "{}"
    return '{"continue": true}'


def _run_hook_forward(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="flywheel hook-forward")
    parser.add_argument("client", help="Client name, e.g. codex, claude-code, or antigravity")
    parser.add_argument("--url", default="http://127.0.0.1:8765", help="Base URL of running ai-flywheel server")
    parser.add_argument(
        "--timeout",
        type=float,
        default=None,
        help=f"Fail-open HTTP/wall-clock timeout in seconds (default: {HOOK_FORWARD_TIMEOUT_SECONDS})",
    )
    args = parser.parse_args(argv)
    timeout_sec = (
        HOOK_FORWARD_TIMEOUT_SECONDS
        if args.timeout is None
        else max(0.2, float(args.timeout))
    )
    raw = _read_stdin_utf8()
    event = _extract_hook_event(raw)
    endpoint = f"{args.url.rstrip('/')}/api/hooks/{args.client}"
    result: list[str] = []

    def _forward() -> None:
        try:
            req = urllib.request.Request(
                endpoint,
                data=raw.encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
                body = resp.read().decode("utf-8")
            if isinstance(json.loads(body), dict):
                result.append(body)
        except Exception:
            return

    worker = threading.Thread(target=_forward, daemon=True)
    worker.start()
    worker.join(timeout_sec)
    is_agy_pre_tool = str(args.client or "").strip().lower() == "antigravity" and event == "PreToolUse"
    if is_agy_pre_tool:
        # Antigravity PreToolUse requires empty stdout to pass through without denying.
        return 0
    if worker.is_alive() or not result:
        sys.stdout.write(_hook_fail_open_body(args.client, event))
    else:
        sys.stdout.write(result[0])
    return 0


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    hook_index = _hook_forward_index(raw_argv)
    if hook_index is not None:
        return _run_hook_forward(raw_argv[hook_index + 1 :])
    parser = argparse.ArgumentParser(prog="flywheel", description="AI Collaboration Flywheel CLI")
    parser.add_argument("--config", default=None, help="Path to flywheel.yaml")
    parser.add_argument("--base-dir", default=None, help="Repository / working root directory")
    sub = parser.add_subparsers(dest="command", required=True)

    p_serve = sub.add_parser("serve", help="Start Web Portal, REST/SSE API, and MCP Streamable HTTP server")
    p_serve.add_argument("--host", default=None)
    p_serve.add_argument("--port", type=int, default=None)
    p_serve.add_argument("--seed", action="store_true", help="Seed built-in demo data if database is empty")

    sub.add_parser("mcp-stdio", help="Run MCP Server over stdio (for Claude Desktop / stdio clients)")

    p_run = sub.add_parser("run", help="Trigger one P00-P07 autonomous workflow run")
    p_run.add_argument(
        "--phase",
        default="daily",
        choices=["auto", "daily", "weekly", "both"],
        help="daily | weekly | both, or auto (daily, plus the weekly review on Friday)",
    )
    p_run.add_argument("--auto-approve", action="store_true", help="Skip interactive approval gate for this run")

    sub.add_parser("seed", help="Populate clean built-in demo data")

    p_config = sub.add_parser("config", help="Inspect the effective configuration (read-only)")
    p_config_explain = p_config.add_subparsers(dest="config_command", required=True)
    p_explain = p_config_explain.add_parser(
        "explain", help="Print the core settings with the value in force and where it comes from"
    )
    p_explain.add_argument("--json", action="store_true", help="Print the report as JSON")

    p_hook = sub.add_parser("hook-forward", help="Thin fail-open hook forwarder reading stdin JSON")
    p_hook.add_argument("client", help="Client name, e.g. codex, claude-code, or antigravity")
    p_hook.add_argument("--url", default="http://127.0.0.1:8765", help="Base URL of running ai-flywheel server")
    p_hook.add_argument(
        "--timeout",
        type=float,
        default=None,
        help=f"Fail-open HTTP/wall-clock timeout in seconds (default: {HOOK_FORWARD_TIMEOUT_SECONDS})",
    )

    p_fcheck = sub.add_parser("feishu-check", help="Verify the Feishu interactive approval link via a running serve")
    p_fcheck.add_argument("--url", default="http://127.0.0.1:8765", help="Base URL of the running ai-flywheel serve")
    p_fcheck.add_argument("--wait", type=int, default=120, help="Seconds the server waits for your click (long mode: 600)")

    p_doctor = sub.add_parser(
        "doctor",
        help="Read-only diagnostics: is this installation able to run as configured?",
    )
    p_doctor.add_argument("--json", action="store_true", help="Print the full report as JSON")

    p_audit = sub.add_parser(
        "audit-rules",
        help="Read-only audit of rules (keep / merge / demote / park / graduate) with zero DB writes",
    )
    p_audit.add_argument("--json", action="store_true", help="Print the audit report as JSON")

    from ai_flywheel.core.onboarding import SUPPORTED_CLIENTS

    p_init = sub.add_parser(
        "init-client",
        help="Render (dry-run) or merge the ai-flywheel MCP entry into a client configuration",
    )
    p_init.add_argument("client", choices=list(SUPPORTED_CLIENTS), help="Which MCP client to configure")
    p_init.add_argument(
        "--transport",
        choices=["http", "stdio"],
        default=None,
        help="MCP transport (default: the client's native one)",
    )
    p_init.add_argument(
        "--apply",
        action="store_true",
        help="Write the merged configuration (a .bak backup is kept); default is a dry-run",
    )
    p_init.add_argument("--target", default=None, help="Explicit configuration file path")
    p_init.add_argument("--json", action="store_true", help="Print the result as JSON")

    args = parser.parse_args(argv)

    if args.command == "config":
        from ai_flywheel import __version__
        from ai_flywheel.config import explain_config, load_config
        from ai_flywheel.core.privacy import redact_secrets

        try:
            cfg = load_config(config_path=args.config, base_dir=args.base_dir)
        except Exception as exc:
            # A validation error quotes the input it rejected: a credential never enters the log.
            print(f"cannot load configuration: {redact_secrets(str(exc))}", file=sys.stderr)
            return 1
        # Only the configuration file is read: no database is opened and no thread starts.
        config_path = cfg.config_path if cfg.config_path and cfg.config_path.exists() else None
        items = explain_config(cfg)
        if args.json:
            print(
                json.dumps(
                    {
                        "version": __version__,
                        "config_path": str(config_path) if config_path else None,
                        "base_dir": str(cfg.base_dir),
                        "items": items,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
        else:
            print(f"AI Flywheel config explain · v{__version__}")
            print(f"config: {config_path if config_path else '(no flywheel.yaml: built-in defaults)'}")
            print(f"base:   {cfg.base_dir}")
            print(f"{'SOURCE':<7} {'KEY':<40} VALUE")
            for item in items:
                value = item["value"]
                shown = value if isinstance(value, str) and value else json.dumps(value, ensure_ascii=False)
                print(f"{item['source']:<7} {item['key']:<40} {shown}")
        return 0

    if args.command == "doctor":
        from ai_flywheel.config import load_config
        from ai_flywheel.core.doctor import PASS, run_doctor

        try:
            cfg = load_config(config_path=args.config, base_dir=args.base_dir)
        except Exception as exc:
            print(f"cannot load configuration: {exc}", file=sys.stderr)
            return 1
        report = run_doctor(cfg)
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            print(f"AI Flywheel doctor · v{report['version']}")
            print(f"{'STATUS':<7} {'CHECK':<15} SUMMARY")
            for check in report["checks"]:
                print(f"{check['status']:<7} {check['name']:<15} {check['summary']}")
                if check["status"] != PASS:
                    print(f"{'':<7} {'':<15} {check['detail']}")
            counts = report["counts"]
            verdict = "OK" if report["ok"] else "FAILED"
            print(
                f"{verdict}: {counts['PASS']} passed, {counts['WARN']} warning(s), "
                f"{counts['FAIL']} failure(s)"
            )
        return 0 if report["ok"] else 1

    if args.command == "audit-rules":
        from ai_flywheel.config import load_config
        from ai_flywheel.core.dream import AUDIT_ACTION_LABELS, audit_rules_readonly

        try:
            cfg = load_config(config_path=args.config, base_dir=args.base_dir)
        except Exception as exc:
            print(f"cannot load configuration: {exc}", file=sys.stderr)
            return 1
        report = audit_rules_readonly(cfg)
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            counts = report["counts"]
            cap_flag = " [超出上限]" if report["over_cap"] else ""
            print(
                f"AI Flywheel audit-rules（只读评估 · 零写库）· "
                f"活跃规则 {report['active_rules']}/{report['max_active_rules']}{cap_flag} · "
                f"总计 {report['total_rules']} 条"
            )
            summary_parts = [f"{label} {counts.get(key, 0)}" for key, label in AUDIT_ACTION_LABELS.items()]
            print("汇总：" + " ｜ ".join(summary_parts))
            if not report["items"]:
                print("（暂无规则记录）")
            else:
                print(f"{'建议':<10} {'状态':<18} {'规则ID':<24} {'标题':<28} 依据")
                for item in report["items"]:
                    reason = "；".join(item["reasons"][:2])
                    print(
                        f"{item['action_label']:<10} {item['status']:<18} "
                        f"{item['rule_id']:<24} {item['title'][:26]:<28} {reason}"
                    )
        return 0

    if args.command == "init-client":
        from ai_flywheel.config import load_config
        from ai_flywheel.core.onboarding import apply_init_client, plan_init_client

        try:
            cfg = load_config(config_path=args.config, base_dir=args.base_dir)
        except Exception as exc:
            print(f"cannot load configuration: {exc}", file=sys.stderr)
            return 2
        run = apply_init_client if args.apply else plan_init_client
        result = run(cfg, args.client, transport=args.transport, target=args.target)
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        elif not result["ok"]:
            print(f"init-client failed: {result['error']}", file=sys.stderr)
        else:
            print(f"client:    {result['client']} ({result['label']})")
            print(f"transport: {result['transport']}")
            print(f"target:    {result['target']}")
            print(f"format:    {result['format']}")
            print(f"mode:      {result['mode']}")
            print(f"action:    {result['action']}")
            print(f"entry:     {json.dumps(result['entry'], ensure_ascii=False)}")
            merge = result["merge"]
            print(
                f"merge:     target_exists={merge['target_exists']} "
                f"existing_servers={len(merge['existing_servers'])} "
                f"replaces_entry={merge['replaces_existing_entry']}"
            )
            if result["backup"]:
                print(f"backup:    {result['backup']}")
            print("entry preview:")
            print(result["entry_preview"], end="" if result["entry_preview"].endswith("\n") else "\n")
        return 0 if result["ok"] else 1

    if args.command == "feishu-check":
        base = args.url.rstrip("/")
        req = urllib.request.Request(
            f"{base}/api/site/feishu-check",
            data=json.dumps({"wait_seconds": args.wait}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                started = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            print(f"feishu-check failed to start: HTTP {exc.code} {detail[:300]}")
            return 1
        print(f"self-check started (wait {started.get('wait_seconds')}s); a test card is on its way — please tap it.")
        deadline = time.time() + args.wait + 90
        last: dict = {}
        while time.time() < deadline:
            time.sleep(2)
            try:
                with urllib.request.urlopen(f"{base}/api/site/feishu-check", timeout=10) as resp:
                    last = json.loads(resp.read().decode("utf-8"))
            except Exception:
                continue
            if last.get("running"):
                continue
            break
        state = last.get("state", "unknown")
        print(json.dumps(last, ensure_ascii=False, indent=2)[:1200])
        if state == "passed" and last.get("valid"):
            print("Feishu interactive link verified.")
            return 0
        print(f"Feishu self-check did not pass (state={state}).")
        return 1

    if args.command == "hook-forward":
        fwd_argv = [args.client, "--url", args.url]
        if args.timeout is not None:
            fwd_argv.extend(["--timeout", str(args.timeout)])
        return _run_hook_forward(fwd_argv)

    if args.command == "serve":
        import uvicorn

        from ai_flywheel.app import create_app
        from ai_flywheel.runtime import FlywheelRuntime

        rt = FlywheelRuntime.create(
            config_path=args.config,
            base_dir=args.base_dir,
            auto_seed=args.seed,
            process_role="serve",
        )
        host = args.host or rt.cfg.server.host
        port = args.port or rt.cfg.server.port
        app = create_app(runtime=rt, bind_host=host)
        print(f"AI Flywheel running at http://{host}:{port}  (MCP HTTP: http://{host}:{port}/mcp)")
        # Grace window lets the lifespan shutdown (listener/recovery threads) actually run
        # instead of waiting forever on open SSE connections; a Ctrl+C does not interrupt
        # a synchronous approve request — that still needs a hard kill.
        uvicorn.run(app, host=host, port=port, timeout_graceful_shutdown=10)
        return 0

    if args.command == "mcp-stdio":
        from ai_flywheel.mcp_server import build_mcp_server
        from ai_flywheel.runtime import FlywheelRuntime

        rt = FlywheelRuntime.create(
            config_path=args.config,
            base_dir=args.base_dir,
            skip_fts_sync=True,
        )
        build_mcp_server(rt).run(transport="stdio")
        return 0

    if args.command == "seed":
        from ai_flywheel.runtime import FlywheelRuntime
        from ai_flywheel.storage.seed import seed_demo_data

        rt = FlywheelRuntime.create(config_path=args.config, base_dir=args.base_dir)
        res = seed_demo_data(rt.cfg, rt.db, rt.activation, rt.receipts)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    if args.command == "run":
        from ai_flywheel.runtime import FlywheelRuntime

        rt = FlywheelRuntime.create(config_path=args.config, base_dir=args.base_dir)
        run = rt.orchestrator.start_run(
            trigger="cli",
            phase=args.phase,
            auto_approve_override=True if args.auto_approve else None,
        )
        print(json.dumps(run.model_dump(mode="json"), ensure_ascii=False, indent=2))
        return 0 if run.status.value in {"PASS", "AWAITING_APPROVAL", "PARTIAL", "CANCELLED"} else 1

    return 1


if __name__ == "__main__":
    sys.exit(main())
