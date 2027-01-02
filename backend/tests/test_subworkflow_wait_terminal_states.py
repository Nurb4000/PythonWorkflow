"""
Regression tests for the SubWorkflowExecutor synchronous-wait terminal-state
handling (deep bug-hunt lead #1).

The parent executor blocks in ``_wait_for_run_completion`` until the sub-run
reaches a terminal state. The engine's own terminal set
(``workflow_engine._execute_workflow``) is ``(completed, failed, timeout,
cancelled)`` and a run can also legitimately sit at ``waiting`` while paused at
a human step. The parent wait loop must recognize those states instead of
spinning until a spurious parent-side timeout.
"""
import asyncio
import types

import pytest
from sqlalchemy import select, update

from app.models.schemas import Workflow, WorkflowRun
from app.services.step_executors import SubWorkflowExecutor


@pytest.fixture
async def db_session(db_engine):
    from sqlalchemy.ext.asyncio import AsyncSession
    from sqlalchemy.orm import sessionmaker

    async_session = sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    async with async_session() as session:
        yield session


async def _seed_run(db, status: str):
    wf = Workflow(name=f"sub-{status}")
    db.add(wf)
    await db.flush()
    run = WorkflowRun(workflow_id=wf.id, status=status)
    db.add(run)
    await db.flush()
    # The poll loop uses a short-lived session (residual 3), so the row must
    # be visible on another connection.
    await db.commit()
    await db.refresh(run)
    return run


@pytest.mark.asyncio
async def test_wait_loop_treats_timeout_run_as_terminal(db_session):
    """A sub-run that genuinely timed out (status 'timeout') is done. The parent
    must return immediately, not poll until a misleading parent-side timeout."""
    run = await _seed_run(db_session, "timeout")
    result = await SubWorkflowExecutor()._wait_for_run_completion(
        db_session, run.id, timeout=1
    )
    assert result is None


@pytest.mark.asyncio
async def test_wait_loop_treats_waiting_run_as_terminal(db_session):
    """A sub-run paused at a human step (status 'waiting') is a legitimate end
    state for a synchronous wait. The parent returns it honestly instead of
    spinning to a fake timeout after the default 300s window."""
    run = await _seed_run(db_session, "waiting")
    result = await SubWorkflowExecutor()._wait_for_run_completion(
        db_session, run.id, timeout=1
    )
    assert result is None


@pytest.mark.asyncio
async def test_wait_loop_still_waits_for_incomplete_run(db_session):
    """Sanity: a still-running run is NOT terminal — the loop keeps polling and
    eventually raises TimeoutError against the (short) parent timeout."""
    run = await _seed_run(db_session, "running")
    with pytest.raises(asyncio.TimeoutError):
        await SubWorkflowExecutor()._wait_for_run_completion(
            db_session, run.id, timeout=1
        )


@pytest.mark.asyncio
async def test_wait_loop_sees_status_written_by_another_session(db_session, db_engine, monkeypatch):
    """H8: polling must refresh the identity-map copy of the run.

    With expire_on_commit=False the plain SELECT kept returning the object cached
    when the child was triggered (status 'running'), so the parent wait never saw
    the child finish and ran into its timeout. Now the poll uses
    populate_existing and sees the 'completed' row written on another connection.
    """
    run = await _seed_run(db_session, "running")
    run_id = run.id
    await db_session.commit()

    # Put the row in the session identity map as 'running'.
    cached = (
        await db_session.execute(select(WorkflowRun).where(WorkflowRun.id == run_id))
    ).scalar_one()
    assert cached.status == "running"

    # Another connection finishes the child run.
    async with db_engine.begin() as conn:
        await conn.execute(
            update(WorkflowRun).where(WorkflowRun.id == run_id).values(status="completed")
        )

    real_sleep = asyncio.sleep

    async def quick_sleep(_seconds):
        await real_sleep(0)

    monkeypatch.setattr(asyncio, "sleep", quick_sleep)

    await SubWorkflowExecutor()._wait_for_run_completion(db_session, run_id, timeout=3)


@pytest.mark.asyncio
async def test_execute_timeout_cancels_child_run(db_session, monkeypatch):
    """H8: when the parent wait times out, the child run is marked cancelled."""
    from app.services import workflow_engine as engine_module

    run = await _seed_run(db_session, "running")
    run_id = run.id
    await db_session.commit()

    async def fake_trigger(db, workflow_id, run_data):
        return types.SimpleNamespace(id=run_id, status="running", custom_data={})

    async def fake_wait(db, rid, timeout):
        raise TimeoutError()

    monkeypatch.setattr(engine_module.workflow_engine, "trigger_workflow", fake_trigger)
    executor = SubWorkflowExecutor()
    monkeypatch.setattr(executor, "_wait_for_run_completion", fake_wait)

    with pytest.raises(TimeoutError):
        await executor.execute(
            {}, {"workflow_id": 1, "timeout_seconds": 1}, db_session
        )

    row = (
        await db_session.execute(
            select(WorkflowRun)
            .where(WorkflowRun.id == run_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    assert row.status == "cancelled"
    assert row.completed_at is not None
