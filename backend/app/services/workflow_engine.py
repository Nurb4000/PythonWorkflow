"""
Core workflow engine for executing workflows and steps
"""
import asyncio
import json
import logging
import os
import socket
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Set

from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.database import async_session_factory
from app.core.database import engine as db_engine
from app.models.auth import User
from app.models.schemas import StepInstance, Task, Workflow, WorkflowRun, WorkflowStep
from app.schemas.workflow import WorkflowCreate, WorkflowRunCreate, WorkflowUpdate
from app.services.email_service import notify_admin, run_email_in_executor
from app.services.interpolation import (
    ReferenceContext,
    context_has_templates,
    interpolate,
)
from app.services.retry_backoff import RetryPolicy, extract_retry_after
from app.services.tenant_scoping import resolve_creation_tenant_id
from app.services.tracing import (
    annotate_run_span,
    run_span,
    set_run_span_status,
    step_span,
)
from app.services.workflow_version_service import snapshot_workflow

logger = logging.getLogger(__name__)

# Safety cap for bounded graph loop re-entry passes. A malformed workflow
# cannot loop the scheduler forever.
MAX_BOUNDED_LOOP_PASSES = 25


class PayloadTooLargeError(ValueError):
    """Raised when a step output or the run context exceeds its configured cap."""


def _payload_size_bytes(value: Any) -> int:
    """Return the UTF-8 JSON size of *value* in bytes (best-effort, never raises)."""
    try:
        encoded = json.dumps(value, default=str, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        encoded = str(value)
    return len(encoded.encode("utf-8", errors="replace"))


def _check_payload_size(value: Any, limit: int, label: str) -> None:
    """Raise PayloadTooLargeError when *value* is larger than *limit* bytes."""
    if not limit or limit <= 0:
        return
    size = _payload_size_bytes(value)
    if size > limit:
        raise PayloadTooLargeError(
            f"{label} is {size} bytes, which exceeds the configured limit of {limit} bytes"
        )


@dataclass(frozen=True)
class StepOutcome:
    """Internal result of one step execution (M6).

    ``bool(outcome)`` keeps the old "should execution continue?" contract:
    completed and handled failures continue; a pause or unhandled failure stops
    the current path. ``handled`` failures are stopped by the caller too, but
    they route to an on-failure handler instead of failing the run.
    """

    status: str  # completed | paused | failed | handled
    handled: bool = False
    failure_target: Optional[int] = None
    error: Optional[str] = None

    def __bool__(self) -> bool:
        return self.status in ("completed", "handled")


class _RunCtx:
    """In-memory coordination state shared across concurrent DAG branch tasks.

    With true parallel execution each branch runs on its *own* ``AsyncSession``, so the
    ORM ``WorkflowRun`` object can no longer be shared (each session has its own identity
    map and updates in one session are not visible in another without a refresh). This
    lightweight stand-in holds exactly the attributes the step-execution helpers read and
    write:

    * ``input_data`` — the accumulated run input. Merging a step's output here is what lets
      a converging (fan-in) step see every predecessor's outputs.
    * ``status`` / ``error_message`` / ``completed_at`` — run-level coordination for
      timeout, per-step failure, and human-task pause.

    It is safe to mutate from multiple coroutines because asyncio is single-threaded and
    every mutation below is a synchronous read-modify-write (no ``await`` in between), so
    two branches can never interleave a partial update. The live engine writes the final
    values back onto the ORM ``run`` before the caller's finalize step reads it.
    """

    __slots__ = (
        "id", "input_data", "status", "error_message", "max_retries",
        "timeout_seconds", "started_at", "completed_at", "priority",
        "tenant_id", "failure_hooks",
        "comp_log", "compensating", "compensations",
    )

    def __init__(self, run: WorkflowRun):
        self.id = run.id
        self.input_data = dict(run.input_data or {})
        self.status = run.status
        self.error_message = run.error_message
        self.max_retries = run.max_retries
        self.timeout_seconds = run.timeout_seconds
        self.started_at = run.started_at
        self.completed_at = run.completed_at
        self.priority = getattr(run, "priority", None)
        self.tenant_id = run.tenant_id
        self.failure_hooks = list(getattr(run, "failure_hooks", None) or [])
        # G6 compensation (SAGA) coordination state, shared across concurrent branch
        # tasks. comp_log collects completed steps so their side effects can be undone
        # in reverse order on failure; compensating guards against double-compensation;
        # compensations holds the audit trail once compensation has run.
        self.comp_log: List[Dict[str, Any]] = []
        self.compensating = False
        self.compensations: Optional[List[Dict[str, Any]]] = None


class WorkflowEngine:
    """Main workflow execution engine"""

    # =====================================================================
    # Run ownership: background task references, per-run advisory lock and
    # crash recovery (engine findings 1 + 2).
    # =====================================================================
    _RUN_LOCK_NAMESPACE = 0x5057  # "PW": keeps our advisory locks apart

    def __init__(self):
        self.step_executors = {}
        # Strong references to in-flight run tasks so the event loop cannot
        # garbage-collect them mid-run (findings 1/2: unretained create_task).
        self._background_tasks: Set[asyncio.Task] = set()
        # Latest in-flight task per run id, so a replay can wait for the old
        # worker to finish finalizing and release its advisory lock.
        self._run_tasks: Dict[int, asyncio.Task] = {}
        # Identity written to workflow_runs.claimed_by by the queue worker and
        # used to refresh heartbeat_at while a run executes.
        self.worker_id = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
        self._register_default_executors()

    @classmethod
    def _run_lock_key(cls, run_id: int) -> int:
        """Postgres advisory lock key for one workflow run."""
        return (cls._RUN_LOCK_NAMESPACE << 48) | int(run_id)

    def _spawn_run(self, run_id: int) -> asyncio.Task | None:
        """Start ``_execute_workflow`` in the background and retain the task.

        In a split deployment (``PROCESS_ROLE=api``) the API process must not
        execute workflow runs itself: the durable queue worker processes claim
        pending runs. Spawning here used to run whole workflows inside the API
        process, compete with workers for the run lock and exhaust the API DB
        pool under concurrent triggers (found in the load test).
        """
        from app.core.config import role_runs_workflows

        if not role_runs_workflows(settings.process_role):
            logger.info(
                "Run %s left pending for worker processes (PROCESS_ROLE=%s)",
                run_id,
                settings.process_role,
            )
            return None
        task = asyncio.create_task(self._execute_workflow(run_id))
        self._background_tasks.add(task)
        self._run_tasks[int(run_id)] = task
        task.add_done_callback(lambda t, rid=run_id: self._on_run_task_done(t, rid))
        return task

    def _on_run_task_done(self, task: asyncio.Task, run_id: int | None = None) -> None:
        self._background_tasks.discard(task)
        if run_id is not None and self._run_tasks.get(int(run_id)) is task:
            self._run_tasks.pop(int(run_id), None)
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            logger.error("Background workflow run task failed: %s", exc)

    async def _wait_for_active_run_task(self, run_id: int, timeout: float = 5.0) -> None:
        """Wait for an in-process task for this run to finish before replay.

        A failed run's background task can commit ``failed`` and still hold its
        advisory lock while it finalizes compensation, notifications and the
        remaining step rows. Replaying during that window spawns a task that
        cannot take the lock and is skipped; the run then stays pending.
        """
        task = self._run_tasks.get(int(run_id))
        if task is None or task.done():
            return
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=timeout)
        except asyncio.TimeoutError:
            raise ValueError("Run is still stopping; try the replay again shortly") from None
        except Exception:
            pass

    async def _acquire_run_lock(self, run_id: int):
        """Try to take this process's ownership lock for a run.

        Returns the held connection on success, ``True`` when the database has
        no advisory locks (non-Postgres, single process), or ``None`` when
        another worker already owns the run.
        """
        dialect = db_engine.sync_engine.dialect.name
        if dialect != "postgresql":
            return True
        conn = await db_engine.connect()
        try:
            # AUTOCOMMIT keeps the lock connection out of a long transaction
            # for the whole run; session-level advisory locks survive commits.
            await conn.execution_options(isolation_level="AUTOCOMMIT")
            got = (
                await conn.execute(
                    text("SELECT pg_try_advisory_lock(:k)"),
                    {"k": self._run_lock_key(run_id)},
                )
            ).scalar()
            if got:
                return conn
        except Exception:
            await conn.close()
            raise
        await conn.close()
        return None

    async def _release_run_lock(self, lock_conn, run_id: int) -> None:
        if lock_conn is None or lock_conn is True:
            return
        try:
            await lock_conn.execute(
                text("SELECT pg_advisory_unlock(:k)"),
                {"k": self._run_lock_key(run_id)},
            )
            await lock_conn.close()
        except Exception:
            # Closing is not enough if the pooled connection survives with the
            # session lock still set; invalidate it to destroy the connection.
            try:
                await lock_conn.invalidate()
            except Exception:
                pass

    async def recover_orphaned_runs(self, pending_grace_seconds: int = 60) -> int:
        """Mark runs left behind by a crashed or restarted worker as failed.

        A run row in ``running`` is orphaned when no live process holds its
        advisory lock (the lock dies with the owning connection, so a restart
        frees it). ``pending`` rows are only swept after a grace period so a run
        that another worker just created is not touched. Each recovered run gets
        a failure message and at least one failed step instance, so the normal
        failure replay path works. Returns the number of runs recovered.
        """
        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(seconds=max(0, pending_grace_seconds))
        msg = "Run was interrupted by a server restart or crash"
        recovered = 0
        async with async_session_factory() as db:
            rows = (
                await db.execute(
                    select(
                        WorkflowRun.id,
                        WorkflowRun.status,
                        WorkflowRun.created_at,
                        WorkflowRun.available_at,
                    )
                    .where(WorkflowRun.status.in_(("running", "pending")))
                )
            ).all()
            candidates = []
            for run_id, status, created_at, available_at in rows:
                if status == "pending":
                    if available_at is not None:
                        available = available_at
                        if available.tzinfo is None:
                            available = available.replace(tzinfo=timezone.utc)
                        if available > now:
                            continue
                    if created_at is not None:
                        created = created_at
                        if created.tzinfo is None:
                            created = created.replace(tzinfo=timezone.utc)
                        if created > cutoff:
                            continue
                    else:
                        continue
                candidates.append(run_id)

            for run_id in candidates:
                lock_conn = await self._acquire_run_lock(run_id)
                if lock_conn is None:
                    # A live worker owns this run; leave it alone.
                    continue
                try:
                    if await self._mark_run_failed(db, run_id, msg, now):
                        recovered += 1
                except Exception:
                    await db.rollback()
                    raise
                finally:
                    await self._release_run_lock(lock_conn, run_id)
        return recovered

    async def _mark_run_failed(self, db, run_id: int, msg: str, now: datetime) -> bool:
        """Mark a running/pending run and its active step failed.

        Shared by the startup orphan sweep and graceful shutdown drain. When no
        step instance was running (crash between steps), the first pending step
        is marked failed so replay_failed_run has a failed step to start from.
        Returns True when the run row was updated.
        """
        upd = await db.execute(
            update(WorkflowRun)
            .where(
                WorkflowRun.id == run_id,
                WorkflowRun.status.in_(("running", "pending")),
            )
            .values(
                status="failed",
                error_message=msg,
                completed_at=now,
            )
        )
        if upd.rowcount != 1:
            await db.rollback()
            return False
        step_upd = await db.execute(
            update(StepInstance)
            .where(
                StepInstance.workflow_run_id == run_id,
                StepInstance.status == "running",
            )
            .values(
                status="failed",
                error_message=msg,
                last_error=msg,
                completed_at=now,
            )
        )
        if step_upd.rowcount == 0:
            first_pending = (
                await db.execute(
                    select(StepInstance.id)
                    .where(
                        StepInstance.workflow_run_id == run_id,
                        StepInstance.status == "pending",
                    )
                    .order_by(StepInstance.position)
                    .limit(1)
                )
            ).scalar_one_or_none()
            if first_pending is not None:
                await db.execute(
                    update(StepInstance)
                    .where(StepInstance.id == first_pending)
                    .values(
                        status="failed",
                        error_message=msg,
                        last_error=msg,
                        completed_at=now,
                    )
                )
        await db.commit()
        try:
            from app.services.notification_service import notify_run_failed

            await notify_run_failed(db, run_id, message=msg)
            await db.commit()
        except Exception:
            await db.rollback()
            logger.exception(
                "Failed to create in-app notification for recovered run %s", run_id
            )
        return True

    async def _heartbeat_loop(self, run_id: int) -> None:
        """Refresh workflow_runs.heartbeat_at while this worker runs a run."""
        interval = max(0.05, float(getattr(settings, "run_worker_heartbeat_seconds", 15.0)))
        while True:
            try:
                async with async_session_factory() as hb:
                    await hb.execute(
                        update(WorkflowRun)
                        .where(
                            WorkflowRun.id == run_id,
                            WorkflowRun.status == "running",
                        )
                        .values(
                            heartbeat_at=datetime.now(timezone.utc),
                            claimed_by=func.coalesce(WorkflowRun.claimed_by, self.worker_id),
                        )
                    )
                    await hb.commit()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Heartbeat update failed for workflow run %s", run_id)
            await asyncio.sleep(interval)

    async def _mark_run_interrupted(self, run_id: int, msg: str) -> None:
        """Best-effort failed marking for a run cancelled by shutdown."""
        try:
            async with async_session_factory() as db:
                await self._mark_run_failed(db, run_id, msg, datetime.now(timezone.utc))
        except Exception:
            logger.exception("Could not mark interrupted workflow run %s as failed", run_id)

    async def drain_running_runs(self, timeout: float = 30.0) -> Dict[str, int]:
        """Wait for background runs during shutdown, then cancel leftovers.

        Returns counts of tasks waited for and tasks cancelled after timeout.
        A cancelled run is marked failed with a shutdown message by
        :meth:`_execute_workflow`, so it can be replayed after restart.
        """
        tasks = [t for t in list(self._background_tasks) if not t.done()]
        if not tasks:
            return {"waited": 0, "cancelled": 0}
        done, pending = await asyncio.wait(tasks, timeout=max(0.0, float(timeout)))
        if pending:
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
        return {"waited": len(done), "cancelled": len(pending)}

    def _register_default_executors(self):
        """Register built-in step executors"""
        from app.services.step_executors import (
            AIConditionExecutor,
            APICallExecutor,
            CalculationExecutor,
            CmdbLookupExecutor,
            CmdbUpdateExecutor,
            ConditionExecutor,
            CustomCodeExecutor,
            DatabaseQueryExecutor,
            DelayExecutor,
            EmailExecutor,
            FormExecutor,
            JoinExecutor,
            LoopExecutor,
            ProgrammableDelayExecutor,
            ReadonlyFormExecutor,
            ReportExecutor,
            SubWorkflowExecutor,
            TransformExecutor,
            TryCatchExecutor,
            WebhookExecutor,
        )

        self.step_executors = {
            "api_call": APICallExecutor(),
            "database_query": DatabaseQueryExecutor(),
            "email": EmailExecutor(),
            "condition": ConditionExecutor(),
            "delay": DelayExecutor(),
            "form": FormExecutor(),
            "webhook": WebhookExecutor(),
            "custom_code": CustomCodeExecutor(),
            "calculation": CalculationExecutor(),  # P5.1
            "report": ReportExecutor(),  # P5.3
            "readonly_form": ReadonlyFormExecutor(),  # P5.3
            "ai_condition": AIConditionExecutor(),  # P5.2
            "programmable_delay": ProgrammableDelayExecutor(),  # P5.5
            "cmdb_lookup": CmdbLookupExecutor(),  # CMDB Phase 3
            "cmdb_update": CmdbUpdateExecutor(),  # CMDB Phase 3
            "sub_workflow": SubWorkflowExecutor(),  # B3: sync sub-workflow
            "loop": LoopExecutor(),  # M1: iterate a collection over an inner step
            "transform": TransformExecutor(),  # M2: data transform / map / merge node
            "try_catch": TryCatchExecutor(),  # M6: try/catch boundary over nested steps
            "join": JoinExecutor(),  # M9: collect/alias fan-in branch outputs
        }

    def validate_input_refs(self, steps: List[Dict[str, Any]], entry_form_schema: Optional[Dict] = None) -> List[str]:
        """B1: Validate $input.* references in steps against entry form schema.

        Returns list of warning/error messages. Empty list means valid.
        """
        import re
        warnings = []

        # Build set of valid input fields from entry form schema
        valid_fields = set()
        if entry_form_schema:
            properties = entry_form_schema.get("properties", {})
            for field_name in properties:
                valid_fields.add(field_name)

        # Extract all $input.* references from steps
        input_pattern = re.compile(r'\$input\.(\w+)')
        referenced_fields = set()

        for i, step in enumerate(steps):
            step_def = step.get("definition", {})
            step_json = str(step_def)

            # Find all $input.* references
            matches = input_pattern.findall(step_json)
            for field in matches:
                referenced_fields.add(field)

                # Check if field exists in entry form schema
                if entry_form_schema and field not in valid_fields:
                    warnings.append(
                        f"Step {i+1} ({step.get('title', step.get('step_type', '?'))}): "
                        f"$input.{field} references a field not in the entry form schema"
                    )

        # Warn about unreferenced form fields
        if entry_form_schema and valid_fields:
            unused = valid_fields - referenced_fields
            if unused:
                warnings.append(
                    f"Entry form has {len(unused)} field(s) not referenced by any step: "
                    f"{', '.join(sorted(unused)[:5])}{'...' if len(unused) > 5 else ''}"
                )

        return warnings

    async def create_workflow(self, db: AsyncSession, workflow_data: WorkflowCreate,
                              created_by: Optional[int] = None,
                              allowed_group_ids: Optional[List[int]] = None) -> Workflow:
        """Create a new workflow"""
        # A1: naming discipline — reject exact case-insensitive duplicates
        norm_name = workflow_data.name.strip()
        if not norm_name:
            raise ValueError("Workflow name cannot be empty")
        if len(norm_name) > 80:
            raise ValueError("Workflow name must be 80 characters or fewer")
        # N1: resolve the creating tenant first so the duplicate-name check is
        # scoped per tenant (two tenants may each have a workflow of the same name).
        user_stmt = select(User).where(User.id == created_by) \
            if created_by is not None else select(User)
        creator_result = await db.execute(user_stmt)
        tenant_id = await resolve_creation_tenant_id(db, creator_result.scalar_one_or_none())

        stmt = select(Workflow.id).where(
            func.lower(Workflow.name) == func.lower(norm_name),
            Workflow.is_active.is_(True),
            Workflow.tenant_id == tenant_id,
        )
        result = await db.execute(stmt)
        if result.scalar() is not None:
            raise ValueError(f"Workflow with name '{norm_name}' already exists (case-insensitive)")

        # B1: validate input refs
        entry_form_schema = None
        if workflow_data.entry_form_id:
            from app.models.forms import Form
            form_stmt = select(Form).where(Form.id == workflow_data.entry_form_id)
            form_result = await db.execute(form_stmt)
            form = form_result.scalar_one_or_none()
            if form:
                import json
                entry_form_schema = json.loads(form.schema_json) if isinstance(form.schema_json, str) else form.schema_json

        validation_warnings = self.validate_input_refs(workflow_data.steps or [], entry_form_schema)
        if validation_warnings:
            logger.warning(f"Workflow '{norm_name}' has input validation warnings: {validation_warnings}")

        # Multi-tenancy (§3.1): assign the creating user's tenant (or the seeded
        # default) so the NOT NULL tenant_id column enforced by the content migration
        # is satisfied and the workflow is scoped to that tenant on read.
        # Always run the query so we get a real Result object; when ``created_by``
        # is None we drop the WHERE clause. ``.scalar_one_or_none()`` then safely
        # yields ``None`` (no matching user). The old code stored ``None`` directly
        # for the no-creator case and then called ``.scalar_one_or_none()`` on that
        # ``None``, crashing every workflow created without an explicit creator
        # (e.g. all engine/graph tests).
        workflow = Workflow(
            name=norm_name,
            description=workflow_data.description,
            version=1,
            config=workflow_data.config or {},
            portal_icon=workflow_data.portal_icon,
            portal_order=workflow_data.portal_order,
            portal_visible=workflow_data.portal_visible,
            entry_form_id=workflow_data.entry_form_id,
            created_by=created_by,
            owner_user_id=workflow_data.owner_user_id or created_by,
            tags=workflow_data.tags or [],
            tenant_id=tenant_id
        )
        db.add(workflow)
        await db.flush()

        # Store input-validation warnings in config for UI display (non-blocking).
        # Assigned after `workflow` is constructed — previously referenced before
        # assignment, raising NameError whenever a workflow had validation warnings.
        if validation_warnings:
            workflow.config = workflow.config or {}
            workflow.config["input_validation_warnings"] = validation_warnings

        # Assign permitted groups (direct association-table insert avoids async lazy-load)
        if allowed_group_ids:
            from sqlalchemy import insert

            from app.models.auth import Group, workflow_permissions
            stmt = select(Group).where(Group.id.in_(allowed_group_ids))
            result = await db.execute(stmt)
            groups = result.scalars().all()
            await db.execute(
                insert(workflow_permissions),
                [{"workflow_id": workflow.id, "group_id": g.id} for g in groups]
            )

        # Create steps
        for i, step_data in enumerate(workflow_data.steps):
            step = WorkflowStep(
                workflow_id=workflow.id,
                step_type=step_data["step_type"],
                definition=step_data.get("definition", {}),
                position=i,
                condition_expr=step_data.get("condition_expr", ""),
                is_enabled=step_data.get("is_enabled", True),
                title=step_data.get("title", ""),
                description=step_data.get("description", ""),
                tenant_id=tenant_id
            )
            db.add(step)

        # §2.4: capture the initial version-1 snapshot. The snapshot query's autoflush
        # flushes the just-added steps so they are included in the stored definition.
        await snapshot_workflow(db, workflow, version_number=1, created_by=created_by)

        await db.commit()
        await db.refresh(workflow, attribute_names=["steps"])
        return workflow

    async def update_workflow(self, db: AsyncSession, workflow_id: int, workflow_data: WorkflowUpdate,
                              created_by: Optional[int] = None) -> Optional[Workflow]:
        """Update an existing workflow"""
        stmt = select(Workflow).where(Workflow.id == workflow_id)
        result = await db.execute(stmt)
        workflow = result.scalar_one_or_none()

        if not workflow:
            return None

        if workflow_data.name is not None:
            norm_name = workflow_data.name.strip()
            if not norm_name:
                raise ValueError("Workflow name cannot be empty")
            if len(norm_name) > 80:
                raise ValueError("Workflow name must be 80 characters or fewer")
            # Check for duplicates excluding this workflow
            stmt_dup = select(Workflow.id).where(
                func.lower(Workflow.name) == func.lower(norm_name),
                Workflow.id != workflow_id,
                Workflow.is_active.is_(True),
                Workflow.tenant_id == workflow.tenant_id,
            )
            result_dup = await db.execute(stmt_dup)
            if result_dup.scalar() is not None:
                raise ValueError(f"Workflow with name '{norm_name}' already exists (case-insensitive)")
            workflow.name = norm_name
        if workflow_data.description is not None:
            workflow.description = workflow_data.description
        if workflow_data.is_active is not None:
            workflow.is_active = workflow_data.is_active
        if workflow_data.is_published is not None:
            workflow.is_published = workflow_data.is_published
        if workflow_data.environment is not None:
            workflow.environment = workflow_data.environment
        if workflow_data.config is not None:
            workflow.config = workflow_data.config
        if workflow_data.portal_icon is not None:
            workflow.portal_icon = workflow_data.portal_icon
        if workflow_data.portal_order is not None:
            workflow.portal_order = workflow_data.portal_order
        if workflow_data.portal_visible is not None:
            workflow.portal_visible = workflow_data.portal_visible
        if workflow_data.portal_link_url is not None:
            current = dict(workflow.config) if workflow.config else {}
            if workflow_data.portal_link_url:
                current["portal_link_url"] = workflow_data.portal_link_url
            else:
                current.pop("portal_link_url", None)
            workflow.config = current

        # P3.3: Entry form — only update if explicitly provided in request
        if "entry_form_id" in workflow_data.model_fields_set:
            workflow.entry_form_id = workflow_data.entry_form_id

        # SERVICE_MANAGEMENT_PLAN Phase 1.4: service association
        if "service_id" in workflow_data.model_fields_set:
            workflow.service_id = workflow_data.service_id

        # P7: Manual version increment
        if workflow_data.manual_version_increment:
            workflow.version += 1

        # A3: owner and tags
        if workflow_data.owner_user_id is not None:
            workflow.owner_user_id = workflow_data.owner_user_id
        if workflow_data.tags is not None:
            workflow.tags = workflow_data.tags

        # E1: deprecation
        if workflow_data.is_deprecated is not None:
            workflow.is_deprecated = workflow_data.is_deprecated
            if workflow_data.is_deprecated:
                workflow.deprecated_at = datetime.now(timezone.utc)
                workflow.deprecated_by_id = created_by
            else:
                workflow.deprecated_at = None
                workflow.deprecated_by_id = None
        if workflow_data.suggested_replacement_id is not None:
            workflow.suggested_replacement_id = workflow_data.suggested_replacement_id

        # M15 fix: validate $input.* references on update (same as create).
        # Previously only create_workflow called validate_input_refs.
        if workflow_data.steps is not None:
            entry_form_schema = None
            if workflow.entry_form_id:
                from app.models.forms import Form
                form_stmt = select(Form).where(Form.id == workflow.entry_form_id)
                form_result = await db.execute(form_stmt)
                form = form_result.scalar_one_or_none()
                if form:
                    import json
                    entry_form_schema = (
                        json.loads(form.schema_json)
                        if isinstance(form.schema_json, str)
                        else form.schema_json
                    )

            validation_warnings = self.validate_input_refs(
                workflow_data.steps or [], entry_form_schema
            )
            if validation_warnings:
                logger.warning(
                    f"Workflow '{workflow.name}' update has input validation warnings: "
                    f"{validation_warnings}"
                )
                workflow.config = workflow.config or {}
                workflow.config["input_validation_warnings"] = validation_warnings

            # Delete existing steps
            stmt = select(WorkflowStep).where(WorkflowStep.workflow_id == workflow_id)
            result = await db.execute(stmt)
            existing_steps = result.scalars().all()

            for step in existing_steps:
                await db.delete(step)

            # Create new steps
            for i, step_data in enumerate(workflow_data.steps):
                step = WorkflowStep(
                    workflow_id=workflow.id,
                    step_type=step_data["step_type"],
                    definition=step_data.get("definition", {}),
                    position=i,
                    condition_expr=step_data.get("condition_expr", ""),
                    is_enabled=step_data.get("is_enabled", True),
                    title=step_data.get("title", ""),
                    description=step_data.get("description", ""),
                    tenant_id=workflow.tenant_id
                )
                db.add(step)

        # H7 fix: auto-increment version only when manual_version_increment was NOT set.
        # Previously both the manual block (line ~256) and this unconditional increment
        # fired together, producing a +2 bump on a single save.
        if not workflow_data.manual_version_increment:
            workflow.version += 1
        # §2.4: capture this version's snapshot. The snapshot query's autoflush flushes
        # the deleted/recreated steps so the stored definition reflects the new graph.
        await snapshot_workflow(
            db, workflow, workflow.version,
            label=workflow_data.version_label or "", created_by=created_by,
        )
        await db.commit()
        await db.refresh(workflow)
        return workflow

    async def delete_workflow(self, db: AsyncSession, workflow_id: int) -> bool:
        """Deactivate a workflow (soft-delete), preserving runs for audit"""
        stmt = select(Workflow).where(Workflow.id == workflow_id)
        result = await db.execute(stmt)
        workflow = result.scalar_one_or_none()

        if not workflow:
            return False

        workflow.is_active = False
        await db.commit()
        return True

    async def trigger_workflow(self, db: AsyncSession, workflow_id: int, run_data: WorkflowRunCreate) -> WorkflowRun:
        """Trigger a new workflow run"""
        # Get workflow with steps and service
        stmt = (
            select(Workflow)
            .where(Workflow.id == workflow_id)
            .options(selectinload(Workflow.steps), selectinload(Workflow.service))
        )
        result = await db.execute(stmt)
        # Low finding: scalar_one() raised NoResultFound (500) before the
        # not-found check could return a ValueError (404).
        workflow = result.scalar_one_or_none()

        if not workflow:
            raise ValueError(f"Workflow {workflow_id} not found")

        if not workflow.is_active:
            raise ValueError(f"Workflow {workflow_id} is not active")

        # T4.3: reject an oversized run input up front, before creating any rows.
        _check_payload_size(
            run_data.input_data or {},
            settings.max_run_context_bytes,
            "Run input",
        )

        # Per-tenant run quotas and fair use: check concurrent runs, step count,
        # input size and cap the run timeout before creating any rows.
        from app.services.run_quotas import apply_tenant_run_quotas

        effective_timeout = await apply_tenant_run_quotas(
            db, workflow, workflow.steps, run_data
        )

        # Populate SLA targets from service config (Phase 5)
        sla_response_target = None
        sla_resolution_target = None
        if workflow.service:
            sla_config = (workflow.service.custom_data or {}).get("sla_targets", {})
            priority_key = str(run_data.priority) if run_data.priority else None
            # Check priority override first, then fall back to default
            if priority_key and priority_key in sla_config.get("response_hours", {}):
                sla_response_target = sla_config["response_hours"][priority_key]
            elif sla_config.get("response_hours", {}).get("default") is not None:
                sla_response_target = sla_config["response_hours"]["default"]
            if priority_key and priority_key in sla_config.get("resolution_hours", {}):
                sla_resolution_target = sla_config["resolution_hours"][priority_key]
            elif sla_config.get("resolution_hours", {}).get("default") is not None:
                sla_resolution_target = sla_config["resolution_hours"]["default"]

        # Engine items 6/9: carry the triggering user in the run context.
        run_custom_data: Dict[str, Any] = {}
        if getattr(run_data, "triggered_by_user_id", None) is not None:
            run_custom_data["triggered_by_user_id"] = int(run_data.triggered_by_user_id)
        # Snapshot the original input before step outputs are merged into run.input_data,
        # so automatic retries always restart from the first run's input.
        run_custom_data["original_input_data"] = dict(run_data.input_data or {})

        # Run-level automatic retry policy: per-run override, else workflow config.
        from app.services.run_retry_service import normalize_retry_policy

        raw_retry_policy = (
            run_data.retry_policy
            if getattr(run_data, "retry_policy", None) is not None
            else (workflow.config or {}).get("retry_policy")
        )
        retry_policy = normalize_retry_policy(raw_retry_policy)
        if retry_policy:
            run_custom_data["retry_policy"] = retry_policy

        # Create run
        run = WorkflowRun(
            workflow_id=workflow_id,
            status="pending",
            triggered_by=run_data.triggered_by,
            workflow_name=workflow.name or "",
            input_data=run_data.input_data,
            timeout_seconds=effective_timeout,
            max_retries=run_data.max_retries,
            failure_hooks=run_data.failure_hooks,
            priority=run_data.priority,
            service_id=run_data.service_id or workflow.service_id,
            sla_response_target_hours=sla_response_target,
            sla_resolution_target_hours=sla_resolution_target,
            tenant_id=workflow.tenant_id,
            custom_data=run_custom_data,
        )
        db.add(run)
        await db.flush()

        # Create step instances
        for step in workflow.steps:
            instance = StepInstance(
                workflow_run_id=run.id,
                step_id=step.id,
                step_title=step.title or step.step_type or "",
                step_type=step.step_type,
                step_description=step.description or "",
                step_definition=dict(step.definition or {}),
                status="pending",
                input_data=run_data.input_data.copy(),
                position=step.position,
                max_retries=step.max_retries or run_data.max_retries,
                tenant_id=workflow.tenant_id,
            )
            db.add(instance)

        await db.commit()
        await db.refresh(run)

        # Execute workflow asynchronously with its own session (the task
        # reference is retained; the worker claims the run atomically).
        self._spawn_run(run.id)

        return run

    async def replay_failed_run(
        self, db: AsyncSession, run_id: int, step_id: Optional[int] = None,
        replayed_by: Optional[str] = None,
        replayed_by_user_id: Optional[int] = None,
    ) -> WorkflowRun:
        """T4.1: re-execute a failed run starting at its failed step.

        Already completed/skipped steps keep their state and are not run again.
        Only the selected failed step (default: the first failed one) is reset to
        pending, then the run continues with the accumulated context. Runs whose
        completed steps were actually undone by SAGA compensation are rejected:
        skipping them would leave their side effects reversed.
        """
        await self._wait_for_active_run_task(run_id)
        # Another worker process may still be finalizing the failed run. The
        # advisory lock is the cross-process signal for that window.
        probe_lock = await self._acquire_run_lock(run_id)
        if probe_lock is None:
            raise ValueError("Run is still stopping; try the replay again shortly")
        await self._release_run_lock(probe_lock, run_id)

        result = await db.execute(select(WorkflowRun).where(WorkflowRun.id == run_id))
        run = result.scalar_one_or_none()
        if not run:
            raise ValueError("Run not found")
        if run.workflow_id is None:
            raise ValueError("Cannot replay: original workflow has been deleted")
        if run.status != "failed":
            raise ValueError(f"Run cannot be replayed (status: {run.status})")

        # Refuse when a completed step's side effect was actually undone (SAGA).
        for entry in (run.custom_data or {}).get("compensations") or []:
            detail = entry.get("detail")
            if isinstance(detail, dict) and detail.get("compensated") is True:
                raise ValueError(
                    "Cannot replay: completed steps were undone by compensation; "
                    "use Re-run with the same input instead"
                )

        inst_result = await db.execute(
            select(StepInstance)
            .where(StepInstance.workflow_run_id == run_id)
            .order_by(StepInstance.position)
        )
        instances = list(inst_result.scalars().all())
        if any(i.status == "running" for i in instances):
            raise ValueError("Run is still stopping; try the replay again shortly")
        failed = [i for i in instances if i.status == "failed"]
        if not failed:
            raise ValueError("Run has no failed step to replay")

        if step_id is not None:
            target = next((i for i in instances if i.step_id == step_id), None)
            if target is None:
                raise ValueError(f"Step {step_id} is not part of this run")
            if target.status != "failed":
                raise ValueError(
                    f"Step {step_id} is not failed (status: {target.status})"
                )
        else:
            target = failed[0]

        # Reset every failed instance plus instances that were only "skipped"
        # because the failure stopped the run (graph finalize marks unreached
        # nodes as skipped with no skip reason). Completed steps and explicitly
        # skipped steps (disabled, on-failure route) keep their state, so the
        # resume-aware executor re-runs from the failed step on.
        reset_ids = self._reset_run_instances_for_resume(instances)

        run.status = "pending"
        run.error_message = ""
        run.completed_at = None
        run.output_data = {}
        # Fresh timeout clock for the replay attempt (M3).
        run.started_at = None
        custom = dict(run.custom_data or {})
        replays = list(custom.get("replays") or [])
        replays.append({
            "step_id": target.step_id,
            "reset_step_ids": reset_ids,
            "replayed_by": replayed_by,
            "at": datetime.utcnow().isoformat(),
        })
        custom["replays"] = replays
        if replayed_by_user_id is not None:
            # Engine items 6/9: the replay executes with the replaying user's permissions.
            custom["triggered_by_user_id"] = int(replayed_by_user_id)
        run.custom_data = custom

        await db.commit()
        await db.refresh(run)

        self._spawn_run(run.id)
        return run

    @staticmethod
    def _reset_run_instances_for_resume(instances, keep_ids=()) -> List[int]:
        """Reset failed steps and failure-skipped steps to pending (T4.1/T4.2).

        Completed steps and explicitly skipped steps (disabled, on-failure route)
        keep their state so the resume-aware executor re-runs from the reset
        steps on. Returns the step ids that were reset.
        """
        reset_ids: List[int] = []
        for inst in instances:
            if inst.step_id in keep_ids:
                continue
            reason = (inst.output_data or {}).get("skipped_reason") if isinstance(inst.output_data, dict) else None
            if inst.status == "failed" or (inst.status == "skipped" and reason not in ("step_disabled", "on_failure_route", "manual_skip")):
                inst.status = "pending"
                inst.error_message = ""
                inst.last_error = ""
                inst.output_data = {}
                inst.completed_at = None
                inst.started_at = None
                inst.retry_count = 0
                reset_ids.append(inst.step_id)
        return reset_ids

    @staticmethod
    def _append_intervention(run: WorkflowRun, entry: Dict[str, Any]) -> None:
        """T4.2: append an audit entry to ``custom_data.interventions``."""
        custom = dict(run.custom_data or {})
        log = list(custom.get("interventions") or [])
        log.append(entry)
        custom["interventions"] = log
        run.custom_data = custom

    async def _apply_pause_request(self, db, run) -> bool:
        """T4.2: apply a pending pause request on the run (linear execution)."""
        custom = dict(run.custom_data or {})
        if not custom.get("pause_requested"):
            return False
        custom.pop("pause_requested", None)
        custom["paused_at"] = datetime.now(timezone.utc).isoformat()
        run.custom_data = custom
        run.status = "paused"
        await db.commit()
        return True

    async def _get_run_or_raise(self, db: AsyncSession, run_id: int) -> WorkflowRun:
        result = await db.execute(select(WorkflowRun).where(WorkflowRun.id == run_id))
        run = result.scalar_one_or_none()
        if run is None:
            raise ValueError("Run not found")
        return run

    async def request_pause(
        self, db: AsyncSession, run_id: int, requested_by: Optional[str] = None
    ) -> WorkflowRun:
        """T4.2: ask a pending/running run to pause before its next step.

        The engine checks for the request at each step boundary. Steps that are
        already running finish first; then the run moves to status ``paused``.
        """
        run = await self._get_run_or_raise(db, run_id)
        if run.status not in ("pending", "running"):
            raise ValueError(f"Run cannot be paused (status: {run.status})")
        custom = dict(run.custom_data or {})
        if custom.get("pause_requested"):
            return run
        now = datetime.now(timezone.utc).isoformat()
        custom["pause_requested"] = {"by": requested_by, "at": now}
        run.custom_data = custom
        self._append_intervention(run, {
            "type": "pause", "step_id": None, "by": requested_by, "at": now,
        })
        await db.commit()
        await db.refresh(run)
        return run

    async def resume_run(
        self, db: AsyncSession, run_id: int, resumed_by: Optional[str] = None
    ) -> WorkflowRun:
        """T4.2: resume a paused run from where it stopped.

        Already completed/skipped steps keep their state and are not re-run. Time
        spent paused does not count toward the run timeout.
        """
        run = await self._get_run_or_raise(db, run_id)
        if run.workflow_id is None:
            raise ValueError("Cannot resume: original workflow has been deleted")
        if run.status != "paused":
            raise ValueError(f"Run cannot be resumed (status: {run.status})")
        inst_result = await db.execute(
            select(StepInstance).where(StepInstance.workflow_run_id == run_id)
        )
        if any(i.status == "running" for i in inst_result.scalars().all()):
            raise ValueError("Run is still stopping; try to resume again shortly")

        custom = dict(run.custom_data or {})
        custom.pop("pause_requested", None)
        paused_at = custom.pop("paused_at", None)
        if paused_at and run.started_at is not None:
            try:
                paused_dt = datetime.fromisoformat(paused_at)
                started = run.started_at
                if started.tzinfo is None:
                    started = started.replace(tzinfo=timezone.utc)
                if paused_dt.tzinfo is None:
                    paused_dt = paused_dt.replace(tzinfo=timezone.utc)
                paused_seconds = (datetime.now(timezone.utc) - paused_dt).total_seconds()
                if paused_seconds > 0:
                    run.started_at = started + timedelta(seconds=paused_seconds)
            except (TypeError, ValueError):
                pass
        run.custom_data = custom
        run.status = "pending"
        run.error_message = ""
        run.completed_at = None
        self._append_intervention(run, {
            "type": "resume", "step_id": None, "by": resumed_by,
            "at": datetime.now(timezone.utc).isoformat(),
        })
        await db.commit()
        await db.refresh(run)
        self._spawn_run(run.id)
        return run

    async def skip_step(
        self, db: AsyncSession, run_id: int, step_id: int,
        skipped_by: Optional[str] = None,
    ) -> StepInstance:
        """T4.2: mark a pending step of a paused run as skipped.

        The step is not executed; the run continues with the next step on resume.
        """
        run = await self._get_run_or_raise(db, run_id)
        if run.status != "paused":
            raise ValueError(
                f"Pause the run before skipping steps (status: {run.status})"
            )
        inst_result = await db.execute(
            select(StepInstance).where(
                StepInstance.workflow_run_id == run_id,
                StepInstance.step_id == step_id,
            )
        )
        instance = inst_result.scalar_one_or_none()
        if instance is None:
            raise ValueError(f"Step {step_id} is not part of this run")
        if instance.status != "pending":
            raise ValueError(
                f"Step {step_id} cannot be skipped (status: {instance.status})"
            )
        instance.status = "skipped"
        instance.output_data = {"skipped_reason": "manual_skip"}
        instance.error_message = ""
        instance.last_error = ""
        instance.started_at = None
        instance.completed_at = datetime.utcnow()
        self._append_intervention(run, {
            "type": "skip", "step_id": step_id, "by": skipped_by,
            "at": datetime.now(timezone.utc).isoformat(),
        })
        await db.commit()
        await db.refresh(instance)
        return instance

    async def force_complete_step(
        self, db: AsyncSession, run_id: int, step_id: int,
        output_data: Optional[Dict[str, Any]] = None,
        completed_by: Optional[str] = None,
    ) -> WorkflowRun:
        """T4.2: mark a pending or failed step as completed with operator data.

        Allowed while the run is ``paused`` (the step becomes completed and the run
        stays paused until ``resume_run``) or ``failed`` (the step becomes completed
        and the run restarts from its remaining failed steps, like partial replay).
        """
        if output_data is not None and not isinstance(output_data, dict):
            raise ValueError("Output data must be a JSON object")
        output = dict(output_data or {})
        run = await self._get_run_or_raise(db, run_id)
        if run.workflow_id is None:
            raise ValueError("Cannot force-complete: original workflow has been deleted")
        if run.status not in ("paused", "failed"):
            raise ValueError(
                f"Pause the run before force-completing steps (status: {run.status})"
            )

        inst_result = await db.execute(
            select(StepInstance)
            .where(StepInstance.workflow_run_id == run_id)
            .order_by(StepInstance.position)
        )
        instances = list(inst_result.scalars().all())
        instance = next((i for i in instances if i.step_id == step_id), None)
        if instance is None:
            raise ValueError(f"Step {step_id} is not part of this run")
        if instance.status not in ("pending", "failed"):
            raise ValueError(
                f"Step {step_id} cannot be force-completed (status: {instance.status})"
            )

        failed_run = run.status == "failed"
        if failed_run:
            if any(i.status == "running" for i in instances):
                raise ValueError("Run is still stopping; try the action again shortly")
            for entry in (run.custom_data or {}).get("compensations") or []:
                detail = entry.get("detail")
                if isinstance(detail, dict) and detail.get("compensated") is True:
                    raise ValueError(
                        "Cannot force-complete: completed steps were undone by "
                        "compensation; use Re-run with the same input instead"
                    )

        now = datetime.now(timezone.utc)
        instance.status = "completed"
        instance.output_data = output
        instance.error_message = ""
        instance.last_error = ""
        instance.completed_at = datetime.utcnow()
        if instance.started_at is None:
            instance.started_at = datetime.utcnow()
        instance.retry_count = 0
        run.input_data = {**(run.input_data or {}), **output}

        custom = dict(run.custom_data or {})
        custom.pop("pause_requested", None)
        run.custom_data = custom
        self._append_intervention(run, {
            "type": "force_complete",
            "step_id": step_id,
            "output_keys": sorted(output.keys()),
            "by": completed_by,
            "at": now.isoformat(),
        })

        if failed_run:
            self._reset_run_instances_for_resume(instances, keep_ids={step_id})
            run.status = "pending"
            run.error_message = ""
            run.completed_at = None
            run.output_data = {}
            run.started_at = None

        await db.commit()
        await db.refresh(run)
        if failed_run:
            self._spawn_run(run.id)
        return run

    async def _check_timeout(self, db, run):
        """Check if the run has exceeded its timeout. Returns True if timed out."""
        if run.timeout_seconds <= 0:
            return False

        started = run.started_at
        # ``started_at`` is a timestamptz column. On the first run it is set in
        # memory as a naive datetime; on a resumed run it is re-loaded from the
        # DB as tz-aware. Normalize to aware so the subtraction below can't raise
        # ``TypeError: can't compare offset-naive and offset-aware datetimes``.
        if started is not None and started.tzinfo is None:
            started = started.replace(tzinfo=timezone.utc)
        elapsed = (datetime.now(timezone.utc) - started).total_seconds()
        if elapsed > run.timeout_seconds:
            run.status = "timeout"
            run.error_message = f"Run timed out after {run.timeout_seconds} seconds (elapsed: {elapsed:.1f}s)"
            run.completed_at = datetime.now(timezone.utc)
            await db.commit()

            await run_email_in_executor(
                notify_admin,
                f"Workflow run timed out: {run.id}",
                f"Run {run.id} exceeded timeout of {run.timeout_seconds} seconds.\n"
                f"Elapsed time: {elapsed:.1f} seconds\n"
                f"Status: {run.status}"
            )
            return True
        return False

    # Engine item 4: while a step or retry backoff is in flight, poll the run
    # row for pause_requested / cancelled / timeout and cancel the step task.
    _INTERRUPT_POLL_SECONDS = 0.2

    async def _interrupt_state(self, run_id: int) -> Optional[str]:
        """Return pause/cancel/timeout state for an in-flight step, or None.

        Uses its own short-lived session so the step's session is never used
        concurrently. Marks the run ``timeout`` in the database when its
        deadline has passed.
        """
        async with async_session_factory() as cdb:
            row = (
                await cdb.execute(
                    select(
                        WorkflowRun.status,
                        WorkflowRun.custom_data,
                        WorkflowRun.timeout_seconds,
                        WorkflowRun.started_at,
                    ).where(WorkflowRun.id == run_id)
                )
            ).first()
            if row is None:
                return None
            status, custom, timeout_seconds, started_at = row
            if status in ("cancelled", "timeout"):
                return status
            if status == "paused":
                return "paused"
            if (custom or {}).get("pause_requested"):
                return "paused"
            if timeout_seconds and timeout_seconds > 0 and started_at is not None:
                started = started_at
                if started.tzinfo is None:
                    started = started.replace(tzinfo=timezone.utc)
                elapsed = (datetime.now(timezone.utc) - started).total_seconds()
                if elapsed > timeout_seconds:
                    msg = (
                        f"Run timed out after {timeout_seconds} seconds "
                        f"(elapsed: {elapsed:.1f}s)"
                    )
                    result = await cdb.execute(
                        update(WorkflowRun)
                        .where(
                            WorkflowRun.id == run_id,
                            WorkflowRun.status == "running",
                        )
                        .values(
                            status="timeout",
                            error_message=msg,
                            completed_at=datetime.now(timezone.utc),
                        )
                    )
                    await cdb.commit()
                    if result.rowcount == 1:
                        logger.warning(
                            "Workflow run %s timed out while a step was running", run_id
                        )
                        return "timeout"
                    return None
        return None

    async def _await_with_interrupt(self, run_id: int, awaitable):
        """Await a step/backoff while watching for pause, cancel or timeout.

        Returns ``(None, result)`` when it finishes normally, or
        ``(state, None)`` when interrupted; the inner task is cancelled then.
        """
        task = asyncio.ensure_future(awaitable)
        while True:
            done, _ = await asyncio.wait(
                {task}, timeout=self._INTERRUPT_POLL_SECONDS
            )
            if done:
                return None, task.result()
            state = await self._interrupt_state(run_id)
            if state:
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass
                logger.info("Workflow run %s step interrupted by %s", run_id, state)
                return state, None

    async def _stop_for_interrupt(self, db, run, instance, state: str) -> StepOutcome:
        """Put an interrupted step back to pending and stop the run in ``state``."""
        instance.status = "pending"
        instance.completed_at = None
        instance.error_message = f"Interrupted by run {state}"
        instance.retry_count = 0
        if state == "paused":
            run.status = "paused"
            # ``run`` is the ORM WorkflowRun in linear mode and the in-memory
            # _RunCtx in graph mode (no custom_data there; graph finalize
            # cleans pause_requested/paused_at on the row itself).
            custom = getattr(run, "custom_data", None)
            if isinstance(custom, dict):
                custom = dict(custom)
                custom.pop("pause_requested", None)
                custom["paused_at"] = datetime.now(timezone.utc).isoformat()
                run.custom_data = custom
        else:
            run.status = state
        await db.commit()
        return StepOutcome(state)

    async def _execute_workflow(self, run_id: int):
        """Execute a workflow run using its own database session.

        engine finding 2: only one executor may own a run. Ownership is taken
        with a Postgres session-level advisory lock (released automatically if
        the process dies) and an atomic status claim (pending/waiting ->
        running), so near-simultaneous resume/replay/force-complete calls or
        duplicate background tasks cannot execute the steps twice.
        """
        lock_conn = await self._acquire_run_lock(run_id)
        if lock_conn is None:
            logger.info(
                "Workflow run %s is already owned by another worker; skipping", run_id
            )
            return
        heartbeat = asyncio.create_task(self._heartbeat_loop(run_id))
        try:
            with run_span(run_id):
                try:
                    await self._execute_workflow_locked(run_id)
                except asyncio.CancelledError:
                    # Graceful shutdown timeout cancelled this run: mark it failed
                    # before the lock is released so it does not stay "running".
                    await asyncio.shield(
                        self._mark_run_interrupted(
                            run_id, "Run was interrupted by server shutdown"
                        )
                    )
                    set_run_span_status("failed")
                    raise
        finally:
            heartbeat.cancel()
            try:
                await heartbeat
            except (asyncio.CancelledError, Exception):
                pass
            await self._release_run_lock(lock_conn, run_id)

    async def _execute_workflow_locked(self, run_id: int):
        """Body of :meth:`_execute_workflow`; caller holds the run lock."""
        run = None
        async with async_session_factory() as db:
            try:
                # Atomic claim: exactly one caller moves the run to running.
                # M3 fix: only set started_at on the initial trigger, not on resume.
                # Previously every resume_workflow call overwrote started_at to now(),
                # resetting the timeout clock and allowing infinite evasion.
                claim = await db.execute(
                    update(WorkflowRun)
                    .where(
                        WorkflowRun.id == run_id,
                        WorkflowRun.status.in_(("pending", "waiting")),
                    )
                    .values(
                        status="running",
                        started_at=func.coalesce(
                            WorkflowRun.started_at, datetime.utcnow()
                        ),
                    )
                )
                if claim.rowcount != 1:
                    await db.rollback()
                    logger.info(
                        "Workflow run %s was already claimed (not pending/waiting); skipping",
                        run_id,
                    )
                    return
                await db.commit()

                # Get run (don't load instances — they'll be loaded fresh in branch sessions)
                stmt = select(WorkflowRun).where(WorkflowRun.id == run_id)
                result = await db.execute(stmt)
                run = result.scalar_one()

                # Load all workflow steps
                wf_stmt = select(Workflow).where(Workflow.id == run.workflow_id).options(selectinload(Workflow.steps))
                wf_result = await db.execute(wf_stmt)
                workflow = wf_result.scalar_one()
                step_lookup = {s.id: s for s in workflow.steps}
                annotate_run_span(
                    workflow_id=workflow.id,
                    workflow_name=workflow.name,
                    tenant_id=getattr(run, "tenant_id", None),
                )

                # Load instances fresh from DB (not from identity map)
                instances_stmt = select(StepInstance).where(StepInstance.workflow_run_id == run_id)
                instances_result = await db.execute(instances_stmt)
                step_instances = sorted(instances_result.scalars().all(), key=lambda x: x.position)

                # Check if the workflow uses an explicit graph (connections / start config)
                config = workflow.config or {}
                has_explicit_start = bool(config.get("start_step_ids"))
                has_connections = any(
                    s.definition.get("next_step_id") or
                    s.definition.get("next_step_ids") or
                    any(r.get("target_step_id") for r in s.definition.get("routes", []) if r.get("target_step_id"))
                    for s in workflow.steps
                )
                has_branches = has_explicit_start or has_connections

                if not has_branches:
                    # Legacy: simple linear execution with condition skip.
                    # Resume-aware: steps already in a terminal status are not
                    # re-executed; a human step whose task is still open re-pauses.
                    # G6: track completed steps so their side effects can be compensated
                    # (undone in reverse order) if a later step fails.
                    comp_log: List[Dict[str, Any]] = []
                    run_failed = False
                    # M6: after a handled failure, jump to the configured on-failure
                    # step and skip the ordinary steps in between.
                    skip_until: Optional[int] = None
                    for instance in step_instances:
                        # Check timeout before each step
                        if await self._check_timeout(db, run):
                            break

                        # N12: flush the previous step's deferred completion + route
                        # before refreshing. Commit batching keeps one commit per
                        # step boundary (done at the start of the next step) while
                        # this refresh still reads our own writes and control
                        # state written by other sessions.
                        await db.flush()

                        # T4.2: refresh control state so pause / cancel requests
                        # from another session take effect at this step boundary.
                        await db.refresh(
                            run,
                            attribute_names=[
                                "status", "custom_data", "input_data",
                                "error_message", "completed_at",
                            ],
                        )
                        await self._apply_pause_request(db, run)
                        if run.status != "running":
                            break
                        # Pick up manual skip / force-complete on this instance.
                        await db.refresh(instance)
                        step = step_lookup.get(instance.step_id)
                        if not step:
                            continue

                        if skip_until is not None and instance.step_id != skip_until:
                            if instance.status == "pending":
                                instance.status = "skipped"
                                instance.output_data = {"skipped_reason": "on_failure_route"}
                                instance.completed_at = datetime.utcnow()
                                self._record_route(instance, [skip_until])
                                await db.commit()
                            continue
                        if instance.step_id == skip_until:
                            skip_until = None

                        if instance.status in ("completed", "failed", "skipped"):
                            if step.step_type in ("human_task", "approval") and not await self._human_task_resolved(db, run_id, step.id):
                                run.status = "waiting"
                                await db.commit()
                                break
                            continue

                        # Merge accumulated run data (prior step outputs and M6 error
                        # context) into this step's input, matching graph-mode fan-in.
                        instance.input_data = {
                            **(instance.input_data or {}), **(run.input_data or {})
                        }
                        if step.condition_expr and not self._evaluate_condition(step.condition_expr, instance.input_data):
                            instance.status = "skipped"
                            instance.completed_at = datetime.utcnow()
                            self._record_route(instance, self._linear_next(step_instances, instance))
                            await db.commit()
                            continue

                        # Only forward steps can be on-failure targets in linear mode;
                        # a backwards edge would have no deterministic stopping point.
                        allowed_targets: Set[int] = {
                            i.step_id for i in step_instances
                            if i.step_id is not None and (i.position or 0) > (instance.position or 0)
                        }
                        outcome = await self._execute_single_step(
                            db, run, instance, step, allowed_failure_targets=allowed_targets
                        )
                        if outcome.status == "completed":
                            # G6: register a compensating transaction for this completed
                            # step so it can be undone if a later step fails.
                            comp_log.append({
                                "instance": instance,
                                "step": step,
                                "executor": self.step_executors.get(step.step_type),
                                "input_data": dict(instance.input_data or {}),
                                "step_definition": step.definition,
                                "output_data": instance.output_data or {},
                            })
                            self._record_route(instance, self._linear_next(step_instances, instance))
                            # N12: the completion, run context and route are flushed
                            # inside _execute_single_step and committed together at
                            # the next step boundary (or at finalize), not with an
                            # extra per-step commit.
                        elif outcome.handled:
                            # M6: handled failures do not fail the run or compensate
                            # prior steps; jump to the error handler instead.
                            self._record_route(instance, [outcome.failure_target])
                            skip_until = outcome.failure_target
                            # N12: committed at the next step boundary / finalize.
                        elif outcome.status in ("paused", "cancelled", "timeout"):
                            # Human task, pause request, cancellation or timeout:
                            # stop here and do not compensate (a paused run resumes
                            # from the interrupted step).
                            break
                        else:
                            run_failed = True
                            break

                    # G6: if a step failed, undo the side effects of every step that
                    # completed before it (reverse order), best-effort. Handled
                    # failures deliberately skip this (the handler owns recovery).
                    if run_failed:
                        await self._run_compensations(db, run, comp_log)
                else:
                    # Graph mode: follow explicit connections. Branches are executed
                    # sequentially via _execute_branching_sync; the visited set still
                    # ensures each step runs at most once per run (DAG semantics).
                    await self._execute_branching_sync(db, run, run_id, workflow, step_instances)

                if run.status == "running":
                    run.status = "completed"

                # I3/I13 fix: include "timeout" and "cancelled" in the terminal set
                # so that completed_at is stamped for all non-running final states.
                if run.status in ("completed", "failed", "timeout", "cancelled"):
                    run.completed_at = datetime.utcnow()
                    # SLA resolution tracking (Phase 5)
                    if run.sla_resolution_target_hours is not None and run.sla_resolution_met is None and run.started_at:
                        from datetime import timezone as tz
                        start = run.started_at.replace(tzinfo=tz.utc) if run.started_at.tzinfo is None else run.started_at
                        elapsed_hours = (datetime.now(tz.utc) - start).total_seconds() / 3600
                        run.sla_resolution_met = elapsed_hours <= run.sla_resolution_target_hours

                run.output_data = run.input_data.copy()
                set_run_span_status(run.status)

                # Only commit the run, not the instances (they were committed by branch sessions)
                await db.commit()

                # Feed failed (and timed-out) runs into the in-app bell/inbox.
                if run.status in ("failed", "timeout"):
                    try:
                        from app.services.notification_service import notify_run_failed

                        await notify_run_failed(db, run.id)
                        await db.commit()
                    except Exception:
                        await db.rollback()
                        logger.exception(
                            "Failed to create in-app notification for failed run %s",
                            run_id,
                        )
                    await self._maybe_schedule_run_retry(db, run)

            except Exception as e:
                logger.error(f"Workflow run {run_id} failed: {str(e)}")
                try:
                    run_stmt = select(WorkflowRun).where(WorkflowRun.id == run_id)
                    run_result = await db.execute(run_stmt)
                    run = run_result.scalar_one()
                    run.status = "failed"
                    run.error_message = f"Run {run_id}: {str(e)}"
                    run.completed_at = datetime.utcnow()
                    await db.commit()
                    set_run_span_status("failed")
                except Exception:
                    pass
                await self._maybe_schedule_run_retry(db, run)
                try:
                    from app.services.notification_service import notify_run_failed

                    await notify_run_failed(db, run_id, message=str(e))
                    await db.commit()
                except Exception:
                    await db.rollback()
                    logger.exception(
                        "Failed to create in-app notification for failed run %s",
                        run_id,
                    )
                await run_email_in_executor(notify_admin, f"Workflow run {run_id} failed", str(e))
                # G4: also push the failure through configured external channels
                # (email / Slack / signed webhook). Best-effort; never raises.
                try:
                    from app.services.notification_service import notify_admins

                    await notify_admins(
                        type="workflow_failed",
                        title=f"Workflow run {run_id} failed",
                        message=str(e),
                        context={"run_id": run_id},
                    )
                except Exception:
                    logger.exception("Failed to dispatch workflow_failed notification channel")

    async def _maybe_schedule_run_retry(self, db, run) -> None:
        """Schedule the next automatic retry when a run fails; never raises."""
        if run is None:
            return
        try:
            from app.services.run_retry_service import schedule_run_retry

            retry_run = await schedule_run_retry(db, run)
            if retry_run is not None:
                logger.info(
                    "Scheduled automatic retry run %s for failed run %s (retry %s)",
                    retry_run.id,
                    run.id,
                    (retry_run.custom_data or {}).get("auto_retry_attempt"),
                )
        except Exception:
            await db.rollback()
            logger.exception(
                "Could not schedule automatic retry for workflow run %s",
                getattr(run, "id", None),
            )

    async def _execute_single_step(
        self,
        db,
        run,
        instance,
        step,
        allowed_failure_targets: Optional[Set[int]] = None,
    ) -> StepOutcome:
        """Execute a single step with retry support.

        ``allowed_failure_targets`` enables M6 on-failure routing: when the step
        exhausts its retries and its definition has a valid
        ``on_failure_target_step_id`` (whose optional ``on_failure_filter``
        passes), the failure is recorded on the instance but the *run* is not
        failed. The caller is told which handler to route to via ``StepOutcome``.
        Passing ``None`` keeps the legacy "any failure is terminal" behavior.
        """
        max_retries = step.max_retries or run.max_retries

        for attempt in range(max_retries + 1):
            try:
                instance.status = "running"
                instance.started_at = datetime.utcnow()
                instance.retry_count = attempt
                # N12: one commit per step boundary. In linear mode this commit
                # also persists the previous step's completion + route (deferred
                # by the caller); in graph mode each node has its own session.
                await db.commit()

                # Handle human_task and approval steps specially
                if step.step_type in ["human_task", "approval"]:
                    with step_span(run.id, step, instance, attempt) as trace_step:
                        trace_step.set_status("paused")
                        await self._handle_human_step(db, run, instance, step)
                    return StepOutcome("paused")

                executor = self.step_executors.get(step.step_type)
                if not executor:
                    raise ValueError(f"No executor for step type: {step.step_type}")

                # Inject run ID so executors (e.g. CalculationExecutor date_target) can reference it
                step_input = dict(instance.input_data or {})
                step_input.setdefault("_workflow_run_id", run.id)
                step_input.setdefault("_workflow_step_id", step.id)

                # G2: resolve cross-step / scoped references ({{ step.<id>.output.<f> }},
                # {{ input.<f> }}) in the definition against accumulated input + prior
                # step outputs. Only queries when the definition actually contains a
                # template, so the common case has zero extra cost.
                step_definition = step.definition
                if context_has_templates(step.definition):
                    ref_ctx = await self._reference_context(db, run, instance.id)
                    step_definition = interpolate(step.definition, ref_ctx)

                # Engine item 4: a pause request, cancellation or run timeout
                # cancels the in-flight step instead of waiting for it to finish.
                with step_span(run.id, step, instance, attempt) as trace_step:
                    state, output_data = await self._await_with_interrupt(
                        run.id, executor.execute(step_input, step_definition, db=db)
                    )
                    if state:
                        trace_step.set_status(state)
                    else:
                        try:
                            # T4.3: cap per-step output and the accumulated run
                            # context so a runaway step cannot bloat the database
                            # or downstream inputs.
                            _check_payload_size(
                                output_data,
                                settings.max_step_output_bytes,
                                f"Step {step.id} output",
                            )
                            merged_context = {**(run.input_data or {}), **output_data}
                            _check_payload_size(
                                merged_context,
                                settings.max_run_context_bytes,
                                f"Run context after step {step.id}",
                            )
                        except Exception:
                            trace_step.set_status("failed")
                            raise
                if state:
                    return await self._stop_for_interrupt(db, run, instance, state)

                instance.status = "completed"
                instance.output_data = output_data
                instance.completed_at = datetime.utcnow()
                instance.retry_count = 0  # Reset retry count on success
                instance.last_error = ""

                # Update run input for next steps
                run.input_data = merged_context

                # N12: flush only. The caller commits once per step, together with
                # the recorded route (linear: at the next step boundary/finalize;
                # graph: right after release bookkeeping in the node session).
                await db.flush()
                return StepOutcome("completed")

            except Exception as e:
                error_msg = str(e)
                logger.error(f"Step {instance.id} attempt {attempt + 1} failed: {error_msg}")

                # Store last error for retry
                instance.last_error = error_msg

                # T4.3: size violations are deterministic — retrying cannot shrink
                # the payload, so fail the step immediately.
                if attempt < max_retries and not isinstance(e, PayloadTooLargeError):
                    # Exponential backoff (G3): base grows by the policy multiplier up
                    # to max_delay, with full jitter; an explicit Retry-After from the
                    # failure (e.g. HTTP 429/503) is honored and still capped at max_delay.
                    retry_after = extract_retry_after(e)
                    delay = RetryPolicy(
                        base_delay=step.retry_delay_seconds or settings.retry_backoff_base_seconds,
                        multiplier=settings.retry_backoff_multiplier,
                        max_delay=settings.retry_backoff_max_seconds,
                    ).delay(attempt + 1, retry_after=retry_after)
                    logger.info(
                        f"Retrying step {instance.id} in {delay:.2f}s "
                        f"(attempt {attempt + 1} of {max_retries})..."
                    )
                    # Engine item 4: stop the backoff early on pause/cancel/timeout.
                    state, _ = await self._await_with_interrupt(run.id, asyncio.sleep(delay))
                    if state:
                        return await self._stop_for_interrupt(db, run, instance, state)
                    continue

                # All retries exhausted, mark the step as failed. Whether the run
                # fails depends on whether an on-failure handler catches it (M6).
                instance.status = "failed"
                instance.error_message = f"Step failed after {max_retries + 1} attempts: {error_msg}"
                instance.completed_at = datetime.utcnow()

                failure_target: Optional[int] = None
                if allowed_failure_targets is not None:
                    failure_target = self._failure_target_step_id(step, e, error_msg, instance)
                    if failure_target is not None and failure_target not in allowed_failure_targets:
                        failure_target = None

                if failure_target is not None:
                    # M6: the handler owns recovery. Keep the step's failed status for
                    # the audit trail, but do not fail the run, fire failure hooks,
                    # or notify admins. Error context is merged into run input so
                    # downstream steps can read {{ input._last_error }}.
                    error_context = self._error_context(instance, step, e, error_msg)
                    custom = dict(instance.custom_data or {})
                    custom.update({
                        "error_handled": True,
                        "error": error_msg,
                        "error_type": type(e).__name__,
                        "on_failure_target_step_id": failure_target,
                    })
                    instance.custom_data = custom
                    run.input_data = {
                        **(run.input_data or {}),
                        **error_context,
                        "_error_handled": True,
                    }
                    # N12: flushed; the caller commits with the failure route.
                    await db.flush()
                    return StepOutcome(
                        "handled", handled=True, failure_target=failure_target, error=error_msg
                    )

                run.status = "failed"
                run.error_message = f"Run {run.id}: Step {instance.id} failed after {max_retries + 1} attempts: {error_msg}"

                # Execute failure hooks
                await self._execute_failure_hooks(db, run, instance, step, error_msg)

                # Send admin notice
                await run_email_in_executor(
                    notify_admin,
                    f"Step failed in workflow run {run.id}",
                    f"Step {instance.id} ({step.title or step.step_type}) failed after {max_retries + 1} attempts.\n"
                    f"Error: {error_msg}\n"
                    f"Run ID: {run.id}"
                )

                await db.commit()
                return StepOutcome("failed", error=error_msg)

        # Should not reach here, but just in case
        instance.status = "failed"
        instance.error_message = "Unknown error"
        instance.completed_at = datetime.utcnow()
        run.status = "failed"
        run.error_message = f"Run {run.id}: Step {instance.id} failed"
        await db.commit()
        return StepOutcome("failed", error="Unknown error")

    @staticmethod
    def _error_context(instance, step, error: Exception, error_msg: str) -> Dict[str, Any]:
        """Error context injected into run input before an M6 failure handler runs."""
        return {
            "_last_error": error_msg,
            "_last_error_type": type(error).__name__,
            "_failed_step_id": instance.step_id,
            "_failed_step_type": step.step_type,
            "_error_handled": True,
            "error": error_msg,
            "error_type": type(error).__name__,
        }

    def _failure_target_step_id(
        self, step, error: Exception, error_msg: str, instance
    ) -> Optional[int]:
        """Return the configured on-failure handler, or None when not catchable.

        A bad target id or an invalid ``on_failure_filter`` expression fails
        closed: the failure stays terminal rather than silently routing. A
        filter that evaluates false simply does not catch.
        """
        d = step.definition or {}
        raw_target = d.get("on_failure_target_step_id")
        if raw_target is None:
            return None
        try:
            target = int(raw_target)
        except (TypeError, ValueError):
            logger.warning(
                "Ignoring invalid on_failure_target_step_id %r on step %s",
                raw_target, instance.step_id,
            )
            return None
        if target == instance.step_id:
            return None

        error_filter = d.get("on_failure_filter")
        if error_filter:
            data = self._error_context(instance, step, error, error_msg)
            try:
                if not self._evaluate_condition(error_filter, data):
                    return None
            except ValueError:
                logger.warning(
                    "Ignoring invalid on_failure_filter %r on step %s; failure stays terminal",
                    error_filter, instance.step_id,
                )
                return None
        return target

    async def _run_compensations(
        self, db: AsyncSession, run_ctx: Any, comp_log: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        """Run compensating transactions for completed steps in reverse order (G6, SAGA).

        ``comp_log`` is the ordered list of successfully completed steps collected during
        execution. Each step's executor ``compensate()`` is invoked from newest to oldest
        so side effects unwind in the opposite order they were applied. Best-effort: a
        compensation that raises is logged and recorded as failed but does not abort the
        remaining compensations. The audit trail is persisted on the ORM run's
        ``custom_data`` (or on ``_RunCtx.compensations`` for graph mode).
        """
        results: List[Dict[str, Any]] = []
        for rec in reversed(comp_log):
            step = rec["step"]
            executor = rec["executor"]
            if executor is None:
                results.append({
                    "step_id": step.id, "step_type": step.step_type,
                    "status": "skipped", "compensated": False,
                    "detail": "no executor registered",
                })
                continue
            try:
                detail = await executor.compensate(
                    rec["input_data"], rec["step_definition"], rec["output_data"], db=db,
                )
                # Engine item 8: only report "compensated" when the executor
                # really undid something. Executors without compensate() return
                # {"compensated": False, "note": "no-op"}; the old code still
                # logged those as "compensated", which hid that nothing was undone.
                was_compensated = isinstance(detail, dict) and detail.get("compensated") is True
                results.append({
                    "step_id": step.id, "step_type": step.step_type,
                    "status": "compensated" if was_compensated else "not_compensable",
                    "compensated": was_compensated,
                    "detail": detail,
                })
            except Exception as e:  # pragma: no cover - defensive; never abort other comps
                logger.error(
                    "Compensation for step %s (%s) failed: %s",
                    step.id, step.step_type, e,
                )
                results.append({
                    "step_id": step.id, "step_type": step.step_type,
                    "status": "failed", "compensated": False,
                    "detail": f"{type(e).__name__}: {e}",
                })

        await db.commit()

        if isinstance(run_ctx, _RunCtx):
            run_ctx.compensations = results
        else:
            custom = dict(run_ctx.custom_data or {})
            custom["compensations"] = results
            run_ctx.custom_data = custom
            await db.commit()
        return results

    async def _reference_context(self, db, run, exclude_instance_id: Optional[int] = None):
        """Build a G2 :class:`ReferenceContext` for cross-step / scoped references.

        ``input_data`` is the accumulated run input (the flat, merged blob of every
        prior step's outputs). ``step_outputs`` maps each *workflow step id* to that
        step's ``output_data`` so a step can reference an earlier one by identity
        (``step.<id>.output.<field>``) instead of relying on merge order.

        Prior outputs are read from committed completed/skipped StepInstances of this
        run. Under true fan-in every predecessor is committed before a converging step
        runs, so querying committed rows is race-free across the separate per-branch
        sessions used by the concurrent scheduler. Any query failure degrades to an
        empty ``step_outputs`` map (input references still work) rather than failing
        the run.
        """
        input_data = dict(run.input_data or {})
        step_outputs: Dict[int, Dict[str, Any]] = {}
        try:
            stmt = select(StepInstance).where(
                StepInstance.workflow_run_id == run.id,
                StepInstance.status.in_(("completed", "skipped")),
            )
            if exclude_instance_id is not None:
                stmt = stmt.where(StepInstance.id != exclude_instance_id)
            result = await db.execute(stmt)
            for inst in result.scalars().all():
                if inst.output_data and isinstance(inst.output_data, dict):
                    step_outputs[int(inst.step_id)] = inst.output_data
        except Exception as e:  # pragma: no cover - defensive; never fail a run on refs
            logger.debug(f"G2 reference context build failed for run {run.id}: {e}")
        return ReferenceContext(input_data=input_data, step_outputs=step_outputs)

    async def _execute_failure_hooks(self, db, run, instance, step, error_msg):
        """Execute failure hooks configured for the workflow or step."""
        import httpx

        # Get failure hooks from run config (workflow-level)
        hooks = run.failure_hooks or []

        # Also check step-level failure hook
        if step.failure_hook_url:
            hooks.append({"url": step.failure_hook_url, "type": "step"})

        if not hooks:
            return

        async with httpx.AsyncClient(timeout=10.0) as client:
            for hook in hooks:
                try:
                    url = hook.get("url")
                    if not url:
                        continue

                    payload = {
                        "run_id": run.id,
                        "step_id": instance.step_id,
                        "step_type": step.step_type,
                        "status": "failed",
                        "error": error_msg,
                        "timestamp": datetime.utcnow().isoformat()
                    }

                    response = await client.post(url, json=payload)
                    logger.info(f"Failure hook {url} responded with status {response.status_code}")

                except Exception as e:
                    logger.error(f"Failed to execute failure hook {hook.get('url')}: {str(e)}")

    async def _prefill_from_run_data(self, db, form_id: int, input_data: Dict[str, Any]) -> Dict[str, Any]:
        """Return the subset of run input data matching the form's field names,
        so a human task form is pre-filled with values entered earlier in the run
        (e.g. the user's entry-form submission)."""
        from app.models.forms import Form
        result = await db.execute(select(Form).where(Form.id == form_id))
        form = result.scalar_one_or_none()
        if not form or not form.schema_json:
            return {}
        schema = form.schema_json if isinstance(form.schema_json, dict) else {}
        properties = schema.get("properties") or {}
        return {key: value for key, value in (input_data or {}).items() if key in properties}

    @staticmethod
    def _resolve_assignment(
        definition: Dict[str, Any],
        input_data: Optional[Dict[str, Any]],
        assigned_to_user_id: Optional[int],
        assigned_group_id: Optional[int],
    ) -> tuple[Optional[int], Optional[int]]:
        """Resolve dynamic ``assignment_rules`` in order.

        Each rule may contain ``when`` (a safe expression over ``data``) and
        optional ``assigned_to_user_id`` / ``assigned_group_id`` overrides. A
        rule with no ``when`` (or a blank one) is an unconditional fallback.
        The first matching rule wins; fields it omits keep the static value.
        Invalid rules/expressions raise ``ValueError`` so the step fails closed.
        """
        rules = definition.get("assignment_rules")
        if rules is None:
            return assigned_to_user_id, assigned_group_id
        if not isinstance(rules, list):
            raise ValueError("assignment_rules must be a list of rule objects")
        if not rules:
            return assigned_to_user_id, assigned_group_id

        from app.services.safe_eval import safe_eval

        data = input_data if isinstance(input_data, dict) else {}
        resolved_user = assigned_to_user_id
        resolved_group = assigned_group_id
        for index, rule in enumerate(rules):
            if not isinstance(rule, dict):
                raise ValueError(f"assignment_rules[{index}] must be an object")
            when = rule.get("when")
            if when is None or (isinstance(when, str) and not when.strip()):
                matched = True
            elif not isinstance(when, str):
                raise ValueError(
                    f"assignment_rules[{index}].when must be a string expression"
                )
            else:
                try:
                    matched = bool(safe_eval(when, data))
                except Exception as exc:
                    raise ValueError(
                        f"Invalid assignment_rules[{index}].when expression {when!r}: "
                        f"{type(exc).__name__}: {exc}"
                    ) from exc
            if not matched:
                continue
            if rule.get("assigned_to_user_id") is not None:
                resolved_user = rule["assigned_to_user_id"]
            if rule.get("assigned_group_id") is not None:
                resolved_group = rule["assigned_group_id"]
            break
        return resolved_user, resolved_group

    @staticmethod
    def _resolve_approval_policy(
        definition: Dict[str, Any],
        assigned_to_user_id: Optional[int],
        assigned_group_id: Optional[int],
    ) -> Optional[Dict[str, Any]]:
        """Resolve an optional multi-approver ``approval_policy``.

        Returns None for the legacy single-task human step. For a policy returns
        ``{"mode", "required_approvals", "assignees": [(user_id, group_id), ...]}``.
        Invalid policies raise ``ValueError`` so the step fails closed.
        """
        policy = definition.get("approval_policy")
        if policy is None:
            return None
        if not isinstance(policy, dict):
            raise ValueError("approval_policy must be an object")
        mode = str(policy.get("mode") or "quorum").strip().lower()
        if mode not in ("all", "any", "quorum"):
            raise ValueError(
                f"approval_policy.mode must be one of all, any, quorum (got {mode!r})"
            )

        assignees: List[tuple] = []
        seen: set = set()

        def _add_pair(user_id, group_id) -> None:
            if user_id is None and group_id is None:
                return
            pair = (user_id, group_id)
            if pair not in seen:
                seen.add(pair)
                assignees.append(pair)

        def _parse_id(raw, label: str) -> int:
            if isinstance(raw, bool):
                raise ValueError(f"{label} must be a positive integer")
            try:
                value = int(raw)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{label} must be a positive integer") from exc
            if value <= 0:
                raise ValueError(f"{label} must be a positive integer")
            return value

        user_ids = policy.get("approver_user_ids") or []
        group_ids = policy.get("approver_group_ids") or []
        if not isinstance(user_ids, list) or not isinstance(group_ids, list):
            raise ValueError(
                "approval_policy.approver_user_ids and approver_group_ids must be lists"
            )
        for raw in user_ids:
            _add_pair(_parse_id(raw, "approval_policy.approver_user_ids entry"), None)
        for raw in group_ids:
            _add_pair(None, _parse_id(raw, "approval_policy.approver_group_ids entry"))

        if not assignees and (assigned_to_user_id is not None or assigned_group_id is not None):
            _add_pair(assigned_to_user_id, assigned_group_id)
        if not assignees:
            raise ValueError(
                "approval_policy requires at least one approver user, group, or static assignment"
            )

        if mode == "all":
            required = len(assignees)
        elif mode == "any":
            required = 1
        else:
            raw_required = policy.get("required_approvals", 1)
            if isinstance(raw_required, bool):
                raise ValueError("approval_policy.required_approvals must be a positive integer")
            try:
                required = int(raw_required)
            except (TypeError, ValueError) as exc:
                raise ValueError(
                    "approval_policy.required_approvals must be a positive integer"
                ) from exc
            if required < 1 or required > len(assignees):
                raise ValueError(
                    "approval_policy.required_approvals must be between 1 and "
                    f"the number of approvers ({len(assignees)})"
                )

        return {
            "mode": mode,
            "required_approvals": required,
            "assignees": assignees,
        }

    async def _handle_human_step(self, db, run, instance, step) -> bool:
        """Handle human_task or approval steps - create task(s) and pause workflow."""
        definition = step.definition or {}

        # Extract assignment info
        assigned_to_user_id = definition.get("assigned_to_user_id")
        assigned_group_id = definition.get("assigned_group_id")
        # Dynamic assignment rules: first matching `when` expression overrides the
        # static assignee fields. Resolve before OLA targets so the resolved group's
        # OLA configuration is used for the task.
        assigned_to_user_id, assigned_group_id = self._resolve_assignment(
            definition, run.input_data, assigned_to_user_id, assigned_group_id
        )
        policy = self._resolve_approval_policy(
            definition, assigned_to_user_id, assigned_group_id
        )
        assignments = policy["assignees"] if policy else [(assigned_to_user_id, assigned_group_id)]
        form_id = definition.get("form_id")

        # Prefill the task form with data accumulated earlier in the run
        # (e.g. an entry-form submission). Explicit per-step task_data wins.
        task_data = dict(definition.get("task_data", {}) or {})
        if form_id:
            prefill = await self._prefill_from_run_data(db, form_id, run.input_data)
            for key, value in prefill.items():
                task_data.setdefault(key, value)

        async def _ola_targets(group_id):
            pickup = None
            closure = None
            if not group_id:
                return pickup, closure
            from app.models.auth import Group
            grp_stmt = select(Group).where(Group.id == group_id)
            grp_result = await db.execute(grp_stmt)
            group = grp_result.scalar_one_or_none()
            if group:
                ola_config = (group.custom_data or {}).get("ola_targets", {})
                priority_key = str(run.priority) if run.priority else None
                # Check priority override first, then fall back to default
                if priority_key and priority_key in ola_config.get("pickup_hours", {}):
                    pickup = ola_config["pickup_hours"][priority_key]
                elif ola_config.get("pickup_hours", {}).get("default") is not None:
                    pickup = ola_config["pickup_hours"]["default"]
                if priority_key and priority_key in ola_config.get("closure_hours", {}):
                    closure = ola_config["closure_hours"][priority_key]
                elif ola_config.get("closure_hours", {}).get("default") is not None:
                    closure = ola_config["closure_hours"]["default"]
            return pickup, closure

        base_title = f"Task: {step.title if hasattr(step, 'title') else step.step_type}"
        created_tasks = []
        for idx, (user_id, group_id) in enumerate(assignments):
            ola_pickup_target, ola_closure_target = await _ola_targets(group_id)
            task_custom = {}
            if policy:
                task_custom = {
                    "approval_policy_index": idx,
                    "approval_policy_total": len(assignments),
                    "approval_policy_mode": policy["mode"],
                }
            task = Task(
                workflow_run_id=run.id,
                step_id=step.id,
                title=base_title,
                description=definition.get("description", ""),
                status="open",
                assigned_to_user_id=user_id,
                assigned_group_id=group_id,
                form_id=form_id,
                task_data=dict(task_data),
                result_data={},
                custom_data=task_custom,
                priority=run.priority,
                ola_pickup_target_hours=ola_pickup_target,
                ola_closure_target_hours=ola_closure_target,
                tenant_id=run.tenant_id,
            )
            db.add(task)
            await db.flush()
            created_tasks.append(task)

        # Mark step instance as completed (but workflow pauses here)
        instance.status = "completed"
        task_ids = [t.id for t in created_tasks]
        if policy:
            instance.output_data = {
                "task_id": task_ids[0],
                "task_ids": task_ids,
                "status": "pending_human_action",
                "approval_mode": policy["mode"],
                "required_approvals": policy["required_approvals"],
                "total_approvals": len(task_ids),
                "approval_progress": {
                    "approved": 0,
                    "rejected": 0,
                    "completed": 0,
                    "total": len(task_ids),
                },
            }
        else:
            instance.output_data = {"task_id": task_ids[0], "status": "pending_human_action"}
        instance.completed_at = datetime.utcnow()

        run.input_data = {**(run.input_data or {}), **instance.output_data}
        # Mark workflow as waiting on human action (resume continues from here)
        run.status = "waiting"

        # Notify direct assignees that they have a new task (Feature-Plan §2.3).
        for task, (user_id, _) in zip(created_tasks, assignments):
            if not user_id:
                continue
            from app.models.auth import User
            from app.services.notification_service import notify

            user = (
                await db.execute(select(User).where(User.id == user_id))
            ).scalar_one_or_none()
            await notify(
                db,
                user,
                type="task_assigned",
                title=f"Task assigned: {task.title}",
                message="You have been assigned a task in a running workflow.",
                related_entity_type="task",
                related_entity_id=task.id,
            )

        await db.commit()

        logger.info(
            f"Created {len(created_tasks)} task(s) for step {step.id}, workflow paused at human step"
        )

        # Return False to pause workflow execution
        return False

    async def resume_workflow(self, run_id: int):
        """Resume a paused workflow after task completion (P3.2).

        Supports both legacy single-task human steps and multi-approver
        ``approval_policy`` steps. A policy step only releases the run once the
        configured approval quorum is decided.
        """
        async with async_session_factory() as db:
            stmt = select(WorkflowRun).where(WorkflowRun.id == run_id)
            result = await db.execute(stmt)
            run = result.scalar_one_or_none()

            if not run or run.status != "waiting":
                logger.warning(f"Cannot resume workflow run {run_id}: not in waiting state (status={run.status if run else 'None'})")
                return

            # Find the workflow
            workflow_stmt = select(Workflow).where(Workflow.id == run.workflow_id)
            workflow_result = await db.execute(workflow_stmt)
            workflow = workflow_result.scalar_one_or_none()

            if not workflow:
                logger.error(f"Workflow {run.workflow_id} not found for run {run_id}")
                return

            # Get all step instances for this run
            instances_stmt = select(StepInstance).where(StepInstance.workflow_run_id == run_id)
            instances_result = await db.execute(instances_stmt)
            step_instances = instances_result.scalars().all()

            waiting_resolved = False
            now = datetime.utcnow()

            for instance in step_instances:
                if instance.status != "completed":
                    continue
                out = instance.output_data or {}
                if out.get("status") != "pending_human_action":
                    continue

                policy_task_ids = out.get("task_ids")
                if policy_task_ids:
                    task_rows = (await db.execute(
                        select(Task).where(
                            Task.workflow_run_id == run_id,
                            Task.step_id == instance.step_id,
                            Task.id.in_(policy_task_ids),
                        )
                    )).scalars().all()
                    total = int(out.get("total_approvals") or len(policy_task_ids) or len(task_rows))
                    required = int(out.get("required_approvals") or 1)
                    mode = out.get("approval_mode") or "quorum"
                    completed_tasks = [t for t in task_rows if t.status == "completed"]
                    approved = sum(
                        1 for t in completed_tasks
                        if str((t.result_data or {}).get("approval_decision", "")).strip().lower() == "approved"
                    )
                    rejected = len(completed_tasks) - approved
                    progress = {
                        "approved": approved,
                        "rejected": rejected,
                        "completed": len(completed_tasks),
                        "total": total,
                    }

                    decision = None
                    if approved >= required:
                        decision = "approved"
                    elif rejected >= (total - required + 1):
                        decision = "rejected"
                    elif len(completed_tasks) >= total:
                        decision = "rejected"

                    if decision is None:
                        instance.output_data = {
                            **out,
                            "approval_progress": progress,
                        }
                        logger.info(
                            f"Approval policy for step {instance.step_id} still waiting: "
                            f"{approved}/{required} approvals, {rejected} rejections"
                        )
                        continue

                    notes = []
                    approval_results = []
                    for t in completed_tasks:
                        rd = t.result_data or {}
                        note = rd.get("approval_notes")
                        if note:
                            notes.append(str(note))
                        approval_results.append({
                            "task_id": t.id,
                            "assigned_to_user_id": t.assigned_to_user_id,
                            "assigned_group_id": t.assigned_group_id,
                            "decision": str(rd.get("approval_decision", "")).strip().lower() or "unknown",
                            "notes": note or "",
                        })

                    aggregate = {
                        "approval_decision": decision,
                        "approval_notes": "; ".join(notes),
                        "approval_policy": mode,
                        "required_approvals": required,
                        "total_approvals": total,
                        "approvals": approved,
                        "rejections": rejected,
                        "approval_results": approval_results,
                    }

                    # Decision reached: close any outstanding approval tasks so they
                    # cannot be acted on after the policy has completed.
                    for t in task_rows:
                        if t.status in ("open", "review", "owned"):
                            t.status = "closed"
                            t.closed_at = now
                            t.updated_at = now
                            t.custom_data = {
                                **(t.custom_data or {}),
                                "reason": "approval_policy_decided",
                            }

                    instance.output_data = {
                        **out,
                        "task_result": aggregate,
                        "status": "task_completed",
                        "approval_progress": {**progress, "decision": decision},
                        "approval_decision": decision,
                    }
                    instance.completed_at = now
                    run.input_data = {**(run.input_data or {}), **aggregate}
                    waiting_resolved = True
                    logger.info(
                        f"Approval policy for step {instance.step_id} decided {decision}: "
                        f"{approved}/{required} approvals, {rejected} rejections"
                    )
                    continue

                # Legacy single-task human step: advance only when a completed task exists.
                task_stmt = select(Task).where(
                    Task.workflow_run_id == run_id,
                    Task.step_id == instance.step_id,
                    Task.status == "completed",
                ).order_by(Task.id.desc())
                task_result = await db.execute(task_stmt)
                task = task_result.scalars().first()

                if task:
                    instance.output_data = {
                        **out,
                        "task_result": task.result_data,
                        "status": "task_completed",
                    }
                    instance.completed_at = now
                    run.input_data = {**(run.input_data or {}), **(task.result_data or {})}
                    waiting_resolved = True
                    logger.info(f"Updated step instance {instance.id} output with task result")

            # In a split deployment the API process hands the resumed run back
            # to the durable queue: set it pending so a worker claims it.
            from app.core.config import role_runs_workflows

            hand_to_workers = waiting_resolved and not role_runs_workflows(settings.process_role)
            if hand_to_workers:
                run.status = "pending"
                run.claimed_by = None
                run.heartbeat_at = None

            await db.commit()

            if not waiting_resolved:
                logger.info(f"Workflow run {run_id} still waiting; no approval decision reached")
                return

            logger.info(f"Resuming workflow run {run_id} with {len(step_instances)} step instances")

            # Re-execute the workflow in the background (engine finding 5:
            # the remaining steps must not run inline in the caller's HTTP
            # request). The run stays "waiting" until _execute_workflow claims
            # it atomically, so two concurrent resumes cannot both run steps.
            # In a split deployment _spawn_run leaves it pending for workers.
            self._spawn_run(run_id)

    async def _execute_branching(self, db, run, run_id: int, workflow: Workflow, step_instances):
        """Execute a workflow following explicit connections.

        Deprecated in favour of :meth:`_execute_branching_sync`; retained for
        backward compatibility and now delegates to the synchronous implementation.
        Branches are executed sequentially (not concurrently) to avoid per-path DB
        session management issues; the ``visited`` set guarantees each step runs at
        most once per run.
        """
        await self._execute_branching_sync(db, run, run_id, workflow, step_instances)

    async def _execute_branching_sync(
        self, db, run, run_id: int, workflow: Workflow, step_instances, _loop_depth: int = 0
    ):
        """Execute a workflow following explicit connections with TRUE PARALLEL execution
        and true fan-in synchronization (G1).

        Independent branches run concurrently via asyncio; a converging step waits for
        ALL of its predecessors to complete before running (fan-in) and runs at most
        once per run (DAG semantics). This replaces the old sequential depth-first
        traversal, which ran branches one after another and — because it shared a
        ``visited`` set — executed a converging step on the *first* path that reached
        it, silently dropping every other branch.

        Model (event-driven DAG scheduler, all state below is shared via closure):

        * Each node has a predecessor counter initialized to its static predecessor
          count. A predecessor "releases" a successor (decrements its counter) when it
          resolves — whether it executed, was skipped/disabled, or was an orphaned
          branch that never ran.
        * A node becomes runnable when its counter hits zero AND it was actually reached
          by at least one predecessor (or is a wired start node).
        * Orphaned nodes (all predecessors resolved but none routed to them) still
          release their own successors, so counters can never deadlock.
        * Resume-aware: instances already in a terminal state (from a prior partial run)
          are "pre-resolved" — their successors are released up front — so the live
          scheduler only drives the not-yet-run portion of the graph.
        """
        instance_lookup = {inst.step_id: inst for inst in step_instances}
        step_lookup = {s.id: s for s in workflow.steps}

        # In-memory coordination state shared across all concurrent branch tasks. Each
        # task runs on its own AsyncSession (see note in _RunCtx); this object is the
        # single source of truth for accumulated input (fan-in) and run status.
        ctx = _RunCtx(run)
        # step_id -> StepInstance.db id, so each task can load its own instance copy.
        step_to_inst_id = {sid: inst.id for sid, inst in instance_lookup.items()}

        config = workflow.config or {}
        start_ids = set(i for i in config.get("start_step_ids", []) if i in instance_lookup)

        # Static successor map (a SUPERSET of the actually-taken targets). Using a
        # superset guarantees every real predecessor releases each successor exactly
        # once -> no deadlock even when condition branches drop some edges.
        static_succ = {sid: self._static_targets(step_lookup[sid]) for sid in instance_lookup}

        # Bounded loops: a route with max_traversals that points back into a cycle
        # must not count as an ordinary predecessor (it would block the cycle's
        # first entry and deadlock fan-in counters). It is handled explicitly when
        # the route is actually taken.
        def _reachable_from(start):
            seen = set()
            stack = [start]
            while stack:
                n = stack.pop()
                if n in seen:
                    continue
                seen.add(n)
                for nxt in static_succ.get(n, ()):
                    if nxt not in seen:
                        stack.append(nxt)
            return seen

        cycle_edges: set = set()
        for sid, step in step_lookup.items():
            routes, _ = self._normalize_condition(step)
            for route in routes:
                target = route.get("target_step_id")
                if target is None or route.get("max_traversals") is None:
                    continue
                if target == sid or sid in _reachable_from(target):
                    cycle_edges.add((sid, target))

        counter_succ = {
            sid: tuple(t for t in succs if (sid, t) not in cycle_edges)
            for sid, succs in static_succ.items()
        }
        loop_counts = (run.custom_data or {}).get("loop_traversals")
        if not isinstance(loop_counts, dict):
            loop_counts = {}
        else:
            loop_counts = dict(loop_counts)
        loop_state = {"changed": False, "requests": []}

        # Static reachability from the wired start nodes, so a dangling predecessor that
        # points at a reachable node (but is itself unreachable) is not counted — it
        # would never resolve and would deadlock the counter.
        reachable = self._static_reachable(start_ids, static_succ)

        preds = {
            tid: [pid for pid in counter_succ
                  if tid in counter_succ.get(pid, ()) and pid in reachable]
            for tid in instance_lookup
        }

        counter = {tid: len(preds[tid]) for tid in instance_lookup}
        reached = {tid: set() for tid in instance_lookup}
        executed = {tid: False for tid in instance_lookup}
        created = {tid: False for tid in instance_lookup}
        resolved: set[int] = set()
        tasks: dict = {}

        async def spawn(tid):
            if created.get(tid) or tid not in reachable or tid in resolved:
                return
            created[tid] = True
            # ``dag_step`` is the nested closure defined below (it closes over db/run/
            # run_id and all the shared state dicts); it is NOT a method on self.
            tasks[tid] = asyncio.create_task(dag_step(tid))

        async def control_state(tdb):
            """T4.2: return "paused"/"cancelled" when the run row asks for a stop."""
            res = await tdb.execute(
                select(WorkflowRun.status, WorkflowRun.custom_data).where(WorkflowRun.id == run_id)
            )
            row = res.first()
            if row is None:
                return None
            status, custom = row
            if status in ("cancelled", "timeout"):
                return status
            if (custom or {}).get("pause_requested"):
                return "paused"
            return None

        async def handle_ready(succ):
            """Called when ``succ``'s predecessor counter has just hit zero."""
            # Engine items 3/8: "waiting" (open human step) and "failed" (a
            # sibling failed and compensation is running) stop the scheduler.
            if ctx.status in ("waiting", "paused", "cancelled", "timeout", "failed"):
                return
            if succ in resolved or executed[succ] or counter[succ] != 0:
                return
            # Runnable only if it was actually reached, or it is a wired start node.
            if succ in start_ids or reached[succ]:
                await spawn(succ)
            else:
                # Orphaned branch (all predecessors resolved but none routed here). It
                # must still release its own successors so their counters can reach zero.
                for s2 in counter_succ.get(succ, ()):
                    if s2 not in counter:
                        continue
                    counter[s2] -= 1
                    if counter[s2] == 0:
                        await handle_ready(s2)

        async def release(tid, route):
            """Decrement each static successor's predecessor counter, mark successors that
            were actually routed to as ``reached``, and spawn/handle any that become
            runnable (counter hit zero). Shared by live execution, disabled-step skip, and
            resume-aware pre-resolution so fan-in counting stays consistent everywhere."""
            for succ in counter_succ.get(tid, ()):
                if succ not in counter:
                    continue
                if succ in route:
                    reached[succ].add(tid)
                counter[succ] -= 1
                if counter[succ] == 0:
                    await handle_ready(succ)

        async def cancel_siblings():
            """Cancel every other running branch task (engine item 8).

            Called before compensation runs so a sibling branch that is still in
            flight cannot keep sending side effects or commit after compensation.
            """
            me = asyncio.current_task()
            victims = [t for t in tasks.values() if t is not me and not t.done()]
            for t in victims:
                t.cancel()
            if victims:
                await asyncio.gather(*victims, return_exceptions=True)

        async def handle_bounded_route(step_id, step, input_data, route, route_meta, instance=None, tdb=None):
            """Count a bounded route and intercept cycle re-entry for a new scheduler pass.

            Returns True when the route was intercepted as a bounded loop request.
            """
            if route_meta is None:
                return False
            key = route_meta["key"]
            loop_counts[key] = int(loop_counts.get(key, 0) or 0) + 1
            loop_state["changed"] = True
            target = route_meta["target"]
            if (step_id, target) not in cycle_edges:
                return False
            loop_state["requests"].append({"source": step_id, "target": target, "route": route})
            if instance is not None:
                self._record_route_instance(instance, target)
            if tdb is not None:
                await tdb.commit()
            return True

        async def dag_step(step_id):
            """Execute a single node of the DAG (one asyncio task). Runs concurrently
            with sibling nodes on its OWN database session, so concurrent commits can't
            corrupt a shared session's transaction state. Fan-in synchronization is
            provided by the caller via the predecessor counter before this task spawns."""
            instance_id = step_to_inst_id.get(step_id)
            if instance_id is None:
                return

            async with async_session_factory() as tdb:
                # Load a fresh copy of this instance for this branch's session.
                instance = await tdb.get(StepInstance, instance_id)
                step = step_lookup.get(step_id)  # read-only; definition never changes
                if instance is None or step is None:
                    return
                executed[step_id] = True

                # Timeout guard (checked per step, like the sequential model).
                if await self._check_timeout(tdb, ctx):
                    return

                # T4.2: stop before running this node when a pause/cancel was requested.
                ctrl = await control_state(tdb)
                if ctrl in ("paused", "cancelled", "timeout"):
                    ctx.status = ctrl
                    return
                # Engine items 3/8: do not start further nodes once the run is
                # waiting on a human task, failed or compensating.
                if ctx.status in ("waiting", "paused", "cancelled", "timeout", "failed"):
                    return

                # Resume-aware: a step already in a terminal state is resolved without
                # re-running; replay its routes so successors can be released.
                if instance.status in ("completed", "skipped"):
                    if step.step_type in ("human_task", "approval") and not await self._human_task_resolved(tdb, run_id, step.id):
                        ctx.status = "waiting"
                        await tdb.commit()
                        return
                    # Re-evaluate the route exactly as a fresh execution would (raises on
                    # a bad/empty condition route, which fails the run).
                    route, route_meta = self._select_route_targets(step, ctx.input_data, loop_counts)
                    if await handle_bounded_route(step_id, step, ctx.input_data, route, route_meta, instance=instance, tdb=tdb):
                        return
                    await release(step_id, route)
                    return

                # Skip disabled steps — mark skipped but still propagate along routes.
                if not step.is_enabled:
                    instance.status = "skipped"
                    instance.output_data = {"skipped_reason": "step_disabled"}
                    instance.completed_at = datetime.utcnow()
                    await tdb.commit()
                    route, route_meta = self._select_route_targets(step, ctx.input_data, loop_counts)
                    if await handle_bounded_route(step_id, step, ctx.input_data, route, route_meta, instance=instance, tdb=tdb):
                        return
                    for t in route:
                        self._record_route_instance(instance, t)
                    await release(step_id, route)
                    return

                # Merge accumulated run data into this step's input (fan-in: a converging
                # step sees every predecessor's outputs, since each merged into
                # ctx.input_data before releasing it).
                instance.input_data = {**(instance.input_data or {}), **ctx.input_data, "_workflow_run_id": ctx.id}

                try:
                    outcome = await self._execute_single_step(
                        tdb, ctx, instance, step,
                        allowed_failure_targets=set(instance_lookup) - {step_id},
                    )
                except asyncio.CancelledError:
                    # Engine item 8: a sibling branch failed and cancelled us. Put
                    # this step back to pending so it is not left stuck as running.
                    try:
                        await tdb.rollback()
                        fresh = await tdb.get(StepInstance, instance_id)
                        if fresh is not None and fresh.status == "running":
                            fresh.status = "pending"
                            fresh.error_message = "Interrupted by sibling branch failure"
                            fresh.retry_count = 0
                            await tdb.commit()
                    except Exception:
                        pass
                    raise
                if outcome.status in ("paused", "cancelled", "timeout"):
                    # Human task / pause request / cancellation / timeout: stop.
                    # No compensation (the step itself did not complete).
                    return
                if outcome.status == "failed":
                    # G6: a step failed — stop sibling branches first, then compensate
                    # every step that completed before it (reverse order). The failure
                    # already set ctx.status; guard with ctx.compensating so
                    # compensation runs once even if siblings also fail.
                    if not ctx.compensating:
                        ctx.compensating = True
                        await cancel_siblings()
                        await self._run_compensations(tdb, ctx, ctx.comp_log)
                    return
                if outcome.handled and outcome.failure_target is not None:
                    # M6: route to the error handler instead of failing the run.
                    # Do not release the ordinary successors, and do not compensate
                    # earlier steps — recovery belongs to the handler subgraph.
                    self._record_route(instance, [outcome.failure_target])
                    await tdb.commit()
                    await release(step_id, [outcome.failure_target])
                    return

                # G6: register a compensating transaction for this completed step, but
                # stop accepting new ones once compensation has begun.
                if not ctx.compensating:
                    ctx.comp_log.append({
                        "instance": instance,
                        "step": step,
                        "executor": self.step_executors.get(step.step_type),
                        "input_data": dict(instance.input_data or {}),
                        "step_definition": step.definition,
                        "output_data": instance.output_data or {},
                    })

                # Record the route taken for the run inspector, then release successors.
                # _get_targets raises ValueError on a bad/empty condition route, which
                # fails the run — matching the sequential model's behavior.
                route, route_meta = self._select_route_targets(step, ctx.input_data, loop_counts)
                if await handle_bounded_route(step_id, step, ctx.input_data, route, route_meta, instance=instance, tdb=tdb):
                    return
                self._record_route(instance, route)
                await tdb.commit()
                await release(step_id, route)

        # --- Resume-aware pre-resolution: replay already-terminal instances so the live
        #     scheduler only has to drive the not-yet-run portion of the graph. Replay a
        #     completed instance's output back into ctx.input_data so a converging step
        #     still sees every predecessor's outputs after a resume (fan-in). ---
        # Engine item 3: a completed human_task/approval instance whose task is
        # still open is NOT resolved. Before, pre-resolution released its
        # successors and started the downstream steps before the human acted.
        # Scan first so no sibling branch starts while the run is waiting.
        unresolved_human: Set[int] = set()
        for inst in step_instances:
            if inst.status not in ("completed", "skipped"):
                continue
            step = step_lookup.get(inst.step_id)
            if step is None:
                continue
            if step.step_type in ("human_task", "approval") and not await self._human_task_resolved(
                db, run_id, inst.step_id
            ):
                unresolved_human.add(inst.step_id)
                resolved.add(inst.step_id)
        if unresolved_human:
            ctx.status = "waiting"

        for inst in step_instances:
            if inst.status not in ("completed", "skipped"):
                continue
            if inst.step_id in unresolved_human:
                continue
            resolved.add(inst.step_id)
            step = step_lookup.get(inst.step_id)
            if step is None:
                continue
            if inst.output_data:
                ctx.input_data = {**ctx.input_data, **(inst.output_data or {})}
            route, route_meta = self._select_route_targets(step, ctx.input_data, loop_counts)
            if await handle_bounded_route(inst.step_id, step, ctx.input_data, route, route_meta, instance=inst):
                # A cycle re-entry was found while replaying already-completed steps.
                # Stop pre-resolution; the outer pass will reset the cycle and run again.
                break
            await release(inst.step_id, route)

        # --- Kick off the wired start nodes. ---
        if not loop_state["requests"]:
            for sid in start_ids:
                await handle_ready(sid)

        # --- Await everything, including tasks spawned while others run. ---
        while True:
            pending = [t for t in tasks.values() if not t.done()]
            if not pending:
                break
            results = await asyncio.gather(*pending, return_exceptions=True)
            # A step failure/route error is recorded on ``ctx`` (or raised) inside
            # dag_step; surface any unexpected exception so it isn't silently swallowed.
            for r in results:
                if isinstance(r, Exception) and not isinstance(r, asyncio.CancelledError):
                    raise r

        # --- Sync the in-memory coordination state back onto the ORM run so the caller's
        #     finalize (status -> completed, completed_at, error, SLA, output_data) sees it.
        #     These were written on the shared _RunCtx by the branch tasks (each task has
        #     its own session), so they must be copied back before the caller commits. ---
        run.status = ctx.status
        run.input_data = ctx.input_data
        run.error_message = ctx.error_message

        if loop_state["changed"]:
            custom = dict(run.custom_data or {})
            custom["loop_traversals"] = dict(loop_counts)
            run.custom_data = custom

        # Bounded loop re-entry: reset the cycle steps and run another graph pass.
        # The safety cap prevents a malformed workflow from looping forever.
        if loop_state["requests"] and ctx.status not in ("waiting", "paused", "cancelled", "timeout", "failed"):
            if _loop_depth >= MAX_BOUNDED_LOOP_PASSES:
                raise ValueError(
                    f"Bounded loop exceeded the maximum of {MAX_BOUNDED_LOOP_PASSES} passes"
                )
            cycle_nodes: set = set()
            for req in loop_state["requests"]:
                cycle_nodes |= self._cycle_nodes(req["source"], req["target"], static_succ)
            # Reload fresh instance rows: branch tasks committed in their own
            # sessions, so this session's loaded instances may be stale.
            fresh_instances = (await db.execute(
                select(StepInstance)
                .where(StepInstance.workflow_run_id == run_id)
                .execution_options(populate_existing=True)
            )).scalars().all()
            for inst in fresh_instances:
                if inst.step_id in cycle_nodes:
                    inst.status = "pending"
                    inst.completed_at = None
                    inst.started_at = None
                    inst.error_message = ""
                    inst.retry_count = 0
                    inst.output_data = {}
            run.status = "running"
            ctx.status = "running"
            await db.commit()
            return await self._execute_branching_sync(
                db, run, run_id, workflow, fresh_instances, _loop_depth=_loop_depth + 1
            )

        if loop_state["changed"]:
            await db.commit()

        # T4.2: consume an applied pause request and remember when the run paused
        # (the timeout clock is extended by the paused time on resume).
        if ctx.status == "paused":
            # Refresh first: another session recorded the pause request (and its
            # audit entry) in custom_data after this session loaded the run.
            await db.refresh(run, attribute_names=["custom_data"])
            custom = dict(run.custom_data or {})
            custom.pop("pause_requested", None)
            custom["paused_at"] = datetime.now(timezone.utc).isoformat()
            run.custom_data = custom

        # G6: surface the compensation audit trail on the run for inspection.
        if ctx.compensations is not None:
            custom = dict(run.custom_data or {})
            custom["compensations"] = ctx.compensations
            run.custom_data = custom

        # --- Mark anything never reached as skipped (matches prior behavior). ---
        # ``executed`` is a dict keyed by step id with a False value for steps that never
        # ran, so the check must read the *value* (``not executed[...]``), not test key
        # presence (every id is always a key).
        finalized = False
        if run.status not in ("paused", "cancelled", "waiting"):
            for inst in step_instances:
                if inst.status == "pending" and not executed.get(inst.step_id, False) and inst.step_id not in resolved:
                    inst.status = "skipped"
                    inst.completed_at = datetime.utcnow()
                    finalized = True
        if finalized:
            await db.commit()

    def _record_route_instance(self, instance, target):
        """Record a single route_taken target on an instance's custom_data."""
        custom = dict(instance.custom_data or {})
        taken = list(custom.get("route_taken") or [])
        if int(target) not in taken:
            taken.append(int(target))
        custom["route_taken"] = taken
        instance.custom_data = custom

    def _static_targets(self, step) -> tuple:
        """Return the static (potential) successor step ids of ``step`` — a superset of
        what :meth:`_get_targets` can return at runtime. Over-approximating is safe: it
        only makes a node wait for predecessors that will resolve anyway."""
        d = step.definition or {}
        ids: set = set()
        # Any step type can route on its result (approval, human_task, condition):
        # routes[] plus default_target_step_id are real graph edges. Omitting them
        # makes the scheduler treat the routed branch as unreachable and drop it.
        for r in d.get("routes") or []:
            t = r.get("target_step_id")
            if t is not None:
                ids.add(t)
        default_target = d.get("default_target_step_id")
        if default_target is not None:
            ids.add(default_target)
        for key in ("on_true", "on_false"):
            if d.get(key) is not None:
                ids.add(d[key])
        ids.update(d.get("next_step_ids") or [])
        if d.get("next_step_id") is not None:
            ids.add(d["next_step_id"])
        # M6: the on-failure edge must be part of the static graph, otherwise the
        # fan-in predecessor counter never includes it and the handler can't be
        # released without deadlocking the scheduler.
        failure_target = d.get("on_failure_target_step_id")
        if failure_target is not None:
            target = int(failure_target)
            if target != getattr(step, "id", None):
                ids.add(target)
        return tuple(i for i in ids if i is not None)

    @staticmethod
    def _static_reachable(start_ids, static_succ) -> set:
        """Set of step ids reachable from ``start_ids`` over the static successor map."""
        seen: set = set()
        stack = list(start_ids)
        while stack:
            sid = stack.pop()
            if sid in seen:
                continue
            seen.add(sid)
            for nxt in static_succ.get(sid, ()):
                if nxt not in seen:
                    stack.append(nxt)
        return seen

    @staticmethod
    def _route_max_traversals(route: Dict[str, Any]) -> Optional[int]:
        """Validate and return a route's ``max_traversals`` limit, if any."""
        if not isinstance(route, dict) or route.get("max_traversals") is None:
            return None
        raw = route.get("max_traversals")
        if isinstance(raw, bool):
            raise ValueError("route max_traversals must be a positive integer")
        try:
            if isinstance(raw, float):
                if not raw.is_integer():
                    raise ValueError
                value = int(raw)
            elif isinstance(raw, int):
                value = raw
            elif isinstance(raw, str) and raw.strip().isdigit():
                value = int(raw.strip())
            else:
                raise ValueError
        except (TypeError, ValueError):
            raise ValueError(f"route max_traversals must be a positive integer (got {raw!r})")
        if value < 1:
            raise ValueError(f"route max_traversals must be a positive integer (got {raw!r})")
        return value

    def _select_route_targets(
        self,
        step: WorkflowStep,
        input_data: Dict[str, Any],
        loop_counts: Optional[Dict[str, Any]] = None,
    ) -> tuple[List[int], Optional[Dict[str, Any]]]:
        """Return ``(targets, loop_route)`` for a step.

        ``loop_route`` is set only when a route with ``max_traversals`` matched.
        When the route's run-level traversal count is already at the limit, that
        route is skipped and normal route/default evaluation continues.
        """
        d = step.definition or {}
        routes, default = self._normalize_condition(step)
        has_routes = bool(routes) or default is not None or "routes" in d or "default_target_step_id" in d
        if step.step_type == "condition" or has_routes:
            for idx, route in enumerate(routes):
                expr = route.get("expression") or ""
                target = route.get("target_step_id")
                limit = self._route_max_traversals(route)
                if not expr:
                    raise ValueError(
                        "Condition step has an empty expression in a route "
                        f"(target_step_id={target}). Use default_target_step_id for "
                        "an unconditional route."
                    )
                if target is not None and self._evaluate_condition(expr, input_data):
                    if limit is not None:
                        key = f"{getattr(step, 'id', None)}:{target}:{idx}"
                        used = 0
                        if isinstance(loop_counts, dict):
                            try:
                                used = int(loop_counts.get(key, 0) or 0)
                            except (TypeError, ValueError):
                                used = 0
                        if isinstance(loop_counts, dict) and used >= limit:
                            continue
                        return [target], {
                            "key": key,
                            "target": target,
                            "route_index": idx,
                            "max_traversals": limit,
                        }
                    return [target], None
            if default is not None:
                return [default], None
            if step.step_type in ("condition", "ai_condition"):
                return [], None
            # For approval/human_task steps with routes but no match and no
            # default, fall through to plain next-step links if any exist.
        ids = d.get("next_step_ids") or []
        if not ids and d.get("next_step_id"):
            ids = [d["next_step_id"]]
        return [i for i in ids], None

    def _get_targets(
        self,
        step: WorkflowStep,
        input_data: Dict[str, Any],
        loop_counts: Optional[Dict[str, Any]] = None,
    ) -> List[int]:
        """Return the target step ids a step connects to based on its definition."""
        targets, _ = self._select_route_targets(step, input_data, loop_counts)
        return targets

    @staticmethod
    def _cycle_nodes(source: int, target: int, static_succ: Dict[int, tuple]) -> set:
        """Return nodes on the cycle between ``source`` and ``target`` (inclusive)."""
        def reachable(start):
            seen = set()
            stack = [start]
            while stack:
                sid = stack.pop()
                if sid in seen:
                    continue
                seen.add(sid)
                for nxt in static_succ.get(sid, ()):
                    if nxt not in seen:
                        stack.append(nxt)
            return seen

        reverse = {sid: set() for sid in static_succ}
        for sid, succs in static_succ.items():
            for nxt in succs:
                if nxt in reverse:
                    reverse[nxt].add(sid)
        ancestors = set()
        stack = [source]
        while stack:
            sid = stack.pop()
            if sid in ancestors:
                continue
            ancestors.add(sid)
            for prev in reverse.get(sid, ()):
                if prev not in ancestors:
                    stack.append(prev)
        return (reachable(target) & ancestors) | {target, source}

    def _record_route(self, instance: StepInstance, targets) -> None:
        """Record which target step ids an instance routed to (run inspector)."""
        if instance is None:
            return
        custom = dict(instance.custom_data or {})
        custom["route_taken"] = [int(t) for t in targets]
        instance.custom_data = custom

    def _linear_next(self, instances, current) -> List[int]:
        """Target step id of the next instance in linear (position) order."""
        ordered = sorted(
            (i.position or 0, i) for i in instances
        )
        current_pos = current.position or 0
        for pos, inst in ordered:
            if pos > current_pos and inst.step_id is not None:
                return [inst.step_id]
        return []

    def _normalize_condition(self, step: WorkflowStep) -> tuple:
        """Return (routes, default) for a condition step.

        Model B (designer): routes[] each {expression, target_step_id} plus an
        optional default_target_step_id. Legacy shapes are backfilled:
        step-level condition_expr + definition.on_true/on_false, and Model A
        definition.expression (ai_service). Backfilled routes are re-evaluated
        every run, so a legacy on_true/on_false without an expression becomes an
        empty-expression error rather than a silent always-true branch.
        """
        d = step.definition or {}
        routes = [dict(r) for r in d.get("routes") or []]
        default = d.get("default_target_step_id")
        if routes:
            return routes, default
        expr = (step.condition_expr or "").strip() or d.get("expression")
        on_true = d.get("on_true")
        on_false = d.get("on_false")
        if on_true is not None or on_false is not None:
            routes = [{"expression": expr or "", "target_step_id": on_true}]
            if on_false is not None and default is None:
                default = on_false
        elif expr:
            routes = [{"expression": expr, "target_step_id": None}]
        return routes, default

    def _evaluate_condition(self, condition_expr: str, data: Dict[str, Any]) -> bool:
        """Evaluate a condition expression with the shared safe AST evaluator.

        Low finding: this used to be a second, drifted copy of the evaluator in
        ``app/services/safe_eval.py`` (neither short-circuited and/or). Both
        paths now use the same code, so condition, calculation and AI-condition
        steps behave the same.
        """
        from app.services.safe_eval import safe_eval

        try:
            return bool(safe_eval(condition_expr, data))
        except Exception as e:
            raise ValueError(
                f"Condition evaluation failed for expression {condition_expr!r}: "
                f"{type(e).__name__}: {e}"
            ) from e

    async def _human_task_resolved(self, db, run_id: int, step_id: int) -> bool:
        """Check if a human task is resolved (completed or closed). For resume to work properly."""
        stmt = select(Task).where(Task.workflow_run_id == run_id, Task.step_id == step_id)
        result = await db.execute(stmt)
        tasks = result.scalars().all()
        if not tasks:
            # No task found — treat as resolved (no human action needed)
            return True
        return all(t.status in ("completed", "closed") for t in tasks)


# Module-level shared engine instance.
#
# ``tasks.py`` (resume-after-reopen) and ``step_executors.py`` (SubWorkflowExecutor)
# both do ``from app.services.workflow_engine import workflow_engine`` and then call
# e.g. ``workflow_engine.resume_workflow(...)`` / ``workflow_engine.trigger_workflow(...)``.
# This singleton is that name; without it those imports raise ImportError. It is safe
# to build here at import time: ``__init__`` only registers the built-in step executors
# (which import back into this module lazily, inside methods, so there is no
# circular-import cycle), and the engine is effectively stateless across runs -- every
# public method receives its own ``db`` session.
workflow_engine = WorkflowEngine()
