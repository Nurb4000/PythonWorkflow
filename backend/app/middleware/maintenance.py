"""Read-only enforcement middleware (findings T5.1).

When maintenance mode is enabled this middleware answers every *write* request
(POST/PUT/DELETE/PATCH) with ``503 Service Unavailable`` while reads (GET/HEAD/OPTIONS)
keep flowing. This lets an operator safely take the platform read-only for a migration
or maintenance window without dropping in-flight queries or blocking health probes.

It is a plain ASGI middleware (no base class), matching ``ActiveTenantMiddleware``: it
inspects the request method/path from the scope and short-circuits before routing so no
endpoint needs to know about maintenance mode. Health probes and the maintenance
management endpoint itself are bypassed (see ``bypass_paths``) so orchestrators keep the
instance healthy and admins can still toggle the mode back off.
"""
from __future__ import annotations

from typing import Iterable, Set

from fastapi.responses import JSONResponse

from app.services.maintenance_mode import is_maintenance_mode

# Methods that mutate state and must be blocked while read-only.
WRITE_METHODS = frozenset({"POST", "PUT", "DELETE", "PATCH"})


class MaintenanceMiddleware:
    def __init__(self, app, bypass_paths: Iterable[str] = ()) -> None:
        self.app = app
        # Normalized set of path prefixes that always pass through, regardless of mode.
        self.bypass: Set[str] = {p.rstrip("/") for p in bypass_paths if p}

    def _bypass(self, path: str) -> bool:
        normalized = path.rstrip("/") or "/"
        return normalized in self.bypass or any(
            normalized == bp or normalized.startswith(bp + "/") for bp in self.bypass
        )

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        method = scope.get("method", "GET").upper()
        path = scope.get("path", "/")

        if method in WRITE_METHODS and not self._bypass(path) and is_maintenance_mode():
            response = JSONResponse(
                {"detail": "Service is in maintenance mode (read-only). Please try again later."},
                status_code=503,
            )
            await response(scope, receive, send)
            return

        await self.app(scope, receive, send)
