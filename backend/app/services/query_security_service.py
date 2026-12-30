"""
Query security service — filters queries based on role permissions.
"""
import logging
from typing import Dict, Any, List, Optional
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, text

logger = logging.getLogger(__name__)

# Built-in roles that bypass table/field permission rows (shared with the API
# layer via has_role): admin and developer see every table and every field.
_PRIVILEGED_ROLE_NAMES = ("admin", "developer")


def is_builtin_privileged(user) -> bool:
    """True when ``user`` holds a built-in admin or developer role.

    Checks both the primary ``role`` string and the multi-role ``roles`` list so
    users with an admin/developer secondary role match the API's ``has_role``.
    """
    if getattr(user, "role", None) in _PRIVILEGED_ROLE_NAMES:
        return True
    roles = getattr(user, "roles", None) or []
    return any(isinstance(r, str) and r in _PRIVILEGED_ROLE_NAMES for r in roles)


# Backwards-compatible private alias.
_is_builtin_privileged = is_builtin_privileged


class QuerySecurityService:
    """Enforce table/field-level security on queries."""
    
    async def filter_query_results(
        self,
        db: AsyncSession,
        user,
        table_name: str,
        results: List[Dict],
        action: str = "view"
    ) -> List[Dict]:
        """Filter query results based on user's visible fields.

        Second review H4: fail closed. Previously an empty ``visible_fields``
        list (for example a role permission row with no fields selected) meant
        "all fields visible", so a restricted role received every column. Now:
        built-in admin/developer and an explicit ``["*"]`` see every field; any
        other caller with no visible fields gets no rows.
        """
        from app.models.role_permissions import role_permission_service

        if _is_builtin_privileged(user):
            return results

        visible_fields = await role_permission_service.get_visible_fields(
            db, user, table_name
        )

        if visible_fields == ["*"]:
            return results
        if not visible_fields:
            # No selected visible fields for a non-privileged caller: deny.
            return []

        # Filter each row to only include visible fields
        filtered = []
        for row in results:
            filtered_row = {}
            for field in visible_fields:
                if field in row:
                    filtered_row[field] = row[field]
            filtered.append(filtered_row)
        
        return filtered
    
    async def validate_query_access(
        self,
        db: AsyncSession,
        user,
        table_name: str,
        action: str = "view"
    ) -> bool:
        """Check if user has access to a table for the given action."""
        from app.models.role_permissions import role_permission_service

        # Built-in admin/developer roles bypass table-level permission rows. Without
        # this, a fresh install with no custom roles hid all workflows/forms from
        # the administrator (default-deny with an empty role list).
        if _is_builtin_privileged(user):
            return True

        return await role_permission_service.can_user_access_table(
            db, user, table_name, action
        )
    
    async def get_allowed_tables(
        self,
        db: AsyncSession,
        user
    ) -> List[str]:
        """Get list of tables user has view access to."""
        from app.models.role_permissions import RolePermission, resolve_role_ids
        from app.services.data_query_service import QUERYABLE_TABLES
        from sqlalchemy import select

        # Built-in admin/developer roles bypass table-level permission rows here
        # too, matching validate_query_access(); otherwise a fresh install with
        # no custom roles leaves the Data Explorer table list empty for admins.
        if _is_builtin_privileged(user):
            return list(QUERYABLE_TABLES.keys())

        # User.roles holds role names (JSON list), not role objects; resolve them
        # to custom_roles ids. Empty roles stay an empty result (fail closed).
        role_ids = await resolve_role_ids(db, user)
        if not role_ids:
            return []
        stmt = select(RolePermission.table_name).where(
            RolePermission.role_id.in_(role_ids),
            RolePermission.can_view == True,
            RolePermission.is_active == True
        )
        result = await db.execute(stmt)
        tables = result.scalars().all()

        return list(set(tables)) if tables else []

    # --- Passthroughs to RolePermissionService -------------------------------
    # Several callers (CMDB list/detail, form detail) reach for these on
    # ``query_security_service``. They are defined on ``role_permission_service``,
    # so expose thin delegators here to keep a single entry point and avoid the
    # AttributeError -> HTTP 500 that occurred when the method was missing
    # (findings #14 / #18).

    async def get_visible_fields(self, db, user, table_name: str) -> list:
        from app.models.role_permissions import role_permission_service
        return await role_permission_service.get_visible_fields(db, user, table_name)

    async def get_editable_fields(self, db, user, table_name: str) -> list:
        from app.models.role_permissions import role_permission_service
        return await role_permission_service.get_editable_fields(db, user, table_name)

    async def has_active_permission(self, db, user, table_name: str) -> bool:
        from app.models.role_permissions import role_permission_service
        return await role_permission_service.has_active_permission(db, user, table_name)


query_security_service = QuerySecurityService()
