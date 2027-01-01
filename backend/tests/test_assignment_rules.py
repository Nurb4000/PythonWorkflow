"""Dynamic assignment rules for human_task and approval steps."""
import asyncio
import time
import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.auth import Group, User
from app.models.schemas import Task, Workflow, WorkflowRun, WorkflowStep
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


async def _make_group(session, label="group"):
    group = Group(name=f"{label}-{uuid.uuid4().hex[:8]}", is_active=True)
    session.add(group)
    await session.flush()
    return group


async def _make_user(session, label="user"):
    user = User(
        username=f"{label}-{uuid.uuid4().hex[:8]}",
        email=f"{label}-{uuid.uuid4().hex[:8]}@example.test",
        password_hash="x",
        role="user",
    )
    session.add(user)
    await session.flush()
    return user


async def _make_human_workflow(session, definition, step_type="human_task"):
    wf = Workflow(name=f"assignment-{uuid.uuid4().hex[:8]}", config={})
    session.add(wf)
    await session.flush()
    step = WorkflowStep(
        workflow_id=wf.id,
        step_type=step_type,
        title="Review",
        definition=definition,
        position=0,
        is_enabled=True,
    )
    session.add(step)
    await session.commit()
    return wf


async def _wait_run(session, run_id, timeout=8.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        await asyncio.sleep(0.05)
        run = await session.get(WorkflowRun, run_id)
        if run is not None:
            await session.refresh(run)
            if run.status in ("waiting", "failed", "completed"):
                return run
    raise AssertionError("run did not finish in time")


async def _trigger(session, engine, wf, input_data):
    run = await engine.trigger_workflow(
        session, wf.id, WorkflowRunCreate(input_data=input_data)
    )
    run = await _wait_run(session, run.id)
    tasks = (await session.execute(
        select(Task).where(Task.workflow_run_id == run.id)
    )).scalars().all()
    return run, tasks


@pytest.mark.asyncio
async def test_matching_rule_overrides_static_assignment(session, engine):
    static_group = await _make_group(session, "static")
    target_group = await _make_group(session, "target")
    static_user = await _make_user(session, "static")
    wf = await _make_human_workflow(
        session,
        {
            "assigned_to_user_id": static_user.id,
            "assigned_group_id": static_group.id,
            "assignment_rules": [
                {
                    "when": "data['estimated_budget'] >= 100000",
                    "assigned_group_id": target_group.id,
                }
            ],
        },
    )

    run, tasks = await _trigger(session, engine, wf, {"estimated_budget": 150000})

    assert run.status == "waiting"
    assert len(tasks) == 1
    assert tasks[0].assigned_group_id == target_group.id
    # The rule did not set a user, so the static user stays assigned.
    assert tasks[0].assigned_to_user_id == static_user.id


@pytest.mark.asyncio
async def test_unconditional_fallback_rule_when_no_rule_matches(session, engine):
    static_group = await _make_group(session, "static")
    finance_user = await _make_user(session, "finance")
    fallback_group = await _make_group(session, "fallback")
    wf = await _make_human_workflow(
        session,
        {
            "assigned_group_id": static_group.id,
            "assignment_rules": [
                {
                    "when": "data['department'] == 'Finance'",
                    "assigned_to_user_id": finance_user.id,
                },
                {"assigned_group_id": fallback_group.id},
            ],
        },
    )

    run, tasks = await _trigger(session, engine, wf, {"department": "Sales"})

    assert run.status == "waiting"
    assert len(tasks) == 1
    assert tasks[0].assigned_group_id == fallback_group.id


@pytest.mark.asyncio
async def test_no_rule_match_keeps_static_assignment(session, engine):
    static_group = await _make_group(session, "static")
    target_group = await _make_group(session, "target")
    wf = await _make_human_workflow(
        session,
        {
            "assigned_group_id": static_group.id,
            "assignment_rules": [
                {
                    "when": "data['estimated_budget'] >= 100000",
                    "assigned_group_id": target_group.id,
                }
            ],
        },
    )

    run, tasks = await _trigger(session, engine, wf, {"estimated_budget": 500})

    assert run.status == "waiting"
    assert len(tasks) == 1
    assert tasks[0].assigned_group_id == static_group.id


@pytest.mark.asyncio
async def test_invalid_rule_expression_fails_closed(session, engine):
    target_group = await _make_group(session, "target")
    wf = await _make_human_workflow(
        session,
        {
            "assignment_rules": [
                {
                    "when": "data['broken'",
                    "assigned_group_id": target_group.id,
                }
            ],
        },
    )

    run, tasks = await _trigger(session, engine, wf, {"estimated_budget": 1})

    assert run.status == "failed"
    assert "assignment_rules[0]" in run.error_message
    assert "data['broken'" in run.error_message
    assert tasks == []
