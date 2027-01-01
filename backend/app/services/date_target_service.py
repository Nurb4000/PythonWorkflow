"""Date target helpers: due-soon notifications for calendar deadlines.

Date targets are absolute calendar deadlines attached to workflow runs, steps,
or tasks (see ``app.models.date_targets.DateTarget``). The breach monitor marks
targets as breached after the deadline. This service handles the earlier
"due soon" reminder so users can act before the deadline passes.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import select, true
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.auth import User
from app.models.date_targets import DateTarget
from app.models.schemas import Workflow, WorkflowRun
from app.services.notification_service import create_notification

logger = logging.getLogger(__name__)


def _make_aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


async def _recipient_ids(db: AsyncSession, run: Optional[WorkflowRun], tenant_id: Optional[int]) -> list[int]:
    """Find active users to notify for a run's due-soon date target."""
    candidates: set[int] = set()
    if run is not None:
        triggered = (run.custom_data or {}).get("triggered_by_user_id")
        try:
            if triggered is not None:
                candidates.add(int(triggered))
        except (TypeError, ValueError):
            pass
        if run.workflow_id is not None:
            workflow = await db.get(Workflow, run.workflow_id)
            if workflow is not None:
                for uid in (getattr(workflow, "owner_user_id", None), workflow.created_by):
                    if uid is not None:
                        try:
                            candidates.add(int(uid))
                        except (TypeError, ValueError):
                            pass

    admin_stmt = select(User.id).where(User.role == "admin", User.is_active.is_(True))
    if tenant_id is not None:
        admin_stmt = admin_stmt.where(User.tenant_id == tenant_id)
    candidates.update(int(uid) for uid in (await db.execute(admin_stmt)).scalars().all() if uid is not None)

    if not candidates:
        return []
    active = (
        await db.execute(
            select(User.id).where(User.id.in_(candidates), User.is_active.is_(True))
        )
    ).scalars().all()
    return sorted(int(uid) for uid in active)


async def check_due_soon_date_targets(
    db: AsyncSession,
    horizon_hours: int = 24,
    now: Optional[datetime] = None,
) -> int:
    """Notify recipients about pending date targets due within ``horizon_hours``.

    A target is notified once: the reminder timestamp is stored in
    ``custom_data['due_soon_notified_at']``. The caller's session is committed.
    Returns the number of targets that received a due-soon reminder.
    """
    current = _make_aware(now) if now is not None else datetime.now(timezone.utc)
    horizon = current + timedelta(hours=max(0, int(horizon_hours)))

    stmt = (
        select(DateTarget)
        .where(
            DateTarget.is_active == true(),
            DateTarget.status == "pending",
            DateTarget.target_datetime >= current,
            DateTarget.target_datetime <= horizon,
        )
        .order_by(DateTarget.target_datetime.asc())
    )
    targets = (await db.execute(stmt)).scalars().all()

    notified = 0
    for target in targets:
        custom = dict(target.custom_data or {})
        if custom.get("due_soon_notified_at"):
            continue

        run = await db.get(WorkflowRun, target.workflow_run_id)
        tenant_id = target.tenant_id if target.tenant_id is not None else (run.tenant_id if run else None)
        recipients = await _recipient_ids(db, run, tenant_id)
        if not recipients:
            logger.warning("Date target %s has no recipients for due-soon notification", target.id)
            continue

        target_dt = _make_aware(target.target_datetime)
        hours_left = max(0.0, (target_dt - current).total_seconds() / 3600)
        run_name = run.workflow_name if run and run.workflow_name else f"Run #{target.workflow_run_id}"
        title = f"Date target due soon: {target.target_key} ({run_name})"
        message = (
            f"Date target '{target.target_key}' for {run_name} is due at "
            f"{target_dt.isoformat()} (about {hours_left:.1f} hours from now)."
        )
        for user_id in recipients:
            await create_notification(
                db,
                user_id=user_id,
                title=title[:255],
                message=message,
                type="date_target_due_soon",
                related_entity_type="date_target",
                related_entity_id=target.id,
                tenant_id=tenant_id,
            )

        custom["due_soon_notified_at"] = current.isoformat()
        target.custom_data = custom
        notified += 1

    if notified:
        await db.commit()
        logger.info("Date target due-soon monitor: notified %s target(s)", notified)
    return notified
