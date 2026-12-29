"""Regression tests for Data Explorer table access with JSON role names.

``User.roles`` stores role-name strings (e.g. ``["analyst"]``) that must be
resolved to ``custom_roles.id`` rows. Built-in ``admin``/``developer`` roles
must see every queryable table without explicit permission rows.
"""
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401 -- register all models
from app.api import data_query as dq
from app.core.database import Base
from app.models.role_permissions import RolePermission, role_permission_service
from app.models.roles import CustomRole
from app.services.data_query_service import QUERYABLE_TABLES
from app.services.query_security_service import query_security_service


@pytest_asyncio.fixture()
async def db():
    eng = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool)
    async with eng.begin() as conn:
        await conn.run_sync(
            lambda sync_conn: Base.metadata.create_all(
                sync_conn, tables=[CustomRole.__table__, RolePermission.__table__]
            )
        )
    maker = async_sessionmaker(eng, expire_on_commit=False)
    async with maker() as session:
        role = CustomRole(name="analyst", permissions=[])
        session.add(role)
        await session.flush()
        session.add(
            RolePermission(
                role_id=role.id,
                table_name="workflows",
                can_view=True,
                visible_fields=["*"],
            )
        )
        await session.commit()
        session.info["analyst_role_id"] = role.id
        yield session
    await eng.dispose()


def _user(role="user", roles=None):
    return SimpleNamespace(role=role, roles=roles if roles is not None else [])


@pytest.mark.asyncio
async def test_admin_and_developer_see_all_tables_without_role_rows(db):
    for builtin in ("admin", "developer"):
        allowed = await query_security_service.get_allowed_tables(db, _user(role=builtin, roles=[]))
        assert set(allowed) == set(QUERYABLE_TABLES.keys())


@pytest.mark.asyncio
async def test_role_names_resolve_to_custom_role_permissions(db):
    user = _user(roles=["analyst"])
    allowed = await query_security_service.get_allowed_tables(db, user)
    assert allowed == ["workflows"]
    assert await role_permission_service.can_user_access_table(db, user, "workflows", "view") is True
    assert await role_permission_service.can_user_access_table(db, user, "workflows", "edit") is False
    assert await role_permission_service.can_user_access_table(db, user, "users", "view") is False
    assert await role_permission_service.get_visible_fields(db, user, "workflows") == ["*"]


@pytest.mark.asyncio
async def test_unknown_or_empty_roles_are_denied(db):
    assert await query_security_service.get_allowed_tables(db, _user(roles=[])) == []
    assert await query_security_service.get_allowed_tables(db, _user(roles=["ghost"])) == []
    assert await role_permission_service.can_user_access_table(db, _user(roles=["ghost"]), "workflows") is False


@pytest.mark.asyncio
async def test_role_objects_with_id_still_work(db):
    role_obj = SimpleNamespace(id=db.info["analyst_role_id"])
    allowed = await query_security_service.get_allowed_tables(db, _user(roles=[role_obj]))
    assert allowed == ["workflows"]


@pytest.mark.asyncio
async def test_list_tables_endpoint_returns_tables_for_admin(db, monkeypatch):
    async def fake_tables(_db):
        return [{"table": "workflows", "display_name": "Workflows"}]

    monkeypatch.setattr(dq, "list_tables_with_fields", fake_tables)
    result = await dq.list_tables(current_user=_user(role="admin", roles=[]), db=db)
    assert result["total"] == 1
    assert result["tables"][0]["table"] == "workflows"
