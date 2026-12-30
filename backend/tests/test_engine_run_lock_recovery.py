"""Engine findings 1 + 2: crash recovery, run lock and task references.

- A startup sweep marks runs left in ``running``/``pending`` by a dead worker
  as failed (and leaves runs owned by a live lock holder alone), so they can
  be replayed or re-run instead of hanging forever in ``running``.
- ``_execute_workflow`` takes a per-run Postgres advisory lock and claims the
  run with an atomic status update (pending/waiting -> running), so duplicate
  or concurrent resume/replay/force-complete calls run each step once.
- Background run tasks are kept in a strong-reference set until done.
"""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.database import engine as app_engine
from app.models.schemas import StepInstance, Workflow, WorkflowRun, WorkflowStep
from app.services import workflow_engine as we_module
from app.services.workflow_engine import WorkflowEngine


@pytest.fixture
async def session(db_engine):
    async with async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)() as s:
        yield s


@pytest.fixture
def engine(db_engine, monkeypatch):
    factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(we_module, "async_session_factory", factory)
    return WorkflowEngine()


async def _seed_run(session, status, step_statuses, created_at=None, step_type="delay"):
    wf = Workflow(name=f"lock-{status}")
    session.add(wf)
    await session.flush()
    steps = []
    for i, _ in enumerate(step_statuses):
        st = WorkflowStep(
            workflow_id=wf.id,
            step_type=step_type,
            definition={"seconds": 0} if step_type == "delay" else {},
            position=i,
            title=f"step-{i}",
            is_enabled=True,
        )
        session.add(st)
        await session.flush()
        steps.append(st)
    run = WorkflowRun(workflow_id=wf.id, status=status, workflow_name=wf.name)
    if created_at is not None:
        run.created_at = created_at
    session.add(run)
    await session.flush()
    instances = []
    for st, stt in zip(steps, step_statuses):
        inst = StepInstance(
            workflow_run_id=run.id,
            step_id=st.id,
            step_title=st.title,
            step_type=step_type,
            step_definition=dict(st.definition or {}),
            status=stt,
            position=st.position,
            input_data={},
        )
        session.add(inst)
        instances.append(inst)
    await session.commit()
    return wf, run, steps, instances


class _CountingExecutor:
    def __init__(self):
        self.calls = 0

    async def execute(self, input_data, step_definition, db=None):
        self.calls += 1
        await asyncio.sleep(0.1)
        return {"done": True}


async def test_startup_sweep_marks_orphaned_running_run_failed(session, engine):
    _, run, _, instances = await _seed_run(session, "running", ("completed", "running", "pending"))
    assert await engine.recover_orphaned_runs() == 1
    await session.refresh(run)
    assert run.status == "failed"
    assert "restart" in run.error_message.lower() or "crash" in run.error_message.lower()
    assert run.completed_at is not None
    for inst in instances:
        await session.refresh(inst)
    assert instances[0].status == "completed"  # already-finished step untouched
    assert instances[1].status == "failed"     # step that was running is failed
    assert instances[2].status == "pending"


async def test_startup_sweep_between_steps_marks_first_pending_step_failed(session, engine):
    """Crashed between steps: no running instance, but replay needs a failed step."""
    _, run, _, instances = await _seed_run(session, "running", ("completed", "pending"))
    assert await engine.recover_orphaned_runs() == 1
    await session.refresh(run)
    assert run.status == "failed"
    await session.refresh(instances[1])
    assert instances[1].status == "failed"


async def test_startup_sweep_skips_run_owned_by_live_lock(session, engine):
    _, run, _, _ = await _seed_run(session, "running", ("running",))
    conn = await app_engine.connect()
    await conn.execution_options(isolation_level="AUTOCOMMIT")
    try:
        got = (
            await conn.execute(
                text("SELECT pg_try_advisory_lock(:k)"),
                {"k": engine._run_lock_key(run.id)},
            )
        ).scalar()
        assert got is True
        assert await engine.recover_orphaned_runs() == 0
        await session.refresh(run)
        assert run.status == "running"
    finally:
        await conn.execute(
            text("SELECT pg_advisory_unlock(:k)"),
            {"k": engine._run_lock_key(run.id)},
        )
        await conn.close()
    # Lock released (owner died): the next sweep recovers the run.
    assert await engine.recover_orphaned_runs() == 1
    await session.refresh(run)
    assert run.status == "failed"


async def test_startup_sweep_pending_grace_period(session, engine):
    old = datetime.now(timezone.utc) - timedelta(minutes=5)
    _, old_run, _, _ = await _seed_run(session, "pending", ("pending",), created_at=old)
    _, fresh_run, _, _ = await _seed_run(session, "pending", ("pending",))
    assert await engine.recover_orphaned_runs() == 1
    await session.refresh(old_run)
    await session.refresh(fresh_run)
    assert old_run.status == "failed"
    assert fresh_run.status == "pending"


async def test_concurrent_execute_runs_steps_once(session, engine):
    _, run, _, instances = await _seed_run(
        session, "pending", ("pending",), step_type="fake_count"
    )
    counter = _CountingExecutor()
    engine.step_executors["fake_count"] = counter
    # Three duplicate workers race for the same run (e.g. duplicate resume calls).
    results = await asyncio.gather(
        engine._execute_workflow(run.id),
        engine._execute_workflow(run.id),
        engine._execute_workflow(run.id),
        return_exceptions=True,
    )
    assert [r for r in results if isinstance(r, Exception)] == []
    assert counter.calls == 1
    await session.refresh(run)
    assert run.status == "completed"


async def test_execute_workflow_skips_when_lock_held_by_other_worker(session, engine):
    _, run, _, instances = await _seed_run(
        session, "pending", ("pending",), step_type="fake_count"
    )
    counter = _CountingExecutor()
    engine.step_executors["fake_count"] = counter
    conn = await app_engine.connect()
    await conn.execution_options(isolation_level="AUTOCOMMIT")
    got = (
        await conn.execute(
            text("SELECT pg_try_advisory_lock(:k)"),
            {"k": engine._run_lock_key(run.id)},
        )
    ).scalar()
    assert got is True
    try:
        await engine._execute_workflow(run.id)
    finally:
        await conn.execute(
            text("SELECT pg_advisory_unlock(:k)"),
            {"k": engine._run_lock_key(run.id)},
        )
        await conn.close()
    assert counter.calls == 0
    await session.refresh(run)
    assert run.status == "pending"


async def test_spawn_run_retains_and_releases_task_reference(engine, monkeypatch):
    started = asyncio.Event()
    release = asyncio.Event()

    async def fake_execute(run_id):
        started.set()
        await release.wait()

    monkeypatch.setattr(engine, "_execute_workflow", fake_execute)
    task = engine._spawn_run(424242)
    await started.wait()
    assert task in engine._background_tasks
    release.set()
    await task
    await asyncio.sleep(0)
    assert task not in engine._background_tasks
