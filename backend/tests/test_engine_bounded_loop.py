"""Bounded graph loops via route ``max_traversals``.

A route with ``max_traversals`` can point back to an earlier step. The graph
scheduler intercepts that route, re-opens the cycle steps, and runs another
scheduler pass until the route limit is exhausted and a later route/default
exits the loop.
"""
import asyncio
import time
import uuid
from datetime import datetime

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.schemas import StepInstance, Task, Workflow, WorkflowRun, WorkflowStep
from app.schemas.workflow import WorkflowRunCreate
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


async def _get_run(session, run_id):
    return (await session.execute(
        select(WorkflowRun)
        .where(WorkflowRun.id == run_id)
        .execution_options(populate_existing=True)
    )).scalar_one_or_none()


async def _wait_status(session, run_id, statuses, timeout=10.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        await asyncio.sleep(0.05)
        run = await _get_run(session, run_id)
        if run is not None and run.status in statuses:
            return run
    raise AssertionError("run did not reach expected status in time")


async def _steps(session, run_id):
    return (await session.execute(
        select(StepInstance)
        .where(StepInstance.workflow_run_id == run_id)
        .execution_options(populate_existing=True)
    )).scalars().all()


async def _make_counter_workflow(session, *, max_traversals, extra_route=False):
    """start -> body (calculation +1) -> decide (condition) -> done.

    ``decide`` loops back to ``body`` while result < 3, bounded by
    ``max_traversals``. Exhaustion falls through to a later route or default.
    """
    wf = Workflow(name=f"loop-{uuid.uuid4().hex[:8]}", config={})
    session.add(wf)
    await session.flush()

    start = WorkflowStep(workflow_id=wf.id, step_type="delay", title="Start",
                         definition={"seconds": 0}, position=0, is_enabled=True)
    body = WorkflowStep(workflow_id=wf.id, step_type="calculation", title="Body",
                        definition={"expression": "data['result'] + 1"}, position=1, is_enabled=True)
    decide = WorkflowStep(workflow_id=wf.id, step_type="condition", title="Decide",
                          definition={}, position=2, is_enabled=True)
    done = WorkflowStep(workflow_id=wf.id, step_type="delay", title="Done",
                        definition={"seconds": 0}, position=3, is_enabled=True)
    session.add_all([start, body, decide, done])
    await session.flush()

    start.definition = {**start.definition, "next_step_id": body.id}
    body.definition = {**body.definition, "next_step_id": decide.id}
    routes = [
        {
            "expression": "data['result'] < 3",
            "target_step_id": body.id,
            "max_traversals": max_traversals,
        }
    ]
    if extra_route:
        alt = WorkflowStep(workflow_id=wf.id, step_type="delay", title="Alternate",
                           definition={"seconds": 0}, position=4, is_enabled=True)
        session.add(alt)
        await session.flush()
        routes.append({"expression": "True", "target_step_id": alt.id})
        decide.definition = {"routes": routes, "default_target_step_id": done.id}
    else:
        decide.definition = {"routes": routes, "default_target_step_id": done.id}
    wf.config = {"start_step_ids": [start.id]}
    await session.commit()
    return wf


@pytest.mark.asyncio
@pytest.mark.parametrize("limit,expected_result", [(1, 2), (2, 3)])
async def test_condition_bounded_loop_repeats_then_default_exits(session, engine, limit, expected_result):
    wf = await _make_counter_workflow(session, max_traversals=limit)
    run = await engine.trigger_workflow(
        session, wf.id, WorkflowRunCreate(input_data={"result": 0})
    )
    run = await _wait_status(session, run.id, ("completed", "failed"))
    assert run.status == "completed", run.error_message
    assert run.input_data["result"] == expected_result
    traversals = (run.custom_data or {}).get("loop_traversals") or {}
    assert len(traversals) == 1
    assert list(traversals.values()) == [limit]

    instances = await _steps(session, run.id)
    by_title = {i.step_title: i for i in instances}
    assert by_title["Body"].status == "completed"
    assert by_title["Body"].output_data["result"] == expected_result
    assert by_title["Done"].status == "completed"


@pytest.mark.asyncio
async def test_exhausted_route_continues_to_later_route(session, engine):
    wf = await _make_counter_workflow(session, max_traversals=1, extra_route=True)
    run = await engine.trigger_workflow(
        session, wf.id, WorkflowRunCreate(input_data={"result": 0})
    )
    run = await _wait_status(session, run.id, ("completed", "failed"))
    assert run.status == "completed", run.error_message
    # Body runs once initially and once through the single bounded traversal.
    assert run.input_data["result"] == 2
    traversals = (run.custom_data or {}).get("loop_traversals") or {}
    assert list(traversals.values()) == [1]

    by_title = {i.step_title: i for i in await _steps(session, run.id)}
    assert by_title["Body"].status == "completed"
    assert by_title["Alternate"].status == "completed"
    assert by_title["Done"].status == "skipped"


async def _make_human_loop_workflow(session):
    """rework (human_task) -> review (condition) -> back to rework or done."""
    wf = Workflow(name=f"human-loop-{uuid.uuid4().hex[:8]}", config={})
    session.add(wf)
    await session.flush()
    rework = WorkflowStep(workflow_id=wf.id, step_type="human_task", title="Rework",
                          definition={}, position=0, is_enabled=True)
    review = WorkflowStep(workflow_id=wf.id, step_type="condition", title="Review",
                          definition={}, position=1, is_enabled=True)
    done = WorkflowStep(workflow_id=wf.id, step_type="delay", title="Done",
                        definition={"seconds": 0}, position=2, is_enabled=True)
    session.add_all([rework, review, done])
    await session.flush()
    rework.definition = {"description": "Rework task", "next_step_id": review.id}
    review.definition = {
        "routes": [{
            "expression": "data['decision'] == 'Rework'",
            "target_step_id": rework.id,
            "max_traversals": 2,
        }],
        "default_target_step_id": done.id,
    }
    wf.config = {"start_step_ids": [rework.id]}
    await session.commit()
    return wf, rework, done


async def _complete_rework_task(session, engine, run_id, decision):
    # Wait for a new open task for the rework step.
    deadline = time.time() + 8.0
    task = None
    while time.time() < deadline:
        task = (await session.execute(
            select(Task)
            .where(
                Task.workflow_run_id == run_id,
                Task.status == "open",
            )
            .order_by(Task.id.desc())
            .execution_options(populate_existing=True)
        )).scalars().first()
        if task is not None:
            break
        await asyncio.sleep(0.05)
    assert task is not None, "rework task was not created"
    task.status = "completed"
    task.result_data = {"decision": decision}
    task.completed_at = datetime.utcnow()
    await session.commit()
    await engine.resume_workflow(run_id)


@pytest.mark.asyncio
async def test_human_task_rework_loop_pauses_each_iteration(session, engine):
    wf, rework, done = await _make_human_loop_workflow(session)
    run = await engine.trigger_workflow(session, wf.id, WorkflowRunCreate(input_data={}))
    run = await _wait_status(session, run.id, ("waiting", "failed"))
    assert run.status == "waiting", run.error_message

    await _complete_rework_task(session, engine, run.id, "Rework")
    run = await _wait_status(session, run.id, ("waiting", "failed", "completed"))
    assert run.status == "waiting", run.error_message
    assert "Task: Rework" in [t.title for t in (await session.execute(
        select(Task).where(Task.workflow_run_id == run.id)
    )).scalars().all()]

    await _complete_rework_task(session, engine, run.id, "Rework")
    run = await _wait_status(session, run.id, ("waiting", "failed", "completed"))
    assert run.status == "waiting", run.error_message

    await _complete_rework_task(session, engine, run.id, "Accepted")
    run = await _wait_status(session, run.id, ("completed", "failed"))
    assert run.status == "completed", run.error_message
    traversals = (run.custom_data or {}).get("loop_traversals") or {}
    assert list(traversals.values()) == [2]

    tasks = (await session.execute(
        select(Task).where(Task.workflow_run_id == run.id).order_by(Task.id)
    )).scalars().all()
    # One task initially, then one per rework traversal (2) = 3 total tasks.
    assert len(tasks) == 3
    by_title = {i.step_title: i for i in await _steps(session, run.id)}
    assert by_title["Done"].status == "completed"


@pytest.mark.asyncio
@pytest.mark.parametrize("bad_limit", [0, -1, 1.5, "two"])
async def test_malformed_max_traversals_fails_run(session, engine, bad_limit):
    wf = await _make_counter_workflow(session, max_traversals=bad_limit)
    run = await engine.trigger_workflow(
        session, wf.id, WorkflowRunCreate(input_data={"result": 0})
    )
    run = await _wait_status(session, run.id, ("completed", "failed"))
    assert run.status == "failed"
    assert "max_traversals" in (run.error_message or "")


@pytest.mark.asyncio
async def test_bounded_loop_safety_cap(session, engine, monkeypatch):
    monkeypatch.setattr(we_module, "MAX_BOUNDED_LOOP_PASSES", 2)
    wf = Workflow(name=f"cap-{uuid.uuid4().hex[:8]}", config={})
    session.add(wf)
    await session.flush()
    body = WorkflowStep(workflow_id=wf.id, step_type="calculation", title="Body",
                        definition={"expression": "data['result'] + 1"}, position=0, is_enabled=True)
    decide = WorkflowStep(workflow_id=wf.id, step_type="condition", title="Decide",
                          definition={}, position=1, is_enabled=True)
    session.add_all([body, decide])
    await session.flush()
    body.definition = {**body.definition, "next_step_id": decide.id}
    decide.definition = {
        "routes": [{
            "expression": "True",
            "target_step_id": body.id,
            "max_traversals": 10,
        }],
    }
    wf.config = {"start_step_ids": [body.id]}
    await session.commit()

    run = await engine.trigger_workflow(
        session, wf.id, WorkflowRunCreate(input_data={"result": 0})
    )
    run = await _wait_status(session, run.id, ("completed", "failed"))
    assert run.status == "failed"
    assert "maximum" in (run.error_message or "")
