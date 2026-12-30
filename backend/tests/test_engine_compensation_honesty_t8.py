"""Engine finding 8: compensation honesty and the graph-mode sibling race.

Before:
  * ``_run_compensations`` recorded ``status: "compensated"`` for every
    non-raising ``compensate()`` call, including executors whose default
    returns ``{"compensated": False, "note": "no-op"}`` (database_query,
    cmdb_update, form, custom_code, ...). The audit trail claimed steps were
    undone when nothing happened.
  * In graph mode a failing node ran compensation while already-spawned
    sibling tasks kept running and committing side effects.
Now: only a real ``compensated: True`` detail is logged as "compensated"
(otherwise "not_compensable", with a boolean field), and a failing graph node
cancels its running sibling branches and resets their step instances to
pending before compensation starts.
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
from app.schemas.workflow import WorkflowCreate, WorkflowRunCreate
from app.services import workflow_engine as we_module
from app.services.step_executors import BaseExecutor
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


async def _wait_status(session, run_id, statuses=("failed", "completed"), timeout=8.0):
    deadline = asyncio.get_event_loop().time() + timeout
    while asyncio.get_event_loop().time() < deadline:
        await asyncio.sleep(0.05)
        run = await session.get(WorkflowRun, run_id)
        await session.refresh(run)
        if run.status in statuses:
            return run
    raise AssertionError(f"run {run_id} did not reach {statuses}")


class _NoOpComp(BaseExecutor):
    async def execute(self, input_data, step_definition, db=None):
        return {"ok": True}


class _RealComp(BaseExecutor):
    def __init__(self):
        self.compensated = []

    async def execute(self, input_data, step_definition, db=None):
        return {"ok": True}

    async def compensate(self, input_data, step_definition, output_data, db=None):
        self.compensated.append(step_definition.get("name"))
        return {"compensated": True}


class _Fail(BaseExecutor):
    async def execute(self, input_data, step_definition, db=None):
        raise ValueError("downstream failed")


@pytest.mark.asyncio
async def test_noop_compensation_is_logged_as_not_compensable(session, engine):
    engine.step_executors = {
        "noop": _NoOpComp(),
        "fail": _Fail(),
    }
    wf = await engine.create_workflow(
        session,
        WorkflowCreate(name="comp-honesty", steps=[
            {"step_type": "noop", "definition": {}},
            {"step_type": "fail", "definition": {}},
        ], config={}),
    )
    run = await engine.trigger_workflow(session, wf.id, WorkflowRunCreate())
    await _wait_status(session, run.id, ("failed",))

    for _ in range(60):
        await session.refresh(run)
        audit = (run.custom_data or {}).get("compensations")
        if audit:
            break
        await asyncio.sleep(0.05)
    assert len(audit) == 1
    entry = audit[0]
    assert entry["status"] == "not_compensable"
    assert entry["compensated"] is False
    assert entry["detail"] == {"compensated": False, "note": "no-op"}

    # Nothing was undone, so a replay of the failed run is allowed (no
    # "undone by compensation" refusal).
    replayed = await engine.replay_failed_run(session, run.id)
    assert replayed.id == run.id
    await _wait_status(session, run.id, ("failed",))


@pytest.mark.asyncio
async def test_real_compensation_is_logged_and_blocks_replay(session, engine):
    real = _RealComp()
    engine.step_executors = {"real": real, "fail": _Fail()}
    wf = await engine.create_workflow(
        session,
        WorkflowCreate(name="comp-real", steps=[
            {"step_type": "real", "definition": {"name": "A"}},
            {"step_type": "fail", "definition": {}},
        ], config={}),
    )
    run = await engine.trigger_workflow(session, wf.id, WorkflowRunCreate())
    await _wait_status(session, run.id, ("failed",))
    for _ in range(60):
        await session.refresh(run)
        audit = (run.custom_data or {}).get("compensations")
        if audit:
            break
        await asyncio.sleep(0.05)
    assert audit[0]["status"] == "compensated"
    assert audit[0]["compensated"] is True
    assert real.compensated == ["A"]

    with pytest.raises(ValueError, match="compensation"):
        await engine.replay_failed_run(session, run.id)


class _GraphExecutor(BaseExecutor):
    """Graph test executor: 'fan' completes at once, 'slow' sleeps then has a
    side effect, 'fail' sleeps briefly and fails."""

    def __init__(self):
        self.side_effects = 0
        self.compensated = []

    async def execute(self, input_data, step_definition, db=None):
        mode = step_definition.get("mode")
        if mode == "fan":
            return {"ok": True}
        if mode == "slow":
            try:
                await asyncio.sleep(1.0)
            except asyncio.CancelledError:
                raise
            self.side_effects += 1
            return {"slow_done": True}
        if mode == "fail":
            await asyncio.sleep(0.1)
            raise ValueError("branch failed")
        raise ValueError(f"unknown mode {mode}")

    async def compensate(self, input_data, step_definition, output_data, db=None):
        self.compensated.append(step_definition.get("mode"))
        return {"compensated": True}


@pytest.mark.asyncio
async def test_graph_failure_cancels_running_sibling_before_compensation(session, engine):
    ex = _GraphExecutor()
    engine.step_executors = {"gexec": ex}

    wf = Workflow(name="graph-sibling-race")
    session.add(wf)
    await session.flush()
    start = WorkflowStep(
        workflow_id=wf.id, step_type="gexec", definition={"mode": "fan"},
        position=0, title="start", is_enabled=True,
    )
    slow = WorkflowStep(
        workflow_id=wf.id, step_type="gexec", definition={"mode": "slow"},
        position=1, title="slow", is_enabled=True,
    )
    fail = WorkflowStep(
        workflow_id=wf.id, step_type="gexec", definition={"mode": "fail"},
        position=2, title="fail", is_enabled=True,
    )
    session.add_all([start, slow, fail])
    await session.flush()
    start.definition = {"mode": "fan", "next_step_ids": [slow.id, fail.id]}
    wf.config = {"start_step_ids": [start.id]}
    run = WorkflowRun(workflow_id=wf.id, status="pending", workflow_name=wf.name, input_data={})
    session.add(run)
    await session.flush()
    insts = []
    for st in (start, slow, fail):
        inst = StepInstance(
            workflow_run_id=run.id, step_id=st.id, step_title=st.title,
            step_type="gexec", step_definition=dict(st.definition or {}),
            status="pending", position=st.position, input_data={},
        )
        session.add(inst)
        insts.append(inst)
    await session.commit()

    await asyncio.wait_for(engine._execute_workflow(run.id), timeout=6)

    # The slow sibling was cancelled while sleeping: no side effect, not completed.
    assert ex.side_effects == 0
    await session.refresh(run)
    await session.refresh(insts[1])
    assert run.status == "failed"
    assert insts[1].status == "pending"
    # Only the completed start step was compensated, and compensation is honest.
    assert ex.compensated == ["fan"]
    audit = (run.custom_data or {}).get("compensations")
    assert audit and audit[0]["step_type"] == "gexec"
    assert audit[0]["status"] == "compensated"
    assert audit[0]["compensated"] is True
