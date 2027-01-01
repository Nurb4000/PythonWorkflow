"""Security regression tests: H4 follow-up for CMDB and forms reads.

``get_visible_fields`` returns [] in two different cases:
  * the user has NO role permission row for the table (role-gated pages such as
    CMDB for a plain cmdb_manager keep the default: all fields), and
  * the user HAS a permission row but no fields were selected (must fail closed).

Before this fix, CMDB list/detail/search and form detail treated [] as "show
everything", so a custom role granted table access with no fields ticked saw
every field. Now:
  * CMDB: an existing permission row with empty visible_fields hides all
    ci_data; no row keeps ["*"].
  * Forms: non-privileged users with [] visible fields get an empty schema;
    built-in admin/developer see every field.
"""
from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401 -- register all models
from app.api import cmdb as cmdb_mod
from app.api import forms as forms_mod
from app.core.database import Base
from app.models.role_permissions import RolePermission, role_permission_service
from app.models.roles import CustomRole
from app.services.query_security_service import query_security_service


def _user(role="user", roles=None):
    return SimpleNamespace(role=role, roles=roles if roles is not None else [])


@pytest_asyncio.fixture()
async def rbac_db():
    eng = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool)
    async with eng.begin() as conn:
        await conn.run_sync(
            lambda sync_conn: Base.metadata.create_all(
                sync_conn, tables=[CustomRole.__table__, RolePermission.__table__]
            )
        )
    maker = async_sessionmaker(eng, expire_on_commit=False)
    async with maker() as session:
        empty = CustomRole(name="ci-empty", permissions=[])
        ci_narrow = CustomRole(name="ci-narrow", permissions=[])
        session.add_all([empty, ci_narrow])
        await session.flush()
        session.add(RolePermission(
            role_id=empty.id, table_name="configuration_items",
            can_view=True, visible_fields=[],
        ))
        session.add(RolePermission(
            role_id=ci_narrow.id, table_name="configuration_items",
            can_view=True, visible_fields=["hostname"],
        ))
        await session.commit()
        yield session
    await eng.dispose()


# --------------------------------------------------------------------------- #
# has_active_permission distinguishes "no row" from "row with no fields"
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_has_active_permission_true_for_row_with_empty_fields(rbac_db):
    user = _user(roles=["ci-empty"])
    assert await role_permission_service.get_visible_fields(
        rbac_db, user, "configuration_items"
    ) == []
    assert await query_security_service.has_active_permission(
        rbac_db, user, "configuration_items"
    ) is True


@pytest.mark.asyncio
async def test_has_active_permission_false_without_rows_or_roles(rbac_db):
    assert await query_security_service.has_active_permission(
        rbac_db, _user(roles=[]), "configuration_items"
    ) is False
    # Has a row for configuration_items, but not for workflows.
    assert await query_security_service.has_active_permission(
        rbac_db, _user(roles=["ci-empty"]), "workflows"
    ) is False


@pytest.mark.asyncio
async def test_cmdb_visible_fields_fail_closed_on_empty_row(rbac_db):
    empty = _user(roles=["ci-empty"])
    assert await cmdb_mod._visible_ci_fields(rbac_db, empty) == []
    assert await cmdb_mod._visible_ci_fields(rbac_db, _user(roles=["ci-narrow"])) == ["hostname"]
    # No permission row at all (for example a plain cmdb_manager): legacy default.
    assert await cmdb_mod._visible_ci_fields(rbac_db, _user(role="cmdb_manager", roles=[])) == ["*"]
    # Built-in privileged users always see all fields.
    assert await cmdb_mod._visible_ci_fields(rbac_db, _user(role="admin", roles=[])) == ["*"]


def test_trim_ci_fields_hides_everything_for_empty_list():
    ci = {"name": "web-1", "ci_data": {"hostname": "w1", "password_hash": "x"}}
    cmdb_mod._trim_ci_fields(ci, [])
    assert ci["ci_data"] == {}
    ci2 = {"name": "web-2", "ci_data": {"hostname": "w2", "os": "linux"}}
    cmdb_mod._trim_ci_fields(ci2, ["hostname"])
    assert ci2["ci_data"] == {"hostname": "w2"}
    ci3 = {"name": "web-3", "ci_data": {"hostname": "w3"}}
    cmdb_mod._trim_ci_fields(ci3, ["*"])
    assert ci3["ci_data"] == {"hostname": "w3"}


# --------------------------------------------------------------------------- #
# /cmdb/search endpoint with fakes
# --------------------------------------------------------------------------- #
class _Type:
    def __init__(self):
        self.name = "server"
        self.key = "servers"


class _FakeCI:
    def __init__(self, ci_id, name, ci_data):
        from datetime import datetime
        self.id = ci_id
        self.type_id = 1
        self.name = name
        self.status = "active"
        self.ci_data = ci_data
        self.custom_data = {}
        self.created_by = 1
        self.updated_by = 1
        self.created_at = datetime.now()
        self.updated_at = datetime.now()
        self.ci_type = _Type()


class _FakeResult:
    def __init__(self, items):
        self._items = items

    def scalars(self):
        return SimpleNamespace(all=lambda: self._items)


class _FakeDB:
    async def execute(self, stmt):
        return _FakeResult([
            _FakeCI(1, "web-1", {"hostname": "w1", "password_hash": "secret"})
        ])


@pytest.mark.asyncio
async def test_search_cis_fails_closed_when_row_has_no_visible_fields(monkeypatch):
    async def fake_visible(db, user, table):
        return []

    async def fake_has_row(db, user, table):
        return True

    monkeypatch.setattr(query_security_service, "get_visible_fields", fake_visible)
    monkeypatch.setattr(query_security_service, "has_active_permission", fake_has_row)

    out = await cmdb_mod.search_cis(
        q="web", type_id=None, current_user=_user(roles=["ci-empty"]), db=_FakeDB()
    )
    items_out = out["items"]
    assert len(items_out) == 1
    assert items_out[0]["ci_data"] == {}


@pytest.mark.asyncio
async def test_search_cis_keeps_all_fields_when_no_permission_row(monkeypatch):
    async def fake_visible(db, user, table):
        return []

    async def fake_has_row(db, user, table):
        return False

    monkeypatch.setattr(query_security_service, "get_visible_fields", fake_visible)
    monkeypatch.setattr(query_security_service, "has_active_permission", fake_has_row)

    out = await cmdb_mod.search_cis(
        q="web", type_id=None, current_user=_user(role="cmdb_manager"), db=_FakeDB()
    )
    assert out["items"][0]["ci_data"] == {"hostname": "w1", "password_hash": "secret"}


# --------------------------------------------------------------------------- #
# GET /forms/{id} field filtering
# --------------------------------------------------------------------------- #
def _fake_form():
    return SimpleNamespace(
        id=1, name="Incident", description="d",
        schema_json={"properties": {"name": {"type": "string"}, "secret": {"type": "string"}}},
        version=1, environment="test", is_published=True,
    )


async def _call_get_form(monkeypatch, user, visible, editable, allowed=True):
    async def fake_form(db, form_id):
        return _fake_form()

    async def fake_validate(db, u, table, action="view"):
        return allowed

    async def fake_visible(db, u, table):
        return visible

    async def fake_editable(db, u, table):
        return editable

    monkeypatch.setattr(forms_mod.form_service, "get_form", fake_form)
    monkeypatch.setattr(query_security_service, "validate_query_access", fake_validate)
    monkeypatch.setattr(query_security_service, "get_visible_fields", fake_visible)
    monkeypatch.setattr(query_security_service, "get_editable_fields", fake_editable)
    return await forms_mod.get_form(1, current_user=user, db=None)


@pytest.mark.asyncio
async def test_get_form_hides_all_fields_when_selection_is_empty(monkeypatch):
    result = await _call_get_form(monkeypatch, _user(roles=["custom"]), [], [])
    assert result["schema"]["properties"] == {}


@pytest.mark.asyncio
async def test_get_form_keeps_only_selected_fields(monkeypatch):
    result = await _call_get_form(monkeypatch, _user(roles=["custom"]), ["name"], ["name"])
    props = result["schema"]["properties"]
    assert set(props.keys()) == {"name"}
    assert props["name"]["_security"] == {"is_visible": True, "is_editable": True}


@pytest.mark.asyncio
async def test_get_form_admin_sees_all_fields_even_if_service_returns_empty(monkeypatch):
    result = await _call_get_form(monkeypatch, _user(role="admin", roles=[]), [], [])
    assert set(result["schema"]["properties"].keys()) == {"name", "secret"}


@pytest.mark.asyncio
async def test_get_form_still_denies_without_table_access(monkeypatch):
    with pytest.raises(HTTPException) as exc:
        await _call_get_form(monkeypatch, _user(roles=["custom"]), ["name"], [], allowed=False)
    assert exc.value.status_code == 403
