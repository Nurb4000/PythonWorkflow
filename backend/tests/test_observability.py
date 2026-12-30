"""Regression tests for T3.1 observability surface.

Covers the dependency-free metrics registry (unit-level) and the three live probes
(`/liveness`, `/readiness`, `/metrics`) wired into the real FastAPI app in
``app.main``. These guard against two regressions already seen during implementation:

* ``metrics_registry`` referenced before import (NameError -> 500 on /metrics).
* Prometheus histogram labels rendered without curly braces
  (``http_request_duration_secondsmethod=...`` instead of ``..._seconds{method=...}``).
"""
import types

import pytest
from fastapi.testclient import TestClient

from app.services.metrics import (
    METRICS_EXCLUDED,
    MetricsMiddleware,
    MetricsRegistry,
    _normalize_path,
)


# ---------------------------------------------------------------------------
# Unit tests: MetricsRegistry + path normalization
# ---------------------------------------------------------------------------


def test_normalize_path_collapses_trailing_id():
    """Dynamic id segments collapse to <id> so counters stay low-cardinality."""
    assert _normalize_path("/workflows/123/steps/7") == "/workflows/<id>/steps/<id>"
    assert _normalize_path("/workflows/123") == "/workflows/<id>"
    assert _normalize_path("/health") == "/health"
    assert _normalize_path("/?a=b") == "/"


def test_probe_paths_are_excluded():
    """Liveness/readiness/metrics/health must not pollute request counters."""
    for path in ("/liveness", "/readiness", "/metrics", "/health"):
        assert path in METRICS_EXCLUDED


def test_record_request_populates_counters_and_render():
    reg = MetricsRegistry()
    reg.record_request("GET", "/workflows/42", 200, 0.010)
    out = reg.render()
    assert 'http_requests_total{method="GET",path="/workflows/<id>",status="200"} 1' in out


def test_histogram_buckets_are_cumulative_and_closed():
    reg = MetricsRegistry()
    for _ in range(3):
        reg.record_request("POST", "/x", 201, 0.02)  # all <= 0.025 bucket
    out = reg.render()
    # Cumulative: each higher bucket count >= the previous; +Inf equals _count.
    counts = []
    for line in out.splitlines():
        if line.startswith("http_request_duration_seconds") and "_bucket " in line:
            counts.append(int(line.rsplit(" ", 1)[1]))
    assert counts == sorted(counts)
    assert counts[-1] == 3  # +Inf bucket equals total observations
    assert "_sum 0.060000" in out
    assert "_count 3" in out


def test_histogram_labels_have_curly_braces():
    """Regression: labels must be wrapped in { } (the brace bug from implementation)."""
    reg = MetricsRegistry()
    reg.record_request("GET", "/x", 200, 0.001)
    out = reg.render()
    assert 'http_request_duration_seconds{method="GET",path="/x"}_bucket' in out
    # The broken form (missing braces) must NOT appear.
    assert "secondsmethod=" not in out


def test_active_gauge_increments_then_decrements():
    """enter/exit must balance so the in-flight gauge returns to zero."""
    reg = MetricsRegistry()
    reg.enter("GET")
    assert f'active_requests{{method="GET"}} 1' in reg.render()
    reg.exit("GET")
    assert f'active_requests{{method="GET"}} 0' in reg.render()


def test_middleware_records_request_through_wrapped_send():
    """The ASGI middleware must record a real request end-to-end."""
    reg = MetricsRegistry()

    async def inner_app(scope, receive, send):
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"text/plain")],
            }
        )
        await send({"type": "http.response.body", "body": b"ok"})

    mw = MetricsMiddleware(inner_app, registry=reg)
    scope = {"type": "http", "method": "GET", "path": "/tracked", "headers": []}

    async def receive():
        return {"type": "http.request"}

    async def send(event):
        pass

    # TestClient runs sync; drive the ASGI coroutine directly via asyncio.
    import asyncio

    asyncio.run(mw(scope, receive, send))
    assert ("GET", "/tracked", "200") in reg.requests


# ---------------------------------------------------------------------------
# Integration tests: live probes against the real app
# ---------------------------------------------------------------------------


@pytest.fixture
def client():
    from app.main import app

    app.dependency_overrides.clear()
    c = TestClient(app, raise_server_exceptions=False)
    try:
        yield c
    finally:
        app.dependency_overrides.clear()


def test_liveness_returns_200(client):
    resp = client.get("/liveness")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_metrics_returns_200_with_prometheus_body(client, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "metrics_token", "test-metrics-token")
    headers = {"Authorization": "Bearer test-metrics-token"}
    resp = client.get("/metrics", headers=headers)
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/")
    body = resp.text
    # Always-present series, plus the request counter once a tracked request has fired.
    assert "app_info" in body
    assert "app_uptime_seconds" in body
    client.get("/openapi.json")
    assert 'http_requests_total{method="GET",path="/openapi.json"' in client.get(
        "/metrics", headers=headers
    ).text


def test_metrics_requires_auth(client, monkeypatch):
    """Second review: /metrics is not anonymous (401 without a token, 401 on wrong)."""
    from app.core.config import settings

    monkeypatch.setattr(settings, "metrics_token", "test-metrics-token")
    assert client.get("/metrics").status_code == 401
    wrong = client.get("/metrics", headers={"Authorization": "Bearer wrong-token"})
    assert wrong.status_code == 401


def test_metrics_allows_developer_token_but_not_plain_user(client, monkeypatch):
    import types
    import app.api.auth as auth_module
    from app.core.config import settings
    from fastapi import HTTPException

    monkeypatch.setattr(settings, "metrics_token", None)

    async def fake_user(token, db):
        if token == "dev-token":
            return types.SimpleNamespace(role="user", roles=["developer"])
        if token == "user-token":
            return types.SimpleNamespace(role="user", roles=[])
        raise HTTPException(status_code=401, detail="Invalid authentication credentials")

    monkeypatch.setattr(auth_module, "get_current_user", fake_user)
    assert client.get("/metrics").status_code == 401
    assert client.get("/metrics", headers={"Authorization": "Bearer user-token"}).status_code == 403
    assert client.get("/metrics", headers={"Authorization": "Bearer dev-token"}).status_code == 200


def test_metrics_records_a_prior_request(client, monkeypatch):
    """A non-excluded request must show up in the counters on the next /metrics call."""
    from app.core.config import settings

    monkeypatch.setattr(settings, "metrics_token", "test-metrics-token")
    headers = {"Authorization": "Bearer test-metrics-token"}
    # Prime one tracked request (path is not in the excluded set).
    client.get("/openapi.json")
    body = client.get("/metrics", headers=headers).text
    assert 'http_requests_total{method="GET",path="/openapi.json"' in body


def test_readiness_returns_200_when_db_up(client):
    resp = client.get("/readiness")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ready"}


def test_readiness_returns_503_when_db_down(client, monkeypatch):
    """Readiness must fail closed: patch the DB factory to raise -> 503."""
    from app import main as main_module

    def boom():
        raise RuntimeError("database unreachable")

    monkeypatch.setattr(main_module, "async_session_factory", boom)
    resp = client.get("/readiness")
    assert resp.status_code == 503
    assert resp.json()["status"] == "not_ready"
