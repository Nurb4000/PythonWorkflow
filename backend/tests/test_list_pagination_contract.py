"""Regression tests for the shared list-pagination contract.

Every JSON list endpoint accepts ``page`` (1-indexed) and ``page_size``
(default 50, max 200) and returns the same envelope:

    {"items": [...], "total": N, "page": P, "page_size": S, "pages": N}
"""

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import audit as audit_api
from app.api.auth import get_current_user
from app.core.pagination import (
    DEFAULT_PAGE_SIZE,
    MAX_PAGE_SIZE,
    page_count,
    page_envelope,
    paginate_sequence,
)


def _entry(idx: int):
    return SimpleNamespace(
        to_dict=lambda: {
            "id": idx,
            "entity_type": "workflow",
            "entity_id": idx,
            "action": "update_workflow",
            "details": f"entry-{idx}",
        }
    )


class _Admin:
    id = 1
    role = "admin"
    username = "admin"
    roles = ["admin"]


# --------------------------------------------------------------------------- #
# Helper contract
# --------------------------------------------------------------------------- #
def test_page_envelope_includes_standard_fields_and_ceiling():
    result = page_envelope([{"id": 1}], total=5, page=2, page_size=2)
    assert result == {
        "items": [{"id": 1}],
        "total": 5,
        "page": 2,
        "page_size": 2,
        "pages": 3,
    }
    assert set(result) == {"items", "total", "page", "page_size", "pages"}


def test_page_count_for_empty_and_exact_multiples():
    assert page_count(0, 50) == 0
    assert page_count(1, 50) == 1
    assert page_count(50, 50) == 1
    assert page_count(51, 50) == 2


def test_paginate_sequence_slices_and_keeps_full_total():
    rows = list(range(1, 8))
    page1 = paginate_sequence(rows, 1, 3)
    page3 = paginate_sequence(rows, 3, 3)
    beyond = paginate_sequence(rows, 4, 3)
    assert page1 == {
        "items": [1, 2, 3],
        "total": 7,
        "page": 1,
        "page_size": 3,
        "pages": 3,
    }
    assert page3 == {"items": [7], "total": 7, "page": 3, "page_size": 3, "pages": 3}
    assert beyond == {"items": [], "total": 7, "page": 4, "page_size": 3, "pages": 3}


def test_paginate_sequence_handles_fastapi_query_defaults_when_called_directly():
    class QueryLike:
        def __init__(self, default):
            self.default = default

    result = paginate_sequence(
        list(range(120)), QueryLike(1), QueryLike(DEFAULT_PAGE_SIZE)
    )
    assert len(result["items"]) == DEFAULT_PAGE_SIZE
    assert result["total"] == 120 and result["pages"] == 3


# --------------------------------------------------------------------------- #
# HTTP contract + validation on a real router
# --------------------------------------------------------------------------- #
@pytest.fixture
def audit_client(monkeypatch):
    async def fake_get_audit_trail(
        db,
        entity_type=None,
        entity_id=None,
        user_id=None,
        limit=100,
        offset=0,
        **kwargs,
    ):
        rows = [_entry(i) for i in range(1, 6)]
        return rows[offset : offset + limit]

    async def fake_count_entries(*args, **kwargs):
        return 5

    monkeypatch.setattr(
        audit_api.audit_service, "get_audit_trail", fake_get_audit_trail
    )
    monkeypatch.setattr(audit_api.audit_service, "count_entries", fake_count_entries)

    application = FastAPI()
    application.include_router(audit_api.router)
    application.dependency_overrides[get_current_user] = lambda: _Admin()
    application.dependency_overrides[audit_api.get_db] = lambda: None
    return TestClient(application)


def test_list_endpoint_returns_standard_envelope_and_paginates(audit_client):
    first = audit_client.get("/audit/", params={"page": 1, "page_size": 2})
    assert first.status_code == 200, first.text
    body = first.json()
    assert set(body) == {"items", "total", "page", "page_size", "pages"}
    assert body["total"] == 5
    assert body["page"] == 1 and body["page_size"] == 2 and body["pages"] == 3
    assert [e["id"] for e in body["items"]] == [1, 2]

    second = audit_client.get("/audit/", params={"page": 2, "page_size": 2}).json()
    assert [e["id"] for e in second["items"]] == [3, 4]
    third = audit_client.get("/audit/", params={"page": 3, "page_size": 2}).json()
    assert [e["id"] for e in third["items"]] == [5]

    empty = audit_client.get("/audit/", params={"page": 9, "page_size": 2}).json()
    assert empty["items"] == [] and empty["total"] == 5 and empty["pages"] == 3


def test_list_endpoint_defaults_and_rejects_invalid_paging(audit_client):
    default = audit_client.get("/audit/")
    assert default.status_code == 200
    body = default.json()
    assert body["page"] == 1
    assert body["page_size"] == DEFAULT_PAGE_SIZE
    assert body["pages"] == 1

    for params in (
        {"page": 0},
        {"page": -1},
        {"page_size": 0},
        {"page_size": MAX_PAGE_SIZE + 1},
    ):
        r = audit_client.get("/audit/", params=params)
        assert r.status_code == 422, (params, r.status_code, r.text)


# --------------------------------------------------------------------------- #
# Route schema coverage
# --------------------------------------------------------------------------- #
def _operation(spec, wanted_path):
    for path, methods in spec["paths"].items():
        if path.rstrip("/") == wanted_path.rstrip("/") and "get" in methods:
            return methods["get"]
    raise AssertionError(f"GET {wanted_path} not found in OpenAPI schema")


@pytest.mark.parametrize(
    "path",
    [
        "/workflows",
        "/forms",
        "/tasks",
        "/notifications",
        "/audit",
        "/auth/users",
        "/auth/groups",
        "/auth/sessions",
        "/auth/{user_id}/tokens",
        "/portal/workflows",
        "/portal/my-runs",
        "/portal/failed-runs",
        "/portal/my-tasks",
        "/reports",
        "/reports/dashboards",
        "/scheduled",
        "/marketplace/items",
        "/marketplace/my-nodes",
        "/credentials",
        "/escalation-rules",
        "/data-fields",
        "/sql-views",
        "/cmdb/types",
        "/cmdb/items",
        "/services/services",
        "/services/categories",
        "/admin/runs",
        "/admin/schedules",
        "/admin/logs",
        "/admin/form-uploads",
        "/admin/webhook-logs",
        "/admin/webhook-logs/dead-letter",
        "/kb-articles",
        "/kb-articles/featured",
        "/kb-articles/admin",
        "/tenants",
        "/tenants/{tenant_id}/members",
        "/date-targets",
        "/field-library",
    ],
)
def test_list_routes_document_standard_page_parameters(path):
    from app.core.api_versioning import API_PREFIX
    from app.main import app

    spec = app.openapi()
    op = _operation(spec, f"{API_PREFIX}{path}")
    by_name = {p["name"]: p for p in op.get("parameters", []) if p.get("in") == "query"}
    assert "page" in by_name, f"{path} is missing page query parameter"
    assert "page_size" in by_name, f"{path} is missing page_size query parameter"
    page_schema = by_name["page"]["schema"]
    size_schema = by_name["page_size"]["schema"]
    assert page_schema.get("minimum", 1) >= 1
    assert size_schema.get("maximum") == MAX_PAGE_SIZE
    assert size_schema.get("default") == DEFAULT_PAGE_SIZE
