"""
Portal API endpoints for user/staff workflow access
"""
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.auth import get_current_user, has_role, user_can_access_workflow
from app.core.database import get_db
from app.core.pagination import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE, paginate_sequence
from app.models.auth import User, workflow_permissions
from app.models.schemas import Workflow
from app.services.tenant_scoping import scope_current_tenant

router = APIRouter()


@router.get("/portal/workflows")
async def get_available_workflows(
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Get workflows available to the current user based on their role and groups (P3.3)"""

    # Published + active + visible + show_in_portal workflows only
    base = and_(Workflow.is_active.is_(True), Workflow.is_published.is_(True), Workflow.portal_visible.is_(True), Workflow.show_in_portal.is_(True))

    # Admins can see all published workflows
    if current_user.role in ("admin", "developer"):
        stmt = select(Workflow).where(base)
    else:
        # Get workflows where user's groups have permission
        user_group_ids = [g.id for g in current_user.groups]

        if not user_group_ids:
            # Users without groups can only see published workflows marked for all
            stmt = select(Workflow).where(
                base,
                Workflow.environment == "production"
            )
        else:
            # Users with groups can see workflows accessible to any of their groups
            permitted_wf_ids = (
                select(workflow_permissions.c.workflow_id)
                .where(workflow_permissions.c.group_id.in_(user_group_ids))
                .distinct()
            )
            stmt = select(Workflow).where(
                base,
                or_(
                    Workflow.id.in_(permitted_wf_ids),
                    Workflow.environment == "production"
                )
            )

    stmt = stmt.order_by(Workflow.portal_order.asc(), Workflow.name.asc())
    result = await db.execute(stmt)
    workflows = result.scalars().all()

    items = [
        {
            "id": w.id,
            "name": w.name,
            "description": w.description,
            "environment": w.environment,
            "is_published": w.is_published,
            "portal_icon": w.portal_icon or "",
            "portal_order": w.portal_order or 0,
            "portal_visible": w.portal_visible,
            "show_in_portal": w.show_in_portal,
            "portal_link_url": (w.config or {}).get("portal_link_url", ""),
            "entry_form_id": w.entry_form_id,  # P3.3
        }
        for w in workflows
    ]
    return paginate_sequence(items, page, page_size)


@router.post("/portal/workflows/{workflow_id}/run")
async def run_workflow(
    workflow_id: int,
    input_data: Optional[dict] = {},
    priority: Optional[int] = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Run a workflow (users and staff only)"""

    # Verify workflow is accessible
    stmt = select(Workflow).where(Workflow.id == workflow_id).options(selectinload(Workflow.service))
    result = await db.execute(stmt)
    workflow = result.scalar_one_or_none()

    if not workflow:
        raise HTTPException(status_code=404, detail="Workflow not found")

    if not workflow.is_active:
        raise HTTPException(status_code=400, detail="Workflow is not active")

    # Check permissions — applied to ALL roles so the portal's published /
    # portal-visible / environment / group scoping cannot be bypassed by an admin,
    # developer, or cmdb_manager (findings #21).
    # Verify workflow is published and visible on the portal
    if not workflow.is_published or not workflow.portal_visible:
        raise HTTPException(status_code=403, detail="Workflow not available for portal use")

    # Production workflows are accessible to all; otherwise check group permissions
    if workflow.environment != "production":
        user_group_ids = [g.id for g in current_user.groups]
        if user_group_ids:
            stmt = (
                select(workflow_permissions)
                .where(
                    workflow_permissions.c.workflow_id == workflow_id,
                    workflow_permissions.c.group_id.in_(user_group_ids)
                )
            )
            result = await db.execute(stmt)
            if not result.fetchone():
                raise HTTPException(status_code=403, detail="You don't have permission to run this workflow")
        else:
            raise HTTPException(status_code=403, detail="You don't have permission to run this workflow")

    # Trigger the workflow
    from app.schemas.workflow import WorkflowRunCreate
    from app.services.workflow_engine import WorkflowEngine

    engine = WorkflowEngine()
    run_data = WorkflowRunCreate(
        input_data=input_data or {},
        triggered_by=f"user:{current_user.id}",
        triggered_by_user_id=current_user.id,
        priority=priority,
        service_id=workflow.service_id,
    )

    run = await engine.trigger_workflow(db, workflow_id, run_data)

    return {
        "success": True,
        "run_id": run.id,
        "message": "Workflow started successfully"
    }


@router.get("/portal/my-runs")
async def get_my_runs(
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Get workflows runs initiated by the current user"""

    from app.models.schemas import WorkflowRun

    stmt = (
        select(WorkflowRun)
        # Exact match, not a LIKE prefix: "user:1%" would also match user:10,
        # user:11, … user:199 — leaking other users' runs (findings #19).
        .where(WorkflowRun.triggered_by == f"user:{current_user.id}")
        .order_by(WorkflowRun.created_at.desc())
    )

    result = await db.execute(stmt)
    runs = result.scalars().all()

    return paginate_sequence([
        {
            "id": r.id,
            "workflow_id": r.workflow_id,
            "workflow_name": r.workflow_name or "",
            "status": r.status,
            "triggered_by": r.triggered_by,
            "started_at": r.started_at,
            "completed_at": r.completed_at,
            "error_message": r.error_message or "",
            "created_at": r.created_at,
        }
        for r in runs
    ], page, page_size)


class FailedRunRetryRequest(BaseModel):
    run_ids: List[int] = Field(default_factory=list)


@router.get("/portal/failed-runs")
async def get_failed_runs(
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List failed runs the current user can access in their active tenant."""
    from app.models.schemas import WorkflowRun

    stmt = (
        select(WorkflowRun, Workflow)
        .outerjoin(Workflow, Workflow.id == WorkflowRun.workflow_id)
        .where(WorkflowRun.status == "failed")
    )
    stmt = scope_current_tenant(db, stmt, current_user)
    stmt = stmt.order_by(
        WorkflowRun.completed_at.desc().nullslast(),
        WorkflowRun.created_at.desc(),
    )
    rows = (await db.execute(stmt)).all()

    access_cache: dict[int, bool] = {}
    items = []
    for run, workflow in rows:
        if run.workflow_id is not None:
            if run.workflow_id not in access_cache:
                access_cache[run.workflow_id] = await user_can_access_workflow(
                    db, current_user, run.workflow_id
                )
            if not access_cache[run.workflow_id]:
                continue
        items.append({
            "id": run.id,
            "workflow_id": run.workflow_id,
            "workflow_name": run.workflow_name or (workflow.name if workflow else ""),
            "status": run.status,
            "triggered_by": run.triggered_by,
            "started_at": run.started_at,
            "completed_at": run.completed_at,
            "created_at": run.created_at,
            "error_message": run.error_message or "",
            "can_retry": bool(workflow and workflow.is_active),
        })

    return paginate_sequence(items, page, page_size)


@router.post("/portal/failed-runs/retry")
async def retry_failed_runs(
    payload: FailedRunRetryRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Re-run one or more failed runs, returning partial success results."""
    from app.api.workflow_runs import rerun_run
    from app.models.schemas import WorkflowRun

    run_ids = list(dict.fromkeys(payload.run_ids))
    if not run_ids:
        raise HTTPException(status_code=400, detail="Select at least one failed run")
    if len(run_ids) > 100:
        raise HTTPException(status_code=400, detail="Too many runs selected (max 100)")

    retried = []
    failed = []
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
            if not await user_can_access_workflow(db, current_user, run.workflow_id):
                raise ValueError("You do not have permission to re-run this workflow")
            workflow = (await db.execute(
                select(Workflow).where(Workflow.id == run.workflow_id)
            )).scalar_one_or_none()
            if not workflow:
                raise ValueError("Cannot re-run: original workflow has been deleted")
            if not workflow.is_active:
                raise ValueError(f"Workflow {run.workflow_id} is not active")
            new_run = await rerun_run(run_id, current_user, db)
            retried.append({"run_id": run_id, "new_run_id": new_run.id})
        except HTTPException as exc:
            failed.append({"run_id": run_id, "error": str(exc.detail)})
        except ValueError as exc:
            failed.append({"run_id": run_id, "error": str(exc)})

    return {
        "retried": retried,
        "failed": failed,
        "retried_count": len(retried),
        "failed_count": len(failed),
    }


@router.get("/portal/my-tasks")
async def get_my_tasks(
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Get open tasks assigned to the current user (P3.3)"""

    from app.models.schemas import Task

    # Tasks individually assigned to this user, plus tasks assigned to groups the
    # user actually belongs to. A user with no groups (empty user_group_ids) sees
    # only their own tasks — the previous base predicate also matched *any*
    # unclaimed group task in the org (`assigned_group_id IS NOT NULL`), leaking
    # cross-group work and enabling task-stealing (findings #20).
    user_group_ids = [g.id for g in current_user.groups]
    conditions = [Task.assigned_to_user_id == current_user.id]
    if user_group_ids:
        conditions.append(Task.assigned_group_id.in_(user_group_ids))

    stmt = select(Task).where(
        or_(*conditions),
        Task.status.in_(["open", "owned"]),
    )
    stmt = stmt.order_by(Task.created_at.desc())
    result = await db.execute(stmt)
    tasks = result.scalars().all()

    return paginate_sequence([
        {
            "id": t.id,
            "title": t.title,
            "description": t.description,
            "status": t.status,
            "workflow_run_id": t.workflow_run_id,
            "step_id": t.step_id,
            "created_at": t.created_at,
            "completed_at": t.completed_at,
        }
        for t in tasks
    ], page, page_size)


@router.get("/portal/search/workflows")
async def search_workflows(
    query: str,
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Search workflows (limited to user's permissions)"""

    from app.models.schemas import Workflow

    stmt = select(Workflow).where(
        or_(
            Workflow.name.contains(query),
            Workflow.description.contains(query)
        ),
        Workflow.is_active.is_(True)
    )

    # Filter by permissions for non-admins
    if not has_role(current_user, "admin"):
        user_group_ids = [g.id for g in current_user.groups]
        if user_group_ids:
            stmt = stmt.where(
                Workflow.id.in_(
                    select(workflow_permissions.c.workflow_id).where(
                        workflow_permissions.c.group_id.in_(user_group_ids)
                    )
                )
            )
        else:
            stmt = stmt.where(Workflow.is_published.is_(True))

    result = await db.execute(stmt)
    workflows = result.scalars().all()

    return paginate_sequence([
        {
            "id": w.id,
            "name": w.name,
            "description": w.description,
            "environment": w.environment
        }
        for w in workflows
    ], page, page_size)



