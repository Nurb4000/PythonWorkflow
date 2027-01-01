"""
API endpoints for workflow management
"""
import logging
from typing import List, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.auth import (
    get_current_developer,
    get_current_user,
    user_can_access_workflow,
)
from app.core.database import get_db
from app.core.pagination import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE, paginate_sequence
from app.models.auth import AuditLog, Group, User, workflow_permissions
from app.models.forms import Form
from app.models.schemas import (
    Task,
    Workflow,
    WorkflowRun,
    WorkflowStep,
)
from app.schemas.workflow import (
    WorkflowCreate,
    WorkflowRunCreate,
    WorkflowRunResponse,
    WorkflowUpdate,
)
from app.services.run_quotas import RunQuotaExceededError
from app.services.tenant_scoping import scope_current_tenant
from app.services.workflow_engine import WorkflowEngine
from app.services.workflow_version_service import (
    get_version,
    list_versions,
    restore_version,
)

router = APIRouter()
engine = WorkflowEngine()
logger = logging.getLogger(__name__)


def _get_client_info(request: Request) -> tuple[str | None, str | None]:
    """Extract client IP and user agent from request."""
    forwarded = request.headers.get("x-forwarded-for")
    ip = forwarded.split(",")[0].strip() if forwarded else request.client.host
    return ip, request.headers.get("user-agent")


async def _log_audit(
    db: AsyncSession,
    user_id: int | None,
    action: str,
    resource_type: str,
    resource_id: int | None,
    details: str | None,
    ip_address: str | None,
    user_agent: str | None,
) -> None:
    """Write an audit log entry."""
    entry = AuditLog(
        user_id=user_id,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        details=details,
        ip_address=ip_address,
        user_agent=user_agent,
    )
    db.add(entry)
    await db.flush()


def _step_to_dict(step: WorkflowStep) -> dict:
    return {
        "id": step.id,
        "workflow_id": step.workflow_id,
        "step_type": step.step_type,
        "definition": step.definition,
        "position": step.position,
        "condition_expr": step.condition_expr,
        "is_enabled": step.is_enabled,
        "title": step.title or "",
        "description": step.description or "",
        "created_at": step.created_at
    }


def _workflow_to_response(workflow: Workflow) -> dict:
    return {
        "id": workflow.id,
        "name": workflow.name,
        "description": workflow.description,
        "version": workflow.version,
        "is_active": workflow.is_active,
        "is_published": workflow.is_published,
        "environment": workflow.environment,
        "config": workflow.config or {},
        "portal_icon": workflow.portal_icon or "",
        "portal_order": workflow.portal_order or 0,
        "portal_visible": workflow.portal_visible,
        "entry_form_id": workflow.entry_form_id,
        "service_id": workflow.service_id,
        "owner_user_id": workflow.owner_user_id,
        "tags": workflow.tags or [],
        "created_at": workflow.created_at,
        "updated_at": workflow.updated_at,
        "steps": [_step_to_dict(s) for s in workflow.steps],
        "allowed_groups": [{"id": g.id, "name": g.name} for g in workflow.allowed_groups]
    }




async def _require_workflow_access(db: AsyncSession, user: User, workflow_id: int) -> None:
    """N1: require that ``user`` may access ``workflow_id`` (404 if missing, 403 if forbidden).

    Fail-closed tenant gate: a user can only read/modify workflows in their member
    tenants (admins/developers included).
    """
    if await db.get(Workflow, workflow_id) is None:
        raise HTTPException(status_code=404, detail="Workflow not found")
    if not await user_can_access_workflow(db, user, workflow_id):
        raise HTTPException(status_code=403, detail="You do not have permission to access this workflow")


@router.post("/")
async def create_workflow(
    workflow_data: WorkflowCreate,
    request: Request,
    developer: User = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db)
):
    """Create a new workflow (admin/developer only)"""
    try:
        workflow = await engine.create_workflow(
            db, workflow_data,
            created_by=developer.id,
            allowed_group_ids=workflow_data.allowed_group_ids
        )
        # FG1: Audit log
        ip, ua = _get_client_info(request)
        await _log_audit(
            db, developer.id, "create_workflow", "workflow", workflow.id,
            f"Created workflow '{workflow.name}'", ip, ua,
        )
        # Reload with steps and groups for response
        stmt = (
            select(Workflow)
            .where(Workflow.id == workflow.id)
            .options(selectinload(Workflow.steps), selectinload(Workflow.allowed_groups))
        )
        result = await db.execute(stmt)
        return _workflow_to_response(result.scalar_one())
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/")
async def list_workflows(
    search: Optional[str] = Query(None, description="Search by name or description"),
    status: Optional[str] = Query(None, description="Filter by status: active, inactive, published, draft"),
    include_inactive: bool = Query(False, description="Include deactivated workflows"),
    sort_by: Optional[str] = Query("name", description="Sort field: name, created_at, runs_count, steps_count, portal_order"),
    sort_order: Optional[str] = Query("asc", description="Sort direction: asc, desc"),
    page: int = Query(1, ge=1, description="Page number (1-indexed)"),
    page_size: int = Query(50, ge=1, le=200, description="Items per page"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """List workflows with counts (restricted by group permissions unless admin/developer).

    By default excludes deactivated workflows. Supports search, filter, and sort query parameters.
    """
    stmt = (
        select(Workflow.id, Workflow.name, Workflow.description, Workflow.is_active, Workflow.created_at,
               Workflow.is_published, Workflow.environment,
               Workflow.portal_icon, Workflow.portal_order, Workflow.portal_visible,
               Workflow.service_id,
               func.count(WorkflowStep.id).label('steps_count'),
               func.count(WorkflowRun.id).label('runs_count'))
        .outerjoin(WorkflowStep, WorkflowStep.workflow_id == Workflow.id)
        .outerjoin(WorkflowRun, WorkflowRun.workflow_id == Workflow.id)
        .group_by(Workflow.id)
    )

    # Tenant isolation (§3.1): never surface another tenant's workflows.
    stmt = scope_current_tenant(db, stmt, current_user)

    # Search filter
    if search:
        search_pattern = f"%{search}%"
        stmt = stmt.where(
            (Workflow.name.ilike(search_pattern)) |
            (Workflow.description.ilike(search_pattern))
        )

    # Status filter
    if status:
        status_lower = status.lower()
        if status_lower == "active":
            stmt = stmt.where(Workflow.is_active.is_(True))
        elif status_lower == "inactive":
            stmt = stmt.where(Workflow.is_active.is_(False))
        elif status_lower == "published":
            stmt = stmt.where(Workflow.is_published.is_(True))
        elif status_lower == "draft":
            stmt = stmt.where(Workflow.is_published.is_(False))
    elif not include_inactive:
        # Default: only show active workflows
        stmt = stmt.where(Workflow.is_active.is_(True))

    # Non-admin/developer users only see workflows permitted to their groups.
    # N12: filter with a SQL subquery instead of loading every workflow into Python.
    is_manager = current_user.role in ("admin", "developer")
    if not is_manager:
        user_group_ids = [g.id for g in current_user.groups]
        if not user_group_ids:
            return paginate_sequence([], page, page_size)
        permitted_subq = select(workflow_permissions.c.workflow_id).where(
            workflow_permissions.c.group_id.in_(user_group_ids)
        )
        stmt = stmt.where(Workflow.id.in_(permitted_subq))

    # Sorting
    valid_sort_fields = {
        "name": Workflow.name,
        "created_at": Workflow.created_at,
        "runs_count": func.count(WorkflowRun.id),
        "steps_count": func.count(WorkflowStep.id),
        "portal_order": Workflow.portal_order,
    }
    sort_col = valid_sort_fields.get(sort_by or "name", Workflow.name)
    stmt = stmt.order_by(sort_col.desc() if sort_order == "desc" else sort_col.asc())

    # A2: pagination
    offset = (page - 1) * page_size
    # N12: count the filtered ids. The previous form selected count(distinct
    # Workflow.id) while selecting from an anonymous subquery, which made
    # SQLAlchemy add the workflows table again (cartesian product) and count
    # every workflow instead of the filtered set.
    count_subq = stmt.order_by(None).with_only_columns(Workflow.id).subquery()
    count_stmt = select(func.count()).select_from(count_subq)
    total_result = await db.execute(count_stmt)
    total = total_result.scalar() or 0

    stmt = stmt.offset(offset).limit(page_size)
    result = await db.execute(stmt)
    rows = result.all()

    # Load allowed groups only for the workflows on this page (N12: previously
    # this loaded every workflow for admin/developer users).
    groups_by_wf: dict[int, list[dict]] = {}
    if rows:
        group_stmt = (
            select(workflow_permissions.c.workflow_id, Group.id, Group.name)
            .join(Group, Group.id == workflow_permissions.c.group_id)
            .where(workflow_permissions.c.workflow_id.in_([r.id for r in rows]))
            .order_by(Group.id.asc())
        )
        group_result = await db.execute(group_stmt)
        for wf_id, group_id, group_name in group_result.all():
            groups_by_wf.setdefault(wf_id, []).append({"id": group_id, "name": group_name})

    # Check security permissions
    from app.services.query_security_service import query_security_service
    has_access = await query_security_service.validate_query_access(db, current_user, "workflows", "view")

    workflows = []
    for row in rows:
        # Non-managers are already limited to group-permitted workflows in SQL.
        workflows.append({
            "id": row.id,
            "name": row.name,
            "description": row.description,
            "is_active": row.is_active,
            "is_published": row.is_published,
            "environment": row.environment,
            "portal_icon": row.portal_icon or "",
            "portal_order": row.portal_order or 0,
            "portal_visible": row.portal_visible,
            "service_id": row.service_id,
            "steps_count": row.steps_count,
            "runs_count": row.runs_count,
            "created_at": row.created_at,
            "allowed_groups": groups_by_wf.get(row.id, [])
        })

    return {
        "items": workflows,
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": (total + page_size - 1) // page_size if total else 0,
        "_security": {"has_access": has_access}
    }


@router.get("/{workflow_id}")
async def get_workflow(
    workflow_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Get workflow details with steps"""
    stmt = (
        select(Workflow)
        .where(Workflow.id == workflow_id)
        .options(selectinload(Workflow.steps), selectinload(Workflow.allowed_groups))
    )
    result = await db.execute(stmt)
    workflow = result.scalar_one_or_none()

    if not workflow:
        raise HTTPException(status_code=404, detail="Workflow not found")

    if not await user_can_access_workflow(db, current_user, workflow_id):
        raise HTTPException(status_code=403, detail="You do not have permission to access this workflow")

    return _workflow_to_response(workflow)


@router.put("/{workflow_id}")
async def update_workflow(
    workflow_id: int,
    workflow_data: WorkflowUpdate,
    request: Request,
    developer: User = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db)
):
    """Update a workflow (admin/developer only)"""
    await _require_workflow_access(db, developer, workflow_id)
    workflow = await engine.update_workflow(db, workflow_id, workflow_data, created_by=developer.id)
    if not workflow:
        raise HTTPException(status_code=404, detail="Workflow not found")
    # FG1: Audit log
    ip, ua = _get_client_info(request)
    changes = list(workflow_data.model_fields_set)
    await _log_audit(
        db, developer.id, "update_workflow", "workflow", workflow_id,
        f"Updated fields: {', '.join(changes)}", ip, ua,
    )
    # Reload with steps for response
    stmt = (
        select(Workflow)
        .where(Workflow.id == workflow.id)
        .options(selectinload(Workflow.steps), selectinload(Workflow.allowed_groups))
    )
    result = await db.execute(stmt)
    return _workflow_to_response(result.scalar_one())


@router.get("/{workflow_id}/versions")
async def list_workflow_versions(
    workflow_id: int,
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    developer: User = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db),
):
    """List version history for a workflow (newest first)."""
    await _require_workflow_access(db, developer, workflow_id)
    versions = await list_versions(db, workflow_id)
    return paginate_sequence(versions, page, page_size)


@router.get("/{workflow_id}/versions/compare")
async def compare_workflow_versions(
    workflow_id: int,
    from_version_id: int = Query(...),
    to_version_id: int = Query(...),
    developer: User = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db),
):
    """Compare two saved versions of a workflow (fields and steps)."""
    from app.services.workflow_version_service import compare_versions

    await _require_workflow_access(db, developer, workflow_id)
    result = await compare_versions(db, workflow_id, from_version_id, to_version_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Version not found")
    return result


@router.get("/{workflow_id}/versions/{version_id}")
async def get_workflow_version(
    workflow_id: int,
    version_id: int,
    developer: User = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db),
):
    """Return a single version snapshot (full definition) for a workflow."""
    await _require_workflow_access(db, developer, workflow_id)
    row = await get_version(db, version_id)
    if row is None or row.workflow_id != workflow_id:
        raise HTTPException(status_code=404, detail="Version not found")
    snapshot = row.snapshot if isinstance(row.snapshot, dict) else {}
    return {
        "id": row.id,
        "workflow_id": row.workflow_id,
        "version_number": row.version_number,
        "label": row.label,
        "created_by": row.created_by,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "snapshot": snapshot,
    }


@router.post("/{workflow_id}/versions/{version_id}/restore")
async def restore_workflow_version(
    workflow_id: int,
    version_id: int,
    request: Request,
    developer: User = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db),
):
    """Restore a workflow to an earlier version (result captured as a new version)."""
    await _require_workflow_access(db, developer, workflow_id)
    restored = await restore_version(db, workflow_id, version_id, created_by=developer.id)
    if restored is None:
        raise HTTPException(status_code=404, detail="Version not found")
    # FG1: Audit log
    ip, ua = _get_client_info(request)
    await _log_audit(
        db, developer.id, "restore_workflow_version", "workflow", workflow_id,
        f"Restored to version {restored.version} (from v{version_id})", ip, ua,
    )
    return _workflow_to_response(restored)


@router.get("/{workflow_id}/associated-forms")
async def get_workflow_associated_forms(
    workflow_id: int,
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    developer: User = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db)
):
    """Get forms associated with a workflow (entry form, step forms, task forms)."""
    stmt = select(Workflow).where(Workflow.id == workflow_id).options(
        selectinload(Workflow.steps)
    )
    result = await db.execute(stmt)
    workflow = result.scalar_one_or_none()

    if not workflow:
        raise HTTPException(status_code=404, detail="Workflow not found")
    if not await user_can_access_workflow(db, developer, workflow_id):
        raise HTTPException(status_code=403, detail="You do not have permission to access this workflow")

    form_ids = set()

    # Entry form
    if workflow.entry_form_id:
        form_ids.add(workflow.entry_form_id)

    # Forms referenced in step definitions (form and readonly_form steps)
    for step in workflow.steps:
        defn = step.definition or {}
        if step.step_type in ("form", "readonly_form") and defn.get("form_id"):
            form_ids.add(defn["form_id"])
        # Human task / approval steps may reference forms
        if step.step_type in ("human_task", "approval") and defn.get("form_id"):
            form_ids.add(defn["form_id"])

    # Forms referenced in tasks created by this workflow's runs
    if form_ids:
        task_stmt = select(Task.form_id).where(
            Task.workflow_run_id.in_(
                select(WorkflowRun.id).where(WorkflowRun.workflow_id == workflow_id)
            ),
            Task.form_id.isnot(None),
            Task.form_id.notin_(form_ids)
        )
    else:
        task_stmt = select(Task.form_id).where(
            Task.workflow_run_id.in_(
                select(WorkflowRun.id).where(WorkflowRun.workflow_id == workflow_id)
            ),
            Task.form_id.isnot(None)
        )
    task_result = await db.execute(task_stmt)
    for row in task_result.scalars().all():
        if row:
            form_ids.add(row)

    # Load form details
    forms = []
    if form_ids:
        form_stmt = select(Form).where(Form.id.in_(form_ids))
        form_result = await db.execute(form_stmt)
        for f in form_result.scalars().all():
            forms.append({
                "id": f.id,
                "name": f.name,
                "description": f.description or "",
            })

    return paginate_sequence(forms, page, page_size)


@router.delete("/{workflow_id}")
async def delete_workflow(
    workflow_id: int,
    request: Request,
    developer: User = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db)
):
    """Deactivate a workflow (admin/developer only). Preserves runs, tasks, and steps for audit."""
    stmt = select(Workflow).where(Workflow.id == workflow_id)
    result = await db.execute(stmt)
    workflow = result.scalar_one_or_none()

    if not workflow:
        raise HTTPException(status_code=404, detail="Workflow not found")
    if not await user_can_access_workflow(db, developer, workflow_id):
        raise HTTPException(status_code=403, detail="You do not have permission to access this workflow")

    workflow.is_active = False
    # FG1: Audit log
    ip, ua = _get_client_info(request)
    await _log_audit(
        db, developer.id, "delete_workflow", "workflow", workflow_id,
        f"Deactivated workflow '{workflow.name}'", ip, ua,
    )
    await db.commit()

    return {
        "message": "Workflow deactivated successfully",
    }


@router.put("/{workflow_id}/permissions")
async def set_workflow_permissions(
    workflow_id: int,
    group_ids: List[int],
    developer: User = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db)
):
    """Set which groups may view/run a workflow (admin/developer only)"""
    from sqlalchemy import delete, insert

    from app.models.auth import workflow_permissions

    stmt = select(Workflow).where(Workflow.id == workflow_id)
    result = await db.execute(stmt)
    workflow = result.scalar_one_or_none()

    if not workflow:
        raise HTTPException(status_code=404, detail="Workflow not found")
    if not await user_can_access_workflow(db, developer, workflow_id):
        raise HTTPException(status_code=403, detail="You do not have permission to access this workflow")

    stmt = select(Group).where(Group.id.in_(group_ids))
    result = await db.execute(stmt)
    groups = result.scalars().all()
    if len(groups) != len(set(group_ids)):
        raise HTTPException(status_code=400, detail="One or more groups not found")

    await db.execute(delete(workflow_permissions).where(workflow_permissions.c.workflow_id == workflow_id))
    if group_ids:
        await db.execute(
            insert(workflow_permissions),
            [{"workflow_id": workflow_id, "group_id": g.id} for g in groups]
        )
    await db.commit()

    return {
        "workflow_id": workflow_id,
        "allowed_groups": [{"id": g.id, "name": g.name} for g in groups]
    }


@router.post("/{workflow_id}/steps")
async def add_step(
    workflow_id: int,
    step_data: dict,
    developer: User = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db)
):
    """Add a step to a workflow (admin/developer only)"""
    stmt = select(Workflow).where(Workflow.id == workflow_id)
    result = await db.execute(stmt)
    workflow = result.scalar_one_or_none()

    if not workflow:
        raise HTTPException(status_code=404, detail="Workflow not found")
    if not await user_can_access_workflow(db, developer, workflow_id):
        raise HTTPException(status_code=403, detail="You do not have permission to access this workflow")

    step = WorkflowStep(
        workflow_id=workflow_id,
        step_type=step_data["step_type"],
        definition=step_data.get("definition", {}),
        position=step_data.get("position", 0),
        condition_expr=step_data.get("condition_expr", ""),
        is_enabled=step_data.get("is_enabled", True),
        tenant_id=workflow.tenant_id
    )
    db.add(step)
    await db.commit()
    await db.refresh(step)
    return _step_to_dict(step)


@router.put("/{workflow_id}/steps/{step_id}")
async def update_step(
    workflow_id: int,
    step_id: int,
    step_data: dict,
    developer: User = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db)
):
    """Update a specific step (admin/developer only)"""
    await _require_workflow_access(db, developer, workflow_id)
    stmt = select(WorkflowStep).where(
        WorkflowStep.id == step_id,
        WorkflowStep.workflow_id == workflow_id
    )
    result = await db.execute(stmt)
    step = result.scalar_one_or_none()

    if not step:
        raise HTTPException(status_code=404, detail="Step not found")

    if "step_type" in step_data:
        step.step_type = step_data["step_type"]
    if "definition" in step_data:
        step.definition = step_data["definition"]
    if "condition_expr" in step_data:
        step.condition_expr = step_data["condition_expr"]
    if "is_enabled" in step_data:
        step.is_enabled = step_data["is_enabled"]
    if "position" in step_data:
        step.position = step_data["position"]
    if "title" in step_data:
        step.title = step_data["title"]
    if "description" in step_data:
        step.description = step_data["description"]

    await db.commit()
    await db.refresh(step)
    return _step_to_dict(step)


@router.delete("/{workflow_id}/steps/{step_id}")
async def delete_step(
    workflow_id: int,
    step_id: int,
    developer: User = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db)
):
    """Disable a step from a workflow (admin/developer only)"""
    await _require_workflow_access(db, developer, workflow_id)
    stmt = select(WorkflowStep).where(
        WorkflowStep.id == step_id,
        WorkflowStep.workflow_id == workflow_id
    )
    result = await db.execute(stmt)
    step = result.scalar_one_or_none()

    if not step:
        raise HTTPException(status_code=404, detail="Step not found")

    step.is_enabled = False
    await db.commit()
    return {"message": "Step disabled successfully"}


@router.post("/{workflow_id}/dry-run")
async def dry_run(
    workflow_id: int,
    payload: dict = Body(default={}),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """T3.6: simulate a workflow with sample input. No side effects, no run rows."""
    if not await user_can_access_workflow(db, current_user, workflow_id):
        raise HTTPException(status_code=403, detail="You do not have permission to run this workflow")
    from app.services.workflow_dry_run import dry_run_workflow
    input_data = payload.get("input_data") if isinstance(payload, dict) else None
    if input_data is not None and not isinstance(input_data, dict):
        raise HTTPException(status_code=400, detail="input_data must be an object")
    try:
        return await dry_run_workflow(db, workflow_id, input_data or {})
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.post("/{workflow_id}/run", response_model=WorkflowRunResponse)
async def trigger_run(
    workflow_id: int,
    run_data: WorkflowRunCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Trigger a workflow run"""
    if not await user_can_access_workflow(db, current_user, workflow_id):
        raise HTTPException(status_code=403, detail="You do not have permission to run this workflow")
    # Engine items 6/9: server-side run context user (ignore any client value).
    run_data.triggered_by_user_id = current_user.id
    try:
        run = await engine.trigger_workflow(db, workflow_id, run_data)
        return run
    except RunQuotaExceededError as e:
        raise HTTPException(status_code=429, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
