"""
D2: Unified search across workflows, forms, field defs, CI types/items.

Single endpoint returning grouped results. Server-side, uses ILIKE for
PostgreSQL text search.
"""

# ruff: noqa: B008
from fastapi import APIRouter, Depends, Query
from sqlalchemy import String, and_, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_user
from app.core.database import get_db
from app.models.auth import User
from app.services.tenant_scoping import scope_current_tenant

router = APIRouter(prefix="/search", tags=["search"])


@router.get("/")
async def unified_search(
    q: str = Query(..., min_length=1, max_length=100, description="Search query"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Search across all major objects. Returns grouped results.

    Results are scoped to the caller's permissions (findings #28): workflows are
    filtered to the caller's groups (admin/developer see all), forms are filtered
    to published+active for non-power users, and shared reference data (field
    definitions, CI types, CI items) is limited to active rows.
    """
    from app.models.auth import workflow_permissions

    pattern = f"%{q}%"
    is_power_user = current_user.role in ("admin", "developer")
    user_group_ids = [g.id for g in (current_user.groups or [])]

    results = {
        "workflows": [],
        "runs": [],
        "tasks": [],
        "forms": [],
        "field_definitions": [],
        "ci_types": [],
        "ci_items": [],
    }

    # Search workflows (name, description). Power users see all; others only see
    # workflows whose allowed_groups intersect the caller's groups.
    from app.models.schemas import Task, Workflow, WorkflowRun
    wf_conditions = [or_(Workflow.name.ilike(pattern), Workflow.description.ilike(pattern))]
    if not is_power_user:
        wf_conditions.append(and_(
            workflow_permissions.c.workflow_id == Workflow.id,
            workflow_permissions.c.group_id.in_(user_group_ids),
        ))
    wf_query = scope_current_tenant(
        db, select(Workflow).where(and_(*wf_conditions)), current_user
    ).limit(page_size)
    wf_result = await db.execute(wf_query)
    workflows = wf_result.scalars().all()
    results["workflows"] = [
        {"id": w.id, "name": w.name, "description": w.description, "type": "workflow"}
        for w in workflows
    ]

    # Search runs (workflow name, status, error, trigger, id). Tenant scoped.
    # Non-power users see their own runs plus runs of workflows granted to
    # their groups; power users see every run in the active tenant.
    run_conditions = [or_(
        WorkflowRun.workflow_name.ilike(pattern),
        WorkflowRun.status.ilike(pattern),
        WorkflowRun.triggered_by.ilike(pattern),
        WorkflowRun.error_message.ilike(pattern),
        cast(WorkflowRun.id, String).ilike(pattern),
    )]
    if not is_power_user:
        allowed_workflow_ids = select(workflow_permissions.c.workflow_id).where(
            workflow_permissions.c.group_id.in_(user_group_ids)
        )
        run_conditions.append(or_(
            WorkflowRun.triggered_by == f"user:{getattr(current_user, 'id', None)}",
            WorkflowRun.workflow_id.in_(allowed_workflow_ids),
        ))
    run_query = scope_current_tenant(
        db, select(WorkflowRun).where(and_(*run_conditions)), current_user
    ).order_by(WorkflowRun.created_at.desc()).limit(page_size)
    run_result = await db.execute(run_query)
    runs = run_result.scalars().all()
    results["runs"] = [
        {
            "id": r.id,
            "workflow_id": r.workflow_id,
            "workflow_name": r.workflow_name or "",
            "status": r.status,
            "triggered_by": r.triggered_by,
            "error_message": r.error_message or "",
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in runs
    ]

    # Search active tasks (title, description, status, id). Tenant scoped and
    # filtered like GET /tasks: admins see all; developer/staff see their own
    # and group tasks; other roles see only their own tasks.
    task_conditions = [
        Task.is_active.is_(True),
        or_(
            Task.title.ilike(pattern),
            Task.description.ilike(pattern),
            Task.status.ilike(pattern),
            cast(Task.id, String).ilike(pattern),
        ),
    ]
    if not is_power_user:
        current_user_id = getattr(current_user, "id", None)
        if current_user.role in ("developer", "staff"):
            task_owners = [Task.assigned_to_user_id == current_user_id]
            if user_group_ids:
                task_owners.append(Task.assigned_group_id.in_(user_group_ids))
            task_conditions.append(or_(*task_owners))
        else:
            task_conditions.append(Task.assigned_to_user_id == current_user_id)
    task_query = scope_current_tenant(
        db, select(Task).where(and_(*task_conditions)), current_user
    ).order_by(Task.created_at.desc()).limit(page_size)
    task_result = await db.execute(task_query)
    tasks = task_result.scalars().all()
    results["tasks"] = [
        {
            "id": t.id,
            "workflow_run_id": t.workflow_run_id,
            "title": t.title,
            "description": t.description or "",
            "status": t.status,
            "assigned_to_user_id": t.assigned_to_user_id,
            "assigned_group_id": t.assigned_group_id,
            "created_at": t.created_at.isoformat() if t.created_at else None,
        }
        for t in tasks
    ]

    # Search forms (name, description). Non-power users only see published+active.
    from app.models.forms import Form
    form_conditions = [Form.is_active.is_(True)]
    if not is_power_user:
        form_conditions.append(Form.is_published.is_(True))
    form_conditions.append(or_(Form.name.ilike(pattern), Form.description.ilike(pattern)))
    form_query = scope_current_tenant(
        db, select(Form).where(and_(*form_conditions)), current_user
    ).limit(page_size)
    form_result = await db.execute(form_query)
    forms = form_result.scalars().all()
    results["forms"] = [
        {"id": f.id, "name": f.name, "description": f.description, "type": "form"}
        for f in forms
    ]

    # Search field definitions (key, label, description). Tenant-scoped, active only.
    from app.models.field_library import FieldDefinition
    field_conditions = [
        FieldDefinition.is_active.is_(True),
        or_(
            FieldDefinition.key.ilike(pattern),
            FieldDefinition.label.ilike(pattern),
            FieldDefinition.description.ilike(pattern)
        ),
    ]
    field_query = scope_current_tenant(
        db, select(FieldDefinition).where(and_(*field_conditions)), current_user
    ).limit(page_size)
    field_result = await db.execute(field_query)
    fields = field_result.scalars().all()
    results["field_definitions"] = [
        {"id": f.id, "key": f.key, "label": f.label, "field_type": f.field_type}
        for f in fields
    ]

    # Search CI types (name, description). Tenant-scoped, active only.
    from app.models.cmdb import CIType
    ci_type_conditions = [
        CIType.is_active.is_(True),
        or_(
            CIType.name.ilike(pattern),
            CIType.description.ilike(pattern)
        ),
    ]
    ci_type_query = scope_current_tenant(
        db, select(CIType).where(and_(*ci_type_conditions)), current_user
    ).limit(page_size)
    ci_type_result = await db.execute(ci_type_query)
    ci_types = ci_type_result.scalars().all()
    results["ci_types"] = [
        {"id": c.id, "name": c.name, "description": c.description}
        for c in ci_types
    ]

    # Search CI items (name). Tenant-scoped, active only.
    from app.models.cmdb import ConfigurationItem
    ci_conditions = [
        ConfigurationItem.is_active.is_(True),
        ConfigurationItem.name.ilike(pattern),
    ]
    ci_query = scope_current_tenant(
        db, select(ConfigurationItem).where(and_(*ci_conditions)), current_user
    ).limit(page_size)
    ci_result = await db.execute(ci_query)
    cis = ci_result.scalars().all()
    results["ci_items"] = [
        {"id": c.id, "name": c.name}
        for c in cis
    ]

    # Compute totals for each type (same tenant/permission scoping as above).
    async def _count(model, conditions):
        scoped = scope_current_tenant(
            db, select(model.id).where(and_(*conditions)), current_user
        )
        total_stmt = select(func.count()).select_from(scoped.subquery())
        return (await db.execute(total_stmt)).scalar() or 0

    totals = {}
    totals[Workflow.__tablename__] = await _count(Workflow, wf_conditions)
    totals[WorkflowRun.__tablename__] = await _count(WorkflowRun, run_conditions)
    totals[Task.__tablename__] = await _count(Task, task_conditions)
    totals[Form.__tablename__] = await _count(Form, form_conditions)
    totals[FieldDefinition.__tablename__] = await _count(FieldDefinition, field_conditions)
    totals[CIType.__tablename__] = await _count(CIType, ci_type_conditions)
    totals[ConfigurationItem.__tablename__] = await _count(ConfigurationItem, ci_conditions)

    return {
        "query": q,
        "results": results,
        "totals": totals,
        "page": page,
        "page_size": page_size
    }
