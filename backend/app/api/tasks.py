"""
Task API endpoints (P6.2: pagination support)
"""

# ruff: noqa: B008
import logging
import os
import uuid
from datetime import UTC, datetime
from urllib.parse import quote

from fastapi import APIRouter, Body, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.auth import get_current_admin, get_current_user, has_role
from app.core.config import settings
from app.core.database import get_db
from app.core.pagination import (
    DEFAULT_PAGE_SIZE,
    MAX_PAGE_SIZE,
    page_envelope,
    paginate_sequence,
)
from app.models.auth import Group, User
from app.models.schemas import (
    Task,
    TaskAttachment,
    TaskComment,
    WorkflowRun,
)
from app.services.notification_service import notify_user_id
from app.services.storage import storage
from app.services.tenant_scoping import scope_current_tenant

logger = logging.getLogger(__name__)

router = APIRouter()

TASK_COMMENT_MAX_CHARS = 5000
TASK_ATTACHMENT_MAX_BYTES = 10 * 1024 * 1024  # 10 MiB


def _task_attachment_dir() -> str:
    return os.path.join(settings.data_dir, "task_attachments")


def _task_attachment_key(ref: str) -> str:
    """Object key for a task attachment reference (path or key)."""
    if ref.startswith("task_attachments/"):
        return ref
    return f"task_attachments/{os.path.basename(ref)}"


def _can_access_task(current_user: User, task: Task) -> bool:
    """True when the caller is an admin, the assignee/delegatee, or in the task's group."""
    if has_role(current_user, "admin"):
        return True
    if task.assigned_to_user_id == current_user.id:
        return True
    if task.delegated_to_user_id == current_user.id:
        return True
    group_ids = [g.id for g in (current_user.groups or [])]
    return bool(task.assigned_group_id and task.assigned_group_id in group_ids)


def _task_extras(task: Task) -> dict:
    return {
        "delegated_to_user_id": task.delegated_to_user_id,
        "escalation_level": task.escalation_level or 0,
        "escalated_at": task.escalated_at.isoformat() if task.escalated_at else None,
    }


def _comment_dict(c: TaskComment) -> dict:
    return {
        "id": c.id,
        "task_id": c.task_id,
        "author_id": c.author_id,
        "author": {
            "id": c.author.id,
            "username": c.author.username,
            "full_name": c.author.full_name,
        } if c.author else None,
        "body": c.body,
        "created_at": c.created_at.isoformat() if c.created_at else None,
    }


def _attachment_dict(a: TaskAttachment) -> dict:
    return {
        "id": a.id,
        "task_id": a.task_id,
        "uploaded_by_id": a.uploaded_by_id,
        "filename": a.filename,
        "content_type": a.content_type,
        "size_bytes": a.size_bytes,
        "created_at": a.created_at.isoformat() if a.created_at else None,
    }


async def _notify_task_user(db: AsyncSession, user_id: int, title: str, message: str, task_id: int, tenant_id=None):
    """Create an in-app notification (best-effort; never blocks the action)."""
    if not user_id:
        return
    try:
        await notify_user_id(
            db, user_id, "task_assigned", title, message,
            related_entity_type="task", related_entity_id=task_id, tenant_id=tenant_id,
        )
    except Exception:
        logger.exception("Failed to create task notification")


@router.get("/tasks")
async def list_tasks(
    status: str | None = None,
    assigned_to: int | None = None,
    workflow_run_id: int | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """List tasks based on user role and permissions"""

    # Build base query with relationships
    stmt = (
        select(Task)
        .options(
            selectinload(Task.assigned_user),
            selectinload(Task.assigned_group),
            selectinload(Task.workflow_run)
        )
        .where(Task.is_active.is_(True))
    )

    # Tenant isolation (§3.1): scope to the caller's tenant.
    stmt = scope_current_tenant(db, stmt, current_user)

    # Filter by status if provided
    if status:
        stmt = stmt.where(Task.status == status)

    # Filter by workflow run if provided
    if workflow_run_id:
        stmt = stmt.where(Task.workflow_run_id == workflow_run_id)

    # Role-based filtering
    if current_user.role == "admin":
        # Admins see all tasks
        pass
    elif current_user.role == "developer":
        # Developers see their own tasks + tasks assigned to their groups
        user_group_ids = [g.id for g in current_user.groups]
        conditions = [
            Task.assigned_to_user_id == current_user.id,
            Task.assigned_group_id.in_(user_group_ids) if user_group_ids else False
        ]
        stmt = stmt.where(or_(*conditions))
    elif current_user.role == "staff":
        # Staff see their own tasks + tasks assigned to their groups
        user_group_ids = [g.id for g in current_user.groups]
        conditions = [
            Task.assigned_to_user_id == current_user.id,
            Task.assigned_group_id.in_(user_group_ids) if user_group_ids else False
        ]
        stmt = stmt.where(or_(*conditions))
    elif current_user.role == "user":
        # Users see only their own tasks
        stmt = stmt.where(Task.assigned_to_user_id == current_user.id)
    else:
        # Unknown/unrecognized role (e.g. cmdb_manager, or a typo/future role):
        # fail safe and restrict to the user's own tasks rather than leaking every
        # active task system-wide (findings #33).
        stmt = stmt.where(Task.assigned_to_user_id == current_user.id)

    # P6.2: Count total for pagination
    count_stmt = select(func.count()).select_from(stmt.subquery())
    total_result = await db.execute(count_stmt)
    total = total_result.scalar()

    # Apply offset and limit
    offset = (page - 1) * page_size
    stmt = stmt.offset(offset).limit(page_size).order_by(Task.created_at.desc())

    result = await db.execute(stmt)
    tasks = result.scalars().all()

    task_items = [
            {
                "id": task.id,
                "workflow_run_id": task.workflow_run_id,
                "step_id": task.step_id,
                "title": task.title,
                "description": task.description,
                "status": task.status,
                "assigned_to_user_id": task.assigned_to_user_id,
                "assigned_group_id": task.assigned_group_id,
                "form_id": task.form_id,
                "task_data": task.task_data,
                "result_data": task.result_data,
                "created_at": task.created_at.isoformat() if task.created_at else None,
                "updated_at": task.updated_at.isoformat() if task.updated_at else None,
                "completed_at": task.completed_at.isoformat() if task.completed_at else None,
                "closed_at": task.closed_at.isoformat() if task.closed_at else None,
                "assigned_user": {
                    "id": task.assigned_user.id,
                    "username": task.assigned_user.username,
                    "full_name": task.assigned_user.full_name
                } if task.assigned_user else None,
                "assigned_group": {
                    "id": task.assigned_group.id,
                    "name": task.assigned_group.name
                } if task.assigned_group else None,
                "priority": task.priority,
                "ola_pickup_met": task.ola_pickup_met,
                "ola_closure_met": task.ola_closure_met,
                "sla_response_met": task.workflow_run.sla_response_met if task.workflow_run else None,
                "sla_resolution_met": task.workflow_run.sla_resolution_met if task.workflow_run else None,
                **_task_extras(task),
            }
            for task in tasks
    ]
    return page_envelope(task_items, total, page, page_size)


@router.get("/tasks/assignable-users")
async def list_assignable_users(
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """T3.7: active users a task can be delegated/reassigned to (any authenticated user)."""
    stmt = (
        select(User)
        .where(User.is_active.is_(True))
        .order_by(User.username)
    )
    result = await db.execute(stmt)
    users = result.scalars().all()
    return paginate_sequence([
        {"id": u.id, "username": u.username, "full_name": u.full_name, "role": u.role}
        for u in users
    ], page, page_size)


@router.get("/tasks/{task_id}", response_model=dict)
async def get_task(
    task_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Get a single task with full details"""

    stmt = (
        select(Task)
        .options(
            selectinload(Task.assigned_user),
            selectinload(Task.assigned_group)
        )
        .where(Task.id == task_id)
    )

    result = await db.execute(stmt)
    task = result.scalar_one_or_none()

    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    # Permission check
    if not _can_access_task(current_user, task):
        raise HTTPException(status_code=403, detail="Access denied")

    return {
        "id": task.id,
        "workflow_run_id": task.workflow_run_id,
        "step_id": task.step_id,
        "title": task.title,
        "description": task.description,
        "status": task.status,
        "assigned_to_user_id": task.assigned_to_user_id,
        "assigned_group_id": task.assigned_group_id,
        "form_id": task.form_id,
        "task_data": task.task_data,
        "result_data": task.result_data,
        "created_at": task.created_at.isoformat() if task.created_at else None,
        "updated_at": task.updated_at.isoformat() if task.updated_at else None,
        "completed_at": task.completed_at.isoformat() if task.completed_at else None,
        "closed_at": task.closed_at.isoformat() if task.closed_at else None,
        "assigned_user": {
            "id": task.assigned_user.id,
            "username": task.assigned_user.username,
            "full_name": task.assigned_user.full_name
        } if task.assigned_user else None,
        "assigned_group": {
            "id": task.assigned_group.id,
            "name": task.assigned_group.name
        } if task.assigned_group else None,
        "priority": task.priority,
        "ola_pickup_met": task.ola_pickup_met,
        "ola_closure_met": task.ola_closure_met,
        **_task_extras(task),
    }


@router.post("/tasks/{task_id}/open")
async def open_task(
    task_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Open a closed task (admin only)"""

    if not has_role(current_user, "admin"):
        raise HTTPException(status_code=403, detail="Admin access required")

    stmt = select(Task).where(Task.id == task_id)
    result = await db.execute(stmt)
    task = result.scalar_one_or_none()

    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    task.status = "open"
    task.closed_at = None
    task.updated_at = __import__('datetime', fromlist=['datetime']).datetime.now(__import__('datetime', fromlist=['timezone']).timezone.utc)

    await db.commit()
    await db.refresh(task)

    # M1 fix: re-trigger resume when a closed task is reopened.
    # Previously the tied run stayed stuck at "waiting" because only
    # complete_task called resume_workflow.
    if task.workflow_run_id:
        from app.services.workflow_engine import workflow_engine
        try:
            await workflow_engine.resume_workflow(task.workflow_run_id)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"Resume after reopen failed for run {task.workflow_run_id}: {e}")

    return {"message": "Task reopened", "task_id": task.id}


@router.post("/tasks/{task_id}/review")
async def review_task(
    task_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Move task to review status"""

    stmt = select(Task).where(Task.id == task_id)
    result = await db.execute(stmt)
    task = result.scalar_one_or_none()

    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    # Permission check
    user_group_ids = [g.id for g in current_user.groups]
    is_assigned_to_user = task.assigned_to_user_id == current_user.id
    is_assigned_to_group = task.assigned_group_id in user_group_ids if user_group_ids else False

    if not (is_assigned_to_user or is_assigned_to_group or current_user.role == "admin"):
        raise HTTPException(status_code=403, detail="Access denied")

    if task.status != "open":
        raise HTTPException(status_code=400, detail="Task must be in 'open' status to review")

    task.status = "review"
    task.updated_at = __import__('datetime', fromlist=['datetime']).datetime.now(__import__('datetime', fromlist=['timezone']).timezone.utc)

    await db.commit()

    return {"message": "Task moved to review", "task_id": task.id}


@router.post("/tasks/{task_id}/take")
async def take_task(
    task_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Take ownership of a task"""

    stmt = select(Task).where(Task.id == task_id)
    result = await db.execute(stmt)
    task = result.scalar_one_or_none()

    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    # Permission check
    user_group_ids = [g.id for g in current_user.groups]
    is_assigned_to_user = task.assigned_to_user_id == current_user.id
    is_assigned_to_group = task.assigned_group_id in user_group_ids if user_group_ids else False

    if not (is_assigned_to_user or is_assigned_to_group or current_user.role == "admin"):
        raise HTTPException(status_code=403, detail="Access denied")

    if task.status not in ["open", "review"]:
        raise HTTPException(status_code=400, detail="Task must be in 'open' or 'review' status to take ownership")

    # H5 fix: guard against double-take — reject if already owned by someone else
    if task.assigned_to_user_id is not None and task.assigned_to_user_id != current_user.id:
        raise HTTPException(
            status_code=409,
            detail=f"Task already taken by user #{task.assigned_to_user_id}"
        )

    task.status = "owned"
    task.assigned_to_user_id = current_user.id
    task.updated_at = __import__('datetime', fromlist=['datetime']).datetime.now(__import__('datetime', fromlist=['timezone']).timezone.utc)

    # OLA pickup tracking: evaluate when task is taken
    if task.ola_pickup_target_hours is not None and task.ola_pickup_met is None and task.created_at:
        now = __import__('datetime', fromlist=['datetime']).datetime.now(UTC)
        created = task.created_at.replace(tzinfo=UTC) if task.created_at.tzinfo is None else task.created_at
        elapsed_hours = (now - created).total_seconds() / 3600
        task.ola_pickup_met = elapsed_hours <= task.ola_pickup_target_hours

    # SLA response tracking (Phase 5): mark response met/breached when first task is taken
    if task.workflow_run_id:
        run_stmt = select(WorkflowRun).where(WorkflowRun.id == task.workflow_run_id)
        run_result = await db.execute(run_stmt)
        run = run_result.scalar_one_or_none()
        if (
            run and run.sla_response_target_hours is not None
            and run.sla_response_met is None and run.started_at
        ):
            started = run.started_at
            if started.tzinfo is None:
                started = started.replace(tzinfo=UTC)
            elapsed_hours = (datetime.now(UTC) - started).total_seconds() / 3600
            run.sla_response_met = elapsed_hours <= run.sla_response_target_hours

    await db.commit()

    return {"message": "Task taken", "task_id": task.id}


@router.post("/tasks/{task_id}/complete")
async def complete_task(
    task_id: int,
    result_data: dict = {},  # noqa: B006
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Complete a task"""

    stmt = select(Task).where(Task.id == task_id)
    result = await db.execute(stmt)
    task = result.scalar_one_or_none()

    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    # Permission check
    user_group_ids = [g.id for g in current_user.groups]
    is_assigned_to_user = task.assigned_to_user_id == current_user.id
    is_assigned_to_group = task.assigned_group_id in user_group_ids if user_group_ids else False

    if not (is_assigned_to_user or is_assigned_to_group or current_user.role == "admin"):
        raise HTTPException(status_code=403, detail="Access denied")

    if task.status != "owned":
        raise HTTPException(status_code=400, detail="Task must be in 'owned' status to complete")

    task.status = "completed"
    task.result_data = result_data
    task.completed_at = __import__('datetime', fromlist=['datetime']).datetime.now(__import__('datetime', fromlist=['timezone']).timezone.utc)
    task.updated_at = __import__('datetime', fromlist=['datetime']).datetime.now(__import__('datetime', fromlist=['timezone']).timezone.utc)

    # OLA closure tracking: evaluate when task is completed
    if task.ola_closure_target_hours is not None and task.ola_closure_met is None and task.created_at:
        now = __import__('datetime', fromlist=['datetime']).datetime.now(UTC)
        created = task.created_at.replace(tzinfo=UTC) if task.created_at.tzinfo is None else task.created_at
        elapsed_hours = (now - created).total_seconds() / 3600
        task.ola_closure_met = elapsed_hours <= task.ola_closure_target_hours

    await db.commit()

    # Resume workflow if this task is associated with a workflow run.
    # Engine finding 5: resume_workflow now schedules the remaining steps in
    # the background and returns, so the HTTP response does not wait for them.
    # Use the shared engine singleton so its task reference set owns the task.
    if task.workflow_run_id:
        from app.services.workflow_engine import workflow_engine
        await workflow_engine.resume_workflow(task.workflow_run_id)

    return {"message": "Task completed", "task_id": task.id}


@router.post("/tasks/{task_id}/close")
async def close_task(
    task_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Close a completed task"""

    stmt = select(Task).where(Task.id == task_id)
    result = await db.execute(stmt)
    task = result.scalar_one_or_none()

    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    # Only admin, developer, staff can close tasks
    if current_user.role not in ["admin", "developer", "staff"]:
        raise HTTPException(status_code=403, detail="Access denied")

    if task.status != "completed":
        raise HTTPException(status_code=400, detail="Task must be completed before closing")

    task.status = "closed"
    task.closed_at = __import__('datetime', fromlist=['datetime']).datetime.now(__import__('datetime', fromlist=['timezone']).timezone.utc)
    task.updated_at = __import__('datetime', fromlist=['datetime']).datetime.now(__import__('datetime', fromlist=['timezone']).timezone.utc)

    # OLA closure tracking: evaluate when task is closed
    if task.ola_closure_target_hours is not None and task.ola_closure_met is None and task.created_at:
        now = __import__('datetime', fromlist=['datetime']).datetime.now(UTC)
        created = task.created_at.replace(tzinfo=UTC) if task.created_at.tzinfo is None else task.created_at
        elapsed_hours = (now - created).total_seconds() / 3600
        task.ola_closure_met = elapsed_hours <= task.ola_closure_target_hours

    await db.commit()

    return {"message": "Task closed", "task_id": task.id}


@router.post("/tasks/{task_id}/reject")
async def reject_task(
    task_id: int,
    reason: str = "",
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Reject a task (move back to open)"""

    stmt = select(Task).where(Task.id == task_id)
    result = await db.execute(stmt)
    task = result.scalar_one_or_none()

    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    # Permission check
    user_group_ids = [g.id for g in current_user.groups]
    is_assigned_to_user = task.assigned_to_user_id == current_user.id
    is_assigned_to_group = task.assigned_group_id in user_group_ids if user_group_ids else False

    if not (is_assigned_to_user or is_assigned_to_group or current_user.role == "admin"):
        raise HTTPException(status_code=403, detail="Access denied")

    if task.status not in ["owned", "completed"]:
        raise HTTPException(status_code=400, detail="Task must be in 'owned' or 'completed' status to reject")

    task.status = "open"
    task.result_data = {**task.result_data, "rejection_reason": reason} if task.result_data else {"rejection_reason": reason}
    task.updated_at = __import__('datetime', fromlist=['datetime']).datetime.now(__import__('datetime', fromlist=['timezone']).timezone.utc)

    await db.commit()

    return {"message": "Task rejected", "task_id": task.id}


@router.put("/tasks/{task_id}")
async def update_task(
    task_id: int,
    task_data: dict,
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db)
):
    """Update a task (admin only)"""

    stmt = select(Task).where(Task.id == task_id)
    result = await db.execute(stmt)
    task = result.scalar_one_or_none()

    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    # Update fields
    for field in ["title", "description", "status", "assigned_to_user_id", "assigned_group_id", "form_id", "task_data", "pause_state"]:
        if field in task_data:
            setattr(task, field, task_data[field])

    task.updated_at = __import__('datetime', fromlist=['datetime']).datetime.now(__import__('datetime', fromlist=['timezone']).timezone.utc)

    await db.commit()
    await db.refresh(task)

    return {"message": "Task updated", "task_id": task.id}


def _task_paused_by(current_user: User, task) -> bool:
    """True if the caller may pause/resume ``task``.

    Findings #32: pausing/resuming is restricted to the assignee, a member of the
    task's assigned group, or an admin — otherwise any authenticated user could
    pause/resume any task (IDOR) and hide SLA/OLA/date-target breaches from the
    periodic monitor by pausing tasks out of breach detection.
    """
    if has_role(current_user, "admin"):
        return True
    if task.assigned_to_user_id == current_user.id:
        return True
    return bool(task.assigned_group_id and task.assigned_group_id in [g.id for g in (current_user.groups or [])])


@router.post("/tasks/{task_id}/pause")
async def pause_task(
    task_id: int,
    pause_state: str = Body(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Set task pause state (SLA/OLA pause)."""
    stmt = select(Task).where(Task.id == task_id)
    result = await db.execute(stmt)
    task = result.scalar_one_or_none()

    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    if not _task_paused_by(current_user, task):
        raise HTTPException(status_code=403, detail="You are not permitted to pause this task")

    task.pause_state = pause_state
    task.updated_at = datetime.now(UTC)
    await db.commit()

    return {"message": f"Task paused with state: {pause_state}", "task_id": task.id, "pause_state": task.pause_state}


@router.post("/tasks/{task_id}/resume")
async def resume_task(
    task_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Resume task (clear pause state)."""
    stmt = select(Task).where(Task.id == task_id)
    result = await db.execute(stmt)
    task = result.scalar_one_or_none()

    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    if not _task_paused_by(current_user, task):
        raise HTTPException(status_code=403, detail="You are not permitted to resume this task")

    task.pause_state = "in_process"
    task.updated_at = datetime.now(UTC)
    await db.commit()

    return {"message": "Task resumed", "task_id": task.id}


@router.delete("/tasks/{task_id}")
async def delete_task(
    task_id: int,
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db)
):
    """Deactivate a task (admin only)"""

    stmt = select(Task).where(Task.id == task_id)
    result = await db.execute(stmt)
    task = result.scalar_one_or_none()

    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    task.is_active = False
    await db.commit()

    return {"message": "Task deactivated", "task_id": task.id}


# ---------------------------------------------------------------------------
# T3.7: delegation, reassignment, comments, and attachments
# ---------------------------------------------------------------------------

@router.post("/tasks/{task_id}/delegate")
async def delegate_task(
    task_id: int,
    payload: dict = Body(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Delegate a task to another user (current assignee or admin)."""
    task = await db.get(Task, task_id)
    if not task or not task.is_active:
        raise HTTPException(status_code=404, detail="Task not found")
    if not (has_role(current_user, "admin") or task.assigned_to_user_id == current_user.id):
        raise HTTPException(status_code=403, detail="Only the current assignee or an admin can delegate this task")
    if task.status in ("completed", "closed"):
        raise HTTPException(status_code=400, detail="Cannot delegate a completed or closed task")

    to_user_id = payload.get("to_user_id")
    if not isinstance(to_user_id, int):
        raise HTTPException(status_code=400, detail="to_user_id is required")
    if to_user_id == current_user.id:
        raise HTTPException(status_code=400, detail="Cannot delegate a task to yourself")
    target = await db.get(User, to_user_id)
    if not target or not target.is_active:
        raise HTTPException(status_code=404, detail="Target user not found")

    note = str(payload.get("note") or "").strip()
    previous_user_id = task.assigned_to_user_id
    custom = dict(task.custom_data or {})
    history = list(custom.get("delegation_history") or [])
    history.append({
        "from_user_id": previous_user_id,
        "to_user_id": to_user_id,
        "by_user_id": current_user.id,
        "at": datetime.now(UTC).isoformat(),
        "note": note,
    })
    custom["delegation_history"] = history[-50:]
    task.custom_data = custom
    task.delegated_to_user_id = to_user_id
    task.assigned_to_user_id = to_user_id
    task.updated_at = datetime.now(UTC)

    if note:
        db.add(TaskComment(task_id=task.id, author_id=current_user.id, body=note))
    await _notify_task_user(
        db, to_user_id,
        f"Task delegated to you: {task.title}",
        f"Delegated by {current_user.full_name or current_user.username}." + (f" Note: {note}" if note else ""),
        task.id, tenant_id=task.tenant_id,
    )
    await db.commit()
    return {
        "message": "Task delegated",
        "task_id": task.id,
        "assigned_to_user_id": to_user_id,
        "delegated_to_user_id": to_user_id,
    }


@router.post("/tasks/{task_id}/reassign")
async def reassign_task(
    task_id: int,
    payload: dict = Body(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Reassign a task to another user and/or group (assignee, group member, or admin)."""
    task = await db.get(Task, task_id)
    if not task or not task.is_active:
        raise HTTPException(status_code=404, detail="Task not found")
    if not _can_access_task(current_user, task):
        raise HTTPException(status_code=403, detail="You are not permitted to reassign this task")
    if task.status in ("completed", "closed"):
        raise HTTPException(status_code=400, detail="Cannot reassign a completed or closed task")
    if "user_id" not in payload and "group_id" not in payload:
        raise HTTPException(status_code=400, detail="Provide user_id and/or group_id")

    if "user_id" in payload and payload["user_id"] is not None:
        target = await db.get(User, payload["user_id"])
        if not target or not target.is_active:
            raise HTTPException(status_code=404, detail="Target user not found")
    if "group_id" in payload and payload["group_id"] is not None:
        group = await db.get(Group, payload["group_id"])
        if not group:
            raise HTTPException(status_code=404, detail="Target group not found")

    if "user_id" in payload:
        task.assigned_to_user_id = payload["user_id"]
        task.delegated_to_user_id = payload["user_id"]
    if "group_id" in payload:
        task.assigned_group_id = payload["group_id"]
    task.updated_at = datetime.now(UTC)

    note = str(payload.get("note") or "").strip()
    if note:
        db.add(TaskComment(task_id=task.id, author_id=current_user.id, body=f"[Reassigned] {note}"))
    if task.assigned_to_user_id:
        await _notify_task_user(
            db, task.assigned_to_user_id,
            f"Task reassigned to you: {task.title}",
            f"Reassigned by {current_user.full_name or current_user.username}.",
            task.id, tenant_id=task.tenant_id,
        )
    await db.commit()
    return {
        "message": "Task reassigned",
        "task_id": task.id,
        "assigned_to_user_id": task.assigned_to_user_id,
        "assigned_group_id": task.assigned_group_id,
    }


@router.get("/tasks/{task_id}/comments")
async def list_task_comments(
    task_id: int,
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    task = await db.get(Task, task_id)
    if not task or not task.is_active:
        raise HTTPException(status_code=404, detail="Task not found")
    if not _can_access_task(current_user, task):
        raise HTTPException(status_code=403, detail="Access denied")
    stmt = (
        select(TaskComment)
        .options(selectinload(TaskComment.author))
        .where(TaskComment.task_id == task_id)
        .order_by(TaskComment.created_at.asc(), TaskComment.id.asc())
    )
    result = await db.execute(stmt)
    return paginate_sequence([_comment_dict(c) for c in result.scalars().all()], page, page_size)


@router.post("/tasks/{task_id}/comments")
async def add_task_comment(
    task_id: int,
    payload: dict = Body(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    task = await db.get(Task, task_id)
    if not task or not task.is_active:
        raise HTTPException(status_code=404, detail="Task not found")
    if not _can_access_task(current_user, task):
        raise HTTPException(status_code=403, detail="Access denied")
    body = str(payload.get("body") or "").strip()
    if not body:
        raise HTTPException(status_code=400, detail="Comment body is required")
    if len(body) > TASK_COMMENT_MAX_CHARS:
        raise HTTPException(status_code=400, detail=f"Comment must be {TASK_COMMENT_MAX_CHARS} characters or fewer")
    comment = TaskComment(task_id=task.id, author_id=current_user.id, body=body)
    db.add(comment)
    await db.commit()
    await db.refresh(comment)
    stmt = select(TaskComment).options(selectinload(TaskComment.author)).where(TaskComment.id == comment.id)
    comment = (await db.execute(stmt)).scalar_one()
    return _comment_dict(comment)


@router.get("/tasks/{task_id}/attachments")
async def list_task_attachments(
    task_id: int,
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    task = await db.get(Task, task_id)
    if not task or not task.is_active:
        raise HTTPException(status_code=404, detail="Task not found")
    if not _can_access_task(current_user, task):
        raise HTTPException(status_code=403, detail="Access denied")
    stmt = (
        select(TaskAttachment)
        .where(TaskAttachment.task_id == task_id)
        .order_by(TaskAttachment.created_at.asc(), TaskAttachment.id.asc())
    )
    result = await db.execute(stmt)
    return paginate_sequence([_attachment_dict(a) for a in result.scalars().all()], page, page_size)


@router.post("/tasks/{task_id}/attachments")
async def upload_task_attachment(
    task_id: int,
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    task = await db.get(Task, task_id)
    if not task or not task.is_active:
        raise HTTPException(status_code=404, detail="Task not found")
    if not _can_access_task(current_user, task):
        raise HTTPException(status_code=403, detail="Access denied")

    dir_path = _task_attachment_dir()
    original_name = os.path.basename(file.filename or "attachment")
    stored_name = f"{uuid.uuid4().hex}_{original_name}"
    buffer = bytearray()
    try:
        while True:
            chunk = await file.read(1024 * 1024)
            if not chunk:
                break
            buffer.extend(chunk)
            if len(buffer) > TASK_ATTACHMENT_MAX_BYTES:
                raise HTTPException(status_code=413, detail="Attachment exceeds the 10 MiB limit")
        size = len(buffer)
        stored_path = await storage.write(
            os.path.join(dir_path, stored_name),
            f"task_attachments/{stored_name}",
            bytes(buffer),
            content_type=file.content_type or "application/octet-stream",
        )
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001
        logger.error(f"Failed to store task attachment: {e}")
        raise HTTPException(status_code=500, detail="Failed to store attachment")

    att = TaskAttachment(
        task_id=task.id,
        uploaded_by_id=current_user.id,
        filename=original_name,
        content_type=file.content_type or "application/octet-stream",
        size_bytes=size,
        stored_path=stored_path,
    )
    db.add(att)
    await db.commit()
    await db.refresh(att)
    return _attachment_dict(att)


@router.get("/tasks/{task_id}/attachments/{attachment_id}/download")
async def download_task_attachment(
    task_id: int,
    attachment_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    task = await db.get(Task, task_id)
    if not task or not task.is_active:
        raise HTTPException(status_code=404, detail="Task not found")
    if not _can_access_task(current_user, task):
        raise HTTPException(status_code=403, detail="Access denied")
    att = await db.get(TaskAttachment, attachment_id)
    if not att or att.task_id != task_id:
        raise HTTPException(status_code=404, detail="Attachment not found")
    if storage.is_remote:
        data = await storage.read(att.stored_path, _task_attachment_key(att.stored_path))
        if data is None:
            raise HTTPException(status_code=404, detail="Attachment file is missing")
        headers = {"Content-Disposition": f"attachment; filename*=UTF-8''{quote(att.filename)}"}
        return Response(
            content=data,
            media_type=att.content_type or "application/octet-stream",
            headers=headers,
        )
    if not os.path.isfile(att.stored_path):
        raise HTTPException(status_code=404, detail="Attachment file is missing")
    return FileResponse(att.stored_path, filename=att.filename, media_type=att.content_type or "application/octet-stream")
