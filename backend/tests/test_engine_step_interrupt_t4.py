"""Engine finding 4: pause, cancel and timeout must interrupt a running step.

Before: cancel/pause/timeout were checked only at step boundaries, so a
running delay/API/retry step kept sleeping, retrying and sending side effects
after the run was cancelled or timed out. Now ``_execute_single_step`` runs the
executor (and retry backoff) under ``_await_with_interrupt``, which polls the
run row and cancels the step task for pause_requested, cancelled or timeout.
The interrupted step goes back to ``pending`` so a paused run resumes from it.
"""
import asyncio

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.schemas import (
    StepInstance,
    Workflow,
    WorkflowRun,
    WorkflowStep,
)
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
    e = WorkflowEngine()
    e._INTERRUPT_POLL_SECONDS = 0.05
    return e


class _SlowExecutor:
    def __init__(self):
        self.calls = 0
        self.cancelled = 0
        self.side_effects = 0

    async def execute(self, input_data, step_definition, db=None):
        self.calls += 1
        try:
            await asyncio.sleep(5)
        except asyncio.CancelledError:
            self.cancelled += 1
            raise
        self.side_effects += 1
        return {"done": True}


async def _seed_run(session, *, status="pending", timeout_seconds=0, two_steps=False):
    wf = Workflow(name="interrupt-wf")
    session.add(wf)
    await session.flush()
    step_count = 2 if two_steps else 1
    steps = []
    for i in range(step_count):
        st = WorkflowStep(
            workflow_id=wf.id, step_type="fake_slow", definition={},
            position=i, title=f"s{i}", is_enabled=True,
        )
        session.add(st)
        await session.flush()
        steps.append(st)
    run = WorkflowRun(
        workflow_id=wf.id, status=status, workflow_name=wf.name,
        input_data={}, timeout_seconds=timeout_seconds,
    )
    session.add(run)
    await session.flush()
    instances = []
    for st in steps:
        inst = StepInstance(
            workflow_run_id=run.id, step_id=st.id, step_title=st.title,
            step_type="fake_slow", step_definition={}, status="pending",
            position=st.position, input_data={},
        )
        session.add(inst)
        instances.append(inst)
    await session.commit()
    return wf, run, steps, instances


async def _start_then(session, engine, run_id, action, timeout=3.0):
    """Run the workflow and perform ``action`` once the step is in flight."""
    task = asyncio.create_task(engine._execute_workflow(run_id))
    deadline = asyncio.get_event_loop().time() + timeout
    while asyncio.get_event_loop().time() < deadline:
        await asyncio.sleep(0.02)
        fresh = await session.get(WorkflowRun, run_id)
        await session.refresh(fresh)
        if fresh.status == "running":
            break
    await action()
    await asyncio.wait_for(task, timeout=timeout)


@pytest.mark.asyncio
async def test_cancel_interrupts_running_step(session, engine):
    _, run, _, instances = await _seed_run(session)
    slow = _SlowExecutor()
    engine.step_executors["fake_slow"] = slow
    # Start the step in the background, then cancel the run in another session.
    task = asyncio.create_task(engine._execute_workflow(run.id))

    async def _cancel():
        other = async_sessionmaker(session.bind, class_=AsyncSession, expire_on_commit=False)()
        async with other:
            r = await other.get(WorkflowRun, run.id)
            r.status = "cancelled"
            await other.commit()

    for _ in range(100):
        await asyncio.sleep(0.02)
        if slow.calls:
            break
    await _cancel()
    await asyncio.wait_for(task, timeout=3)

    assert slow.calls == 1
    assert slow.cancelled == 1
    assert slow.side_effects == 0
    await session.refresh(run)
    await session.refresh(instances[0])
    assert run.status == "cancelled"
    assert instances[0].status == "pending"  # not left dangling as running


@pytest.mark.asyncio
async def test_pause_request_interrupts_running_step_and_resume_reruns_it(session, engine):
    _, run, _, instances = await _seed_run(session)
    slow = _SlowExecutor()
    engine.step_executors["fake_slow"] = slow
    task = asyncio.create_task(engine._execute_workflow(run.id))

    for _ in range(100):
        await asyncio.sleep(0.02)
        if slow.calls:
            break
    other_factory = async_sessionmaker(session.bind, class_=AsyncSession, expire_on_commit=False)
    async with other_factory() as other:
        r = await other.get(WorkflowRun, run.id)
        custom = dict(r.custom_data or {})
        custom["pause_requested"] = {"by": "tester", "at": "now"}
        r.custom_data = custom
        await other.commit()
    await asyncio.wait_for(task, timeout=3)

    assert slow.cancelled == 1
    assert slow.side_effects == 0
    await session.refresh(run)
    await session.refresh(instances[0])
    assert run.status == "paused"
    assert "pause_requested" not in (run.custom_data or {})
    assert "paused_at" in (run.custom_data or {})
    assert instances[0].status == "pending"

    # Resume re-runs the interrupted step.
    slow2 = _SlowExecutor()
    slow2.execute = lambda *a, **k: _fast_result(slow2)
    engine.step_executors["fake_slow"] = slow2
    await engine.resume_run(session, run.id)
    await asyncio.gather(*list(engine._background_tasks))
    await session.refresh(run)
    await session.refresh(instances[0])
    assert run.status == "completed"
    assert slow2.calls == 1
    assert instances[0].status == "completed"


async def _fast_result(slow):
    slow.calls += 1
    return {"done": True}


@pytest.mark.asyncio
async def test_run_timeout_interrupts_running_step(session, engine):
    _, run, _, instances = await _seed_run(session, timeout_seconds=1)
    slow = _SlowExecutor()
    engine.step_executors["fake_slow"] = slow

    task = asyncio.create_task(engine._execute_workflow(run.id))
    await asyncio.wait_for(task, timeout=4)

    assert slow.calls == 1
    assert slow.cancelled == 1
    assert slow.side_effects == 0
    await session.refresh(run)
    await session.refresh(instances[0])
    assert run.status == "timeout"
    assert "timed out" in (run.error_message or "").lower()
    assert instances[0].status == "pending"


@pytest.mark.asyncio
async def test_retry_backoff_is_interrupted_by_cancel(session, engine):
    """A failing step waiting to retry stops at once when the run is cancelled."""
    _, run, _, instances = await _seed_run(session)
    run.max_retries = 3
    await session.commit()

    attempts = {"n": 0}

    class _Failing:
        async def execute(self, input_data, step_definition, db=None):
            attempts["n"] += 1
            raise ValueError("boom")

    engine.step_executors["fake_slow"] = _Failing()
    # Keep backoff long enough that a boundary-only check would hang for it.
    from app.core.config import settings
    old_base, old_max = settings.retry_backoff_base_seconds, settings.retry_backoff_max_seconds
    settings.retry_backoff_base_seconds = 30
    settings.retry_backoff_max_seconds = 30
    try:
        task = asyncio.create_task(engine._execute_workflow(run.id))
        for _ in range(100):
            await asyncio.sleep(0.02)
            if attempts["n"]:
                break
        async with async_sessionmaker(session.bind, class_=AsyncSession, expire_on_commit=False)() as other:
            r = await other.get(WorkflowRun, run.id)
            r.status = "cancelled"
            await other.commit()
        await asyncio.wait_for(task, timeout=3)
    finally:
        settings.retry_backoff_base_seconds = old_base
        settings.retry_backoff_max_seconds = old_max

    assert attempts["n"] == 1  # did not sleep 30s or retry after cancel
    await session.refresh(run)
    await session.refresh(instances[0])
    assert run.status == "cancelled"
    assert instances[0].status == "pending"
