"""Multi-approver approval_policy support for approval/human_task steps."""
import asyncio
import time
import uuid
from datetime import datetime

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.auth import User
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


async def _make_user(session, label="approver"):
    user = User(
        username=f"{label}-{uuid.uuid4().hex[:8]}",
        email=f"{label}-{uuid.uuid4().hex[:8]}@example.test",
        password_hash="x",
        role="user",
    )
    session.add(user)
    await session.flush()
    return user


async def _make_workflow(session, definition):
    wf = Workflow(name=f"quorum-{uuid.uuid4().hex[:8]}", config={})
    session.add(wf)
    await session.flush()
    approval = WorkflowStep(
        workflow_id=wf.id,
        step_type="approval",
        title="Board Approval",
        definition=definition,
        position=0,
        is_enabled=True,
    )
    downstream = WorkflowStep(
        workflow_id=wf.id,
        step_type="delay",
        title="After Approval",
        definition={"seconds": 0},
        position=1,
        is_enabled=True,
    )
    session.add_all([approval, downstream])
    await session.flush()
    approval.definition = {**definition, "next_step_id": downstream.id}
    wf.config = {"start_step_ids": [approval.id]}
    await session.commit()
    return wf, approval, downstream


async def _get_run(session, run_id):
    return (await session.execute(
        select(WorkflowRun)
        .where(WorkflowRun.id == run_id)
        .execution_options(populate_existing=True)
    )).scalar_one_or_none()


async def _wait_status(session, run_id, statuses, timeout=8.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        await asyncio.sleep(0.05)
        run = await _get_run(session, run_id)
        if run is not None and run.status in statuses:
            return run
    raise AssertionError("run did not reach expected status in time")


async def _trigger_waiting(session, engine, wf):
    run = await engine.trigger_workflow(session, wf.id, WorkflowRunCreate(input_data={}))
    run = await _wait_status(session, run.id, ("waiting", "failed", "completed"))
    assert run.status == "waiting", run.error_message
    tasks = (await session.execute(
        select(Task).where(Task.workflow_run_id == run.id).order_by(Task.id)
    )).scalars().all()
    return run, tasks


async def _complete(session, task_id, decision, notes=""):
    task = await session.get(Task, task_id)
    task.status = "completed"
    task.result_data = {"approval_decision": decision, "approval_notes": notes}
    task.completed_at = datetime.utcnow()
    await session.commit()


async def _resume_and_wait_final(session, engine, run_id):
    await engine.resume_workflow(run_id)
    return await _wait_status(session, run_id, ("completed", "failed"))


async def _step_instance(session, run_id, step_id):
    return (await session.execute(
        select(StepInstance)
        .where(
            StepInstance.workflow_run_id == run_id,
            StepInstance.step_id == step_id,
        )
        .execution_options(populate_existing=True)
    )).scalar_one()


@pytest.mark.asyncio
async def test_all_mode_requires_every_approval(session, engine):
    users = [await _make_user(session) for _ in range(2)]
    wf, step, downstream = await _make_workflow(
        session,
        {"approval_policy": {"mode": "all", "approver_user_ids": [u.id for u in users]}},
    )
    run, tasks = await _trigger_waiting(session, engine, wf)
    assert len(tasks) == 2

    await _complete(session, tasks[0].id, "approved", "sponsor ok")
    await engine.resume_workflow(run.id)
    await asyncio.sleep(0.15)
    run = await _get_run(session, run.id)
    assert run.status == "waiting"
    assert (await _step_instance(session, run.id, downstream.id)).status == "pending"

    await _complete(session, tasks[1].id, "approved", "finance ok")
    run = await _resume_and_wait_final(session, engine, run.id)
    assert run.status == "completed", run.error_message
    assert (await _step_instance(session, run.id, downstream.id)).status == "completed"
    inst = await _step_instance(session, run.id, step.id)
    result = inst.output_data["task_result"]
    assert result["approval_decision"] == "approved"
    assert result["approvals"] == 2
    assert result["required_approvals"] == 2
    assert "sponsor ok" in result["approval_notes"]
    assert "finance ok" in result["approval_notes"]


@pytest.mark.asyncio
async def test_any_mode_one_approval_closes_remaining_tasks(session, engine):
    users = [await _make_user(session) for _ in range(2)]
    wf, step, downstream = await _make_workflow(
        session,
        {"approval_policy": {"mode": "any", "approver_user_ids": [u.id for u in users]}},
    )
    run, tasks = await _trigger_waiting(session, engine, wf)
    assert len(tasks) == 2

    await _complete(session, tasks[0].id, "approved", "one yes")
    run = await _resume_and_wait_final(session, engine, run.id)
    assert run.status == "completed", run.error_message
    await session.refresh(tasks[1])
    assert tasks[1].status == "closed"
    assert tasks[1].custom_data.get("reason") == "approval_policy_decided"
    inst = await _step_instance(session, run.id, step.id)
    assert inst.output_data["task_result"]["approval_decision"] == "approved"
    assert (await _step_instance(session, run.id, downstream.id)).status == "completed"


@pytest.mark.asyncio
async def test_quorum_two_of_three_waits_then_approves(session, engine):
    users = [await _make_user(session) for _ in range(3)]
    wf, step, downstream = await _make_workflow(
        session,
        {"approval_policy": {
            "mode": "quorum",
            "required_approvals": 2,
            "approver_user_ids": [u.id for u in users],
        }},
    )
    run, tasks = await _trigger_waiting(session, engine, wf)
    assert len(tasks) == 3

    await _complete(session, tasks[0].id, "approved", "a1")
    await engine.resume_workflow(run.id)
    await asyncio.sleep(0.15)
    run = await _get_run(session, run.id)
    assert run.status == "waiting"
    assert (await _step_instance(session, run.id, downstream.id)).status == "pending"

    await _complete(session, tasks[1].id, "approved", "a2")
    run = await _resume_and_wait_final(session, engine, run.id)
    assert run.status == "completed", run.error_message
    await session.refresh(tasks[2])
    assert tasks[2].status == "closed"
    inst = await _step_instance(session, run.id, step.id)
    result = inst.output_data["task_result"]
    assert result["approval_decision"] == "approved"
    assert result["approvals"] == 2
    assert result["rejections"] == 0
    assert result["required_approvals"] == 2


@pytest.mark.asyncio
async def test_rejections_block_quorum_and_reject(session, engine):
    users = [await _make_user(session) for _ in range(3)]
    wf, step, downstream = await _make_workflow(
        session,
        {"approval_policy": {
            "mode": "quorum",
            "required_approvals": 2,
            "approver_user_ids": [u.id for u in users],
        }},
    )
    run, tasks = await _trigger_waiting(session, engine, wf)

    await _complete(session, tasks[0].id, "rejected", "no budget")
    await engine.resume_workflow(run.id)
    await asyncio.sleep(0.15)
    run = await _get_run(session, run.id)
    assert run.status == "waiting"

    await _complete(session, tasks[1].id, "rejected", "no capacity")
    run = await _resume_and_wait_final(session, engine, run.id)
    assert run.status == "completed", run.error_message
    await session.refresh(tasks[2])
    assert tasks[2].status == "closed"
    inst = await _step_instance(session, run.id, step.id)
    result = inst.output_data["task_result"]
    assert result["approval_decision"] == "rejected"
    assert result["approvals"] == 0
    assert result["rejections"] == 2
    assert "no budget" in result["approval_notes"]
    assert "no capacity" in result["approval_notes"]
    assert (await _step_instance(session, run.id, downstream.id)).status == "completed"


@pytest.mark.asyncio
async def test_legacy_single_approval_still_works(session, engine):
    user = await _make_user(session)
    wf, step, downstream = await _make_workflow(
        session, {"assigned_to_user_id": user.id}
    )
    run, tasks = await _trigger_waiting(session, engine, wf)
    assert len(tasks) == 1
    assert "task_ids" not in (await _step_instance(session, run.id, step.id)).output_data

    await _complete(session, tasks[0].id, "approved", "ok")
    run = await _resume_and_wait_final(session, engine, run.id)
    assert run.status == "completed", run.error_message
    inst = await _step_instance(session, run.id, step.id)
    assert inst.output_data["task_result"]["approval_decision"] == "approved"
    assert (await _step_instance(session, run.id, downstream.id)).status == "completed"
