"""Host and Origin validation for the portal HTTP surface.

The portal is loopback-first and has no account system: its trust boundary is "who can
reach the loopback port from this machine". A browser on another origin breaks that
boundary by reading responses through CORS or by reaching the port under a foreign Host
name (DNS rebinding). This module enforces the boundary for every portal path except
``/mcp``, which keeps its own DNS-rebinding protection:

* ``Host`` must name a loopback host (``127.0.0.1``, ``localhost``, ``[::1]``) or one
  configured in ``server.allowed_hosts``; any port is accepted.
* A request without an ``Origin`` header passes (CLI, hooks, local scripts, tests).
* An ``Origin`` must be same-origin with the request (scheme, host, port compared after
  default-port normalization) or listed in ``server.allowed_origins``. ``null`` and
  malformed values are refused.
* Disallowed actual requests get 403; disallowed preflights get 400 without
  ``Access-Control-Allow-Origin``. Neither reaches a route or changes state.

The same ``server.allowed_hosts`` / ``server.allowed_origins`` values feed the MCP
sub-app's transport security lists, so a deployment configures its accepted hosts and
origins once.
"""
from __future__ import annotations

import ipaddress
from typing import Iterable
from urllib.parse import urlsplit

from starlette.datastructures import Headers
from starlette.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware, parse_host_header
from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from ai_flywheel.core.supervisor import route_path

#: Host names of the local loopback interface, matched case-insensitively for any port.
DEFAULT_LOOPBACK_HOSTS: tuple[str, ...] = ("127.0.0.1", "localhost", "[::1]")

#: The MCP sub-app's built-in loopback transport patterns (kept from before the portal
#: guard existed; no test-only host lives here).
MCP_DEFAULT_ALLOWED_HOSTS: tuple[str, ...] = (
    "127.0.0.1:*",
    "localhost:*",
    "[::1]:*",
    "127.0.0.1",
    "localhost",
)
MCP_DEFAULT_ALLOWED_ORIGINS: tuple[str, ...] = (
    "http://127.0.0.1:*",
    "http://localhost:*",
    "http://[::1]:*",
)

MCP_PREFIX = "/mcp"


def normalize_host_entry(raw: str) -> str:
    """A configured host name in the form a Host header carries it (IPv6 bracketed)."""
    host = str(raw or "").strip().lower()
    if not host:
        return ""
    if host.count(":") >= 2 and not host.startswith("["):
        host = f"[{host}]"
    return host


def allowed_portal_hosts(configured: Iterable[str]) -> list[str]:
    """Loopback host names plus configured extras; any port is accepted."""
    allowed: list[str] = list(DEFAULT_LOOPBACK_HOSTS)
    for raw in configured or ():
        host = normalize_host_entry(raw)
        if host and host not in allowed:
            allowed.append(host)
    return allowed


def _default_port(scheme: str) -> int | None:
    if scheme == "http":
        return 80
    if scheme == "https":
        return 443
    return None


def _parse_origin(raw: str | None) -> tuple[str, str, int] | None:
    """(scheme, host, port) of an http(s) Origin value, or None when invalid."""
    if raw is None:
        return None
    text = str(raw).strip()
    if not text or text.lower() == "null":
        return None
    try:
        parts = urlsplit(text)
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        return None
    if parts.username is not None or parts.password is not None:
        return None
    if parts.path or parts.query or parts.fragment:
        return None
    host = (parts.hostname or "").lower()
    if not host:
        return None
    try:
        port = parts.port
    except ValueError:
        return None
    if port is None:
        port = _default_port(scheme)
    if port is None:
        return None
    return scheme, host, port


def normalize_origin(raw: str | None) -> str | None:
    """Canonical ``scheme://host[:port]`` form, or None when not an http(s) origin."""
    parsed = _parse_origin(raw)
    if parsed is None:
        return None
    scheme, host, port = parsed
    host_part = f"[{host}]" if ":" in host else host
    if port == _default_port(scheme):
        return f"{scheme}://{host_part}"
    return f"{scheme}://{host_part}:{port}"


def is_same_origin(origin: str | None, host_header: str | None, scheme: str) -> bool:
    """Whether an Origin value names the scheme/host/port the Host header names."""
    parsed_origin = _parse_origin(origin)
    if parsed_origin is None or not host_header:
        return False
    parsed_host = parse_host_header(host_header)
    if parsed_host is None:
        return False
    request_scheme = (scheme or "http").lower()
    default_port = _default_port(request_scheme)
    if default_port is None:
        return False
    host = parsed_host.host.lower()
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    try:
        port = int(parsed_host.port) if parsed_host.port else default_port
    except (TypeError, ValueError):
        return False
    origin_scheme, origin_host, origin_port = parsed_origin
    return (request_scheme, host, port) == (origin_scheme, origin_host, origin_port)


def allowed_portal_origins(configured: Iterable[str]) -> list[str]:
    """Configured origins in canonical form; malformed entries are ignored."""
    normalized: list[str] = []
    for raw in configured or ():
        origin = normalize_origin(raw)
        if origin and origin not in normalized:
            normalized.append(origin)
    return normalized


def origin_is_allowed(
    origin: str | None,
    host_header: str | None,
    scheme: str,
    allowed_origins: Iterable[str],
) -> bool:
    """No Origin passes; otherwise same-origin or an explicitly configured origin."""
    if origin is None:
        return True
    if is_same_origin(origin, host_header, scheme):
        return True
    normalized = normalize_origin(origin)
    if normalized is None:
        return False
    allowed = {item for item in (normalize_origin(raw) for raw in allowed_origins) if item}
    return normalized in allowed


def is_mcp_scope(scope: Scope) -> bool:
    """Whether the request goes to the MCP sub-app mounted at ``/mcp``."""
    path = route_path(scope.get("path") or "", scope.get("root_path") or "")
    return path == MCP_PREFIX or path.startswith(MCP_PREFIX + "/")


def is_loopback_bind_host(host: str | None) -> bool:
    text = str(host or "").strip().strip("[]").lower()
    if not text:
        return False
    if text == "localhost":
        return True
    try:
        return ipaddress.ip_address(text).is_loopback
    except ValueError:
        return False


def allowed_mcp_hosts(configured: Iterable[str]) -> list[str]:
    patterns = list(MCP_DEFAULT_ALLOWED_HOSTS)
    for raw in configured or ():
        host = normalize_host_entry(raw)
        if not host:
            continue
        for pattern in (host, f"{host}:*"):
            if pattern not in patterns:
                patterns.append(pattern)
    return patterns


def allowed_mcp_origins(configured: Iterable[str]) -> list[str]:
    origins = list(MCP_DEFAULT_ALLOWED_ORIGINS)
    for origin in allowed_portal_origins(configured):
        if origin not in origins:
            origins.append(origin)
    return origins


class _OriginGuard:
    """Refuse a request whose Origin is neither same-origin nor allowlisted."""

    def __init__(self, app: ASGIApp, allowed_origins: Iterable[str]) -> None:
        self.app = app
        self.allowed_origins = allowed_portal_origins(allowed_origins)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        origin = headers.get("origin")
        if origin is None:
            await self.app(scope, receive, send)
            return
        host = headers.get("host")
        scheme = scope.get("scheme") or "http"
        if origin_is_allowed(origin, host, scheme, self.allowed_origins):
            await self.app(scope, receive, send)
            return
        is_preflight = (
            scope.get("method") == "OPTIONS"
            and "access-control-request-method" in headers
        )
        response = PlainTextResponse(
            "Disallowed CORS origin" if is_preflight else "Disallowed Origin",
            status_code=400 if is_preflight else 403,
        )
        await response(scope, receive, send)


class PortalRequestGuardMiddleware:
    """Host validation then Origin validation for every portal path except ``/mcp``."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        allowed_hosts: Iterable[str],
        allowed_origins: Iterable[str],
    ) -> None:
        self.app = app
        origin_guard = _OriginGuard(app, allowed_origins)
        self.trusted_host = TrustedHostMiddleware(
            origin_guard,
            allowed_hosts=allowed_portal_hosts(allowed_hosts),
            www_redirect=False,
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket") and is_mcp_scope(scope):
            await self.app(scope, receive, send)
            return
        await self.trusted_host(scope, receive, send)


class _NormalizedCORSMiddleware(CORSMiddleware):
    """CORSMiddleware whose allowlist compares normalized origins."""

    def __init__(self, app: ASGIApp, *, allowed_origins: Iterable[str]) -> None:
        normalized = allowed_portal_origins(allowed_origins)
        super().__init__(
            app,
            allow_origins=normalized,
            allow_methods=["*"],
            allow_headers=["*"],
        )
        self._allowed_normalized = set(normalized)

    def is_allowed_origin(self, origin: str) -> bool:
        if self.allow_all_origins:
            return True
        normalized = normalize_origin(origin)
        return bool(normalized and normalized in self._allowed_normalized)


class PortalCORSMiddleware:
    """Portal CORS honors only configured origins; ``/mcp`` keeps its wildcard CORS."""

    def __init__(self, app: ASGIApp, *, allowed_origins: Iterable[str]) -> None:
        self.app = app
        self.portal = _NormalizedCORSMiddleware(app, allowed_origins=allowed_origins)
        self.mcp = CORSMiddleware(
            app,
            allow_origins=["*"],
            allow_methods=["*"],
            allow_headers=["*"],
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and not is_mcp_scope(scope):
            await self.portal(scope, receive, send)
            return
        await self.mcp(scope, receive, send)
