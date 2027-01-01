"""N12 follow-up: engine commit batching.

The workflow engine used to commit three times per step (mark running, mark
completed, record route). It now commits once per step boundary:

* the "running" marker is committed before a step executes, so other sessions
  (Run Monitor polling, pause/cancel checks) can see the in-flight step;
* the step completion, output, run context and recorded route are flushed and
  committed together at the next step boundary (linear mode) or in the node's
  completion commit (graph mode);
* failures, human waits, pauses and timeouts still commit immediately.

These tests count real session commits and pin the visibility contract.
"""
import asyncio

import pytest
import pytest_asyncio
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Session as SyncSession

import app.services.workflow_engine as we_module
from app.models.schemas import StepInstance, Workflow, WorkflowRun
from app.schemas.workflow import WorkflowCreate, WorkflowRunCreate
from app.services.step_executors import BaseExecutor
from app.services.workflow_engine import WorkflowEngine


def _bind_engine(db_engine, monkeypatch):
    factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(we_module, "async_session_factory", factory)
    return WorkflowEngine()


@pytest_asyncio.fixture
async def session(db_engine):
    async with async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)() as s:
        yield s


class _CommitCounter:
    """Counts ORM session commits (``after_commit`` fires once per commit)."""

    def __init__(self):
        self.count = 0

    def _after_commit(self, session):
        self.count += 1

    def start(self):
        event.listen(SyncSession, "after_commit", self._after_commit)

    def stop(self):
        event.remove(SyncSession, "after_commit", self._after_commit)
        return self.count


async def _wait_run(session, run_id, timeout=10.0):
    loop = asyncio.get_event_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        await asyncio.sleep(0.05)
        session.expunge_all()
        run = await session.get(WorkflowRun, run_id)
        if run is not None and run.status in ("completed", "failed", "waiting"):
            return run
    raise AssertionError(f"run {run_id} did not finish in time")


class _RecorderExecutor(BaseExecutor):
    def __init__(self):
        self.executed = []

    async def execute(self, input_data, step_definition, db=None):
        name = step_definition.get("name", "step")
        self.executed.append(name)
        return {"step": name}


class _VisibilityExecutor(BaseExecutor):
    """On the target step, records what another session can see in the DB."""

    def __init__(self, db_engine, target):
        self.db_engine = db_engine
        self.target = target
        self.seen = None

    async def execute(self, input_data, step_definition, db=None):
        name = step_definition.get("name", "step")
        if name == self.target:
            factory = async_sessionmaker(
                self.db_engine, class_=AsyncSession, expire_on_commit=False
            )
            async with factory() as other:
                rows = (await other.execute(
                    select(StepInstance).where(
                        StepInstance.workflow_run_id == input_data["_workflow_run_id"]
                    )
                )).scalars().all()
                ordered = sorted(rows, key=lambda r: r.position)
                self.seen = [r.status for r in ordered]
        return {"step": name}


@pytest.mark.asyncio
async def test_linear_run_commits_once_per_step_boundary(db_engine, session, monkeypatch):
    engine = _bind_engine(db_engine, monkeypatch)
    fake = _RecorderExecutor()
    monkeypatch.setattr(engine, "step_executors", {"batch": fake})
    wf = await engine.create_workflow(
        session,
        WorkflowCreate(name="batch-linear", steps=[
            {"step_type": "batch", "definition": {"name": "A"}},
            {"step_type": "batch", "definition": {"name": "B"}},
            {"step_type": "batch", "definition": {"name": "C"}},
        ], config={}),
    )

    counter = _CommitCounter()
    counter.start()
    try:
        run = await engine.trigger_workflow(session, wf.id, WorkflowRunCreate(input_data={"x": 1}))
        run = await _wait_run(session, run.id)
    finally:
        commits = counter.stop()

    assert run.status == "completed"
    assert fake.executed == ["A", "B", "C"]
    # Trigger commit + run-start commit + one commit per step boundary +
    # finalize commit (3 + 4 = 7). The old per-step commit pattern used 12.
    assert commits <= 3 + 4, f"linear run used {commits} commits for 3 steps"


@pytest.mark.asyncio
async def test_completed_step_and_running_next_step_visible_from_another_session(
    db_engine, session, monkeypatch
):
    engine = _bind_engine(db_engine, monkeypatch)
    fake = _VisibilityExecutor(db_engine, "B")
    monkeypatch.setattr(engine, "step_executors", {"batch": fake})
    wf = await engine.create_workflow(
        session,
        WorkflowCreate(name="batch-visible", steps=[
            {"step_type": "batch", "definition": {"name": "A"}},
            {"step_type": "batch", "definition": {"name": "B"}},
            {"step_type": "batch", "definition": {"name": "C"}},
        ], config={}),
    )
    run = await engine.trigger_workflow(session, wf.id, WorkflowRunCreate())
    run = await _wait_run(session, run.id)

    assert run.status == "completed"
    # While B runs, another session must see A completed and B running: the
    # batched commit at B's start persisted A's completion + B's running marker.
    assert fake.seen == ["completed", "running", "pending"]


@pytest.mark.asyncio
async def test_graph_run_commits_at_most_twice_per_node(db_engine, session, monkeypatch):
    engine = _bind_engine(db_engine, monkeypatch)
    fake = _RecorderExecutor()
    monkeypatch.setattr(engine, "step_executors", {"batch": fake})
    wf = await engine.create_workflow(
        session,
        WorkflowCreate(name="batch-graph", steps=[
            {"step_type": "batch", "title": "A", "definition": {"name": "A"}},
            {"step_type": "batch", "title": "B", "definition": {"name": "B"}},
        ], config={}),
    )
    wf = await session.get(Workflow, wf.id)
    await session.refresh(wf, attribute_names=["steps"])
    by = {s.title: s for s in wf.steps}
    by["A"].definition = {"name": "A", "next_step_ids": [by["B"].id]}
    by["B"].definition = {"name": "B"}
    wf.config = {"start_step_ids": [by["A"].id]}
    await session.commit()

    counter = _CommitCounter()
    counter.start()
    try:
        run = await engine.trigger_workflow(session, wf.id, WorkflowRunCreate())
        run = await _wait_run(session, run.id)
    finally:
        commits = counter.stop()

    assert run.status == "completed"
    assert fake.executed == ["A", "B"]
    # Trigger + run start + heartbeat + (start + completion) per node +
    # finalize = 8. The heartbeat writes one commit when the worker starts.
    assert commits <= 2 * 2 + 4, f"graph run used {commits} commits for 2 nodes"
