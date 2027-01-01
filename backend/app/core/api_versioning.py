"""API version constants and legacy deprecation response headers.

The current stable API is served under ``/api/v1``. The old unversioned
backend paths (for example ``/workflows``, reached publicly as
``/api/workflows``) stay available as deprecated aliases until the sunset date.
Legacy responses carry ``Deprecation``, ``Sunset`` and ``Link`` headers so
clients can find the versioned successor.
"""

from __future__ import annotations

from typing import Optional

API_VERSION = "v1"
API_PREFIX = "/api/v1"
# RFC 8594 HTTP-date (IMF-fixdate) for removal of the unversioned aliases.
LEGACY_SUNSET = "Sat, 31 Dec 2028 23:59:59 GMT"

# Non-API operational endpoints stay unversioned and are not deprecated.
_UNVERSIONED_EXACT = frozenset(
    {
        "/",
        "/health",
        "/liveness",
        "/readiness",
        "/metrics",
        "/docs",
        "/redoc",
        "/openapi.json",
    }
)


def is_unversioned_exempt(path: str) -> bool:
    """True for operational endpoints that live outside the API contract."""
    return (
        path in _UNVERSIONED_EXACT
        or path.startswith("/docs/")
        or path.startswith("/redoc/")
    )


def apply_api_version_headers(response, path: str, query: Optional[str] = None) -> None:
    """Attach version or deprecation headers to an API response."""
    if path == API_PREFIX or path.startswith(API_PREFIX + "/"):
        response.headers.setdefault("X-API-Version", API_VERSION)
        return
    if is_unversioned_exempt(path):
        return
    target = f"{API_PREFIX}{path}"
    if query:
        target = f"{target}?{query}"
    response.headers.setdefault("Deprecation", "true")
    response.headers.setdefault("Sunset", LEGACY_SUNSET)
    response.headers.setdefault("Link", f'<{target}>; rel="successor-version"')
