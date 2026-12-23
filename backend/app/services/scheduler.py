"""
Enhanced scheduler service with webhook and external trigger support
"""
import logging
from typing import Dict, Any, Optional, List
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from apscheduler.triggers.date import DateTrigger
from datetime import datetime, timedelta, timezone
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.models.schemas import Workflow, WorkflowRun, Schedule
from app.models.services import Service
from app.services.workflow_engine import WorkflowEngine
from app.schemas.workflow import WorkflowRunCreate

logger = logging.getLogger(__name__)


def _make_aware(dt: datetime) -> datetime:
    """Ensure a datetime is timezone-aware (UTC)."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


class SchedulerService:
    """Manage workflow scheduling and triggers"""
    
    def __init__(self):
        self.scheduler = AsyncIOScheduler()
        self.engine = WorkflowEngine()
        self._initialized = False
        self.db_session_factory = None
    
    async def initialize(self, db_session_factory):
        """Initialize scheduler with existing schedules.

        Idempotent across restarts and test runs. ``scheduler_service`` is a
        module-level singleton shared by the whole process, so when the app
        lifespan re-enters (e.g. each ``TestClient(app)`` in the suite starts
        and stops its own event loop) the previous APScheduler instance may
        still hold a reference to a now-closed loop. APScheduler's
        ``AsyncIOScheduler.start()`` captures ``asyncio.get_event_loop()`` only
        once (the ``_eventloop`` class attribute is never cleared by
        ``shutdown()``), so reusing the stale instance raises
        ``RuntimeError: Event loop is closed``. Recreate it here so ``start()``
        binds to the current running loop; jobs are reloaded from the DB below.
        """
        if self._initialized or self.scheduler.running:
            try:
                if self.scheduler.running:
                    self.scheduler.shutdown(wait=False)
            except Exception as exc:  # noqa: BLE001 - scheduler may hold a closed loop
                logger.warning(f"Discarding stale scheduler during re-initialize: {exc}")
            self.scheduler = AsyncIOScheduler()
            self._initialized = False

        self.db_session_factory = db_session_factory

        # Load existing schedules from database
        async with db_session_factory() as db:
            stmt = select(Schedule).where(Schedule.is_enabled == True)
            result = await db.execute(stmt)
            schedules = result.scalars().all()
            
            for schedule in schedules:
                await self._add_schedule_job(schedule)
        
        self._initialized = True
        self.scheduler.start()

        # SLA breach monitoring job (Phase 5) — runs every 15 minutes
        self.scheduler.add_job(
            self._check_sla_breaches,
            trigger=IntervalTrigger(minutes=15),
            id="sla_breach_monitor",
            replace_existing=True,
        )

        # Date target breach monitoring (INCIDENT_CHANGE_PLAN Phase 0) — runs every 5 minutes
        self.scheduler.add_job(
            self._check_date_target_breaches,
            trigger=IntervalTrigger(minutes=5),
            id="date_target_breach_monitor",
            replace_existing=True,
        )

        # T3.2: prune old workflow run history (runs + steps + tasks + related
        # logs/submissions) once a day, off-peak. Retention window is configurable
        # via settings.run_history_retention_days. misfire_grace_time/coalesce mean
        # a brief downtime does not drop the run or re-run a stale backlog.
        from app.core.config import settings  # noqa: F401 - imported for timezone

        self.scheduler.add_job(
            self._prune_run_history,
            trigger=CronTrigger(hour=2, minute=0, timezone=settings.scheduler_timezone),
            id="run_history_retention",
            replace_existing=True,
            misfire_grace_time=3600,
            coalesce=True,
        )
        logger.info(f"Scheduler initialized with {len(schedules)} schedules + SLA monitor + date target monitor + run-history retention")
    
    async def _add_schedule_job(self, schedule: Schedule):
        """Add a scheduled workflow run job"""
        
        async def run_workflow():
            """Async function to run the workflow"""
            async with self.db_session_factory() as db:
                try:
                    # Get workflow
                    stmt = select(Workflow).where(Workflow.id == schedule.workflow_id)
                    result = await db.execute(stmt)
                    workflow = result.scalar_one_or_none()
                    
                    if not workflow or not workflow.is_active:
                        logger.warning(f"Workflow {schedule.workflow_id} not found or inactive")
                        return
                    
                    # Trigger run
                    run_data = WorkflowRunCreate(triggered_by="schedule")
                    run = await self.engine.trigger_workflow(db, workflow.id, run_data)
                    
                    # Update schedule
                    schedule.last_run_at = datetime.utcnow()
                    await db.commit()
                    
                    logger.info(f"Scheduled workflow {workflow.id} run {run.id}")
                    
                except Exception as e:
                    logger.error(f"Scheduled run failed: {str(e)}")
        
        # Create trigger based on cron expression
        try:
            from app.core.config import settings

            parts = schedule.cron_expression.split()
            # I1 fix: accept both standard 5-field crons (minute hour day month
            # weekday) and 6-field crons that also specify seconds. Previously any
            # expression that was not exactly 5 fields was silently ignored, so the
            # job was never registered. CronTrigger validates each field and raises
            # on malformed expressions instead of firing at the wrong time.
            if len(parts) == 6:
                trigger = CronTrigger(
                    second=parts[0],
                    minute=parts[1],
                    hour=parts[2],
                    day=parts[3],
                    month=parts[4],
                    day_of_week=parts[5],
                    timezone=settings.scheduler_timezone,
                )
            elif len(parts) == 5:
                trigger = CronTrigger(
                    minute=parts[0],
                    hour=parts[1],
                    day=parts[2],
                    month=parts[3],
                    day_of_week=parts[4],
                    timezone=settings.scheduler_timezone,
                )
            else:
                raise ValueError(
                    f"Invalid cron expression '{schedule.cron_expression}': "
                    f"expected 5 or 6 fields, got {len(parts)}"
                )

            self.scheduler.add_job(
                run_workflow,
                trigger=trigger,
                id=f"schedule_{schedule.id}",
                replace_existing=True
            )

            # Recompute the next fire time from the resolved trigger so the stored
            # next_run_at reflects the actual schedule rather than a stale estimate.
            next_run = trigger.get_next_fire_time(None, datetime.utcnow())
            if next_run is not None:
                schedule.next_run_at = next_run
                # Persist it (findings #23): the previous code only set the attribute
                # in memory and never committed, so during initialize() the owning
                # session closed before the write landed and list_schedules returned a
                # stale/NULL "next run at". Fetch by id in a fresh session to avoid any
                # session-attachment conflicts with the caller's session.
                async with self.db_session_factory() as db:
                    stored = await db.get(Schedule, schedule.id)
                    if stored is not None:
                        stored.next_run_at = next_run
                        await db.commit()

            logger.info(f"Added schedule job for workflow {schedule.workflow_id}")

        except Exception as e:
            logger.error(f"Failed to add schedule job: {str(e)}")
    
    async def add_schedule(self, schedule: Schedule):
        """Add a new schedule"""
        await self._add_schedule_job(schedule)

    def remove_schedule(self, schedule_id: int):
        """Remove a schedule job"""
        job_id = f"schedule_{schedule_id}"
        if self.scheduler.get_job(job_id):
            self.scheduler.remove_job(job_id)
            logger.info(f"Removed schedule job {job_id}")
    
    async def update_schedule(self, schedule: Schedule):
        """Update an existing schedule"""
        self.remove_schedule(schedule.id)
        await self._add_schedule_job(schedule)
    
    async def trigger_webhook(self, workflow_id: int, payload: Dict[str, Any], auth_token: Optional[str] = None) -> WorkflowRun:
        """Trigger a workflow via webhook"""
        
        async with self.db_session_factory() as db:
            # Verify workflow exists and is active
            stmt = select(Workflow).where(Workflow.id == workflow_id)
            result = await db.execute(stmt)
            workflow = result.scalar_one_or_none()
            
            if not workflow:
                raise ValueError(f"Workflow {workflow_id} not found")
            
            if not workflow.is_active:
                raise ValueError(f"Workflow {workflow_id} is not active")
            
            # Create run with webhook data
            run_data = WorkflowRunCreate(
                input_data=payload,
                triggered_by="webhook"
            )
            run = await self.engine.trigger_workflow(db, workflow_id, run_data)
            
            logger.info(f"Webhook triggered workflow {workflow_id} run {run.id}")
            return run
    
    async def trigger_external_api(self, workflow_id: int, input_data: Dict[str, Any], 
                                    api_key: Optional[str] = None) -> WorkflowRun:
        """Trigger a workflow via external API"""
        
        async with self.db_session_factory() as db:
            # Verify workflow exists and is active
            stmt = select(Workflow).where(Workflow.id == workflow_id)
            result = await db.execute(stmt)
            workflow = result.scalar_one_or_none()
            
            if not workflow:
                raise ValueError(f"Workflow {workflow_id} not found")
            
            if not workflow.is_active:
                raise ValueError(f"Workflow {workflow_id} is not active")
            
            # Create run with external data
            run_data = WorkflowRunCreate(
                input_data=input_data,
                triggered_by="api"
            )
            run = await self.engine.trigger_workflow(db, workflow_id, run_data)
            
            logger.info(f"External API triggered workflow {workflow_id} run {run.id}")
            return run
    
    def get_active_schedules(self) -> List[Dict[str, Any]]:
        """Get all active schedules with their next run times"""
        schedules = []

        for job in self.scheduler.get_jobs():
            # Permanent monitor jobs (e.g. "sla_breach_monitor") have no numeric id,
            # so int(job.id.replace("schedule_", "")) raised ValueError and broke the
            # whole call (findings #22). Skip any job whose id is not a schedule_.
            if not job.id.startswith("schedule_"):
                continue
            try:
                schedule_id = int(job.id.replace("schedule_", ""))
            except ValueError:
                continue
            next_run = job.next_run_time

            schedules.append({
                "id": schedule_id,
                "next_run_at": next_run,
                "job_id": job.id
            })

        return schedules
    
    async def _check_sla_breaches(self):
        """Periodic job: check for SLA breaches and send notifications."""
        if not self.db_session_factory:
            return

        from app.services.email_service import notify_admin, run_email_in_executor

        async with self.db_session_factory() as db:
            try:
                # Find running/waiting/pending runs with SLA targets that haven't been evaluated yet
                stmt = select(WorkflowRun).where(
                    WorkflowRun.status.in_(["running", "waiting", "pending"]),
                    WorkflowRun.sla_response_target_hours.isnot(None),
                    WorkflowRun.sla_response_met.is_(None),
                )
                result = await db.execute(stmt)
                runs = result.scalars().all()

                now = datetime.now(timezone.utc)
                breached_ids = []

                for run in runs:
                    if not run.started_at:
                        continue

                    start = _make_aware(run.started_at)
                    elapsed_hours = (now - start).total_seconds() / 3600
                    target_hours = run.sla_response_target_hours

                    # I2 fix: breach only when strictly past the target (>100%).
                    # Using >= wrongly flagged a run that responded exactly at
                    # its deadline as breached.
                    if elapsed_hours > target_hours:
                        run.sla_response_met = False
                        breached_ids.append(run.id)

                        # Get service name for notification
                        svc_name = f"Run #{run.id}"
                        if run.service_id:
                            svc_stmt = select(Service.name).where(Service.id == run.service_id)
                            svc_result = await db.execute(svc_stmt)
                            svc_row = svc_result.scalar_one_or_none()
                            if svc_row:
                                svc_name = f"{svc_row} (Run #{run.id})"

                        sla_message = (
                            f"Workflow run #{run.id} has breached its response SLA.\n\n"
                            f"Workflow: {run.workflow_name}\n"
                            f"Priority: {run.priority}\n"
                            f"Target: {target_hours}h\n"
                            f"Elapsed: {elapsed_hours:.1f}h\n"
                            f"Status: {run.status}\n"
                            f"Started: {run.started_at.isoformat()}"
                        )
                        await run_email_in_executor(
                            notify_admin,
                            f"SLA Response Breach: {svc_name}",
                            sla_message,
                        )
                        # G4: also push the breach through configured external channels.
                        try:
                            from app.services.notification_service import notify_admins

                            await notify_admins(
                                type="sla_breach",
                                title=f"SLA Response Breach: {svc_name}",
                                message=sla_message,
                                context={"run_id": run.id},
                            )
                        except Exception:
                            logger.exception("Failed to dispatch sla_breach notification channel")

                    # Check if approaching breach (>=80% of target) — log warning only
                    elif elapsed_hours >= target_hours * 0.8:
                        logger.warning(
                            f"SLA Response approaching breach for run #{run.id}: "
                            f"{elapsed_hours:.1f}h / {target_hours}h target ({elapsed_hours/target_hours*100:.0f}%)"
                        )

                if breached_ids:
                    await db.commit()
                    logger.info(f"SLA monitor: marked {len(breached_ids)} run(s) as response breached")

            except Exception as e:
                logger.error(f"SLA breach check failed: {e}")

    async def _check_date_target_breaches(self):
        """Periodic job: check for date target breaches and send notifications."""
        if not self.db_session_factory:
            return

        from datetime import timezone as tz
        from app.models.date_targets import DateTarget
        from app.services.email_service import notify_admin, run_email_in_executor

        async with self.db_session_factory() as db:
            try:
                now = datetime.now(tz.utc)

                # Exclude date targets for paused tasks
                from app.models.schemas import Task
                stmt = (
                    select(DateTarget)
                    .join(Task, Task.id == DateTarget.task_id, isouter=True)
                    .where(
                        DateTarget.status == "pending",
                        DateTarget.target_datetime <= now,
                        (Task.pause_state.is_(None)) | (Task.pause_state == "in_process"),
                    )
                )
                result = await db.execute(stmt)
                breached = result.scalars().all()

                if not breached:
                    return

                for dt in breached:
                    dt.status = "breached"

                    run_id = dt.workflow_run_id
                    target_key = dt.target_key
                    target_str = dt.target_datetime.isoformat() if dt.target_datetime else "unknown"

                    date_target_message = (
                        f"Date target '{target_key}' for workflow run #{run_id} has been breached.\n\n"
                        f"Target datetime: {target_str}\n"
                        f"Current time: {now.isoformat()}\n"
                        f"Step ID: {dt.step_id}\n"
                        f"Task ID: {dt.task_id}"
                    )
                    await run_email_in_executor(
                        notify_admin,
                        f"Date Target Breach: {target_key} (Run #{run_id})",
                        date_target_message,
                    )
                    # G4: also push the breach through configured external channels.
                    try:
                        from app.services.notification_service import notify_admins

                        await notify_admins(
                            type="sla_breach",
                            title=f"Date Target Breach: {target_key} (Run #{run_id})",
                            message=date_target_message,
                            context={"run_id": run_id, "step_id": dt.step_id},
                        )
                    except Exception:
                        logger.exception("Failed to dispatch date-target notification channel")

                await db.commit()
                logger.info(f"Date target monitor: marked {len(breached)} target(s) as breached")

            except Exception as e:
                logger.error(f"Date target breach check failed: {e}")

    async def _prune_run_history(self):
        """T3.2 daily job: prune old workflow run history.

        Delegates to ``run_retention_service.prune_run_history`` with the operator
        configured window (``settings.run_history_retention_days``). Best-effort:
        any error is logged and swallowed so a broken prune never crashes the loop.
        """
        try:
            from app.core.config import settings
            from app.services.run_retention_service import prune_run_history

            retention_days = int(getattr(settings, "run_history_retention_days", 90))
            counts = await prune_run_history(retention_days)
            total = sum(counts.values())
            if total:
                logger.info(
                    "Run-history retention pruned %s row(s) older than %d day(s): %s",
                    total,
                    retention_days,
                    counts,
                )
            else:
                logger.debug("Run-history retention: nothing older than %d days", retention_days)
        except Exception as e:
            logger.error(f"Run-history retention job failed: {e}")

    def stop(self):
        """Stop the scheduler and email monitor"""
        self.stop_email_monitor()
        if self.scheduler.running:
            self.scheduler.shutdown()
            logger.info("Scheduler stopped")

    # ------------------------------------------------------------------
    # Email monitor integration
    # ------------------------------------------------------------------

    async def start_email_monitor(self):
        """Start the IMAP email polling job based on admin settings."""
        from app.services.email_monitor import email_monitor
        await email_monitor._load_settings()
        email_monitor.start_polling()

    def stop_email_monitor(self):
        """Stop the IMAP email polling job."""
        from app.services.email_monitor import email_monitor
        email_monitor.stop_polling()
        email_monitor.disconnect()

    def restart_email_monitor(self):
        """Restart polling with updated settings (called after admin changes settings)."""
        from app.services.email_monitor import email_monitor
        email_monitor.restart_polling()


# Global scheduler instance
scheduler_service = SchedulerService()
