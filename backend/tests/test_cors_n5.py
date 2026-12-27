"""Regression tests for finding N5: CORS omits X-Tenant-Id / X-Request-ID and the Docker origin.

Before the fix, `allow_headers` on the CORSMiddleware listed only Authorization,
Content-Type, Accept, X-Webhook-Secret, X-Api-Key -- missing X-Tenant-Id (sent by the
frontend on every request for tenant switching) and X-Request-ID (echoed on responses
for tracing). Cross-origin preflight (OPTIONS) for those headers therefore failed, so
tenant switching broke from a browser origin. The default `cors_origins` also omitted
the bundled Docker frontend (`http://localhost:9000`, docker-compose maps 9000:80).

These tests exercise the real FastAPI app through TestClient and assert that a CORS
preflight now succeeds for the Docker origin and carries both headers, while an
unregistered origin is still rejected.
"""
import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client():
    from app.main import app

    app.dependency_overrides.clear()
    c = TestClient(app, raise_server_exceptions=False)
    try:
        yield c
    finally:
        app.dependency_overrides.clear()


DOCKER_ORIGIN = "http://localhost:9000"
LOCAL_DEV_ORIGIN = "http://localhost:3000"
UNKNOWN_ORIGIN = "http://evil.example.com"


def _preflight(client, origin, request_headers):
    """Send a CORS preflight OPTIONS and return the response."""
    return client.options(
        "/workflows",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": request_headers,
        },
    )


def test_docker_origin_is_allowed(client):
    # N5: the bundled Docker frontend origin must now be an allowed CORS origin.
    r = _preflight(client, DOCKER_ORIGIN, "X-Tenant-Id")
    assert r.status_code == 200, r.text
    assert r.headers["access-control-allow-origin"] == DOCKER_ORIGIN


def test_local_dev_origin_still_allowed(client):
    r = _preflight(client, LOCAL_DEV_ORIGIN, "X-Tenant-Id")
    assert r.status_code == 200, r.text
    assert r.headers["access-control-allow-origin"] == LOCAL_DEV_ORIGIN


def test_preflight_allows_x_tenant_id_and_x_request_id(client):
    # N5: both headers the frontend/tracing rely on must be in Access-Control-Allow-Headers.
    r = _preflight(
        client,
        DOCKER_ORIGIN,
        "X-Tenant-Id, X-Request-ID",
    )
    assert r.status_code == 200, r.text
    allowed = r.headers["access-control-allow-headers"].lower()
    assert "x-tenant-id" in allowed
    assert "x-request-id" in allowed


def test_preflight_allows_legacy_headers(client):
    # The previously-allowed headers must keep working (no regression).
    r = _preflight(
        client,
        LOCAL_DEV_ORIGIN,
        "Authorization, Content-Type, X-Webhook-Secret, X-Api-Key",
    )
    assert r.status_code == 200, r.text
    allowed = r.headers["access-control-allow-headers"].lower()
    for h in ("authorization", "content-type", "x-webhook-secret", "x-api-key"):
        assert h in allowed


def test_unknown_origin_rejected(client):
    # An origin not in cors_origins must not be granted access (fail closed).
    r = _preflight(client, UNKNOWN_ORIGIN, "X-Tenant-Id")
    # CORSMiddleware returns 200 for the preflight itself but omits the
    # Access-Control-Allow-Origin header when the origin is not allowed.
    assert "access-control-allow-origin" not in r.headers
