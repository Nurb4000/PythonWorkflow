"""
API endpoints for workflow runs (P6.2: pagination support)
"""
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.auth import get_current_user, user_can_access_workflow
from app.core.database import get_db
from app.core.pagination import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE, page_envelope
from app.models.auth import User
from app.models.schemas import StepInstance, Workflow, WorkflowRun
from app.schemas.workflow import (
    StepInstanceResponse,
    WorkflowRunResponse,
    WorkflowRunsListResponse,
)
from app.services.tenant_scoping import scope_current_tenant

router = APIRouter()
runs_router = APIRouter()


async def _check_workflow_access(db: AsyncSession, current_user: User, workflow_id: int) -> None:
    if not await user_can_access_workflow(db, current_user, workflow_id):
        raise HTTPException(status_code=403, detail="You do not have permission to access this workflow")


@router.get("/", response_model=WorkflowRunsListResponse)
async def list_runs(
    workflow_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    status: Optional[str] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
) -> Dict[str, Any]:
    """List runs for a workflow with pagination (P6.2)."""
    await _check_workflow_access(db, current_user, workflow_id)

    stmt = (
        select(WorkflowRun)
        .where(WorkflowRun.workflow_id == workflow_id)
    )

    # Tenant isolation (§3.1): never surface another tenant's runs.
    stmt = scope_current_tenant(db, stmt, current_user)

    if status:
        stmt = stmt.where(WorkflowRun.status == status)

    # P6.2: Count total for pagination
    count_stmt = select(func.count()).select_from(stmt.subquery())
    total_result = await db.execute(count_stmt)
    total = total_result.scalar()

    # Apply pagination
    offset = (page - 1) * page_size
    stmt = stmt.order_by(WorkflowRun.created_at.desc()).offset(offset).limit(page_size)
    result = await db.execute(stmt)
    runs = result.scalars().all()

    return page_envelope(
        [WorkflowRunResponse.model_validate(run) for run in runs],
        total,
        page,
        page_size,
    )


@router.get("/{run_id}", response_model=WorkflowRunResponse)
async def get_run(
    workflow_id: int,
    run_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Get details of a specific run"""
    await _check_workflow_access(db, current_user, workflow_id)
    stmt = (
        select(WorkflowRun)
        .where(WorkflowRun.id == run_id, WorkflowRun.workflow_id == workflow_id)
    )
    result = await db.execute(stmt)
    run = result.scalar_one_or_none()

    if not run:
        raise HTTPException(status_code=404, detail="Run not found")

    return run


@router.get("/{run_id}/steps")
async def get_run_steps(
    workflow_id: int,
    run_id: int,
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Get all step instances for a run"""
    await _check_workflow_access(db, current_user, workflow_id)
    stmt = (
        select(StepInstance)
        .where(StepInstance.workflow_run_id == run_id)
        .order_by(StepInstance.position)
    )
    result = await db.execute(stmt)
    instances = result.scalars().all()
    from app.core.pagination import paginate_sequence
    return paginate_sequence([StepInstanceResponse.model_validate(i) for i in instances], page, page_size)


@router.delete("/{run_id}")
async def cancel_run(
    workflow_id: int,
    run_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, str]:
    """Cancel a running workflow run"""
    await _check_workflow_access(db, current_user, workflow_id)
    stmt = select(WorkflowRun).where(WorkflowRun.id == run_id, WorkflowRun.workflow_id == workflow_id)
    result = await db.execute(stmt)
    run = result.scalar_one_or_none()

    if not run:
        raise HTTPException(status_code=404, detail="Run not found")

    # M2 fix: allow cancelling waiting/timeout runs (admin-only for waiting)
    # T4.2: paused runs can be cancelled too.
    if run.status not in ["pending", "running", "waiting", "timeout", "paused"]:
        raise HTTPException(status_code=400, detail="Run cannot be cancelled")

    run.status = "cancelled"
    # #35 fix: assign a Python datetime, not db.func.now(). The latter produces a
    # server-side SQL now() expression; assigning it to the mapped DateTime column
    # makes SQLAlchemy bind it as a parameter, which asyncpg cannot serialize ->
    # commit raises (HTTP 500). Use a tz-aware UTC datetime to match the
    # DateTime(timezone=True) column.
    run.completed_at = datetime.now(timezone.utc)
    await db.commit()

    return {"message": "Run cancelled successfully"}


@runs_router.get("/runs/{run_id}", response_model=WorkflowRunResponse)
async def get_run_by_id(
    run_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> WorkflowRun:
    """Get details of a run by its id (with workflow access check)"""
    stmt = select(WorkflowRun).where(WorkflowRun.id == run_id)
    result = await db.execute(stmt)
    run = result.scalar_one_or_none()

    if not run:
        raise HTTPException(status_code=404, detail="Run not found")

    if not await user_can_access_workflow(db, current_user, run.workflow_id):
        raise HTTPException(status_code=403, detail="You do not have permission to access this run")

    return run


@runs_router.get("/runs/{run_id}/steps")
async def get_run_steps_by_id(
    run_id: int,
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Get all step instances for a run by its id"""
    stmt = select(WorkflowRun).where(WorkflowRun.id == run_id)
    result = await db.execute(stmt)
    run = result.scalar_one_or_none()

    if not run:
        raise HTTPException(status_code=404, detail="Run not found")

    if not await user_can_access_workflow(db, current_user, run.workflow_id):
        raise HTTPException(status_code=403, detail="You do not have permission to access this run")

    stmt = (
        select(StepInstance)
        .where(StepInstance.workflow_run_id == run_id)
        .order_by(StepInstance.position)
    )
    result = await db.execute(stmt)
    instances = result.scalars().all()
    from app.core.pagination import paginate_sequence
    return paginate_sequence([StepInstanceResponse.model_validate(i) for i in instances], page, page_size)


@runs_router.delete("/runs/{run_id}")
async def cancel_run_global(
    run_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, str]:
    """Cancel a running workflow run (global endpoint, no workflow id needed)."""
    stmt = select(WorkflowRun).where(WorkflowRun.id == run_id)
    result = await db.execute(stmt)
    run = result.scalar_one_or_none()

    if not run:
        raise HTTPException(status_code=404, detail="Run not found")

    if not await user_can_access_workflow(db, current_user, run.workflow_id):
        raise HTTPException(status_code=403, detail="You do not have permission to cancel this run")

    if run.status not in ["pending", "running", "paused"]:
        raise HTTPException(status_code=400, detail=f"Run cannot be cancelled (status: {run.status})")

    from datetime import datetime
    run.status = "cancelled"
    run.completed_at = datetime.utcnow()
    await db.commit()

    return {"message": "Run cancelled successfully", "id": run.id}


@runs_router.post("/runs/{run_id}/rerun")
async def rerun_run(
    run_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Re-trigger the same workflow with the original input data."""
    from app.schemas.workflow import WorkflowRunCreate
    from app.services.workflow_engine import WorkflowEngine

    stmt = select(WorkflowRun).where(WorkflowRun.id == run_id)
    result = await db.execute(stmt)
    run = result.scalar_one_or_none()

    if not run:
        raise HTTPException(status_code=404, detail="Run not found")

    if run.workflow_id is None:
        raise HTTPException(status_code=400, detail="Cannot re-run: original workflow has been deleted")

    if not await user_can_access_workflow(db, current_user, run.workflow_id):
        raise HTTPException(status_code=403, detail="You do not have permission to re-run this workflow")

    engine = WorkflowEngine()
    # M4 fix: rerun with the original input_data only (not the accumulated
    # output_data from prior steps).  Previously run.input_data contained every
    # step's output merged in, causing double-submit on form/CMDB/API steps.
    original_input = run.input_data or {}
    # Strip engine-injected keys so they are re-generated for the new run
    clean_input = {k: v for k, v in original_input.items() if not k.startswith("_")}

    new_run = await engine.trigger_workflow(
        db,
        run.workflow_id,
        WorkflowRunCreate(
            input_data=clean_input,
            triggered_by=f"rerun:{current_user.username}",
            triggered_by_user_id=current_user.id,
            timeout_seconds=run.timeout_seconds,
            max_retries=run.max_retries,
            failure_hooks=run.failure_hooks or [],
        ),
    )

    return WorkflowRunResponse.model_validate(new_run)


class ReplayRequest(BaseModel):
    step_id: Optional[int] = None


@runs_router.post("/runs/{run_id}/replay", response_model=WorkflowRunResponse)
async def replay_failed_run(
    run_id: int,
    payload: Optional[ReplayRequest] = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """T4.1: re-run a failed run starting at its failed step (partial replay)."""
    from app.services.workflow_engine import WorkflowEngine

    stmt = select(WorkflowRun).where(WorkflowRun.id == run_id)
    result = await db.execute(stmt)
    run = result.scalar_one_or_none()
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    if run.workflow_id is None:
        raise HTTPException(status_code=400, detail="Cannot replay: original workflow has been deleted")
    if not await user_can_access_workflow(db, current_user, run.workflow_id):
        raise HTTPException(status_code=403, detail="You do not have permission to replay this run")

    engine = WorkflowEngine()
    try:
        replayed = await engine.replay_failed_run(
            db,
            run_id,
            step_id=payload.step_id if payload else None,
            replayed_by=current_user.username,
            replayed_by_user_id=current_user.id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    return WorkflowRunResponse.model_validate(replayed)


class ForceCompleteRequest(BaseModel):
    output_data: Dict[str, Any] = {}


@runs_router.post("/runs/{run_id}/pause", response_model=WorkflowRunResponse)
async def pause_run(
    run_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """T4.2: pause a pending/running run before its next step."""
    from app.services.workflow_engine import WorkflowEngine

    stmt = select(WorkflowRun).where(WorkflowRun.id == run_id)
    run = (await db.execute(stmt)).scalar_one_or_none()
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    if not await user_can_access_workflow(db, current_user, run.workflow_id):
        raise HTTPException(status_code=403, detail="You do not have permission to pause this run")

    try:
        paused = await WorkflowEngine().request_pause(db, run_id, requested_by=current_user.username)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return WorkflowRunResponse.model_validate(paused)


@runs_router.post("/runs/{run_id}/resume", response_model=WorkflowRunResponse)
async def resume_run(
    run_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """T4.2: resume a paused run from where it stopped."""
    from app.services.workflow_engine import WorkflowEngine

    stmt = select(WorkflowRun).where(WorkflowRun.id == run_id)
    run = (await db.execute(stmt)).scalar_one_or_none()
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    if not await user_can_access_workflow(db, current_user, run.workflow_id):
        raise HTTPException(status_code=403, detail="You do not have permission to resume this run")

    try:
        resumed = await WorkflowEngine().resume_run(db, run_id, resumed_by=current_user.username)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return WorkflowRunResponse.model_validate(resumed)


@runs_router.post("/runs/{run_id}/steps/{step_id}/skip", response_model=StepInstanceResponse)
async def skip_run_step(
    run_id: int,
    step_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """T4.2: skip a pending step of a paused run."""
    from app.services.workflow_engine import WorkflowEngine

    stmt = select(WorkflowRun).where(WorkflowRun.id == run_id)
    run = (await db.execute(stmt)).scalar_one_or_none()
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    if not await user_can_access_workflow(db, current_user, run.workflow_id):
        raise HTTPException(status_code=403, detail="You do not have permission to change this run")

    try:
        skipped = await WorkflowEngine().skip_step(
            db, run_id, step_id, skipped_by=current_user.username
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return StepInstanceResponse.model_validate(skipped)


@runs_router.post("/runs/{run_id}/steps/{step_id}/force-complete", response_model=WorkflowRunResponse)
async def force_complete_run_step(
    run_id: int,
    step_id: int,
    payload: Optional[ForceCompleteRequest] = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """T4.2: mark a pending or failed step as completed with operator output."""
    from app.services.workflow_engine import WorkflowEngine

    stmt = select(WorkflowRun).where(WorkflowRun.id == run_id)
    run = (await db.execute(stmt)).scalar_one_or_none()
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    if not await user_can_access_workflow(db, current_user, run.workflow_id):
        raise HTTPException(status_code=403, detail="You do not have permission to change this run")

    try:
        updated = await WorkflowEngine().force_complete_step(
            db,
            run_id,
            step_id,
            output_data=payload.output_data if payload else None,
            completed_by=current_user.username,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return WorkflowRunResponse.model_validate(updated)


@runs_router.get("/runs/{run_id}/diff/{other_run_id}")
async def diff_runs(
    run_id: int,
    other_run_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    """Compare two runs of the same workflow (inputs, outputs, steps, routes)."""
    from app.services.run_diff_service import build_run_diff

    stmt = select(WorkflowRun).where(WorkflowRun.id.in_([run_id, other_run_id]))
    stmt = scope_current_tenant(db, stmt, current_user)
    result = await db.execute(stmt)
    runs = {run.id: run for run in result.scalars().all()}
    if run_id not in runs or other_run_id not in runs:
        raise HTTPException(status_code=404, detail="Run not found")

    run_a = runs[run_id]
    run_b = runs[other_run_id]
    if not await user_can_access_workflow(db, current_user, run_a.workflow_id):
        raise HTTPException(status_code=403, detail="You do not have permission to access this run")
    if not await user_can_access_workflow(db, current_user, run_b.workflow_id):
        raise HTTPException(status_code=403, detail="You do not have permission to access this run")
    if run_a.workflow_id is None or run_b.workflow_id is None:
        raise HTTPException(status_code=400, detail="Cannot compare runs of deleted workflows")
    if run_a.workflow_id != run_b.workflow_id:
        raise HTTPException(status_code=400, detail="Runs belong to different workflows")

    steps_stmt = (
        select(StepInstance)
        .where(StepInstance.workflow_run_id.in_([run_id, other_run_id]))
        .order_by(StepInstance.position)
    )
    steps_result = await db.execute(steps_stmt)
    all_steps = steps_result.scalars().all()
    steps_a = [step for step in all_steps if step.workflow_run_id == run_id]
    steps_b = [step for step in all_steps if step.workflow_run_id == other_run_id]
    return build_run_diff(run_a, steps_a, run_b, steps_b)


@runs_router.get("/runs/{run_id}/inspector")
async def get_run_inspector(
    run_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Combined run + steps + workflow graph payload for the Run Inspector.

    Returns a single response with everything needed to render the graph view:
    - run: WorkflowRunResponse
    - steps: list of StepInstanceResponse (enriched)
    - workflow: {id, name, environment} or null if deleted
    - graph: {start_step_ids, steps: [...]} — step definitions for rendering
      (falls back to instance snapshots when the workflow is gone)
    """
    # 1. Fetch run + access check
    stmt = select(WorkflowRun).where(WorkflowRun.id == run_id)
    result = await db.execute(stmt)
    run = result.scalar_one_or_none()
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    if not await user_can_access_workflow(db, current_user, run.workflow_id):
        raise HTTPException(status_code=403, detail="You do not have permission to access this run")

    # 2. Fetch step instances
    inst_stmt = (
        select(StepInstance)
        .where(StepInstance.workflow_run_id == run_id)
        .order_by(StepInstance.position)
    )
    inst_result = await db.execute(inst_stmt)
    instances = inst_result.scalars().all()

    # 3. Workflow info + graph payload
    workflow_info: Optional[Dict[str, Any]] = None
    graph_steps: List[Dict[str, Any]] = []
    start_step_ids: List[int] = []

    if run.workflow_id is not None:
        wf_stmt = select(Workflow).where(Workflow.id == run.workflow_id).options(selectinload(Workflow.steps))
        wf_result = await db.execute(wf_stmt)
        workflow = wf_result.scalar_one_or_none()
        if workflow:
            workflow_info = {
                "id": workflow.id,
                "name": workflow.name,
                "environment": workflow.environment,
            }
            config = workflow.config or {}
            start_step_ids = config.get("start_step_ids") or []
            for ws in workflow.steps:
                d = ws.definition or {}
                graph_steps.append({
                    "id": ws.id,
                    "step_type": ws.step_type,
                    "title": ws.title or "",
                    "description": ws.description or "",
                    "position": ws.position,
                    "next_step_ids": d.get("next_step_ids") or [],
                    "next_step_id": d.get("next_step_id"),
                    "routes": d.get("routes") or [],
                    "default_target_step_id": d.get("default_target_step_id"),
                    "on_failure_target_step_id": d.get("on_failure_target_step_id"),
                    "on_failure_filter": d.get("on_failure_filter"),
                    "pos_x": d.get("pos_x"),
                    "pos_y": d.get("pos_y"),
                    "definition": d,
                })

    # 4. If workflow is gone, build graph from instance snapshots
    if not graph_steps:
        for inst in instances:
            d = inst.step_definition or {}
            graph_steps.append({
                "id": inst.id,
                "step_type": inst.step_type or "",
                "title": inst.title or "",
                "description": inst.description or "",
                "position": inst.position,
                "next_step_ids": d.get("next_step_ids") or [],
                "next_step_id": d.get("next_step_id"),
                "routes": d.get("routes") or [],
                "default_target_step_id": d.get("default_target_step_id"),
                "on_failure_target_step_id": d.get("on_failure_target_step_id"),
                "on_failure_filter": d.get("on_failure_filter"),
                "pos_x": d.get("pos_x"),
                "pos_y": d.get("pos_y"),
                "definition": d,
            })

    return {
        "run": WorkflowRunResponse.model_validate(run),
        "steps": [StepInstanceResponse.model_validate(i) for i in instances],
        "workflow": workflow_info,
        "graph": {
            "start_step_ids": start_step_ids,
            "steps": graph_steps,
        },
    }
