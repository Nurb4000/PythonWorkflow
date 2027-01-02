"""
T2.1: Scheduled report export API.

Implements the documented-but-missing "scheduled report export" feature
(docs/features/reporting/scheduled-exports.md). Each report definition may have
one scheduled delivery (upsert semantics, matching the documented
``/reports/{id}/schedule`` contract): a cron expression, output format, email
recipients/templates, and an attachment flag. Endpoints:

* ``GET    /reports/scheduled``          — list all schedules (+ next run time)
* ``POST   /reports/{id}/schedule``      — create/upsert a schedule
* ``PUT    /reports/{id}/schedule``      — update an existing schedule
* ``DELETE /reports/{id}/schedule``      — delete a schedule
* ``POST   /reports/{id}/run-now``       — run a schedule immediately (test)
* ``GET    /reports/{id}/history``       — execution history for a schedule

All endpoints are admin-only: schedules can email internal recipients and export
data. Delivery config is validated; cron expressions must be 5-field.
"""
import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.auth import get_current_admin
from app.core.database import get_db
from app.core.pagination import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE, paginate_sequence
from app.models.auth import User
from app.models.reports import ReportDefinition, ScheduledReport, ScheduledReportRun
from app.services import scheduled_report_service as srs
from app.services.scheduler import scheduler_service
from app.services.tenant_scoping import current_tenant_id, scope_current_tenant

logger = logging.getLogger(__name__)

router = APIRouter()


# ---------------------------------------------------------------------------
# Serialization helpers
# ---------------------------------------------------------------------------

def _serialize_schedule(s: ScheduledReport) -> dict:
    # next run time comes from the scheduler's job, if registered
    next_run = None
    job_id = f"scheduled_report_{s.id}"
    try:
        job = scheduler_service.scheduler.get_job(job_id)
        if job and job.next_run_time:
            next_run = job.next_run_time.isoformat()
    except Exception:
        next_run = None
    return {
        "id": s.id,
        "report_definition_id": s.report_definition_id,
        "report_name": s.report.name if s.report else None,
        "name": s.name,
        "cron_expression": s.cron_expression,
        "timezone": s.timezone,
        "format": s.format,
        "recipients": s.recipients,
        "subject_template": s.subject_template,
        "body_template": s.body_template,
        "include_attachment": s.include_attachment,
        "enabled": s.enabled,
        "created_by": s.created_by,
        "created_at": s.created_at.isoformat() if s.created_at else None,
        "updated_at": s.updated_at.isoformat() if s.updated_at else None,
        "last_run_at": s.last_run_at.isoformat() if s.last_run_at else None,
        "last_status": s.last_status,
        "next_run_at": next_run,
    }


def _serialize_run(r: ScheduledReportRun) -> dict:
    return {
        "id": r.id,
        "scheduled_report_id": r.scheduled_report_id,
        "status": r.status,
        "triggered_by": r.triggered_by,
        "started_at": r.started_at.isoformat() if r.started_at else None,
        "completed_at": r.completed_at.isoformat() if r.completed_at else None,
        "rows_exported": r.rows_exported,
        "email_sent": r.email_sent,
        "error": r.error,
        "output_path": r.output_path,
    }


def _parse_cron(value: str) -> str:
    parts = (value or "").split()
    if len(parts) != 5:
        raise HTTPException(
            status_code=400,
            detail=(
                "cron_expression must be a 5-field expression: "
                "'minute hour day-of-month month day-of-week' (e.g. '0 9 * * 1')"
            ),
        )
    return value.strip()


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@router.get("/scheduled")
async def list_scheduled_reports(
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_admin),
):
    """List all scheduled report deliveries (admin only)."""
    stmt = scope_current_tenant(db, select(ScheduledReport), current_user).options(
        selectinload(ScheduledReport.report)
    ).order_by(ScheduledReport.id)
    rows = (await db.execute(stmt)).scalars().all()
    return paginate_sequence([_serialize_schedule(s) for s in rows], page, page_size)


@router.post("/{report_id}/schedule")
async def create_schedule(
    report_id: int,
    data: dict,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_admin),
):
    """Create (or upsert) a scheduled delivery for a report (admin only)."""
    report = (await db.execute(
        scope_current_tenant(db, select(ReportDefinition).where(ReportDefinition.id == report_id), current_user)
    )).scalar_one_or_none()
    if not report:
        raise HTTPException(status_code=404, detail="Report definition not found")

    cron = _parse_cron(data.get("cron_expression", ""))
    recipients = data.get("recipients", "")
    if not recipients or not recipients.strip():
        raise HTTPException(status_code=400, detail="recipients is required")

    fmt = (data.get("format") or "csv").lower()
    if fmt not in srs._NATIVE_FORMATS | {"excel"}:
        raise HTTPException(status_code=400, detail=f"Unsupported format: {fmt!r}")

    # Upsert: one schedule per report.
    stmt = scope_current_tenant(db, select(ScheduledReport).where(
        ScheduledReport.report_definition_id == report_id
    ), current_user).options(selectinload(ScheduledReport.report))
    existing = (await db.execute(stmt)).scalar_one_or_none()

    subject = data.get("subject_template", "{report_name} - {date}")
    body = data.get("body_template", "")
    if existing is not None:
        existing.cron_expression = cron
        existing.timezone = data.get("timezone", "UTC") or "UTC"
        existing.format = fmt
        existing.recipients = recipients
        existing.subject_template = subject
        existing.body_template = body
        existing.include_attachment = bool(data.get("include_attachment", True))
        existing.enabled = bool(data.get("enabled", True))
        existing.name = data.get("name", report.name)
        action = "updated"
    else:
        existing = ScheduledReport(
            tenant_id=current_tenant_id(current_user) or report.tenant_id,
            report=report,
            report_definition_id=report_id,
            name=data.get("name", report.name),
            cron_expression=cron,
            timezone=data.get("timezone", "UTC") or "UTC",
            format=fmt,
            recipients=recipients,
            subject_template=subject,
            body_template=body,
            include_attachment=bool(data.get("include_attachment", True)),
            enabled=bool(data.get("enabled", True)),
            created_by=current_user.id,
        )
        db.add(existing)
        action = "created"

    await db.commit()
    await db.refresh(existing)
    _register_job(existing)
    return {"message": f"Scheduled report {action}", "schedule": _serialize_schedule(existing)}


@router.put("/{report_id}/schedule")
async def update_schedule(
    report_id: int,
    data: dict,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_admin),
):
    """Update an existing schedule for a report (admin only)."""
    stmt = scope_current_tenant(db, select(ScheduledReport).where(
        ScheduledReport.report_definition_id == report_id
    ), current_user).options(selectinload(ScheduledReport.report))
    existing = (await db.execute(stmt)).scalar_one_or_none()
    if not existing:
        raise HTTPException(
            status_code=404, detail="Scheduled report not found for this report"
        )

    if "cron_expression" in data:
        existing.cron_expression = _parse_cron(data["cron_expression"])
    if "timezone" in data:
        existing.timezone = data["timezone"] or "UTC"
    if "format" in data:
        fmt = (data["format"] or "csv").lower()
        if fmt not in srs._NATIVE_FORMATS | {"excel"}:
            raise HTTPException(status_code=400, detail=f"Unsupported format: {fmt!r}")
        existing.format = fmt
    if "recipients" in data:
        if not data["recipients"] or not str(data["recipients"]).strip():
            raise HTTPException(status_code=400, detail="recipients cannot be empty")
        existing.recipients = data["recipients"]
    if "subject_template" in data:
        existing.subject_template = data["subject_template"]
    if "body_template" in data:
        existing.body_template = data["body_template"]
    if "include_attachment" in data:
        existing.include_attachment = bool(data["include_attachment"])
    if "enabled" in data:
        existing.enabled = bool(data["enabled"])
    if "name" in data:
        existing.name = data["name"]

    await db.commit()
    await db.refresh(existing)
    _register_job(existing)
    return {"message": "Scheduled report updated", "schedule": _serialize_schedule(existing)}


@router.delete("/{report_id}/schedule")
async def delete_schedule(
    report_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_admin),
):
    """Delete the schedule for a report (admin only)."""
    stmt = scope_current_tenant(db, select(ScheduledReport).where(
        ScheduledReport.report_definition_id == report_id
    ), current_user).options(selectinload(ScheduledReport.report))
    existing = (await db.execute(stmt)).scalar_one_or_none()
    if not existing:
        raise HTTPException(status_code=404, detail="Scheduled report not found")

    _remove_job(existing.id)
    await db.delete(existing)
    await db.commit()
    return {"message": "Scheduled report deleted"}


@router.post("/{report_id}/run-now")
async def run_now(
    report_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_admin),
):
    """Run a schedule immediately as a test (admin only)."""
    stmt = scope_current_tenant(db, select(ScheduledReport).where(
        ScheduledReport.report_definition_id == report_id
    ), current_user).options(selectinload(ScheduledReport.report))
    existing = (await db.execute(stmt)).scalar_one_or_none()
    if not existing:
        raise HTTPException(status_code=404, detail="Scheduled report not found")

    run = await srs.run_scheduled_report(db, existing, triggered_by="manual")
    return {
        "message": "Scheduled report run now",
        "run": _serialize_run(run),
    }


@router.get("/{report_id}/history")
async def run_history(
    report_id: int,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_admin),
):
    """Execution history for a report's schedule (admin only)."""
    # When called directly (unit tests) rather than over HTTP, FastAPI does not
    # resolve the Query() defaults to their scalar values, so page/page_size are
    # Query objects here. Fall back to their declared defaults in that case.
    page = page.default if hasattr(page, "default") else page
    page_size = page_size.default if hasattr(page_size, "default") else page_size
    stmt = scope_current_tenant(db, select(ScheduledReport).where(
        ScheduledReport.report_definition_id == report_id
    ), current_user).options(selectinload(ScheduledReport.report))
    existing = (await db.execute(stmt)).scalar_one_or_none()
    if not existing:
        raise HTTPException(status_code=404, detail="Scheduled report not found")

    count_stmt = select(func.count()).select_from(
        select(ScheduledReportRun).where(
            ScheduledReportRun.scheduled_report_id == existing.id
        ).subquery()
    )
    total = (await db.execute(count_stmt)).scalar() or 0

    stmt = select(ScheduledReportRun).where(
        ScheduledReportRun.scheduled_report_id == existing.id
    ).order_by(ScheduledReportRun.started_at.desc())
    offset = (page - 1) * page_size
    stmt = stmt.offset(offset).limit(page_size)
    rows = (await db.execute(stmt)).scalars().all()

    return {
        "items": [_serialize_run(r) for r in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": (total + page_size - 1) // page_size if total else 0,
    }


# ---------------------------------------------------------------------------
# Scheduler integration
# ---------------------------------------------------------------------------

def _register_job(s: ScheduledReport):
    """(Re)register a scheduled-report cron job with the shared scheduler."""
    try:
        from app.core.config import tenant_in_scheduler_shard
        from app.services.scheduled_report_service import resolve_cron_trigger

        job_id = f"scheduled_report_{s.id}"
        if scheduler_service.scheduler.get_job(job_id):
            scheduler_service.scheduler.remove_job(job_id)
        if not s.enabled or not tenant_in_scheduler_shard(s.tenant_id):
            return
        trigger = resolve_cron_trigger(s.cron_expression, s.timezone)

        async def _run():
            async with get_db()() as db:
                stmt = select(ScheduledReport).where(
                    ScheduledReport.id == s.id
                )
                sched = (await db.execute(stmt)).scalar_one_or_none()
                if sched and sched.enabled:
                    await srs.run_scheduled_report(db, sched, triggered_by="schedule")

        scheduler_service.scheduler.add_job(
            _run,
            trigger=trigger,
            id=job_id,
            replace_existing=True,
            misfire_grace_time=3600,
        )
    except Exception as exc:  # noqa: BLE001 - a bad cron shouldn't break the request
        raise HTTPException(
            status_code=400, detail=f"Invalid cron expression: {exc}"
        )


def _remove_job(scheduled_report_id: int):
    job_id = f"scheduled_report_{scheduled_report_id}"
    try:
        if scheduler_service.scheduler.get_job(job_id):
            scheduler_service.scheduler.remove_job(job_id)
    except Exception:
        pass


async def register_all_schedules(db: AsyncSession):
    """Sync enabled scheduled reports for this scheduler shard.

    Called on startup and periodically by the scheduler DB sync job. Removes
    jobs that are disabled, deleted or belong to another shard and adds missing
    ones, so report schedule changes made through the API process are picked up.
    """
    from app.core.config import tenant_in_scheduler_shard

    stmt = select(ScheduledReport).where(ScheduledReport.enabled.is_(True))
    rows = (await db.execute(stmt)).scalars().all()
    wanted = {
        f"scheduled_report_{s.id}": s
        for s in rows
        if tenant_in_scheduler_shard(s.tenant_id)
    }
    try:
        for job in list(scheduler_service.scheduler.get_jobs()):
            if job.id.startswith("scheduled_report_") and job.id not in wanted:
                scheduler_service.scheduler.remove_job(job.id)
    except Exception:  # noqa: BLE001 - scheduler may not be running yet
        pass
    for s in wanted.values():
        try:
            _register_job(s)
        except Exception as exc:
            logger.error("Failed to register scheduled report %s: %s", s.id, exc)
