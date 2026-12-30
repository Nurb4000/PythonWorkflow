"""Engine finding 5: task completion must not run the rest of the workflow inline.

Before: ``task complete`` / ``open_task`` -> ``resume_workflow`` awaited
``_execute_workflow``, so the HTTP request stayed open until the remaining
workflow finished or paused again. Now ``resume_workflow`` schedules the run
task in the background and returns after propagating the task result.
"""
import asyncio
import time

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


class _SlowExecutor:
    def __init__(self, delay=0.8):
        self.calls = 0
        self.delay = delay

    async def execute(self, input_data, step_definition, db=None):
        self.calls += 1
        await asyncio.sleep(self.delay)
        return {"after_task": True}


@pytest.mark.asyncio
async def test_resume_workflow_returns_before_steps_finish(session, engine):
    wf = Workflow(name="bg-resume")
    session.add(wf)
    await session.flush()

    human = WorkflowStep(
        workflow_id=wf.id, step_type="human_task", definition={},
        position=0, title="approve", is_enabled=True,
    )
    after = WorkflowStep(
        workflow_id=wf.id, step_type="fake_slow", definition={},
        position=1, title="after", is_enabled=True,
    )
    session.add_all([human, after])
    await session.flush()

    run = WorkflowRun(workflow_id=wf.id, status="waiting", workflow_name=wf.name, input_data={})
    session.add(run)
    await session.flush()

    inst_human = StepInstance(
        workflow_run_id=run.id, step_id=human.id, step_title="approve",
        step_type="human_task", step_definition={}, status="completed",
        output_data={"status": "pending_human_action"},
        position=0, input_data={},
    )
    inst_after = StepInstance(
        workflow_run_id=run.id, step_id=after.id, step_title="after",
        step_type="fake_slow", step_definition={}, status="pending",
        position=1, input_data={},
    )
    session.add_all([inst_human, inst_after])
    task = Task(
        workflow_run_id=run.id, step_id=human.id, title="approve",
        status="completed", result_data={"approved": True},
    )
    session.add(task)
    await session.commit()

    executor = _SlowExecutor(delay=0.8)
    engine.step_executors["fake_slow"] = executor

    started = time.monotonic()
    await engine.resume_workflow(run.id)
    elapsed = time.monotonic() - started

    # Returned while the downstream step is still sleeping.
    assert elapsed < 0.5
    assert executor.calls == 0
    assert len(engine._background_tasks) == 1

    await asyncio.gather(*list(engine._background_tasks))

    assert executor.calls == 1
    await session.refresh(run)
    assert run.status == "completed"
    await session.refresh(inst_human)
    assert inst_human.output_data.get("status") == "task_completed"
    assert inst_human.output_data.get("task_result") == {"approved": True}
    await session.refresh(inst_after)
    assert inst_after.status == "completed"
    assert inst_after.output_data.get("after_task") is True
