from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_developer
from app.core.database import get_db
from app.core.pagination import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE, paginate_sequence
from app.models.auth import User
from app.models.sql_views import SQLView
from app.services.tenant_scoping import current_tenant_id, scope_current_tenant

router = APIRouter()


def _view_to_dict(view: SQLView) -> dict:
    return {
        "id": view.id,
        "name": view.name,
        "description": view.description,
        "definition_sql": view.definition_sql,
        "is_active": view.is_active,
        "created_by": view.created_by,
        "created_at": view.created_at.isoformat() if view.created_at else None,
        "updated_at": view.updated_at.isoformat() if view.updated_at else None,
    }


@router.get("/")
async def list_views(
    include_inactive: bool = Query(False),
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    current_user: User = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db),
):
    """List SQL views for the caller's tenant. By default excludes deactivated views."""
    stmt = select(SQLView)
    if not include_inactive:
        stmt = stmt.where(SQLView.is_active.is_(True))
    stmt = scope_current_tenant(db, stmt, current_user)
    stmt = stmt.order_by(SQLView.name)
    views = (await db.execute(stmt)).scalars().all()
    return paginate_sequence([_view_to_dict(v) for v in views], page, page_size)


@router.post("/")
async def create_view(
    name: str,
    definition_sql: str,
    description: Optional[str] = "",
    current_user: User = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db),
):
    """Create a new SQL view."""
    existing = await db.execute(select(SQLView).where(SQLView.name == name))
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=409, detail=f"SQL view '{name}' already exists")

    view = SQLView(
        tenant_id=current_tenant_id(current_user),
        name=name,
        description=description or "",
        definition_sql=definition_sql,
        created_by=current_user.id,
        is_active=True,
    )
    db.add(view)
    try:
        await db.execute(text(definition_sql))
        await db.commit()
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=400, detail=f"Invalid SQL view definition: {e}")
    await db.refresh(view)
    return _view_to_dict(view)


@router.put("/{view_id}")
async def update_view(
    view_id: int,
    definition_sql: Optional[str] = None,
    description: Optional[str] = None,
    is_active: Optional[bool] = None,
    current_user: User = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db),
):
    """Update an existing SQL view."""
    stmt = scope_current_tenant(db, select(SQLView).where(SQLView.id == view_id), current_user)
    view = (await db.execute(stmt)).scalar_one_or_none()
    if not view:
        raise HTTPException(status_code=404, detail="View not found")

    if description is not None:
        view.description = description
    if is_active is not None:
        view.is_active = is_active
    if definition_sql is not None:
        try:
            await db.execute(text(definition_sql))
        except Exception as e:
            await db.rollback()
            raise HTTPException(status_code=400, detail=f"Invalid SQL view definition: {e}")
        view.definition_sql = definition_sql
    await db.commit()
    await db.refresh(view)
    return _view_to_dict(view)


@router.delete("/{view_id}")
async def delete_view(
    view_id: int,
    current_user: User = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db),
):
    """Deactivate a SQL view (drops from database but keeps record)."""
    stmt = scope_current_tenant(db, select(SQLView).where(SQLView.id == view_id), current_user)
    view = (await db.execute(stmt)).scalar_one_or_none()
    if not view:
        raise HTTPException(status_code=404, detail="View not found")

    from app.services.sql_view_service import is_valid_identifier
    if is_valid_identifier(view.name):
        try:
            await db.execute(text(f'DROP VIEW IF EXISTS "{view.name}"'))
        except Exception:
            await db.rollback()
    view.is_active = False
    await db.commit()
    return {"message": "View deactivated successfully"}
