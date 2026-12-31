"""
E2: Bulk operations for workflows, forms, CI types.

Multi-select tag/reassign-owner/move/deactivate in list views.
"""
from datetime import UTC, datetime
from typing import List, Optional

from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_admin
from app.core.database import get_db
from app.models.auth import User
from app.models.cmdb import CIType
from app.models.forms import Form
from app.models.schemas import Workflow, WorkflowRun
from app.services.tenant_scoping import current_tenant_id, scope_current_tenant

router = APIRouter(prefix="/bulk", tags=["bulk-operations"])

_RUN_CANCELLABLE_STATUSES = ("pending", "running", "waiting", "timeout", "paused")


class BulkRunRequest(BaseModel):
    run_ids: list[int] = Field(default_factory=list)


@router.post("/workflows/deprecate")
async def bulk_deprecate_workflows(
    workflow_ids: List[int] = Body(...),
    suggested_replacement_id: Optional[int] = None,
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db)
):
    """Deprecate multiple workflows."""
    tid = current_tenant_id(current_user)
    stmt = update(Workflow).where(Workflow.id.in_(workflow_ids))
    if tid is not None:
        stmt = stmt.where(Workflow.tenant_id == tid)
    stmt = stmt.values(
        is_deprecated=True,
        deprecated_by_id=current_user.id
    )
    if suggested_replacement_id:
        stmt = stmt.values(suggested_replacement_id=suggested_replacement_id)

    await db.execute(stmt)
    await db.commit()

    return {"deprecated": len(workflow_ids), "workflow_ids": workflow_ids}


@router.post("/workflows/reactivate")
async def bulk_reactivate_workflows(
    workflow_ids: List[int] = Body(...),
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db)
):
    """Reactivate multiple workflows."""
    tid = current_tenant_id(current_user)
    stmt = update(Workflow).where(Workflow.id.in_(workflow_ids))
    if tid is not None:
        stmt = stmt.where(Workflow.tenant_id == tid)
    stmt = stmt.values(
        is_deprecated=False,
        deprecated_at=None,
        deprecated_by_id=None,
        suggested_replacement_id=None
    )
    await db.execute(stmt)
    await db.commit()

    return {"reactivated": len(workflow_ids), "workflow_ids": workflow_ids}


@router.post("/workflows/reassign-owner")
async def bulk_reassign_owner(
    workflow_ids: List[int] = Body(...),
    new_owner_id: int = Body(...),
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db)
):
    """Reassign ownership of multiple workflows."""
    tid = current_tenant_id(current_user)
    stmt = update(Workflow).where(Workflow.id.in_(workflow_ids))
    if tid is not None:
        stmt = stmt.where(Workflow.tenant_id == tid)
    stmt = stmt.values(owner_user_id=new_owner_id)
    await db.execute(stmt)
    await db.commit()

    return {"reassigned": len(workflow_ids), "new_owner_id": new_owner_id}


@router.post("/forms/deprecate")
async def bulk_deprecate_forms(
    form_ids: List[int] = Body(...),
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db)
):
    """Deprecate multiple forms."""
    tid = current_tenant_id(current_user)
    stmt = update(Form).where(Form.id.in_(form_ids))
    if tid is not None:
        stmt = stmt.where(Form.tenant_id == tid)
    stmt = stmt.values(
        is_deprecated=True,
        deprecated_by_id=current_user.id
    )
    await db.execute(stmt)
    await db.commit()

    return {"deprecated": len(form_ids), "form_ids": form_ids}


@router.post("/forms/reactivate")
async def bulk_reactivate_forms(
    form_ids: List[int] = Body(...),
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db)
):
    """Reactivate multiple forms."""
    tid = current_tenant_id(current_user)
    stmt = update(Form).where(Form.id.in_(form_ids))
    if tid is not None:
        stmt = stmt.where(Form.tenant_id == tid)
    stmt = stmt.values(
        is_deprecated=False,
        deprecated_at=None,
        deprecated_by_id=None
    )
    await db.execute(stmt)
    await db.commit()

    return {"reactivated": len(form_ids), "form_ids": form_ids}


@router.post("/ci-types/deprecate")
async def bulk_deprecate_ci_types(
    ci_type_ids: List[int] = Body(...),
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db)
):
    """Deprecate multiple CI types (sets is_active=False)."""
    tid = current_tenant_id(current_user)
    stmt = update(CIType).where(CIType.id.in_(ci_type_ids))
    if tid is not None:
        stmt = stmt.where(CIType.tenant_id == tid)
    stmt = stmt.values(is_active=False)
    await db.execute(stmt)
    await db.commit()

    return {"deactivated": len(ci_type_ids), "ci_type_ids": ci_type_ids}


@router.post("/ci-types/reactivate")
async def bulk_reactivate_ci_types(
    ci_type_ids: List[int] = Body(...),
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db)
):
    """Reactivate multiple CI types (sets is_active=True)."""
    tid = current_tenant_id(current_user)
    stmt = update(CIType).where(CIType.id.in_(ci_type_ids))
    if tid is not None:
        stmt = stmt.where(CIType.tenant_id == tid)
    stmt = stmt.values(is_active=True)
    await db.execute(stmt)
    await db.commit()

    return {"reactivated": len(ci_type_ids), "ci_type_ids": ci_type_ids}


@router.post("/runs/cancel")
async def bulk_cancel_runs(
    payload: BulkRunRequest,
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    """Cancel multiple active runs in the admin's active tenant."""
    run_ids = list(dict.fromkeys(payload.run_ids))
    if not run_ids:
        raise HTTPException(status_code=400, detail="Select at least one run")
    if len(run_ids) > 100:
        raise HTTPException(status_code=400, detail="Too many runs selected (max 100)")

    cancelled: list[int] = []
    failed: list[dict] = []
    now = datetime.now(UTC)
    for run_id in run_ids:
        try:
            stmt = select(WorkflowRun).where(WorkflowRun.id == run_id)
            stmt = scope_current_tenant(db, stmt, current_user)
            run = (await db.execute(stmt)).scalar_one_or_none()
            if not run:
                raise ValueError("Run not found or not in your tenant")
            if run.status not in _RUN_CANCELLABLE_STATUSES:
                raise ValueError(f"Run cannot be cancelled (status: {run.status})")
            run.status = "cancelled"
            run.completed_at = now
            cancelled.append(run_id)
        except ValueError as exc:
            failed.append({"run_id": run_id, "error": str(exc)})

    if cancelled:
        await db.commit()

    return {
        "cancelled": cancelled,
        "failed": failed,
        "cancelled_count": len(cancelled),
        "failed_count": len(failed),
    }


@router.post("/runs/retry")
async def bulk_retry_runs(
    payload: BulkRunRequest,
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    """Retry multiple failed runs in the admin's active tenant."""
    from app.api.workflow_runs import rerun_run

    run_ids = list(dict.fromkeys(payload.run_ids))
    if not run_ids:
        raise HTTPException(status_code=400, detail="Select at least one run")
    if len(run_ids) > 100:
        raise HTTPException(status_code=400, detail="Too many runs selected (max 100)")

    retried: list[dict] = []
    failed: list[dict] = []
    for run_id in run_ids:
        try:
            stmt = select(WorkflowRun).where(WorkflowRun.id == run_id)
            stmt = scope_current_tenant(db, stmt, current_user)
            run = (await db.execute(stmt)).scalar_one_or_none()
            if not run:
                raise ValueError("Run not found or not in your tenant")
            if run.status != "failed":
                raise ValueError(f"Run cannot be retried (status: {run.status})")
            if run.workflow_id is None:
                raise ValueError("Cannot re-run: original workflow has been deleted")
            workflow = (await db.execute(
                select(Workflow).where(Workflow.id == run.workflow_id)
            )).scalar_one_or_none()
            if not workflow:
                raise ValueError("Cannot re-run: original workflow has been deleted")
            if not workflow.is_active:
                raise ValueError(f"Workflow {run.workflow_id} is not active")
            try:
                new_run = await rerun_run(run_id, current_user, db)
            except HTTPException as exc:
                raise ValueError(str(exc.detail))
            retried.append({"run_id": run_id, "new_run_id": new_run.id})
        except ValueError as exc:
            failed.append({"run_id": run_id, "error": str(exc)})

    return {
        "retried": retried,
        "failed": failed,
        "retried_count": len(retried),
        "failed_count": len(failed),
    }
