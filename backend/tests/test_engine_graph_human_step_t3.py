"""Engine finding 3: graph pre-resolution must not release an open human step.

Before: resume-aware pre-resolution in ``_execute_branching_sync`` marked every
``completed``/``skipped`` instance resolved and called ``release()``, including
a ``human_task`` whose Task was still open, so its successors ran and the run
could complete before anyone approved. ``handle_ready`` also ignored the
``waiting`` status, so sibling branches kept starting.

Also covers the graph finalize change: pending downstream steps stay pending
while the run waits (not marked skipped), so the resume can still run them.
"""
import asyncio

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.schemas import (
    StepInstance,
    Task,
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
    return WorkflowEngine()


class _Counter:
    def __init__(self):
        self.calls = 0

    async def execute(self, input_data, step_definition, db=None):
        self.calls += 1
        return {"after_human": True}


async def _seed_waiting_graph(session, task_status="open"):
    wf = Workflow(name="graph-human", config={})
    session.add(wf)
    await session.flush()

    human = WorkflowStep(
        workflow_id=wf.id, step_type="human_task", definition={},
        position=0, title="approve", is_enabled=True,
    )
    after = WorkflowStep(
        workflow_id=wf.id, step_type="fake_after", definition={},
        position=1, title="after", is_enabled=True,
    )
    session.add_all([human, after])
    await session.flush()
    # Wire human -> after, and mark the human step as the graph start node.
    human.definition = {"next_step_id": after.id}
    wf.config = {"start_step_ids": [human.id]}

    run = WorkflowRun(workflow_id=wf.id, status="waiting", workflow_name=wf.name, input_data={})
    session.add(run)
    await session.flush()

    inst_human = StepInstance(
        workflow_run_id=run.id, step_id=human.id, step_title="approve",
        step_type="human_task", step_definition={}, status="completed",
        output_data={"task_id": 1, "status": "pending_human_action"},
        position=0, input_data={},
    )
    inst_after = StepInstance(
        workflow_run_id=run.id, step_id=after.id, step_title="after",
        step_type="fake_after", step_definition={}, status="pending",
        position=1, input_data={},
    )
    session.add_all([inst_human, inst_after])
    task = Task(
        workflow_run_id=run.id, step_id=human.id, title="approve",
        status=task_status, result_data={"approved": True} if task_status == "completed" else {},
    )
    session.add(task)
    await session.commit()
    return wf, run, human, after, inst_human, inst_after, task


@pytest.mark.asyncio
async def test_open_human_step_is_not_released_by_pre_resolution(session, engine):
    _, run, _, _, _, inst_after, task = await _seed_waiting_graph(session, task_status="open")
    counter = _Counter()
    engine.step_executors["fake_after"] = counter

    await engine._execute_workflow(run.id)

    assert counter.calls == 0
    await session.refresh(run)
    await session.refresh(inst_after)
    assert run.status == "waiting"
    # Downstream step must stay pending (not skipped) so resume can run it.
    assert inst_after.status == "pending"
    await session.refresh(task)
    assert task.status == "open"

    # Human completes the task -> resume -> downstream step runs and run completes.
    task.status = "completed"
    task.result_data = {"approved": True}
    await session.commit()

    await engine.resume_workflow(run.id)
    await asyncio.gather(*list(engine._background_tasks))

    assert counter.calls == 1
    await session.refresh(run)
    await session.refresh(inst_after)
    assert run.status == "completed"
    assert inst_after.status == "completed"
    assert inst_after.output_data == {"after_human": True}


@pytest.mark.asyncio
async def test_resolved_human_step_releases_successor(session, engine):
    """Sanity: when the task is already completed the graph resumes normally."""
    _, run, _, _, _, inst_after, _ = await _seed_waiting_graph(session, task_status="completed")
    counter = _Counter()
    engine.step_executors["fake_after"] = counter

    run.status = "pending"
    await session.commit()
    await engine._execute_workflow(run.id)

    assert counter.calls == 1
    await session.refresh(run)
    await session.refresh(inst_after)
    assert run.status == "completed"
    assert inst_after.status == "completed"
