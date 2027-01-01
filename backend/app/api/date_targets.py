"""
Date target tracking API — INCIDENT_CHANGE_PLAN Phase 0.3

Provides CRUD for date-based targets (calendar deadlines) attached to
workflow runs, steps, or tasks. Used by change management and any flow
that needs absolute deadline tracking rather than relative SLA/OLA hours.
"""
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_admin, get_current_user
from app.core.database import get_db
from app.core.pagination import (
    DEFAULT_PAGE_SIZE,
    MAX_PAGE_SIZE,
    paginate_sequence,
    resolve_query_default,
)
from app.models.auth import User
from app.models.date_targets import DateTarget
from app.models.schemas import WorkflowRun
from app.services.tenant_scoping import current_tenant_id, scope_current_tenant

router = APIRouter()


def _target_to_dict(t: DateTarget) -> dict:
    return {
        "id": t.id,
        "workflow_run_id": t.workflow_run_id,
        "step_id": t.step_id,
        "task_id": t.task_id,
        "target_key": t.target_key,
        "target_datetime": t.target_datetime.isoformat() if t.target_datetime else None,
        "status": t.status,
        "custom_data": t.custom_data or {},
        "created_at": t.created_at.isoformat() if t.created_at else None,
        "updated_at": t.updated_at.isoformat() if t.updated_at else None,
    }


@router.get("")
async def list_date_targets(
    run_id: Optional[int] = Query(None, description="Filter by workflow run ID"),
    run_ids: Optional[str] = Query(None, description="Comma-separated workflow run IDs (batch fetch, Phase 4.2)"),
    status: Optional[str] = Query(None, description="Filter by status (pending/met/breached)"),
    target_key: Optional[str] = Query(None, description="Filter by target key"),
    from_date: Optional[str] = Query(None, description="Start of target_datetime range (ISO 8601, inclusive)"),
    to_date: Optional[str] = Query(None, description="End of target_datetime range (ISO 8601, inclusive)"),
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """List date targets with optional filters."""
    stmt = select(DateTarget).where(DateTarget.is_active == true())
    stmt = scope_current_tenant(db, stmt, current_user)

    if run_id is not None:
        stmt = stmt.where(DateTarget.workflow_run_id == run_id)
    if run_ids:
        try:
            id_list = [int(x) for x in run_ids.split(",") if x.strip()]
        except ValueError:
            raise HTTPException(status_code=400, detail="run_ids must be a comma-separated list of integers")
        if id_list:
            stmt = stmt.where(DateTarget.workflow_run_id.in_(id_list))
    if status:
        stmt = stmt.where(DateTarget.status == status)
    if target_key:
        stmt = stmt.where(DateTarget.target_key == target_key)

    from_date = resolve_query_default(from_date)
    to_date = resolve_query_default(to_date)
    if from_date:
        try:
            from_dt = datetime.fromisoformat(str(from_date).replace("Z", "+00:00"))
        except (ValueError, TypeError):
            raise HTTPException(status_code=400, detail="Invalid from_date format. Use ISO 8601.")
        if from_dt.tzinfo is None:
            from_dt = from_dt.replace(tzinfo=timezone.utc)
        stmt = stmt.where(DateTarget.target_datetime >= from_dt)
    if to_date:
        try:
            to_dt = datetime.fromisoformat(str(to_date).replace("Z", "+00:00"))
        except (ValueError, TypeError):
            raise HTTPException(status_code=400, detail="Invalid to_date format. Use ISO 8601.")
        if to_dt.tzinfo is None:
            to_dt = to_dt.replace(tzinfo=timezone.utc)
        if from_date and from_dt > to_dt:
            raise HTTPException(status_code=400, detail="from_date must be before or equal to to_date")
        stmt = stmt.where(DateTarget.target_datetime <= to_dt)

    stmt = stmt.order_by(DateTarget.target_datetime.asc())
    result = await db.execute(stmt)
    targets = result.scalars().all()

    return paginate_sequence([_target_to_dict(t) for t in targets], page, page_size)


@router.get("/stats")
async def get_date_target_stats(
    days: int = Query(30, ge=1, le=365, description="Lookback window in days"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Return compliance stats for date targets over the given period."""
    from datetime import timedelta
    from datetime import timezone as tz

    cutoff = datetime.now(tz.utc) - timedelta(days=days)

    stmt = select(
        func.count(DateTarget.id),
        func.sum(func.case((DateTarget.status == "met", 1), else_=0)),
        func.sum(func.case((DateTarget.status == "breached", 1), else_=0)),
        func.sum(func.case((DateTarget.status == "pending", 1), else_=0)),
    ).where(
        DateTarget.created_at >= cutoff
    )
    stmt = scope_current_tenant(db, stmt, current_user)
    result = await db.execute(stmt)
    row = result.one()

    total = row[0] or 0
    met = row[1] or 0
    breached = row[2] or 0
    pending = row[3] or 0
    evaluated = met + breached
    compliance_pct = round((met / evaluated * 100), 1) if evaluated > 0 else None

    return {
        "total": total,
        "met": met,
        "breached": breached,
        "pending": pending,
        "compliance_pct": compliance_pct,
        "period_days": days,
    }


@router.post("")
async def create_date_target(
    target_data: dict,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_admin),
):
    """Create a new date target. Admin only."""
    required = ["workflow_run_id", "target_key", "target_datetime"]
    for field in required:
        if field not in target_data:
            raise HTTPException(status_code=400, detail=f"Missing required field: {field}")

    try:
        target_dt = datetime.fromisoformat(target_data["target_datetime"].replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        raise HTTPException(status_code=400, detail="Invalid target_datetime format. Use ISO 8601.")

    # Validate the target run belongs to the caller's tenant (N1 phase 3).
    run_stmt = scope_current_tenant(
        db, select(WorkflowRun).where(WorkflowRun.id == target_data["workflow_run_id"]), current_user
    )
    if (await db.execute(run_stmt)).scalar_one_or_none() is None:
        raise HTTPException(status_code=404, detail="Workflow run not found")

    target = DateTarget(
        tenant_id=current_tenant_id(current_user),
        workflow_run_id=target_data["workflow_run_id"],
        step_id=target_data.get("step_id"),
        task_id=target_data.get("task_id"),
        target_key=target_data["target_key"],
        target_datetime=target_dt,
        status="pending",
        custom_data=target_data.get("custom_data", {}),
    )
    db.add(target)
    await db.flush()
    await db.commit()

    return _target_to_dict(target)


@router.patch("/{target_id}")
async def update_date_target(
    target_id: int,
    target_data: dict,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_admin),
):
    """Update a date target (e.g., mark as met). Admin only."""
    stmt = scope_current_tenant(db, select(DateTarget).where(DateTarget.id == target_id), current_user)
    result = await db.execute(stmt)
    target = result.scalar_one_or_none()

    if not target:
        raise HTTPException(status_code=404, detail="Date target not found")

    updatable = {"status", "target_datetime", "custom_data"}
    for key, value in target_data.items():
        if key in updatable:
            if key == "target_datetime" and value is not None:
                try:
                    value = datetime.fromisoformat(value.replace("Z", "+00:00"))
                except (ValueError, AttributeError):
                    raise HTTPException(status_code=400, detail="Invalid target_datetime format.")
            setattr(target, key, value)

    await db.commit()
    return _target_to_dict(target)


@router.delete("/{target_id}")
async def delete_date_target(
    target_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_admin),
):
    """Deactivate a date target. Admin only."""
    stmt = scope_current_tenant(db, select(DateTarget).where(DateTarget.id == target_id), current_user)
    result = await db.execute(stmt)
    target = result.scalar_one_or_none()

    if not target:
        raise HTTPException(status_code=404, detail="Date target not found")

    target.is_active = False
    await db.commit()
    return {"detail": "Date target deactivated"}
