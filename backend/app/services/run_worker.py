"""Durable run queue and worker model (findings section 6).

Workflow runs are stored as ``workflow_runs`` rows in status ``pending``.
Each API/worker process runs one :class:`RunWorker`. It polls the queue,
claims the oldest eligible pending run with ``SELECT ... FOR UPDATE SKIP
LOCKED`` (Postgres; other dialects fall back to a conditional update), and
starts the engine task for it. The engine's per-run advisory lock and atomic
status claim still protect against duplicate execution.

The worker also enforces optional per-workflow and per-tenant concurrency
limits before it claims a run. ``claimed_by`` and ``heartbeat_at`` on the run
row show the owning worker and its last heartbeat. On shutdown the worker
stops claiming new runs and the application waits for active runs to finish
(see ``WorkflowEngine.drain_running_runs``).
"""
import asyncio
import logging
import os
import socket
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, or_, select, update

from app.core.config import settings
from app.models.schemas import WorkflowRun

logger = logging.getLogger(__name__)

# Statuses that are waiting to be picked up by a worker. ``waiting`` runs are
# paused on a human task and are resumed by resume_workflow, not by polling.
QUEUE_STATUS = "pending"


class RunWorker:
    """Claim pending workflow runs and start them in this process."""

    def __init__(
        self,
        engine=None,
        *,
        worker_id: str | None = None,
        poll_seconds: float | None = None,
        max_concurrent: int | None = None,
        session_factory=None,
        tenant_ids: list[int] | None = None,
    ):
        self._engine = engine
        self.worker_id = worker_id or (
            f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
        )
        self._poll_seconds = float(
            poll_seconds if poll_seconds is not None else settings.run_worker_poll_seconds
        )
        self._max_concurrent = max(
            1,
            int(
                max_concurrent
                if max_concurrent is not None
                else settings.run_worker_max_concurrent
            ),
        )
        self._session_factory = session_factory
        # Per-tenant pools: a dedicated worker claims only its tenants; a shared
        # worker skips tenants that have dedicated workers. Empty = one shared
        # pool for all tenants (the default).
        if tenant_ids is None:
            tenant_ids = getattr(settings, "worker_tenant_ids", None) or []
        self._tenant_ids = [int(t) for t in tenant_ids]
        self._dedicated_tenants = [
            int(t) for t in (getattr(settings, "dedicated_worker_tenants", None) or [])
        ]
        self._loop_task: asyncio.Task | None = None
        self._active: dict[int, asyncio.Task] = {}
        self._stopping = False
        self._wakeup = asyncio.Event()

    @property
    def active_run_ids(self):
        return list(self._active.keys())

    def _get_engine(self):
        if self._engine is not None:
            return self._engine
        from app.services.workflow_engine import workflow_engine
        return workflow_engine

    def _sessions(self):
        if self._session_factory is not None:
            return self._session_factory
        from app.core.database import async_session_factory
        return async_session_factory

    async def _has_capacity(self, db, workflow_id, tenant_id) -> bool:
        """Return False when a configured per-workflow/tenant limit is full."""
        workflow_limit = int(getattr(settings, "max_concurrent_runs_per_workflow", 0) or 0)
        if workflow_limit > 0 and workflow_id is not None:
            count = (
                await db.execute(
                    select(func.count())
                    .select_from(WorkflowRun)
                    .where(
                        WorkflowRun.status == "running",
                        WorkflowRun.workflow_id == workflow_id,
                    )
                )
            ).scalar_one()
            if count >= workflow_limit:
                return False
        tenant_limit = 0
        if tenant_id is not None:
            from app.models.tenancy import Tenant

            tenant = await db.get(Tenant, tenant_id)
            if tenant is not None:
                tenant_limit = int(getattr(tenant, "max_concurrent_runs", 0) or 0)
        if tenant_limit <= 0:
            tenant_limit = int(getattr(settings, "max_concurrent_runs_per_tenant", 0) or 0)
        if tenant_limit > 0 and tenant_id is not None:
            count = (
                await db.execute(
                    select(func.count())
                    .select_from(WorkflowRun)
                    .where(
                        WorkflowRun.status == "running",
                        WorkflowRun.tenant_id == tenant_id,
                    )
                )
            ).scalar_one()
            if count >= tenant_limit:
                return False
        return True

    async def claim_next_run(self) -> int | None:
        """Claim one eligible pending run for this worker, or return None.

        Locks one candidate row at a time with ``FOR UPDATE SKIP LOCKED`` on
        Postgres, so concurrent workers do not claim the same row and do not
        lock the whole queue. The claim sets ``claimed_by`` and ``heartbeat_at``
        and leaves the status ``pending``; the engine's atomic claim later moves
        it to ``running``. Runs skipped by a concurrency limit are excluded for
        the rest of this call.
        """
        if len(self._active) >= self._max_concurrent:
            return None
        excluded = []
        for _ in range(25):
            now = datetime.now(UTC)
            stale_seconds = int(getattr(settings, "run_heartbeat_stale_seconds", 120) or 120)
            stale_cutoff = now - timedelta(seconds=max(0, stale_seconds))
            unclaimed = or_(
                WorkflowRun.claimed_by.is_(None),
                WorkflowRun.heartbeat_at.is_(None),
                WorkflowRun.heartbeat_at < stale_cutoff,
            )
            async with self._sessions()() as db:
                stmt = (
                    select(
                        WorkflowRun.id,
                        WorkflowRun.workflow_id,
                        WorkflowRun.tenant_id,
                    )
                    .where(
                        WorkflowRun.status == QUEUE_STATUS,
                        unclaimed,
                        or_(
                            WorkflowRun.available_at.is_(None),
                            WorkflowRun.available_at <= now,
                        ),
                    )
                    .order_by(WorkflowRun.created_at.asc().nullsfirst(), WorkflowRun.id.asc())
                    .limit(1)
                )
                if excluded:
                    stmt = stmt.where(WorkflowRun.id.notin_(excluded))
                if self._tenant_ids:
                    # Dedicated tenant pool: claim only the assigned tenants.
                    stmt = stmt.where(WorkflowRun.tenant_id.in_(self._tenant_ids))
                elif self._dedicated_tenants:
                    # Shared pool: skip tenants served by dedicated workers.
                    stmt = stmt.where(
                        or_(
                            WorkflowRun.tenant_id.is_(None),
                            WorkflowRun.tenant_id.notin_(self._dedicated_tenants),
                        )
                    )
                try:
                    dialect = db.get_bind().dialect.name
                except Exception:  # noqa: BLE001 - dialect lookup is best effort
                    dialect = ""
                if dialect == "postgresql":
                    stmt = stmt.with_for_update(skip_locked=True)
                row = (await db.execute(stmt)).first()
                if row is None:
                    await db.rollback()
                    return None
                run_id, workflow_id, tenant_id = row
                if not await self._has_capacity(db, workflow_id, tenant_id):
                    excluded.append(run_id)
                    await db.rollback()
                    continue
                upd = await db.execute(
                    update(WorkflowRun)
                    .where(
                        WorkflowRun.id == run_id,
                        WorkflowRun.status == QUEUE_STATUS,
                        unclaimed,
                    )
                    .values(claimed_by=self.worker_id, heartbeat_at=now)
                )
                if upd.rowcount == 1:
                    await db.commit()
                    return run_id
                excluded.append(run_id)
                await db.rollback()
        return None

    async def process_once(self) -> int | None:
        """Claim one run and start it in the background."""
        if len(self._active) >= self._max_concurrent:
            return None
        run_id = await self.claim_next_run()
        if run_id is None:
            return None
        engine = self._get_engine()
        task = engine._spawn_run(run_id)
        self._active[run_id] = task

        def _done(finished, rid=run_id):
            self._active.pop(rid, None)
            self._wakeup.set()

        task.add_done_callback(_done)
        return run_id

    async def start(self) -> None:
        """Start the background polling loop."""
        self._stopping = False
        if self._loop_task is None or self._loop_task.done():
            self._loop_task = asyncio.create_task(self._run_loop())

    async def _run_loop(self) -> None:
        while not self._stopping:
            try:
                while not self._stopping and len(self._active) < self._max_concurrent:
                    claimed = await self.process_once()
                    if claimed is None:
                        break
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Run queue worker poll failed")
            if self._stopping:
                break
            try:
                await asyncio.wait_for(self._wakeup.wait(), timeout=self._poll_seconds)
            except TimeoutError:
                pass
            self._wakeup.clear()

    async def stop(self) -> None:
        """Stop claiming new runs (active runs are drained by the app)."""
        self._stopping = True
        self._wakeup.set()
        task, self._loop_task = self._loop_task, None
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception:
                logger.exception("Run queue worker loop failed on stop")


# Process-wide queue worker started by the API lifespan.
run_worker = RunWorker()
