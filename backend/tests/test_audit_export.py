"""
Tests for T5.3: audit-trail export + global search.

Covers the two gaps called out in the review:
  * date-range filtering and free-text / field search across the whole trail;
  * a CSV download of the same filtered set.

It also locks in the fix for a latent bug discovered while implementing T5.3:
``audit_service`` previously imported a non-existent ``app.models.audit_log``
module and queried ``entity_type``/``entity_id``/``changes`` columns that do not
exist on the real ``audit_logs`` table (whose columns are
``resource_type``/``resource_id``/``details``). Both audit endpoints therefore
failed at runtime. The service now reads/writes the real model, so these tests
exercise actual persisted rows.

Persistence uses the fresh-schema PostgreSQL ``db_engine`` fixture; entries are
written through the real ``AuditLog`` model and read back through the service.
Admin/seed helpers are plain async functions (mirroring test_webhook_retry.py)
so there is no fixture-name collision with the audit fixtures under test.
"""
import csv
import io
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import app.models  # noqa: F401 -- register every model on Base.metadata
from app.models.auth import AuditLog, User
from app.services import audit_service as audit_svc
from app.api import audit as audit_api


# --------------------------------------------------------------------------- #
# Fixtures / helpers
# --------------------------------------------------------------------------- #
@pytest_asyncio.fixture
async def session(db_engine):
    """Committed-seed session on the test DB (data must be visible to the service)."""
    factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as s:
        yield s


async def _make_admin(session):
    admin = User(
        username="admin_t53",
        email="admin_t53@test.local",
        password_hash="x",
        role="admin",
    )
    session.add(admin)
    await session.flush()
    return admin


def _row(session, *, action, resource_type, resource_id, details, user_id, age_hours=0):
    """Insert one audit_logs row ``age_hours`` in the past."""
    ts = datetime.now(timezone.utc) - timedelta(hours=age_hours)
    session.add(AuditLog(
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        details=details,
        user_id=user_id,
        timestamp=ts,
    ))


async def _seed(session):
    """Create an admin + a mix of rows across entities/users/ages. Returns the admin."""
    admin = await _make_admin(session)
    _row(session, action="create_workflow", resource_type="workflow",
         resource_id=100, details="Created workflow 'invoicing'", user_id=admin.id, age_hours=1)
    _row(session, action="update_workflow", resource_type="workflow",
         resource_id=100, details="Changed trigger node", user_id=admin.id, age_hours=100)
    _row(session, action="delete_workflow", resource_type="workflow",
         resource_id=200, details="Deleted draft", user_id=admin.id, age_hours=2)
    _row(session, action="role_change", resource_type="user",
         resource_id=admin.id, details="Promoted to admin", user_id=admin.id, age_hours=3)
    await session.commit()
    return admin


# --------------------------------------------------------------------------- #
# Service: filtering + search + ordering + count
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_filters_by_entity_type(session):
    admin = await _seed(session)
    _row(session, action="run_workflow", resource_type="workflow",
         resource_id=300, details="different tenant", user_id=admin.id, age_hours=1)
    await session.commit()
    entries = await audit_svc.audit_service.get_audit_trail(session, entity_type="workflow", limit=50)
    assert {e.entity_id for e in entries} == {100, 200, 300}
    assert all(e.entity_type == "workflow" for e in entries)


@pytest.mark.asyncio
async def test_filters_by_user_id(session):
    admin = await _seed(session)
    entries = await audit_svc.audit_service.get_audit_trail(session, user_id=admin.id, limit=50)
    assert len(entries) == 4
    assert all(e.user_id == admin.id for e in entries)


@pytest.mark.asyncio
async def test_filters_by_entity_id(session):
    await _seed(session)
    entries = await audit_svc.audit_service.get_audit_trail(
        session, entity_type="workflow", entity_id=100, limit=50
    )
    assert {e.entity_id for e in entries} == {100}
    assert len(entries) == 2


@pytest.mark.asyncio
async def test_date_range_is_inclusive_window(session):
    # Seeded rows live in the past (age_hours). A window of the last 24h captures
    # the 1h/2h/3h-old rows and excludes the 100h-old row.
    now = datetime.now(timezone.utc)
    await _seed(session)
    entries = await audit_svc.audit_service.get_audit_trail(
        session, limit=50,
        start_date=(now - timedelta(hours=24)).isoformat(),
        end_date=now.isoformat(),
    )
    ages = [(now - e.timestamp).total_seconds() / 3600 for e in entries]
    assert len(ages) == 3, f"expected 3 rows in window, got {len(ages)}: {ages}"
    assert all(0 <= a <= 24 for a in ages)
    # The 100h-old row must be excluded.
    assert not any(a > 24 for a in ages)


@pytest.mark.asyncio
async def test_search_matches_action_details_and_type_case_insensitive(session):
    await _seed(session)
    # "INVOICING" appears only in workflow 100's details; case-insensitive.
    entries = await audit_svc.audit_service.get_audit_trail(session, search="invoicing", limit=50)
    assert len(entries) == 1
    assert entries[0].entity_id == 100
    assert "invoicing" in entries[0].details.lower()

    # Search on resource_type.
    by_type = await audit_svc.audit_service.get_audit_trail(session, search="USER", limit=50)
    assert len(by_type) == 1
    assert by_type[0].entity_type == "user"

    # Search on action substring.
    by_action = await audit_svc.audit_service.get_audit_trail(session, search="delete", limit=50)
    assert len(by_action) == 1
    assert by_action[0].action == "delete_workflow"


@pytest.mark.asyncio
async def test_newest_first_and_limit(session):
    await _seed(session)
    entries = await audit_svc.audit_service.get_audit_trail(session, limit=50)
    timestamps = [e.timestamp for e in entries]
    assert timestamps == sorted(timestamps, reverse=True)

    limited = await audit_svc.audit_service.get_audit_trail(session, limit=2)
    assert len(limited) == 2


@pytest.mark.asyncio
async def test_count_entries_respects_filters(session):
    await _seed(session)
    total = await audit_svc.audit_service.count_entries(session)
    assert total == 4
    wf = await audit_svc.audit_service.count_entries(session, entity_type="workflow")
    assert wf == 3
    matched = await audit_svc.audit_service.count_entries(session, search="workflow")
    # create/update/delete_workflow rows (3) match "workflow" in details/type.
    assert matched == 3


@pytest.mark.asyncio
async def test_bad_date_params_degrade_to_no_bound(session):
    await _seed(session)
    # Invalid / empty date strings must not raise; they act as unbounded.
    entries = await audit_svc.audit_service.get_audit_trail(
        session, limit=50, start_date="not-a-date", end_date=""
    )
    assert len(entries) == 4


# --------------------------------------------------------------------------- #
# API: JSON list endpoint
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_list_endpoint_json_filters_and_total(session):
    admin = await _seed(session)
    resp = await audit_api.list_audit_trail(
        entity_type="workflow", entity_id=None, user_id=None,
        start_date=None, end_date=None, search=None, page=1, page_size=50,
        current_user=admin, db=session,
    )
    assert resp["total"] == 3
    assert len(resp["items"]) == 3
    assert resp["page"] == 1 and resp["page_size"] == 50 and resp["pages"] == 1
    assert all(e["entity_type"] == "workflow" for e in resp["items"])


@pytest.mark.asyncio
async def test_list_endpoint_search(session):
    admin = await _seed(session)
    resp = await audit_api.list_audit_trail(
        entity_type=None, entity_id=None, user_id=None,
        start_date=None, end_date=None, search="invoicing", page=1, page_size=50,
        current_user=admin, db=session,
    )
    assert resp["total"] == 1
    assert resp["items"][0]["entity_id"] == 100


# --------------------------------------------------------------------------- #
# API: CSV export endpoint
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_export_csv_content_and_headers(session):
    admin = await _seed(session)
    resp = await audit_api.export_audit_trail(
        entity_type="workflow", entity_id=None, user_id=None,
        start_date=None, end_date=None, search=None, limit=50,
        current_user=admin, db=session,
    )
    assert resp.headers["content-type"].startswith("text/csv")
    disp = resp.headers["content-disposition"]
    assert disp.startswith("attachment; filename=audit_")

    text = resp.body.decode("utf-8")
    reader = csv.DictReader(io.StringIO(text))
    rows = list(reader)
    assert len(rows) == 3
    assert {r["entity_id"] for r in rows} == {"100", "200"}
    # Header column order is stable and includes the real fields.
    assert reader.fieldnames[:4] == ["id", "timestamp", "entity_type", "entity_id"]
    assert any(r["details"] == "Created workflow 'invoicing'" for r in rows)


@pytest.mark.asyncio
async def test_export_csv_search_filter(session):
    admin = await _seed(session)
    resp = await audit_api.export_audit_trail(
        entity_type=None, entity_id=None, user_id=None,
        start_date=None, end_date=None, search="role_change", limit=50,
        current_user=admin, db=session,
    )
    text = resp.body.decode("utf-8")
    rows = list(csv.DictReader(io.StringIO(text)))
    assert len(rows) == 1
    assert rows[0]["action"] == "role_change"


@pytest.mark.asyncio
async def test_export_csv_inverted_range_returns_400(session):
    admin = await _make_admin(session)
    with pytest.raises(HTTPException) as exc:
        await audit_api.export_audit_trail(
            start_date="2020-01-02", end_date="2020-01-01",
            limit=50, current_user=admin, db=session,
        )
    assert exc.value.status_code == 400


# --------------------------------------------------------------------------- #
# API: existing per-entity / per-user endpoints still work against real model
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_entity_endpoint_returns_real_rows(session):
    admin = await _seed(session)
    resp = await audit_api.get_entity_audit_trail(
        "workflow", 100, page=1, page_size=50, current_user=admin, db=session
    )
    assert resp["total"] == 2
    assert resp["page"] == 1 and resp["page_size"] == 50 and resp["pages"] == 1
    assert all(e["action"].startswith("create_workflow") or e["action"].startswith("update_workflow")
               for e in resp["items"])


@pytest.mark.asyncio
async def test_user_endpoint_returns_real_rows(session):
    admin = await _seed(session)
    resp = await audit_api.get_user_audit_trail(
        admin.id, page=1, page_size=50, current_user=admin, db=session
    )
    assert resp["total"] == 4
    assert len(resp["items"]) == 4


# --------------------------------------------------------------------------- #
# API: FastAPI integration — admin guard on the new endpoints
# --------------------------------------------------------------------------- #
@pytest.fixture
def app():
    application = FastAPI()
    application.include_router(audit_api.router)
    application.dependency_overrides.clear()
    return application


def test_integration_list_endpoint_rejects_non_admin(app):
    from app.api.auth import get_current_user

    class _FakeUser:
        role = "user"
        id = 9
        username = "u9"
        roles = []

    application = app
    application.dependency_overrides[get_current_user] = lambda: _FakeUser()
    client = TestClient(application)
    resp = client.get("/audit/")
    assert resp.status_code == 403


def test_integration_export_endpoint_ok_as_admin(app):
    """Admin reaches the export endpoint; a non-admin is rejected at the guard.

    The service is monkeypatched to return fake entries (matching the pattern in
    test_audit_authorization.py) and get_db is overridden to None, so the CSV
    generation path is exercised without touching Postgres (avoids an asyncpg
    protocol conflict from a second sessionmaker on db_engine).
    """
    from app.api.auth import get_current_user

    class _FakeUser:
        role = "user"
        id = 9
        username = "u9"
        roles = []

    class _AdminUser:
        role = "admin"
        id = 1
        username = "admin"
        roles = []

    class _FakeEntry:
        def to_dict(self):
            return {
                "id": 1, "timestamp": "2026-01-01T00:00:00+00:00",
                "entity_type": "workflow", "entity_id": 5, "action": "create_workflow",
                "user_name": "admin", "user_id": 1, "details": "Created workflow",
                "ip_address": "127.0.0.1", "user_agent": "test",
            }

    async def _fake_get_audit_trail(*a, **k):
        return [_FakeEntry()]

    application = app
    audit_api.audit_service.get_audit_trail = _fake_get_audit_trail
    application.dependency_overrides[get_current_user] = lambda: _FakeUser()
    application.dependency_overrides[audit_api.get_db] = lambda: None
    client = TestClient(application)

    # get_current_admin is declared before get_db in the signature, so a non-admin
    # is rejected with 403 before any DB query runs.
    assert client.get("/audit/export").status_code == 403

    # Admin path: the monkeypatched service returns one entry, so CSV has header + 1 row.
    application.dependency_overrides[get_current_user] = lambda: _AdminUser()
    resp = client.get("/audit/export")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/csv")
    assert resp.headers["content-disposition"].startswith("attachment; filename=audit_")
    body = resp.text
    assert body.count("\n") >= 2, "expected header row plus one data row"
    assert "create_workflow" in body
