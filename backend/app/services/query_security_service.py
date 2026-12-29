"""
Query security service — filters queries based on role permissions.
"""
import logging
from typing import Dict, Any, List, Optional
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, text

logger = logging.getLogger(__name__)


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
        """Filter query results based on user's visible fields."""
        from app.models.role_permissions import role_permission_service
        
        # Get visible fields for this user/table
        visible_fields = await role_permission_service.get_visible_fields(
            db, user, table_name
        )
        
        if not visible_fields or visible_fields == ["*"]:
            # No restrictions or all fields visible
            return results
        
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
        if getattr(user, "role", None) in ("admin", "developer"):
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
        if isinstance(getattr(user, "role", None), str) and user.role in ("admin", "developer"):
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


query_security_service = QuerySecurityService()
