"""API versioning: /api/v1 routes, legacy aliases and deprecation headers.

The stable API lives under /api/v1 and appears in the OpenAPI schema. The old
unversioned backend paths stay available as deprecated aliases with
Deprecation, Sunset and Link (successor-version) response headers.
"""

from pathlib import Path

from fastapi.testclient import TestClient

from app.core.api_versioning import API_PREFIX, API_VERSION, LEGACY_SUNSET


def _client():
    from app.main import app

    app.dependency_overrides.clear()
    return TestClient(app, raise_server_exceptions=False)


def test_openapi_lists_v1_routes_and_hides_legacy_aliases():
    app_obj = _client().app
    spec = app_obj.openapi()
    paths = set(spec["paths"])
    normalized = {p.rstrip("/") or "/" for p in paths}
    assert f"{API_PREFIX}/workflows" in normalized
    assert f"{API_PREFIX}/version" in normalized
    assert f"{API_PREFIX}/trigger/{{workflow_id}}" in normalized
    assert f"{API_PREFIX}/webhook/{{workflow_id}}" in normalized
    assert "/workflows" not in normalized
    assert "/auth/login" not in normalized
    # Non-API probes stay at the root and are still documented.
    for probe in ("/", "/health", "/liveness", "/readiness", "/metrics"):
        assert probe in paths
    for path in paths:
        assert path.startswith(API_PREFIX) or path in {
            "/",
            "/health",
            "/liveness",
            "/readiness",
            "/metrics",
        }, path


def test_v1_version_endpoint_and_header():
    client = _client()
    r = client.get(f"{API_PREFIX}/version")
    assert r.status_code == 200
    body = r.json()
    assert body["api_version"] == API_VERSION
    assert body["prefix"] == API_PREFIX
    assert body["legacy_deprecated"] is True
    assert body["legacy_sunset"] == LEGACY_SUNSET
    assert r.headers["x-api-version"] == API_VERSION
    assert "deprecation" not in r.headers
    assert "sunset" not in r.headers


def test_v1_and_legacy_routes_reach_the_same_handler():
    client = _client()
    v1 = client.post(f"{API_PREFIX}/auth/login", data={})
    legacy = client.post("/auth/login", data={})
    assert v1.status_code == 422
    assert legacy.status_code == 422
    assert v1.headers.get("x-api-version") == API_VERSION
    assert "deprecation" not in v1.headers


def test_legacy_route_gets_deprecation_sunset_and_link_headers():
    client = _client()
    r = client.post("/auth/login", data={})
    assert r.headers["deprecation"] == "true"
    assert r.headers["sunset"] == LEGACY_SUNSET
    assert r.headers["link"] == '</api/v1/auth/login>; rel="successor-version"'
    assert "x-api-version" not in r.headers


def test_legacy_link_header_keeps_query_string():
    client = _client()
    r = client.post("/auth/login?next=%2Fdashboard", data={})
    assert (
        r.headers["link"]
        == '</api/v1/auth/login?next=%2Fdashboard>; rel="successor-version"'
    )


def test_operational_probes_are_not_deprecated():
    client = _client()
    r = client.get("/liveness")
    assert r.status_code == 200
    assert "deprecation" not in r.headers
    assert "sunset" not in r.headers
    assert "x-api-version" not in r.headers


def test_versioning_doc_exists_and_matches_constants():
    doc = (
        Path(__file__).resolve().parents[2]
        / "docs"
        / "development"
        / "api-versioning.md"
    )
    text = doc.read_text(encoding="utf-8")
    assert API_PREFIX in text
    assert LEGACY_SUNSET in text
    assert "Deprecation" in text
    assert "Sunset" in text
    assert "successor-version" in text
