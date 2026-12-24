"""
Tests for T5.2 — scheduler misfire/catch-up handling and a persistent (SQLAlchemy)
job store instead of APScheduler's default in-memory store.

Covers the two consequences called out in the finding:
  (1) jobs now carry a sensible ``misfire_grace_time`` + ``coalesce=True`` so a brief
      downtime does not silently drop a run or pile up a stale backlog;
  (2) jobs live in a persistent job store that survives a process restart and is
      shared across app instances (single-instance scheduling under horizontal scale).

The persistent-store tests use a temp file-backed SQLite store; the isolation/unit
tests build an in-memory store via ``SchedulerService._build_scheduler``.
"""
import asyncio
import os
import pickle
import tempfile
from datetime import datetime, timedelta

import pytest
from apscheduler.jobstores.sqlalchemy import SQLAlchemyJobStore
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.date import DateTrigger

from app.services.scheduler import (
    SchedulerService,
    DEFAULT_MISFIRE_GRACE_TIME,
    _run_scheduled_workflow,
)


# ---------------------------------------------------------------------------
# Job store type + misfire/coalesce on every registered job
# ---------------------------------------------------------------------------

def test_build_scheduler_uses_sqlalchemy_jobstore():
    svc = SchedulerService()
    try:
        sched = svc._build_scheduler("sqlite:///:memory:")
        stores = list(sched._jobstores.values())
        assert len(stores) == 1
        assert isinstance(stores[0], SQLAlchemyJobStore)
    finally:
        if sched.running:
            sched.shutdown(wait=False)


@pytest.mark.asyncio
async def test_monitors_carry_misfire_grace_and_coalesce(db_engine):
    """Every job registered by initialize() must have misfire grace + coalesce."""
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    svc = SchedulerService()
    svc.db_session_factory = async_sessionmaker(
        db_engine, class_=AsyncSession, expire_on_commit=False
    )
    svc.scheduler = svc._build_scheduler("sqlite:///:memory:")
    await svc.initialize(svc.db_session_factory)
    job_ids = {j.id for j in svc.scheduler.get_jobs()}
    # Both permanent monitors plus the T3.2 retention job are registered.
    assert {"sla_breach_monitor", "date_target_breach_monitor", "run_history_retention"} <= job_ids
    # Every job must carry a sensible (non-zero) misfire grace window and
    # coalesce=True, so a brief downtime never silently drops a run or piles up
    # a stale backlog. Different jobs may use different grace windows (e.g. the
    # daily retention job uses 3600s), so assert > 0 rather than an exact value.
    for job in svc.scheduler.get_jobs():
        assert job.misfire_grace_time > 0, job.id
        assert job.coalesce is True, job.id
    if svc.scheduler.running:
        svc.scheduler.shutdown(wait=False)


def test_default_misfire_grace_is_positive():
    # A brief downtime should not drop a run; 0 would make every late fire a skip.
    assert DEFAULT_MISFIRE_GRACE_TIME > 0


# ---------------------------------------------------------------------------
# run_workflow is now a serializable module-level callable
# ---------------------------------------------------------------------------

def test_run_scheduled_workflow_is_module_level():
    # APScheduler determines the textual reference from __module__/__qualname__.
    assert _run_scheduled_workflow.__module__ == "app.services.scheduler"
    assert _run_scheduled_workflow.__qualname__ == "_run_scheduled_workflow"


def test_run_scheduled_workflow_serializes():
    # A persistent job store pickles the job on add; the callable must survive.
    from apscheduler.triggers.date import DateTrigger

    sched = AsyncIOScheduler(
        jobstores={"default": SQLAlchemyJobStore(url="sqlite:///:memory:")},
        default_job_store="default",
    )
    sched.start()
    try:
        sched.add_job(
            _run_scheduled_workflow,
            trigger=DateTrigger(run_date=datetime.utcnow() + timedelta(minutes=10)),
            id="schedule_999",
            args=(999,),
            replace_existing=True,
            misfire_grace_time=DEFAULT_MISFIRE_GRACE_TIME,
            coalesce=True,
        )
        job = sched.get_job("schedule_999")
        # Round-trips through pickle without raising (would fail for a closure).
        state = pickle.loads(pickle.dumps(job.__getstate__()))
        # APScheduler stores the textual reference as module:function (colon).
        assert state["func"] == "app.services.scheduler:_run_scheduled_workflow"
        assert state["args"] == (999,)
    finally:
        sched.shutdown(wait=False)


# ---------------------------------------------------------------------------
# Bound-method jobs serialize + reload callable when using a persistent store
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_bound_method_job_persists_and_reloads():
    """A monitor bound method must survive a restart and remain callable.

    APScheduler serializes a bound job as (func_ref, args=(self,)); on reload it
    reconstructs ``self`` via __setstate__, which drops the unpicklable scheduler/
    engine/session-factory handles and rebuilds them — restoring db_session_factory
    from the module-level session maker so the reloaded job can actually run.

    APScheduler's SQLAlchemyJobStore creates its tables only on start(), and start()
    is also what flushes in-memory jobs to the store, so the scheduler must be
    started (as production initialize() does) before jobs are added. This test runs
    in an event loop (pytest-asyncio) so AsyncIOScheduler.start() binds to a live
    loop instead of silently failing to start. The job row is committed on add_job,
    so a fresh scheduler on the same file reads it back as a genuine restart.
    """
    svc = SchedulerService()
    svc.engine = None
    svc.db_session_factory = None

    # _build_scheduler returns the AsyncIOScheduler itself (not a SchedulerService).
    def build(url):
        return SchedulerService._build_scheduler(svc, url)

    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    s1 = None
    s2 = None
    try:
        # APScheduler's SQLAlchemyJobStore creates its tables only on start(), and
        # start() is also what flushes in-memory jobs to the store. Production
        # initialize() starts the scheduler before/around registering jobs, so the
        # test mirrors that: start first, then add. The job row is committed to disk
        # on add_job, so a fresh scheduler on the same file can read it back.
        s1 = build(f"sqlite:///{path}")
        s1.start()
        s1.add_job(
            svc._check_sla_breaches,
            trigger=DateTrigger(run_date=datetime.utcnow() + timedelta(minutes=10)),
            id="sla_breach_monitor",
            replace_existing=True,
            misfire_grace_time=DEFAULT_MISFIRE_GRACE_TIME,
            coalesce=True,
        )

        # Simulate a restart: a fresh scheduler instance reading the same store.
        s2 = build(f"sqlite:///{path}")
        s2.start()
        job = s2.get_job("sla_breach_monitor")
        assert job is not None
        # get_job() resolves the persisted textual reference (module:function) back to
        # the real function, proving the bound-method job was stored as a serializable
        # textual reference rather than an un-picklable closure.
        assert job.func is SchedulerService._check_sla_breaches
        # The bound self unpickles (via __setstate__) and its method stays callable.
        reloaded_self = pickle.loads(pickle.dumps(job.args[0]))
        # __setstate__ restores db_session_factory from the module-level maker.
        assert reloaded_self.db_session_factory is not None
        await reloaded_self._check_sla_breaches()
    finally:
        # Each scheduler is still running here, so this shuts each down exactly once.
        # (AsyncIOScheduler.shutdown is deferred via call_soon_threadsafe, so checking
        # .running immediately after a shutdown call is unreliable -- hence no explicit
        # mid-test shutdown that could be scheduled twice.)
        for s in (s1, s2):
            if s is not None and s.running:
                s.shutdown(wait=False)
        os.remove(path)
