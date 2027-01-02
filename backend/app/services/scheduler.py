"""
Enhanced scheduler service with webhook and external trigger support
"""
import logging
from datetime import UTC, datetime
from typing import Any

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from sqlalchemy import create_engine, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.pool import StaticPool

from app.core.config import scheduler_shard, tenant_in_scheduler_shard
from app.models.schemas import Schedule, Task, Workflow, WorkflowRun
from app.models.services import Service
from app.schemas.workflow import WorkflowRunCreate
from app.services.workflow_engine import WorkflowEngine

logger = logging.getLogger(__name__)

# How long (seconds) after a job's scheduled fire time it may still run before
# APScheduler treats it as "misfired" and skips it. A modest window means a brief
# downtime does not silently drop a run; coalesce=True (set on every job below)
# prevents a backlog of missed runs from piling up. For strict single-instance
# execution across N app instances, operators set this to 0 so a job already taken
# by another instance is skipped rather than re-run.
DEFAULT_MISFIRE_GRACE_TIME = 60


def _make_aware(dt: datetime) -> datetime:
    """Ensure a datetime is timezone-aware (UTC)."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt


async def _alert_schedule_failure(
    schedule_id: int,
    message: str,
    *,
    workflow_id: int | None = None,
    tenant_id: int | None = None,
) -> None:
    """Send in-app + external admin alerts for a failed scheduled job; never raises."""
    from app.core.database import async_session_factory
    from app.services import ops_alert_service

    try:
        async with async_session_factory() as adb:
            await ops_alert_service.alert_schedule_failed(
                adb,
                schedule_id=schedule_id,
                message=message,
                workflow_id=workflow_id,
                tenant_id=tenant_id,
            )
    except Exception:
        logger.exception("Could not send alert for failed schedule %s", schedule_id)


async def _run_scheduled_workflow(schedule_id: int):
    """Module-level job callable for a scheduled workflow run.

    Lives at module scope (not a closure) so APScheduler can determine a textual
    reference and serialize it into the persistent job store. Looks the schedule up
    by id and triggers its workflow using the global session factory.
    """
    from app.core.database import async_session_factory

    async with async_session_factory() as db:
        schedule = None
        try:
            stmt = select(Schedule).where(Schedule.id == schedule_id)
            schedule = (await db.execute(stmt)).scalar_one_or_none()
            if not schedule:
                logger.warning(f"Scheduled workflow run: schedule {schedule_id} not found")
                await _alert_schedule_failure(
                    schedule_id, f"Schedule {schedule_id} was not found"
                )
                return

            stmt = select(Workflow).where(Workflow.id == schedule.workflow_id)
            workflow = (await db.execute(stmt)).scalar_one_or_none()
            if not workflow or not workflow.is_active:
                logger.warning(f"Workflow {schedule.workflow_id} not found or inactive")
                await _alert_schedule_failure(
                    schedule_id,
                    f"Workflow {schedule.workflow_id} was not found or is inactive",
                    workflow_id=schedule.workflow_id,
                    tenant_id=schedule.tenant_id,
                )
                return

            run_data = WorkflowRunCreate(triggered_by="schedule")
            run = await WorkflowEngine().trigger_workflow(db, workflow.id, run_data)

            schedule.last_run_at = datetime.now(UTC).replace(tzinfo=None)
            await db.commit()

            logger.info(f"Scheduled workflow {workflow.id} run {run.id}")
        except Exception as e:  # noqa: BLE001
            logger.error(f"Scheduled run failed: {e!s}")
            await _alert_schedule_failure(
                schedule_id,
                f"Scheduled run failed: {e}",
                workflow_id=getattr(schedule, "workflow_id", None),
                tenant_id=getattr(schedule, "tenant_id", None),
            )


class SchedulerService:
    """Manage workflow scheduling and triggers"""

    def __init__(self):
        self.scheduler = self._build_scheduler()
        self.engine = WorkflowEngine()
        self._initialized = False
        self.db_session_factory = None

    def _build_scheduler(self, job_store_url=None):
        """Create the AsyncIOScheduler backed by a persistent SQLAlchemyJobStore.

        A persistent (DB-backed) job store — rather than APScheduler's default
        in-memory store — is what makes scheduling safe under horizontal scaling:
        every app instance shares one job store so each schedule is registered once
        and only one instance runs it, and jobs survive a process restart instead of
        being lost. The URL defaults to a file-based SQLite DB (dependency-free);
        point ``settings.scheduler_job_store_url`` at PostgreSQL/MySQL for multi-host.
        """
        from app.core.config import settings

        url = job_store_url or getattr(settings, "scheduler_job_store_url", None)
        if not url:
            url = "sqlite:///:memory:"

        kwargs = {}
        if url in ("sqlite://", "sqlite:///:memory:"):
            # In-memory SQLite gives each connection its own DB by default; StaticPool
            # pins a single shared connection so the store is consistent for the
            # scheduler's lifetime (this is what tests use for per-test isolation).
            kwargs["poolclass"] = StaticPool
        elif url.startswith("sqlite:///"):
            # File-based SQLite: make sure the parent directory exists.
            import os

            db_path = url[len("sqlite:///"):]
            parent = os.path.dirname(db_path)
            if parent and not os.path.exists(parent):
                os.makedirs(parent, exist_ok=True)

        engine = create_engine(url, **kwargs)
        from apscheduler.jobstores.sqlalchemy import SQLAlchemyJobStore

        store_kwargs = {}
        shard_index, shard_count = scheduler_shard()
        if shard_count > 1:
            # Each shard gets its own job-store table so one shard's scheduler
            # never loads or runs another shard's persisted jobs.
            store_kwargs["tablename"] = f"apscheduler_jobs_shard_{shard_index}"

        return AsyncIOScheduler(
            jobstores={"default": SQLAlchemyJobStore(engine=engine, **store_kwargs)},
            default_job_store="default",
        )

    def __getstate__(self):
        """Make SchedulerService picklable so its bound-method jobs can live in a
        persistent job store. APScheduler serializes a bound job as
        ``(func_ref, args=(self,))``, so the whole service is pickled. Drop the three
        transient handles — the APScheduler instance (live event loop + threads), the
        WorkflowEngine, and the async ``db_session_factory`` (whose SQLAlchemy engine
        wraps a non-picklable local ``connect`` closure) — and rebuild them on load
        via ``__setstate__``. The monitor callables only need ``db_session_factory``,
        which is restored from the module-level session maker so a reloaded job runs
        against the same database after a real process restart."""
        state = self.__dict__.copy()
        for key in ("scheduler", "engine", "db_session_factory"):
            state.pop(key, None)
        return state

    def __setstate__(self, state):
        self.__dict__.update(state)
        self.scheduler = self._build_scheduler()
        try:
            from app.core.database import async_session_factory

            self.db_session_factory = async_session_factory
        except Exception:  # noqa: BLE001 - best effort; monitor guards on None
            self.db_session_factory = None
        self.engine = WorkflowEngine()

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
            self.scheduler = self._build_scheduler()
            self._initialized = False

        self.db_session_factory = db_session_factory

        shard_index, shard_count = scheduler_shard()

        # Load existing schedules from database that belong to this shard.
        async with db_session_factory() as db:
            stmt = select(Schedule).where(Schedule.is_enabled.is_(True))
            result = await db.execute(stmt)
            all_schedules = result.scalars().all()
            schedules = [
                s for s in all_schedules
                if tenant_in_scheduler_shard(s.tenant_id)
            ]

            for schedule in schedules:
                await self._add_schedule_job(schedule)

        self._initialized = True
        self.scheduler.start()

        # Keep schedules and scheduled reports in sync with the database. This
        # lets sharded scheduler processes pick up changes made through the API
        # process, and lets one API/worker process create a schedule without
        # owning the scheduler. Remove jobs that no longer belong to this shard.
        self._remove_stale_schedule_jobs({f"schedule_{s.id}" for s in schedules})
        self.scheduler.add_job(
            self._sync_schedules_from_db,
            trigger=IntervalTrigger(seconds=60),
            id="scheduler_db_sync",
            replace_existing=True,
            misfire_grace_time=DEFAULT_MISFIRE_GRACE_TIME,
            coalesce=True,
        )

        if shard_index == 0:
            # SLA breach monitoring job (Phase 5) — runs every 15 minutes
            self.scheduler.add_job(
                self._check_sla_breaches,
                trigger=IntervalTrigger(minutes=15),
                id="sla_breach_monitor",
                replace_existing=True,
                misfire_grace_time=DEFAULT_MISFIRE_GRACE_TIME,
                coalesce=True,
            )

            # Date target breach monitoring (INCIDENT_CHANGE_PLAN Phase 0) — runs every 5 minutes
            self.scheduler.add_job(
                self._check_date_target_breaches,
                trigger=IntervalTrigger(minutes=5),
                id="date_target_breach_monitor",
                replace_existing=True,
                misfire_grace_time=DEFAULT_MISFIRE_GRACE_TIME,
                coalesce=True,
            )

            # Date target due-soon reminders — runs every 15 minutes
            self.scheduler.add_job(
                self._check_due_soon_date_targets,
                trigger=IntervalTrigger(minutes=15),
                id="date_target_due_soon_monitor",
                replace_existing=True,
                misfire_grace_time=DEFAULT_MISFIRE_GRACE_TIME,
                coalesce=True,
            )

            # T3.2: prune old workflow run history (runs + steps + tasks + related
            # logs/submissions) once a day, off-peak. Retention window is configurable
            # via settings.run_history_retention_days. misfire_grace_time/coalesce mean
            # a brief downtime does not drop the run or re-run a stale backlog.
            from app.core.config import settings

            self.scheduler.add_job(
                self._prune_run_history,
                trigger=CronTrigger(hour=2, minute=0, timezone=settings.scheduler_timezone),
                id="run_history_retention",
                replace_existing=True,
                misfire_grace_time=3600,
                coalesce=True,
            )
        logger.info(
            "Scheduler initialized (shard %d/%d) with %d schedules + DB sync%s",
            shard_index + 1,
            shard_count,
            len(schedules),
            " + SLA monitor + date target monitors + run-history retention"
            if shard_index == 0 else "",
        )

    def _remove_stale_schedule_jobs(self, wanted_ids: set[str]) -> None:
        """Remove workflow-schedule jobs that are no longer enabled or not ours."""
        for job in self.scheduler.get_jobs():
            if job.id.startswith("schedule_") and job.id not in wanted_ids:
                try:
                    self.scheduler.remove_job(job.id)
                except Exception:  # noqa: BLE001 - best effort cleanup
                    logger.exception("Failed to remove stale schedule job %s", job.id)

    async def _sync_schedules_from_db(self) -> None:
        """Reload enabled workflow schedules and scheduled reports for this shard."""
        if not self.db_session_factory:
            return
        try:
            async with self.db_session_factory() as db:
                stmt = select(Schedule).where(Schedule.is_enabled.is_(True))
                rows = (await db.execute(stmt)).scalars().all()
                wanted = {
                    s: f"schedule_{s.id}"
                    for s in rows
                    if tenant_in_scheduler_shard(s.tenant_id)
                }
                wanted_ids = set(wanted.values())
                self._remove_stale_schedule_jobs(wanted_ids)
                for schedule, job_id in wanted.items():
                    if self.scheduler.get_job(job_id) is None:
                        await self._add_schedule_job(schedule, persist_next_run=False)
                # Scheduled reports share the same APScheduler instance.
                try:
                    from app.api.scheduled_reports import register_all_schedules

                    await register_all_schedules(db)
                except Exception:  # noqa: BLE001 - import/registration should not stop schedules
                    logger.exception("Failed to sync scheduled reports")
        except Exception as e:  # noqa: BLE001
            logger.error("Scheduler DB sync failed: %s", e)

    async def _add_schedule_job(self, schedule: Schedule, *, persist_next_run: bool = True):
        """Add a scheduled workflow run job.

        The job callable is the module-level ``_run_scheduled_workflow`` (keyed by
        ``schedule.id``) rather than a closure here, so APScheduler can serialize it
        into the persistent job store.
        """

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
                _run_scheduled_workflow,
                trigger=trigger,
                id=f"schedule_{schedule.id}",
                replace_existing=True,
                args=(schedule.id,),
                misfire_grace_time=DEFAULT_MISFIRE_GRACE_TIME,
                coalesce=True,
            )

            # Recompute the next fire time from the resolved trigger so the stored
            # next_run_at reflects the actual schedule rather than a stale estimate.
            next_run = trigger.get_next_fire_time(None, datetime.now(UTC).replace(tzinfo=None))
            if next_run is not None:
                schedule.next_run_at = next_run
                # Persist it (findings #23): the previous code only set the attribute
                # in memory and never committed, so during initialize() the owning
                # session closed before the write landed and list_schedules returned a
                # stale/NULL "next run at". Fetch by id in a fresh session to avoid any
                # session-attachment conflicts with the caller's session.
                if persist_next_run:
                    async with self.db_session_factory() as db:
                        stored = await db.get(Schedule, schedule.id)
                        if stored is not None:
                            stored.next_run_at = next_run
                            await db.commit()

            logger.info(f"Added schedule job for workflow {schedule.workflow_id}")

        except Exception as e:  # noqa: BLE001
            logger.error(f"Failed to add schedule job: {e!s}")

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

    async def trigger_webhook(self, workflow_id: int, payload: dict[str, Any], auth_token: str | None = None) -> WorkflowRun:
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

    async def trigger_external_api(self, workflow_id: int, input_data: dict[str, Any],
                                    api_key: str | None = None) -> WorkflowRun:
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

    def get_active_schedules(self) -> list[dict[str, Any]]:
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

                now = datetime.now(UTC)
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

                # T3.7: auto-escalate tasks whose OLA pickup/closure target is breached.
                try:
                    await self._check_task_escalations(db, now)
                except Exception:
                    logger.exception("Task escalation check failed")

                # Feature gap: apply admin-configured task escalation rules
                # (reminder before deadline, auto-reassign, manager escalation,
                # auto-approve/deny on expiry).
                try:
                    from app.services.task_escalation_service import (
                        process_escalation_rules,
                    )

                    await process_escalation_rules(db, now)
                except Exception:
                    logger.exception("Task escalation rule check failed")

            except Exception as e:  # noqa: BLE001
                logger.error(f"SLA breach check failed: {e}")

    async def _check_task_escalations(self, db: AsyncSession, now: datetime) -> int:
        """T3.7: escalate active tasks past their OLA target (no notification spam).

        Each task escalates once when it first breaches pickup or closure OLA:
        escalation_level becomes 1, escalated_at is stamped, the breach reason is
        recorded in custom_data, and the assignee + admins get an in-app
        notification. If custom_data names ``escalation_user_id`` or
        ``escalation_group_id``, the task is reassigned to them (auto-escalation).
        Returns the number of tasks escalated.
        """
        from app.models.auth import Group, User

        stmt = select(Task).where(
            Task.is_active.is_(True),
            Task.status.in_(["open", "review", "owned"]),
            (Task.ola_pickup_target_hours.isnot(None)) | (Task.ola_closure_target_hours.isnot(None)),
        )
        result = await db.execute(stmt)
        tasks = result.scalars().all()
        escalated = 0

        for task in tasks:
            if (task.escalation_level or 0) >= 1:
                continue
            reasons = []
            created = _make_aware(task.created_at) if task.created_at else None
            elapsed_hours = (now - created).total_seconds() / 3600 if created else None

            if (task.ola_pickup_target_hours is not None and task.ola_pickup_met is None
                    and elapsed_hours is not None and elapsed_hours > task.ola_pickup_target_hours):
                task.ola_pickup_met = False
                reasons.append(f"pickup OLA breached ({elapsed_hours:.1f}h > {task.ola_pickup_target_hours}h)")
            if (task.ola_closure_target_hours is not None and task.ola_closure_met is None
                    and elapsed_hours is not None and elapsed_hours > task.ola_closure_target_hours):
                task.ola_closure_met = False
                reasons.append(f"closure OLA breached ({elapsed_hours:.1f}h > {task.ola_closure_target_hours}h)")
            if not reasons:
                continue

            custom = dict(task.custom_data or {})
            # Optional auto-escalation targets configured on the task.
            esc_user_id = custom.get("escalation_user_id")
            if isinstance(esc_user_id, int):
                esc_user = await db.get(User, esc_user_id)
                if esc_user and esc_user.is_active:
                    task.assigned_to_user_id = esc_user_id
                    task.delegated_to_user_id = esc_user_id
            esc_group_id = custom.get("escalation_group_id")
            if isinstance(esc_group_id, int):
                esc_group = await db.get(Group, esc_group_id)
                if esc_group:
                    task.assigned_group_id = esc_group_id

            task.escalation_level = (task.escalation_level or 0) + 1
            task.escalated_at = now
            task.updated_at = now
            esc_log = list(custom.get("escalations") or [])
            esc_log.append({
                "level": task.escalation_level,
                "at": now.isoformat(),
                "reasons": reasons,
            })
            custom["escalations"] = esc_log[-20:]
            task.custom_data = custom
            escalated += 1

            title = f"Task escalated: {task.title}"
            message = "Auto-escalated: " + "; ".join(reasons)
            recipients = set()
            if task.assigned_to_user_id:
                recipients.add(task.assigned_to_user_id)
            admin_rows = (await db.execute(
                select(User.id).where(User.role == "admin", User.is_active.is_(True))
            )).scalars().all()
            recipients.update(admin_rows)
            for uid in recipients:
                try:
                    from app.services.notification_service import notify_user_id

                    await notify_user_id(
                        db, uid, "task_escalated", title, message,
                        related_entity_type="task", related_entity_id=task.id,
                        tenant_id=task.tenant_id,
                    )
                except Exception:
                    logger.exception(f"Failed to notify user {uid} about escalated task {task.id}")

        if escalated:
            await db.commit()
            logger.info(f"Task escalation monitor: escalated {escalated} task(s)")
        return escalated

    async def _check_date_target_breaches(self):
        """Periodic job: check for date target breaches and send notifications."""
        if not self.db_session_factory:
            return


        from app.models.date_targets import DateTarget
        from app.services.email_service import notify_admin, run_email_in_executor

        async with self.db_session_factory() as db:
            try:
                now = datetime.now(UTC)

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

            except Exception as e:  # noqa: BLE001
                logger.error(f"Date target breach check failed: {e}")

    async def _check_due_soon_date_targets(self):
        """Periodic job: create in-app reminders for pending targets due soon."""
        if not self.db_session_factory:
            return
        try:
            from app.services.date_target_service import check_due_soon_date_targets

            async with self.db_session_factory() as db:
                notified = await check_due_soon_date_targets(db, horizon_hours=24)
            if notified:
                logger.info(
                    "Date target due-soon monitor: notified %s target(s)", notified
                )
        except Exception as e:  # noqa: BLE001
            logger.error(f"Date target due-soon check failed: {e}")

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
        except Exception as e:  # noqa: BLE001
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
