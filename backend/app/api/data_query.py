import asyncio
import logging
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Optional, List, Dict, Any

from app.core.database import get_db
from app.models.auth import User
from app.api.auth import get_current_developer, get_current_user
from app.services.data_query_service import (
    list_tables_with_fields,
    execute_visual_query,
    execute_sql_query,
    extract_raw_sql_tables,
    QueryTimeoutError,
    update_custom_data,
    bulk_update_custom_data,
    QUERYABLE_TABLES,
)
from app.services.tenant_scoping import current_tenant_id
from app.services.query_security_service import is_builtin_privileged

router = APIRouter()
logger = logging.getLogger(__name__)


@router.get("/tables")
async def list_tables(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List all queryable tables with security filtering."""
    try:
        from app.services.query_security_service import query_security_service
        
        # Get allowed tables for this user
        allowed_tables = await query_security_service.get_allowed_tables(db, current_user)

        # Get full table list
        result = await list_tables_with_fields(db)

        # Filter by allowed tables. An empty allowed set means the user has no
        # granted table permissions, so they must see NO tables (fail-closed),
        # not the entire catalog. The previous `if allowed_tables:` fallback
        # leaked every table to any user whose role had no RolePermission rows
        # (findings #13).
        if not allowed_tables:
            return {"tables": [], "total": 0, "allowed_count": 0}

        filtered = [t for t in result if t["table"] in allowed_tables]
        return {"tables": filtered, "total": len(filtered), "allowed_count": len(allowed_tables)}
    except Exception as e:
        logger.error(f"Failed to list tables: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to load tables: {str(e)}")


@router.post("/build")
async def run_visual_query(
    query_body: Dict[str, Any],
    current_user: User = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db),
):
    """Execute a visual filter builder query with security filtering."""
    table_name = query_body.get("table", "")
    if table_name not in QUERYABLE_TABLES:
        raise HTTPException(status_code=400, detail=f"Unknown table: {table_name}")

    # Check access permission
    from app.services.query_security_service import query_security_service
    has_access = await query_security_service.validate_query_access(
        db, current_user, table_name, "view"
    )
    if not has_access:
        raise HTTPException(status_code=403, detail=f"Access denied to table: {table_name}")

    try:
        result = await execute_visual_query(
            db,
            table_name=table_name,
            filters=query_body.get("filters"),
            logic=query_body.get("logic", "AND"),
            sort_by=query_body.get("sort_by"),
            sort_order=query_body.get("sort_order", "asc"),
            limit=min(query_body.get("limit", 100), 10000),
            offset=query_body.get("offset", 0),
            custom_field_scope_id=query_body.get("custom_field_scope_id"),
            # Second review H3: scope visual query rows to the caller's tenant.
            tenant_id=current_tenant_id(current_user),
        )
        
        # Filter results based on visible fields. execute_visual_query returns
        # its rows under the "items" key (not "results"), so guard on that to
        # actually apply field-level RBAC (findings #11).
        if "items" in result:
            result["items"] = await query_security_service.filter_query_results(
                db, current_user, table_name, result["items"], "view"
            )

        return result
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/sql")
async def run_sql_query(
    query_body: Dict[str, str],
    current_user: User = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db),
):
    """Execute a raw SQL query (read-only, admin/developer only)."""
    sql = query_body.get("sql", "").strip()
    if not sql:
        raise HTTPException(status_code=400, detail="SQL query is required")

    # Second review H3: raw SQL must only reference queryable tables the caller
    # may view, and must use unqualified names so the tenant-scoped temp views
    # installed by execute_sql_query shadow every tenant table.
    from app.services.query_security_service import query_security_service
    for table in extract_raw_sql_tables(sql):
        if "." in table:
            raise HTTPException(
                status_code=400,
                detail="Schema-qualified table names are not allowed; use the bare table name",
            )
        if table not in QUERYABLE_TABLES:
            raise HTTPException(status_code=400, detail=f"Unknown table: {table}")
        has_access = await query_security_service.validate_query_access(
            db, current_user, table, "view"
        )
        if not has_access:
            raise HTTPException(status_code=403, detail=f"Access denied to table: {table}")

    try:
        async def _run():
            return await execute_sql_query(
                db, sql, max_rows=10000, user=current_user,
                tenant_id=current_tenant_id(current_user),
            )

        result = await asyncio.wait_for(_run(), timeout=30.0)
        return result
    except QueryTimeoutError as e:
        # Server-side statement_timeout fired (findings #12 DoS guard).
        raise HTTPException(status_code=408, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except asyncio.TimeoutError:
        raise HTTPException(status_code=408, detail="Query timed out after 30 seconds")
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Query execution failed: {str(e)}")


@router.put("/records/{table_name}/{record_id}/custom-data")
async def update_record_custom_data(
    table_name: str,
    record_id: int,
    data: Dict[str, Any],
    current_user: User = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db),
):
    """Update a custom_data field on a specific record.

    Body: { "field_key": "cost_center", "value": "CC-101" }
    """
    if table_name not in QUERYABLE_TABLES:
        raise HTTPException(status_code=400, detail=f"Unknown table: {table_name}")

    field_key = data.get("field_key")
    value = data.get("value")
    if not field_key:
        raise HTTPException(status_code=400, detail="field_key is required")

    # Second review H3: require table edit access and the custom_data field, and
    # scope the lookup to the caller's tenant.
    from app.services.query_security_service import query_security_service
    from app.models.role_permissions import role_permission_service
    has_edit = await query_security_service.validate_query_access(
        db, current_user, table_name, "edit"
    )
    if not has_edit:
        raise HTTPException(status_code=403, detail=f"Edit access denied to table: {table_name}")
    if not is_builtin_privileged(current_user):
        editable = await role_permission_service.get_editable_fields(db, current_user, table_name)
        if editable != ["*"] and "custom_data" not in editable:
            raise HTTPException(status_code=403, detail="Field 'custom_data' is not editable")

    success = await update_custom_data(
        db, table_name, record_id, field_key, value,
        tenant_id=current_tenant_id(current_user),
    )
    if not success:
        raise HTTPException(status_code=404, detail=f"Record {record_id} not found in {table_name}")

    # Audit log
    from app.services.data_query_service import log_custom_field_audit
    await log_custom_field_audit(
        db, current_user.id, "update_custom_data", table_name, record_id,
        f"Set '{field_key}' = {value!r}"
    )

    return {"message": f"Updated {field_key} on {table_name}.{record_id}", "success": True}


@router.post("/bulk-update/custom-data")
async def bulk_update_custom_data_endpoint(
    data: Dict[str, Any],
    current_user: User = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db),
):
    """Bulk update a custom_data field on multiple records.

    Body: {
      "table": "tasks",
      "record_ids": [1, 2, 3],
      "field_key": "cost_center",
      "value": "CC-101"
    }
    """
    table_name = data.get("table", "")
    if table_name not in QUERYABLE_TABLES:
        raise HTTPException(status_code=400, detail=f"Unknown table: {table_name}")

    record_ids = data.get("record_ids", [])
    field_key = data.get("field_key", "")
    value = data.get("value")

    if not record_ids:
        raise HTTPException(status_code=400, detail="record_ids is required and must not be empty")
    if not field_key:
        raise HTTPException(status_code=400, detail="field_key is required")

    # Second review H3: same edit/field/tenant guards as the single-record route.
    from app.services.query_security_service import query_security_service
    from app.models.role_permissions import role_permission_service
    has_edit = await query_security_service.validate_query_access(
        db, current_user, table_name, "edit"
    )
    if not has_edit:
        raise HTTPException(status_code=403, detail=f"Edit access denied to table: {table_name}")
    if not is_builtin_privileged(current_user):
        editable = await role_permission_service.get_editable_fields(db, current_user, table_name)
        if editable != ["*"] and "custom_data" not in editable:
            raise HTTPException(status_code=403, detail="Field 'custom_data' is not editable")

    count = await bulk_update_custom_data(
        db, table_name, record_ids, field_key, value,
        tenant_id=current_tenant_id(current_user),
    )

    from app.services.data_query_service import log_custom_field_audit
    await log_custom_field_audit(
        db, current_user.id, "bulk_update_custom_data", table_name, None,
        f"Set '{field_key}' = {value!r} on {count} records (ids: {record_ids[:10]}...)"
    )

    return {"message": f"Updated {count} records", "count": count}
