"""
Audit trail API — view change history for all objects.

Admin-only (findings #27). Endpoints:
  * ``GET /{entity_type}/{entity_id}``  — one resource's history
  * ``GET /user/{user_id}``             — one user's actions
  * ``GET /``                           — global, filterable search across the
    whole trail (resource type, user, date range, free-text) as JSON
  * ``GET /export``                     — the same filtered set as a CSV download

The list/export endpoints share ``audit_service.get_audit_trail`` /
``count_entries``; filters are AND-combined and all optional.
"""
import csv
import io
from datetime import datetime

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_admin
from app.core.database import get_db
from app.core.pagination import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE, page_envelope
from app.models.auth import User
from app.services.audit_service import _parse_dt, audit_service

router = APIRouter(prefix="/audit", tags=["audit"])

# Stable column order for the CSV export.
_CSV_COLUMNS = [
    "id", "timestamp", "entity_type", "entity_id", "action",
    "user_name", "user_id", "details", "ip_address", "user_agent",
]


@router.get("/{entity_type}/{entity_id}")
async def get_entity_audit_trail(
    entity_type: str,
    entity_id: int,
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    start_date: str | None = Query(None),
    end_date: str | None = Query(None),
    search: str | None = Query(None),
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    """Get audit trail for a specific entity.

    Admin-only (findings #27). Previously any authenticated user could enumerate
    the full change history — including ``changes`` JSON, acting user, and
    timestamps — for any object they could guess an id for. Restricting to admin
    closes that enumeration/IDOR surface; it is consistent with the audit-log
    endpoint in ``api/admin.py``.
    """
    entries = await audit_service.get_audit_trail(
        db, entity_type, entity_id, limit=page_size, offset=(page - 1) * page_size,
        start_date=start_date, end_date=end_date, search=search,
    )
    total = await audit_service.count_entries(
        db, entity_type, entity_id,
        start_date=start_date, end_date=end_date, search=search,
    )
    return page_envelope([e.to_dict() for e in entries], total, page, page_size)


@router.get("/user/{user_id}")
async def get_user_audit_trail(
    user_id: int,
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    start_date: str | None = Query(None),
    end_date: str | None = Query(None),
    search: str | None = Query(None),
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    """Get audit trail for a specific user's actions.

    Admin-only (findings #27). Previously any authenticated user could read the
    complete activity history of *any* user (logins, role changes, password
    updates, deletions) — a privacy violation useful for targeting. Restricting
    to admin prevents that.
    """
    entries = await audit_service.get_audit_trail(
        db, None, None, user_id=user_id, limit=page_size, offset=(page - 1) * page_size,
        start_date=start_date, end_date=end_date, search=search,
    )
    total = await audit_service.count_entries(
        db, None, None, user_id=user_id,
        start_date=start_date, end_date=end_date, search=search,
    )
    return page_envelope([e.to_dict() for e in entries], total, page, page_size)


@router.get("/")
async def list_audit_trail(
    entity_type: str | None = Query(None, alias="entity_type"),
    entity_id: int | None = Query(None),
    user_id: int | None = Query(None),
    start_date: str | None = Query(None),
    end_date: str | None = Query(None),
    search: str | None = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    """Global, filterable audit-trail search across all entities/users.

    Compliance audits (SOX/GDPR/ITIL) need to pull and search the *whole* trail,
    not one entity at a time. All filters are optional and AND-combined; results
    are newest-first. Use ``/export`` for a downloadable CSV of the same query.
    """
    entries = await audit_service.get_audit_trail(
        db, entity_type, entity_id, user_id=user_id, limit=page_size,
        offset=(page - 1) * page_size,
        start_date=start_date, end_date=end_date, search=search,
    )
    total = await audit_service.count_entries(
        db, entity_type, entity_id, user_id=user_id,
        start_date=start_date, end_date=end_date, search=search,
    )
    return page_envelope([e.to_dict() for e in entries], total, page, page_size)


@router.get("/export")
async def export_audit_trail(
    entity_type: str | None = Query(None),
    entity_id: int | None = Query(None),
    user_id: int | None = Query(None),
    start_date: str | None = Query(None),
    end_date: str | None = Query(None),
    search: str | None = Query(None),
    limit: int = Query(1000, ge=1, le=50000),
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    """Download the filtered audit trail as CSV.

    Same filter set as ``GET /`` (resource type, user, inclusive date range,
    free-text search). Intended for compliance export; the cap is generous but
    bounded to avoid unbounded memory on a very large table.
    """
    # Validate date bounds up front so a bad param yields 400, not a half-written
    # CSV. _parse_dt already treats empty/invalid as "no bound"; here we reject
    # an inverted range explicitly.
    start = _parse_dt(start_date)
    end = _parse_dt(end_date)
    if start is not None and end is not None and start > end:
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail="start_date is after end_date")

    entries = await audit_service.get_audit_trail(
        db, entity_type, entity_id, user_id=user_id, limit=limit,
        start_date=start_date, end_date=end_date, search=search,
    )

    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=_CSV_COLUMNS)
    writer.writeheader()
    for e in entries:
        d = e.to_dict()
        writer.writerow({k: d.get(k, "") for k in _CSV_COLUMNS})
    csv_content = buffer.getvalue()

    stamp = datetime.utcnow().strftime("%Y%m%d")
    return Response(
        content=csv_content,
        media_type="text/csv",
        headers={
            "Content-Disposition": f"attachment; filename=audit_{stamp}.csv"
        },
    )
