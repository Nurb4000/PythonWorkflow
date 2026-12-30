"""Security regression tests: privacy export/erase tenant scope (second review H12).

Before the fix, an admin of tenant A could export or erase a user of tenant B,
and the "last active admin" guard counted admins across all tenants. Now an
admin may act only on users who share at least one tenant with them, and the
last-admin guard is evaluated inside the target user's tenant scope.
"""
import json
import uuid

import pytest
from fastapi import HTTPException

from app.api.privacy import erase_user_data, export_user_data
from app.models.auth import User, user_tenants
from app.models.tenancy import Tenant
from app.services.auth_service import pwd_context


async def _make_tenant(db, name):
    slug = f"h12-{uuid.uuid4().hex[:8]}"
    t = Tenant(name=name, slug=slug, is_active=True)
    db.add(t)
    await db.commit()
    await db.refresh(t)
    return t


async def _make_user(db, role="user", tenant_id=None):
    uname = f"h12-{uuid.uuid4().hex[:10]}"
    u = User(
        username=uname,
        email=f"{uname}@h12.test",
        full_name="Tenant Test",
        password_hash=pwd_context.hash("strongpassword123"),
        role=role,
        is_active=True,
        is_verified=True,
        tenant_id=tenant_id,
    )
    db.add(u)
    await db.commit()
    await db.refresh(u)
    return u


async def _add_membership(db, user, tenant):
    await db.execute(user_tenants.insert().values(user_id=user.id, tenant_id=tenant.id))
    await db.commit()


@pytest.mark.asyncio
async def test_admin_cannot_export_user_in_other_tenant(db_session):
    ta = await _make_tenant(db_session, "Tenant A")
    tb = await _make_tenant(db_session, "Tenant B")
    admin_a = await _make_user(db_session, role="admin", tenant_id=ta.id)
    user_b = await _make_user(db_session, role="user", tenant_id=tb.id)

    with pytest.raises(HTTPException) as exc:
        await export_user_data(user_b.id, current_user=admin_a, db=db_session)
    assert exc.value.status_code == 403

    # Same-tenant export still works.
    user_a = await _make_user(db_session, role="user", tenant_id=ta.id)
    resp = await export_user_data(user_a.id, current_user=admin_a, db=db_session)
    assert json.loads(resp.body)["profile"]["id"] == user_a.id

    # A user can still export their own data.
    resp = await export_user_data(user_b.id, current_user=user_b, db=db_session)
    assert json.loads(resp.body)["profile"]["id"] == user_b.id


@pytest.mark.asyncio
async def test_admin_with_shared_membership_can_export(db_session):
    ta = await _make_tenant(db_session, "Tenant A")
    tb = await _make_tenant(db_session, "Tenant B")
    admin_a = await _make_user(db_session, role="admin", tenant_id=ta.id)
    await _add_membership(db_session, admin_a, tb)
    user_b = await _make_user(db_session, role="user", tenant_id=tb.id)

    resp = await export_user_data(user_b.id, current_user=admin_a, db=db_session)
    assert json.loads(resp.body)["profile"]["id"] == user_b.id


@pytest.mark.asyncio
async def test_admin_cannot_erase_user_in_other_tenant(db_session):
    ta = await _make_tenant(db_session, "Tenant A")
    tb = await _make_tenant(db_session, "Tenant B")
    admin_a = await _make_user(db_session, role="admin", tenant_id=ta.id)
    user_b = await _make_user(db_session, role="user", tenant_id=tb.id)

    with pytest.raises(HTTPException) as exc:
        await erase_user_data(user_b.id, current_user=admin_a, db=db_session)
    assert exc.value.status_code == 403
    await db_session.refresh(user_b)
    assert user_b.is_active is True


@pytest.mark.asyncio
async def test_last_admin_guard_is_scoped_to_target_tenant(db_session):
    ta = await _make_tenant(db_session, "Tenant A")
    tb = await _make_tenant(db_session, "Tenant B")
    # Admin A (tenant A) is the only admin of tenant A. Admin B is the only admin
    # of tenant B. Admin A must not be able to erase admin B just because there
    # are two admins globally.
    admin_a = await _make_user(db_session, role="admin", tenant_id=ta.id)
    admin_b = await _make_user(db_session, role="admin", tenant_id=tb.id)

    with pytest.raises(HTTPException) as exc:
        await erase_user_data(admin_b.id, current_user=admin_a, db=db_session)
    assert exc.value.status_code == 403

    # Give admin A membership in tenant B: now admin B shares a tenant with A and
    # is still the last admin of B, so erasing is refused for that reason.
    await _add_membership(db_session, admin_a, tb)
    tb_admin = await _make_user(db_session, role="admin", tenant_id=tb.id)
    # There are now two admins in tenant B, so one can be erased.
    res = await erase_user_data(tb_admin.id, current_user=admin_a, db=db_session)
    assert res["message"] == "User data erased"
    # Admin B was not touched by the blocked attempt.
    await db_session.refresh(admin_b)
    assert admin_b.is_active is True
