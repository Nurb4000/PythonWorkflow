"""Security regression tests: Data Explorer tenant isolation and access checks (H3).

Before the fix, ``/data-query/build``, ``/data-query/sql``, the CSV exports and the
``custom_data`` record updates did not filter by tenant, and raw SQL had no table
permission check. A developer/admin of tenant A could read tenant B rows and
overwrite ``custom_data`` in tenant B.

These tests use the PostgreSQL ``db_session`` fixture from conftest (real
schema, real temp views for raw SQL).
"""
import uuid

import pytest
from fastapi import HTTPException

import app.models  # noqa: F401 -- register all models
from app.api import data_query
from app.models.auth import User
from app.models.role_permissions import RolePermission
from app.models.roles import CustomRole
from app.models.tenancy import Tenant
from app.services.data_query_service import (
    execute_sql_query,
    execute_visual_query,
    export_table_to_csv,
    extract_raw_sql_tables,
    update_custom_data,
)


def _uniq(prefix):
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


async def _tenant(db, name):
    t = Tenant(name=name, slug=_uniq("h3"), is_active=True)
    db.add(t)
    await db.commit()
    await db.refresh(t)
    return t


async def _user(db, role="user", tenant_id=None, roles=None):
    name = _uniq("h3")
    u = User(
        username=name,
        email=f"{name}@h3.test",
        password_hash="x",
        role=role,
        roles=roles or [],
        is_active=True,
        is_verified=True,
        tenant_id=tenant_id,
    )
    db.add(u)
    await db.commit()
    await db.refresh(u)
    return u


@pytest.fixture
async def two_tenants(db_session):
    ta = await _tenant(db_session, "Tenant A")
    tb = await _tenant(db_session, "Tenant B")
    admin_a = await _user(db_session, role="admin", tenant_id=ta.id)
    admin_b = await _user(db_session, role="admin", tenant_id=tb.id)
    user_a = await _user(db_session, role="user", tenant_id=ta.id)
    user_b = await _user(db_session, role="user", tenant_id=tb.id)
    return {
        "ta": ta, "tb": tb,
        "admin_a": admin_a, "admin_b": admin_b,
        "user_a": user_a, "user_b": user_b,
    }


def test_extract_raw_sql_tables():
    assert extract_raw_sql_tables("SELECT * FROM users WHERE id = 1") == ["users"]
    assert extract_raw_sql_tables(
        "SELECT a.id FROM users a JOIN groups g ON a.id = g.id"
    ) == ["users", "groups"]
    assert extract_raw_sql_tables('SELECT * FROM "users"') == ["users"]
    assert extract_raw_sql_tables("SELECT * FROM public.users") == ["public.users"]
    assert extract_raw_sql_tables(
        "SELECT * FROM (SELECT id FROM users) sub"
    ) == ["users"]


@pytest.mark.asyncio
async def test_visual_query_only_returns_active_tenant_rows(db_session, two_tenants):
    res = await execute_visual_query(
        db_session, "users", tenant_id=two_tenants["ta"].id
    )
    usernames = {row["username"] for row in res["items"]}
    assert usernames == {
        two_tenants["admin_a"].username, two_tenants["user_a"].username
    }
    assert two_tenants["user_b"].username not in usernames


@pytest.mark.asyncio
async def test_visual_query_endpoint_scopes_to_caller_tenant(db_session, two_tenants):
    result = await data_query.run_visual_query(
        {"table": "users", "filters": []},
        current_user=two_tenants["admin_a"],
        db=db_session,
    )
    usernames = {row["username"] for row in result["items"]}
    assert two_tenants["user_b"].username not in usernames
    assert two_tenants["user_a"].username in usernames


@pytest.mark.asyncio
async def test_raw_sql_only_returns_active_tenant_rows(db_session, two_tenants):
    admin_a = two_tenants["admin_a"]
    ta = two_tenants["ta"]

    out = await execute_sql_query(
        db_session,
        "SELECT id, username FROM users",
        user=admin_a,
        tenant_id=ta.id,
    )
    usernames = {row["username"] for row in out["items"]}
    assert usernames == {two_tenants["admin_a"].username, two_tenants["user_a"].username}

    counted = await execute_sql_query(
        db_session, "SELECT COUNT(*) AS c FROM users", user=admin_a, tenant_id=ta.id
    )
    # Two users in tenant A; tenant B's two users are hidden by the temp view.
    assert counted["items"][0]["c"] == 2


@pytest.mark.asyncio
async def test_raw_sql_endpoint_rejects_unknown_and_qualified_tables(
    db_session, two_tenants
):
    admin_a = two_tenants["admin_a"]

    with pytest.raises(HTTPException) as exc:
        await data_query.run_sql_query(
            {"sql": "SELECT * FROM api_tokens"}, current_user=admin_a, db=db_session
        )
    assert exc.value.status_code == 400
    assert "Unknown table" in exc.value.detail

    with pytest.raises(HTTPException) as exc:
        await data_query.run_sql_query(
            {"sql": "SELECT * FROM public.users"}, current_user=admin_a, db=db_session
        )
    assert exc.value.status_code == 400
    assert "Schema-qualified" in exc.value.detail


@pytest.mark.asyncio
async def test_raw_sql_endpoint_checks_table_permission(db_session, two_tenants):
    ta = two_tenants["ta"]
    role = CustomRole(name=_uniq("viewer"), permissions=[])
    db_session.add(role)
    await db_session.flush()
    db_session.add(RolePermission(
        role_id=role.id, table_name="users", can_view=True, visible_fields=["*"],
    ))
    await db_session.commit()
    viewer = await _user(db_session, role="user", tenant_id=ta.id, roles=[role.name])

    with pytest.raises(HTTPException) as exc:
        await data_query.run_sql_query(
            {"sql": "SELECT * FROM workflows"}, current_user=viewer, db=db_session
        )
    assert exc.value.status_code == 403

    out = await data_query.run_sql_query(
        {"sql": "SELECT id, username FROM users"}, current_user=viewer, db=db_session
    )
    usernames = {row["username"] for row in out["items"]}
    # Tenant A accounts (including the viewer) only; tenant B stays hidden.
    assert usernames == {
        two_tenants["admin_a"].username,
        two_tenants["user_a"].username,
        viewer.username,
    }
    assert two_tenants["user_b"].username not in usernames


@pytest.mark.asyncio
async def test_update_custom_data_is_tenant_scoped(db_session, two_tenants):
    ta = two_tenants["ta"]
    tb = two_tenants["tb"]
    user_b = two_tenants["user_b"]

    # Tenant A cannot update a tenant B record.
    ok = await update_custom_data(
        db_session, "users", user_b.id, "cost_center", "A-100", tenant_id=ta.id
    )
    assert ok is False
    await db_session.refresh(user_b)
    assert not (user_b.custom_data or {}).get("cost_center")

    # The owner tenant can.
    ok = await update_custom_data(
        db_session, "users", user_b.id, "cost_center", "B-200", tenant_id=tb.id
    )
    assert ok is True
    await db_session.refresh(user_b)
    assert user_b.custom_data["cost_center"] == "B-200"


@pytest.mark.asyncio
async def test_custom_data_endpoint_requires_edit_permission_and_tenant(
    db_session, two_tenants
):
    admin_a = two_tenants["admin_a"]
    admin_b = two_tenants["admin_b"]
    user_b = two_tenants["user_b"]

    # Admin A cannot touch tenant B's record (scoped lookup => 404).
    with pytest.raises(HTTPException) as exc:
        await data_query.update_record_custom_data(
            "users", user_b.id, {"field_key": "note", "value": "x"},
            current_user=admin_a, db=db_session,
        )
    assert exc.value.status_code == 404

    # Admin B can.
    res = await data_query.update_record_custom_data(
        "users", user_b.id, {"field_key": "note", "value": "ok"},
        current_user=admin_b, db=db_session,
    )
    assert res["success"] is True
    await db_session.refresh(user_b)
    assert user_b.custom_data["note"] == "ok"

    # A custom role with view-only permission is refused (403), not 404/200.
    role = CustomRole(name=_uniq("viewer"), permissions=[])
    db_session.add(role)
    await db_session.flush()
    db_session.add(RolePermission(
        role_id=role.id, table_name="users", can_view=True, can_edit=False,
        visible_fields=["*"], editable_fields=[],
    ))
    await db_session.commit()
    viewer = await _user(db_session, role="user", tenant_id=two_tenants["tb"].id, roles=[role.name])
    with pytest.raises(HTTPException) as exc:
        await data_query.update_record_custom_data(
            "users", user_b.id, {"field_key": "note", "value": "y"},
            current_user=viewer, db=db_session,
        )
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_custom_data_endpoint_requires_custom_data_editable(db_session, two_tenants):
    tb = two_tenants["tb"]
    user_b = two_tenants["user_b"]
    role = CustomRole(name=_uniq("editor"), permissions=[])
    db_session.add(role)
    await db_session.flush()
    db_session.add(RolePermission(
        role_id=role.id, table_name="users", can_view=True, can_edit=True,
        visible_fields=["*"], editable_fields=["username"],
    ))
    await db_session.commit()
    editor = await _user(db_session, role="user", tenant_id=tb.id, roles=[role.name])

    with pytest.raises(HTTPException) as exc:
        await data_query.update_record_custom_data(
            "users", user_b.id, {"field_key": "note", "value": "z"},
            current_user=editor, db=db_session,
        )
    assert exc.value.status_code == 403
    assert "custom_data" in exc.value.detail


@pytest.mark.asyncio
async def test_export_table_is_tenant_scoped(db_session, two_tenants):
    csv_text = await export_table_to_csv(
        db_session,
        "users",
        columns=["id", "username"],
        current_user=two_tenants["admin_a"],
        tenant_id=two_tenants["ta"].id,
    )
    assert two_tenants["user_a"].username in csv_text
    assert two_tenants["user_b"].username not in csv_text
