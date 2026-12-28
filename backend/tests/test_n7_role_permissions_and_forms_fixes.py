"""N7: backend fixes found while wiring the admin UI.

1. Role permission helpers must not pass an empty list as a WHERE criterion when
   the user has no custom roles (SQLAlchemy ArgumentError -> HTTP 500).
2. Built-in admin/developer roles bypass table-level permission rows, otherwise a
   fresh install with no custom roles hides all workflows/forms from the admin.
3. GET /forms/templates must be registered before GET /forms/{form_id}, otherwise
   "templates" is parsed as form_id and the endpoint returns 422.
"""
from pathlib import Path

import pytest

from app.models.role_permissions import role_permission_service
from app.services.query_security_service import query_security_service


class _User:
    def __init__(self, role="user", roles=None):
        self.role = role
        self.roles = roles if roles is not None else []


@pytest.mark.asyncio
async def test_role_permission_helpers_handle_empty_roles_without_sql_error():
    user = _User(roles=[])
    assert await role_permission_service.can_user_access_table(object(), user, "workflows", "view") is False
    assert await role_permission_service.get_visible_fields(object(), user, "workflows") == []
    assert await role_permission_service.get_editable_fields(object(), user, "workflows") == []


@pytest.mark.asyncio
async def test_admin_and_developer_bypass_table_permission_rows():
    assert await query_security_service.validate_query_access(
        object(), _User(role="admin", roles=[]), "workflows", "view"
    ) is True
    assert await query_security_service.validate_query_access(
        object(), _User(role="developer", roles=[]), "forms", "view"
    ) is True


def test_form_templates_route_is_registered_before_form_id_route():
    # FastAPI matches routes in declaration order; /forms/templates must be declared
    # before /forms/{form_id} or "templates" is parsed as an integer form_id (422).
    source = (Path(__file__).resolve().parents[1] / "app" / "api" / "forms.py").read_text()
    templates_pos = source.index('@router.get("/forms/templates")')
    form_id_pos = source.index('@router.get("/forms/{form_id}")')
    assert templates_pos < form_id_pos
