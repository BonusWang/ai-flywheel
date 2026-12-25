"""Reject unknown query parameters on the portal API instead of silently ignoring them.

FastAPI ignores query keys an endpoint does not declare: a mistyped filter
(``?proejct=alpha``) would return the full unfiltered list with HTTP 200 and look like
a successful filter. This router dependency compares the request's query keys with the
route's declared query parameters and answers 422 for every unknown key.

Only the console API is guarded — ``/api/site/*`` and the supervisor's own surface
``/api/supervisor/*``: the public layer (``/health``, ``/llms.txt``) and the hook
receiver keep their permissive parsing.
"""
from __future__ import annotations

from fastapi import HTTPException, Request

from ai_flywheel.core.supervisor import route_path

_GUARDED_PREFIXES = ("/api/site/", "/api/supervisor/")


def declared_query_params(request: Request) -> set[str]:
    """The query parameter names the matched route declares (aliases as sent on the wire)."""
    route = request.scope.get("route")
    dependant = getattr(route, "dependant", None)
    if dependant is None:
        return set()
    names: set[str] = set()
    for field in getattr(dependant, "query_params", ()) or ():
        alias = getattr(field, "alias", None)
        if alias:
            names.add(alias)
    return names


def reject_unknown_query_params(request: Request) -> None:
    """422 when a guarded request carries a query key the endpoint does not declare."""
    path = route_path(request.scope.get("path") or "", request.scope.get("root_path") or "")
    if not path.startswith(_GUARDED_PREFIXES):
        return
    allowed = declared_query_params(request)
    unknown = sorted(key for key in request.query_params.keys() if key not in allowed)
    if unknown:
        raise HTTPException(
            status_code=422,
            detail={
                "message": f"Unknown query parameter(s): {', '.join(unknown)}",
                "unknown": unknown,
                "allowed": sorted(allowed),
            },
        )
