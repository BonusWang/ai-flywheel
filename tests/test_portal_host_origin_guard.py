"""Portal Host / Origin boundary: loopback trust boundary for the HTTP surface.

The portal has no account system: its trust boundary is "who can reach the loopback
port from this machine". These tests pin the guard that keeps a browser on another
origin (or a DNS-rebound page under a foreign Host) out of the portal API, while
keeping the console, CLI, hooks, local scripts, tests and the MCP sub-app working:

1. Host must be a loopback host name (any port) or configured in
   ``server.allowed_hosts``; other Host headers get 400.
2. No Origin passes; a same-origin Origin (scheme, host, port) or one in
   ``server.allowed_origins`` passes; any other Origin (including ``null``) gets 403
   for an actual request and 400 without CORS headers for a preflight, before any
   route or side effect.
3. ``/mcp`` keeps the MCP sub-app's own DNS-rebinding protection and CORS behavior.
4. A non-loopback bind with an empty ``server.allowed_hosts`` logs one startup
   WARNING naming that key; the Host check still applies.
"""
from __future__ import annotations

import logging

import pytest
from fastapi.testclient import TestClient

from ai_flywheel.app import create_app
from ai_flywheel.config import ServerConfig
from ai_flywheel.core.portal_security import (
    allowed_mcp_hosts,
    allowed_portal_hosts,
    is_loopback_bind_host,
    is_same_origin,
    normalize_origin,
)
from ai_flywheel.runtime import FlywheelRuntime


def _client(rt: FlywheelRuntime, *, base_url: str = "http://127.0.0.1:8765") -> TestClient:
    return TestClient(create_app(runtime=rt, process_role="cli"), base_url=base_url)


# ---------------------------------------------------------------- defaults & helpers


def test_server_defaults_keep_the_boundary_closed_and_carry_no_test_host():
    defaults = ServerConfig()
    assert defaults.allowed_hosts == []
    assert defaults.allowed_origins == []
    assert "testserver" not in allowed_portal_hosts(defaults.allowed_hosts)
    assert "testserver" not in allowed_mcp_hosts(defaults.allowed_hosts)


def test_origin_normalization_and_same_origin_compare_host_and_default_ports():
    assert normalize_origin("HTTP://LocalHost:80") == "http://localhost"
    assert normalize_origin("https://[::1]:443") == "https://[::1]"
    assert normalize_origin("http://example.invalid:8080") == "http://example.invalid:8080"
    assert normalize_origin("null") is None
    assert normalize_origin("http://user@localhost:8765") is None
    assert normalize_origin("http://localhost:8765/path") is None
    assert normalize_origin("not-a-url") is None

    assert is_same_origin("http://localhost", "localhost:80", "http")
    assert is_same_origin("http://localhost:8765", "LOCALHOST:8765", "http")
    assert is_same_origin("http://[::1]:8765", "[::1]:8765", "http")
    assert is_same_origin("http://127.0.0.1", "127.0.0.1:80", "http")
    assert not is_same_origin("https://localhost:8765", "localhost:8765", "http")
    assert not is_same_origin("http://localhost:8766", "localhost:8765", "http")
    assert not is_same_origin("http://127.0.0.1:8765", "localhost:8765", "http")
    assert not is_same_origin("null", "localhost:8765", "http")

    assert is_loopback_bind_host("127.0.0.1")
    assert is_loopback_bind_host("::1")
    assert is_loopback_bind_host("localhost")
    assert not is_loopback_bind_host("0.0.0.0")
    assert not is_loopback_bind_host("192.168.1.10")


# ---------------------------------------------------------------- Host validation


@pytest.mark.parametrize(
    "base_url",
    [
        "http://127.0.0.1:8765",
        "http://localhost:8765",
        "http://[::1]:8765",
        "http://localhost",
    ],
)
def test_loopback_hosts_any_port_are_accepted(make_runtime, base_url: str):
    rt = make_runtime(skills_dir=None, skip_fts_sync=True)
    with _client(rt, base_url=base_url) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/api/site/knowledge?limit=1").status_code == 200


@pytest.mark.parametrize(
    "host_header",
    ["evil.example", "evil.example:8765", "127.0.0.1.evil.example"],
)
def test_foreign_host_gets_400_before_any_route(make_runtime, host_header: str):
    rt = make_runtime(skills_dir=None, skip_fts_sync=True)
    app = create_app(runtime=rt, process_role="cli")
    with TestClient(app, base_url=f"http://{host_header}") as client:
        for method, path in (("GET", "/health"), ("GET", "/"), ("GET", "/api/site/knowledge?limit=1"), ("POST", "/api/site/seed")):
            response = client.request(method, path)
            assert response.status_code == 400, (method, path, response.status_code)
            assert response.text == "Invalid host header"
    assert rt.db.list_rules() == []


def test_configured_allowed_hosts_accepts_host_on_any_port_and_keeps_others_out(make_runtime):
    rt = make_runtime(skills_dir=None, skip_fts_sync=True)
    rt.cfg.server.allowed_hosts = ["My-Host.Local", "fd00::1"]
    app = create_app(runtime=rt, process_role="cli")

    client = TestClient(app, base_url="http://my-host.local:9000")
    assert client.get("/health").status_code == 200
    # Same-origin remains the default for the configured host.
    assert client.get("/health", headers={"Origin": "http://my-host.local:9000"}).status_code == 200
    assert client.get("/health", headers={"Origin": "https://evil.example"}).status_code == 403

    client = TestClient(app, base_url="http://[fd00::1]:9000")
    assert client.get("/health").status_code == 200

    client = TestClient(app, base_url="http://other.example:9000")
    assert client.get("/health").status_code == 400


# ---------------------------------------------------------------- Origin validation


def test_no_origin_passes_and_same_origin_origin_passes(make_runtime):
    rt = make_runtime(skills_dir=None, skip_fts_sync=True)
    with _client(rt, base_url="http://127.0.0.1:8765") as client:
        assert client.get("/api/site/knowledge?limit=1").status_code == 200
        same = client.get(
            "/api/site/knowledge?limit=1",
            headers={"Origin": "http://127.0.0.1:8765"},
        )
        assert same.status_code == 200
        # A same-origin POST with a body is allowed as well.
        assert client.post(
            "/api/site/preflight",
            json={"task": "同源请求"},
            headers={"Origin": "http://127.0.0.1:8765"},
        ).status_code == 200

    with _client(rt, base_url="http://localhost:80") as client:
        assert client.get("/health", headers={"Origin": "http://localhost"}).status_code == 200

    with _client(rt, base_url="http://[::1]:8765") as client:
        assert client.get("/health", headers={"Origin": "http://[::1]:8765"}).status_code == 200


def test_configured_origin_passes_actual_and_preflight_with_cors_headers(make_runtime):
    rt = make_runtime(skills_dir=None, skip_fts_sync=True)
    rt.cfg.server.allowed_origins = ["https://console.example"]
    app = create_app(runtime=rt, process_role="cli")

    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        actual = client.get(
            "/api/site/knowledge?limit=1",
            headers={"Origin": "https://console.example:443"},
        )
        assert actual.status_code == 200
        assert actual.headers.get("access-control-allow-origin") == "https://console.example:443"

        preflight = client.options(
            "/api/site/runs",
            headers={
                "Origin": "https://console.example",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert preflight.status_code == 200
        assert preflight.headers.get("access-control-allow-origin") == "https://console.example"
        assert "GET" in preflight.headers.get("access-control-allow-methods", "")


@pytest.mark.parametrize(
    ("origin", "expected_status"),
    [
        ("https://evil.example", 403),
        ("http://127.0.0.1:9999", 403),  # another loopback port is not same-origin by default
        ("https://127.0.0.1:8765", 403),  # scheme differs from the http request
        ("null", 403),
        ("https://evil.example/path", 403),
        ("not-a-url", 403),
    ],
)
def test_other_origins_get_403_without_cors_headers(make_runtime, origin: str, expected_status: int):
    rt = make_runtime(skills_dir=None, skip_fts_sync=True)
    with _client(rt) as client:
        response = client.get("/api/site/knowledge?limit=1", headers={"Origin": origin})
        assert response.status_code == expected_status
        assert "access-control-allow-origin" not in response.headers


@pytest.mark.parametrize("origin", ["https://evil.example", "null", "http://127.0.0.1:9999"])
def test_foreign_preflight_gets_400_without_cors_headers(make_runtime, origin: str):
    rt = make_runtime(skills_dir=None, skip_fts_sync=True)
    with _client(rt) as client:
        response = client.options(
            "/api/site/runs",
            headers={"Origin": origin, "Access-Control-Request-Method": "GET"},
        )
        assert response.status_code == 400
        assert "access-control-allow-origin" not in response.headers


def test_foreign_origin_no_body_post_is_rejected_without_side_effects(make_runtime, monkeypatch):
    rt = make_runtime(skills_dir=None, skip_fts_sync=True)
    refresh_calls: list[str] = []
    original_refresh = rt.refresh_core_card

    def _refresh_spy():
        refresh_calls.append("called")
        return original_refresh()

    rt.refresh_core_card = _refresh_spy  # type: ignore[method-assign]

    seed_calls: list[str] = []
    monkeypatch.setattr(
        "ai_flywheel.routes.overview.seed_demo_data",
        lambda *args, **kwargs: seed_calls.append("called") or {"seeded": 1},
    )

    with _client(rt) as client:
        blocked_refresh = client.post(
            "/api/site/core-card/refresh",
            headers={"Origin": "https://evil.example"},
        )
        blocked_seed = client.post(
            "/api/site/seed",
            headers={"Origin": "https://evil.example"},
        )
        assert blocked_refresh.status_code == 403
        assert blocked_seed.status_code == 403
        assert refresh_calls == []
        assert seed_calls == []

        # Positive control: the same no-body POST without Origin does execute.
        assert client.post("/api/site/core-card/refresh").status_code == 200
        assert refresh_calls == ["called"]
        assert client.post("/api/site/seed").status_code == 200
        assert seed_calls == ["called"]


def test_vite_dev_proxy_keeps_the_browser_host_for_same_origin(repo_root):
    config = (repo_root / "frontend" / "vite.config.ts").read_text(encoding="utf-8")
    for prefix in ("/api", "/mcp", "/llms.txt", "/health"):
        assert (
            f"'{prefix}': {{ target: 'http://127.0.0.1:8765', changeOrigin: false }}"
            in config
        ), prefix


def test_host_is_checked_before_origin(make_runtime):
    rt = make_runtime(skills_dir=None, skip_fts_sync=True)
    with _client(rt, base_url="http://evil.example") as client:
        response = client.get("/health", headers={"Origin": "http://evil.example"})
        assert response.status_code == 400
        assert response.text == "Invalid host header"


# ---------------------------------------------------------------- MCP sub-app


def _mcp_initialize(client: TestClient, headers: dict[str, str] | None = None):
    return client.post(
        "/mcp",
        headers={"Accept": "application/json, text/event-stream", **({"Content-Type": "application/json"} if not headers else headers)},
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "pytest-client", "version": "1.0.0"},
            },
        },
    )


def test_mcp_subapp_keeps_its_own_protection_and_cors_behavior(make_runtime):
    rt = make_runtime(skills_dir=None, skip_fts_sync=True)
    with _client(rt) as client:
        ok = _mcp_initialize(client)
        assert ok.status_code == 200
        assert ok.json()["result"]["serverInfo"]["name"] == "ai-flywheel"

        # The MCP sub-app answers a bad Host with its own 421, not the portal's 400.
        bad_host = client.post(
            "/mcp",
            headers={
                "Host": "evil.example",
                "Accept": "application/json, text/event-stream",
                "Content-Type": "application/json",
            },
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        )
        assert bad_host.status_code == 421
        assert bad_host.text == "Invalid Host header"

        # Its own Origin check answers 403; the legacy wildcard CORS header is unchanged.
        bad_origin = _mcp_initialize(
            client,
            headers={
                "Accept": "application/json, text/event-stream",
                "Content-Type": "application/json",
                "Origin": "https://evil.example",
            },
        )
        assert bad_origin.status_code == 403
        assert bad_origin.headers.get("access-control-allow-origin") == "*"

        preflight = client.options(
            "/mcp",
            headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"},
        )
        assert preflight.status_code == 200
        assert preflight.headers.get("access-control-allow-origin") == "*"


def test_mcp_subapp_uses_the_shared_configured_hosts_and_origins(make_runtime):
    rt = make_runtime(skills_dir=None, skip_fts_sync=True)
    rt.cfg.server.allowed_hosts = ["mcp-host.local"]
    rt.cfg.server.allowed_origins = ["https://mcp-client.example"]
    app = create_app(runtime=rt, process_role="cli")

    with TestClient(app, base_url="http://mcp-host.local:8765") as client:
        assert _mcp_initialize(client).status_code == 200
        with_origin = _mcp_initialize(
            client,
            headers={
                "Accept": "application/json, text/event-stream",
                "Content-Type": "application/json",
                "Origin": "https://mcp-client.example",
            },
        )
        assert with_origin.status_code == 200
        assert with_origin.headers.get("access-control-allow-origin") == "*"


# ---------------------------------------------------------------- non-loopback warning


def test_non_loopback_bind_without_allowed_hosts_logs_a_warning(make_runtime, caplog):
    rt = make_runtime(skills_dir=None, skip_fts_sync=True)
    app = create_app(runtime=rt, process_role="cli", bind_host="0.0.0.0")
    with caplog.at_level(logging.WARNING, logger="ai_flywheel.security"):
        with TestClient(app) as client:
            assert client.get("/health").status_code == 200
    warnings = [record for record in caplog.records if record.name == "ai_flywheel.security"]
    assert len(warnings) == 1
    message = warnings[0].getMessage()
    assert "server.allowed_hosts" in message
    assert "0.0.0.0" in message


def test_loopback_bind_or_configured_allowed_hosts_does_not_warn(make_runtime, caplog):
    rt = make_runtime(skills_dir=None, skip_fts_sync=True)
    app = create_app(runtime=rt, process_role="cli", bind_host="127.0.0.1")
    with caplog.at_level(logging.WARNING, logger="ai_flywheel.security"):
        with TestClient(app) as client:
            assert client.get("/health").status_code == 200
    assert not [record for record in caplog.records if record.name == "ai_flywheel.security"]

    caplog.clear()
    rt.cfg.server.allowed_hosts = ["app.example"]
    app = create_app(runtime=rt, process_role="cli", bind_host="0.0.0.0")
    with caplog.at_level(logging.WARNING, logger="ai_flywheel.security"):
        with TestClient(app) as client:
            # Host validation still applies: loopback Host passes, the bind IP needs config.
            assert client.get("/health").status_code == 200
    assert not [record for record in caplog.records if record.name == "ai_flywheel.security"]
