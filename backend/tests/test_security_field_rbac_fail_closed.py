"""Security regression tests: field-level RBAC fails closed (second review H4).

Before the fix, ``filter_query_results`` treated an empty visible-fields list as
"no restriction". A custom role granted table view with no fields selected
therefore received every column, including sensitive ones such as
``password_hash``. The filter now fails closed: built-in admin/developer (by
primary role or by the multi-role list) and an explicit ``["*"]`` see all
fields; every other caller with no visible fields gets no rows.
"""
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401 -- register all models
from app.core.database import Base
from app.models.role_permissions import RolePermission
from app.models.roles import CustomRole
from app.services.query_security_service import query_security_service

ROWS = [
    {"id": 1, "username": "ada", "password_hash": "s3cret", "mfa_secret": "TOTP"},
    {"id": 2, "username": "linus", "password_hash": "pw", "mfa_secret": "TOTP2"},
]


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
        role = CustomRole(name="empty-fields", permissions=[])
        narrow = CustomRole(name="narrow-fields", permissions=[])
        session.add_all([role, narrow])
        await session.flush()
        # Table view allowed, but NO fields selected (visible_fields=[]).
        session.add(RolePermission(
            role_id=role.id, table_name="users", can_view=True, visible_fields=[],
        ))
        # Table view allowed with one explicit field.
        session.add(RolePermission(
            role_id=narrow.id, table_name="users", can_view=True,
            visible_fields=["username"],
        ))
        await session.commit()
        yield session
    await eng.dispose()


def _user(role="user", roles=None):
    return SimpleNamespace(role=role, roles=roles if roles is not None else [])


@pytest.mark.asyncio
async def test_empty_visible_fields_returns_no_rows(db):
    user = _user(roles=["empty-fields"])
    out = await query_security_service.filter_query_results(db, user, "users", ROWS, "view")
    assert out == []


@pytest.mark.asyncio
async def test_no_role_permission_rows_fails_closed_for_non_privileged(db):
    user = _user(role="user", roles=[])
    out = await query_security_service.filter_query_results(db, user, "users", ROWS, "view")
    assert out == []


@pytest.mark.asyncio
async def test_explicit_visible_fields_filter_columns(db):
    user = _user(roles=["narrow-fields"])
    out = await query_security_service.filter_query_results(db, user, "users", ROWS, "view")
    assert out == [{"username": "ada"}, {"username": "linus"}]
    assert "password_hash" not in out[0]


@pytest.mark.asyncio
async def test_admin_and_developer_see_all_fields(db):
    for u in (_user(role="admin"), _user(role="developer"), _user(roles=["admin"])):
        out = await query_security_service.filter_query_results(db, u, "users", ROWS, "view")
        assert out == ROWS


@pytest.mark.asyncio
async def test_privileged_check_supports_multi_role_list(db):
    multi = _user(role="user", roles=["developer"])
    assert await query_security_service.validate_query_access(db, multi, "users", "view") is True
    assert "users" in await query_security_service.get_allowed_tables(db, multi)
