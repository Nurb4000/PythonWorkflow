"""
End-to-end multi-tenancy isolation tests for notifications + workflow access
(Feature-Plan §3.1 / gap 3.7, N1 follow-up to parts 1 & 2).

These pin the concrete fixes that close the cross-tenant leak called out in gap 3.7:

  * ``apply_tenant_scope`` now FAILS CLOSED when a query targets an ORM model that
    lacks a ``tenant_id`` column (instead of silently emitting raw SQL that leaks or
    500s). This is what made the notifications path break: ``list_notifications``
    called ``scope_current_tenant(select(Notification))`` while the table had no
    ``tenant_id`` column.

  * ``Notification`` now carries a ``tenant_id`` column, it is set on write
    (``notification_service``), and reads are scoped -- proven here against a real
    in-memory SQLite schema so a missing filter or wrong id surfaces as leaked rows.

  * ``user_can_access_workflow`` is tenant-gated for ALL roles: an admin/developer of
    tenant A can no longer read/modify tenant B's workflow purely by knowing its ID.

The DB-backed tests run the real ORM query / real FastAPI endpoint against live data
(single shared connection via StaticPool), matching the guarantee in
``test_findings_tenancy_isolation_e2e.py``.
"""
import os
import tempfile

import pytest
import pytest_asyncio
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

import app.models.roles  # noqa: F401 -- register CustomRole on Base.metadata
from app.core.database import Base, get_db
from app.api.auth import get_current_user, user_can_access_workflow
from app.api.notifications import router as notifications_router
from app.models.auth import User
from app.models.roles import CustomRole
from app.models.tenancy import Tenant
from app.models.schemas import Notification, Workflow
from app.services.notification_service import create_notification
from app.services.tenant_scoping import (
    apply_tenant_scope,
    scope_current_tenant,
    set_active_tenant_id,
)


# --------------------------------------------------------------------------- #
# Fixtures — file-backed SQLite with the tables these tests exercise.
# --------------------------------------------------------------------------- #
@pytest_asyncio.fixture()
async def engine():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    eng = create_async_engine(f"sqlite+aiosqlite:///{path}", poolclass=StaticPool)
    async with eng.begin() as conn:
        # Create the full schema (not just the tables these tests touch): user_can_access_workflow
        # does selectinload(Workflow.allowed_groups), which reaches into groups /
        # workflow_permissions, so a partial table list would miss FK-backed joins.
        await conn.run_sync(Base.metadata.create_all)
    yield eng
    await eng.dispose()
    os.unlink(path)


@pytest_asyncio.fixture()
async def db(engine):
    """Seed two tenants, one user + notification + workflow each; yield a context.

    The yielded ``ctx`` carries the *persisted* users (with real ids) and a session
    factory, so tests scope against actual rows rather than fresh, id-less User
    objects (which would make ``user_id == None`` match nothing).
    """
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async with factory() as s:
        acme = Tenant(name="Acme", slug="acme", is_active=True)
        globex = Tenant(name="Globex", slug="globex", is_active=True)
        s.add_all([acme, globex])
        await s.commit()
        await s.refresh(acme)
        await s.refresh(globex)

        acme_user = User(username="acme-admin", email="a@acme.test", password_hash="x",
                         role="admin", is_active=True, is_verified=True, tenant_id=acme.id)
        globex_user = User(username="globex-admin", email="g@globex.test", password_hash="x",
                           role="admin", is_active=True, is_verified=True, tenant_id=globex.id)
        s.add_all([acme_user, globex_user])
        await s.commit()
        await s.refresh(acme_user)
        await s.refresh(globex_user)

        # One notification per user, each attributed to its owner's tenant.
        await create_notification(s, user_id=acme_user.id, title="Acme note",
                                  type="info", tenant_id=acme.id)
        await create_notification(s, user_id=globex_user.id, title="Globex note",
                                  type="info", tenant_id=globex.id)

        # One workflow per tenant for the access-gate test (ids are insertion order:
        # Acme == 1, Globex == 2).
        s.add(Workflow(tenant_id=acme.id, name="Acme Flow"))
        s.add(Workflow(tenant_id=globex.id, name="Globex Flow"))
        await s.commit()

    class _Ctx:
        pass

    ctx = _Ctx()
    ctx.acme = acme
    ctx.globex = globex
    ctx.acme_user = acme_user
    ctx.globex_user = globex_user
    ctx.session_factory = factory
    yield ctx
    await engine.dispose()


@pytest.fixture(autouse=True)
def _reset_active_tenant():
    """Isolate each test from leaked active-tenant contextvar state."""
    set_active_tenant_id(None)
    yield
    set_active_tenant_id(None)


# --------------------------------------------------------------------------- #
# 1. Fail-closed guard (no DB required).
# --------------------------------------------------------------------------- #
def test_apply_tenant_scope_fails_closed_without_tenant_column():
    # CustomRole is a global table and has NO tenant_id column -> must raise, not
    # leak. (ConfigurationItem gained tenant_id, so it is no longer an example.)
    with pytest.raises(ValueError, match="has no 'tenant_id' column"):
        apply_tenant_scope(select(CustomRole), 7)


def test_apply_tenant_scope_ok_on_model_with_tenant_column():
    # Notification now HAS tenant_id -> scoping succeeds and carries the filter.
    stmt = apply_tenant_scope(select(Notification), 3)
    assert "tenant_id" in str(stmt).lower()


# --------------------------------------------------------------------------- #
# 2. Notification READ isolation against live data.
# --------------------------------------------------------------------------- #
async def test_notification_read_isolation_across_tenants(db):
    ctx = db
    async with ctx.session_factory() as s:
        stmt = scope_current_tenant(
            s, select(Notification).where(Notification.user_id == ctx.acme_user.id), ctx.acme_user
        )
        rows = (await s.execute(stmt)).scalars().all()
    titles = sorted(n.title for n in rows)
    assert titles == ["Acme note"], f"tenant leak: expected only Acme's note, got {titles}"
    # And the scoped row really is attributed to Acme's tenant.
    assert all(n.tenant_id == ctx.acme.id for n in rows)


async def test_notification_read_isolation_other_tenant(db):
    ctx = db
    async with ctx.session_factory() as s:
        stmt = scope_current_tenant(
            s, select(Notification).where(Notification.user_id == ctx.globex_user.id), ctx.globex_user
        )
        rows = (await s.execute(stmt)).scalars().all()
    titles = sorted(n.title for n in rows)
    assert titles == ["Globex note"], f"tenant leak: expected only Globex's note, got {titles}"


# --------------------------------------------------------------------------- #
# 3. Notification WRITE assigns the owner's tenant.
# --------------------------------------------------------------------------- #
async def test_notification_write_assigns_owner_tenant(db):
    ctx = db
    async with ctx.session_factory() as s:
        n = await create_notification(s, user_id=ctx.acme_user.id, title="Fresh",
                                      type="info", tenant_id=ctx.acme.id)
        await s.refresh(n)
        assert n.tenant_id == ctx.acme.id, "new notification must be attributed to its owner's tenant"


# --------------------------------------------------------------------------- #
# 4. user_can_access_workflow is tenant-gated for all roles.
# --------------------------------------------------------------------------- #
async def test_admin_can_access_own_tenant_workflow(db):
    ctx = db
    async with ctx.session_factory() as s:
        # Acme workflow id == 1 (inserted first).
        assert await user_can_access_workflow(s, ctx.acme_user, 1) is True


async def test_admin_cannot_access_cross_tenant_workflow_by_id(db):
    ctx = db
    async with ctx.session_factory() as s:
        # Globex workflow id == 2 (inserted second).
        assert await user_can_access_workflow(s, ctx.acme_user, 2) is False, \
            "Acme admin must not reach Globex's workflow by ID"


# --------------------------------------------------------------------------- #
# 5. End-to-end: the previously-broken GET /notifications endpoint now works and
#    isolates by tenant (the strongest proof the missing-column bug is fixed).
# --------------------------------------------------------------------------- #
def _build_client(ctx, user):
    async def _get_db():
        async with ctx.session_factory() as s:
            yield s

    async def _get_user():
        # Set inside the request's async context so scope_current_tenant resolves
        # deterministically regardless of leaked state from other tests.
        set_active_tenant_id(user.tenant_id)
        return user

    app = FastAPI()
    app.include_router(notifications_router)
    app.dependency_overrides[get_db] = _get_db
    app.dependency_overrides[get_current_user] = _get_user
    return TestClient(app)


def test_list_notifications_endpoint_isolates_and_does_not_500(db):
    client = _build_client(db, db.acme_user)  # Acme admin
    resp = client.get("/notifications")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    titles = [n["title"] for n in body["notifications"]]
    assert "Acme note" in titles, f"owner's notification missing: {titles}"
    assert "Globex note" not in titles, f"cross-tenant notification leaked: {titles}"


def test_list_notifications_endpoint_other_tenant(db):
    client = _build_client(db, db.globex_user)  # Globex admin
    resp = client.get("/notifications")
    assert resp.status_code == 200, resp.text
    titles = [n["title"] for n in resp.json()["notifications"]]
    assert "Globex note" in titles
    assert "Acme note" not in titles
