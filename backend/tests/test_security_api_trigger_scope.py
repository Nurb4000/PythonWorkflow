"""Security regression tests: external API trigger scope (second review H1).

Before the fix, ``POST /api/trigger/{workflow_id}`` only checked that the
``X-Api-Key`` header resolved to an API token:

* the token's ``permissions`` were never checked, so a token issued without
  ``workflow_trigger`` could still start workflows;
* the workflow's tenant was never compared with the token owner's tenants, so a
  token from tenant A could start a workflow in tenant B;
* an inactive user's token still authenticated.

These tests use in-memory SQLite (aiosqlite) with the real
``create_api_token`` / ``verify_api_token_record`` code paths, mirroring
``test_findings_31_api_trigger_auth.py``.
"""
import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import app.api.webhooks as webhooks_module
from app.core.database import Base
from app.models.auth import User, user_tenants
from app.models.schemas import Workflow
from app.models.tenancy import Tenant
from app.services.auth_service import api_token_has_permission, auth_service


@pytest.fixture
async def db(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as session:
        monkeypatch.setattr(webhooks_module, "_check_rate_limit", lambda key: None)
        yield session
    await engine.dispose()


class _FakeRun:
    def __init__(self, run_id):
        self.id = run_id


@pytest.fixture
async def fake_scheduler(monkeypatch):
    class _FakeScheduler:
        async def trigger_external_api(self, workflow_id, input_data, api_key=None):
            return _FakeRun(run_id=999)

    fake = _FakeScheduler()
    monkeypatch.setattr(webhooks_module, "scheduler_service", fake)
    return fake


async def _make_tenant(db, name, slug):
    t = Tenant(name=name, slug=slug, is_active=True)
    db.add(t)
    await db.commit()
    await db.refresh(t)
    return t


async def _make_user(db, username, tenant_id=None, active=True):
    u = User(
        username=username,
        email=f"{username}@h1.test",
        password_hash="x",
        role="user",
        is_active=active,
        is_verified=True,
        tenant_id=tenant_id,
    )
    db.add(u)
    await db.commit()
    await db.refresh(u)
    return u


async def _make_workflow(db, name, tenant_id=None, wf_id=None):
    kwargs = {"name": name, "is_active": True, "tenant_id": tenant_id}
    if wf_id is not None:
        kwargs["id"] = wf_id
    wf = Workflow(**kwargs)
    db.add(wf)
    await db.commit()
    await db.refresh(wf)
    return wf


async def _issue_token(db, user, permissions):
    res = await auth_service.create_api_token(
        db, user.id, name="t", permissions=permissions
    )
    api_token = res["api_token"]
    # SQLite drops tz info; null expiry to avoid the tz-aware expiry comparison.
    api_token.expires_at = None
    await db.commit()
    return res["token"]


async def _call(db, x_api_key, workflow_id):
    return await webhooks_module.external_trigger(
        workflow_id=workflow_id,
        input_data={},
        x_api_key=x_api_key,
        x_forwarded_for="1.2.3.4",
        request=None,
        db=db,
    )


def test_api_token_has_permission_parsing():
    class _Tok:
        def __init__(self, perms):
            self.permissions = perms

    assert api_token_has_permission(_Tok("workflow_trigger"), "workflow_trigger")
    assert api_token_has_permission(_Tok("cmdb_read, workflow_trigger"), "workflow_trigger")
    assert not api_token_has_permission(_Tok("cmdb_read"), "workflow_trigger")
    assert not api_token_has_permission(_Tok(None), "workflow_trigger")
    # cmdb_all is a wildcard for CMDB permissions only.
    assert api_token_has_permission(_Tok("cmdb_all"), "cmdb_write")
    assert not api_token_has_permission(_Tok("cmdb_all"), "workflow_trigger")


@pytest.mark.asyncio
async def test_token_without_workflow_trigger_permission_is_403(db, fake_scheduler):
    user = await _make_user(db, "h1-noperm")
    token = await _issue_token(db, user, ["cmdb_read"])
    wf = await _make_workflow(db, "wf-h1-noperm")

    with pytest.raises(HTTPException) as exc:
        await _call(db, token, wf.id)
    assert exc.value.status_code == 403
    assert "workflow_trigger" in exc.value.detail


@pytest.mark.asyncio
async def test_token_can_trigger_workflow_in_own_tenant(db, fake_scheduler):
    tenant = await _make_tenant(db, "Tenant A", "h1-a")
    user = await _make_user(db, "h1-a-user", tenant_id=tenant.id)
    token = await _issue_token(db, user, ["workflow_trigger"])
    wf = await _make_workflow(db, "wf-h1-a", tenant_id=tenant.id)

    result = await _call(db, token, wf.id)
    assert result["success"] is True
    assert result["run_id"] == 999
    assert result["workflow_id"] == wf.id


@pytest.mark.asyncio
async def test_token_cannot_trigger_workflow_in_other_tenant(db, fake_scheduler):
    tenant_a = await _make_tenant(db, "Tenant A", "h1-a2")
    tenant_b = await _make_tenant(db, "Tenant B", "h1-b2")
    user = await _make_user(db, "h1-b-user", tenant_id=tenant_a.id)
    token = await _issue_token(db, user, ["workflow_trigger"])
    wf = await _make_workflow(db, "wf-h1-b", tenant_id=tenant_b.id)

    with pytest.raises(HTTPException) as exc:
        await _call(db, token, wf.id)
    # Same 404 as an unknown workflow: do not reveal other tenants' ids.
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_token_member_of_multiple_tenants_can_trigger_both(db, fake_scheduler):
    tenant_a = await _make_tenant(db, "Tenant A", "h1-a3")
    tenant_b = await _make_tenant(db, "Tenant B", "h1-b3")
    user = await _make_user(db, "h1-multi", tenant_id=tenant_a.id)
    await db.execute(
        user_tenants.insert().values(user_id=user.id, tenant_id=tenant_b.id)
    )
    await db.commit()
    token = await _issue_token(db, user, ["workflow_trigger"])
    wf = await _make_workflow(db, "wf-h1-b3", tenant_id=tenant_b.id)

    result = await _call(db, token, wf.id)
    assert result["success"] is True


@pytest.mark.asyncio
async def test_inactive_user_token_is_rejected(db, fake_scheduler):
    tenant = await _make_tenant(db, "Tenant A", "h1-a4")
    user = await _make_user(db, "h1-inactive", tenant_id=tenant.id)
    token = await _issue_token(db, user, ["workflow_trigger"])
    wf = await _make_workflow(db, "wf-h1-inactive", tenant_id=tenant.id)

    # Disable the user after the token was issued.
    user.is_active = False
    await db.commit()

    with pytest.raises(HTTPException) as exc:
        await _call(db, token, wf.id)
    assert exc.value.status_code == 401

    # verify_api_token itself also returns None for an inactive owner.
    assert await auth_service.verify_api_token(db, token) is None
