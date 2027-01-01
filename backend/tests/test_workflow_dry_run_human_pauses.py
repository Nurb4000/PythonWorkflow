"""Dry-run and debug mode report steps that would pause for human action."""
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.schemas import Workflow
from app.schemas.workflow import WorkflowCreate
from app.services import workflow_debug as debug_service
from app.services import workflow_engine as we_module
from app.services.workflow_dry_run import dry_run_workflow
from app.services.workflow_engine import WorkflowEngine


@pytest_asyncio.fixture
async def session(db_engine):
    async with async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)() as s:
        yield s


@pytest.fixture
def engine(db_engine, monkeypatch):
    factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(we_module, "async_session_factory", factory)
    return WorkflowEngine()


async def _create(engine, session, steps):
    wf = await engine.create_workflow(
        session, WorkflowCreate(name="DryRunPauseWF", steps=steps, config={})
    )
    wf = await session.get(Workflow, wf.id)
    await session.refresh(wf, attribute_names=["steps"])
    return wf


@pytest.mark.asyncio
async def test_dry_run_reports_human_pause_steps_and_warning(engine, session):
    wf = await _create(engine, session, [
        {"step_type": "delay", "title": "Prepare", "definition": {"seconds": 0}},
        {"step_type": "human_task", "title": "Approve ticket", "definition": {"title": "Approve"}},
        {"step_type": "approval", "title": "Manager sign-off", "definition": {"title": "Sign"}},
    ])
    steps = sorted(wf.steps, key=lambda s: s.position)
    delay_step, human_step, approval_step = steps

    rep = await dry_run_workflow(session, wf.id, {"ticket": 1})
    assert rep["valid"] is True, rep["errors"]
    assert rep["pause_steps"] == [
        {"step_id": human_step.id, "title": "Approve ticket", "step_type": "human_task"},
        {"step_id": approval_step.id, "title": "Manager sign-off", "step_type": "approval"},
    ]
    by_id = {s["step_id"]: s for s in rep["steps"]}
    assert by_id[delay_step.id]["pauses_for_human"] is False
    assert by_id[human_step.id]["pauses_for_human"] is True
    assert by_id[approval_step.id]["pauses_for_human"] is True
    assert any(
        "pause for human action" in w
        and "Approve ticket" in w
        and "Manager sign-off" in w
        for w in rep["warnings"]
    ), rep["warnings"]


@pytest.mark.asyncio
async def test_disabled_human_step_is_not_a_pause(engine, session):
    wf = await _create(engine, session, [
        {"step_type": "human_task", "title": "Disabled review", "is_enabled": False,
         "definition": {"title": "Review"}},
        {"step_type": "delay", "title": "Work", "definition": {"seconds": 0}},
    ])
    rep = await dry_run_workflow(session, wf.id, {})
    assert rep["valid"] is True, rep["errors"]
    assert rep["pause_steps"] == []
    human = next(s for s in rep["steps"] if s["step_type"] == "human_task")
    assert human["status"] == "skipped"
    assert human["pauses_for_human"] is False
    assert not any("pause for human action" in w for w in rep["warnings"])


@pytest.mark.asyncio
async def test_workflow_without_human_steps_has_no_pause_list(engine, session):
    wf = await _create(engine, session, [
        {"step_type": "delay", "title": "Only work", "definition": {"seconds": 0}},
    ])
    rep = await dry_run_workflow(session, wf.id, {})
    assert rep["pause_steps"] == []


@pytest.mark.asyncio
async def test_debug_session_marks_human_pause_steps(engine, session):
    wf = await _create(engine, session, [
        {"step_type": "delay", "title": "Prepare", "definition": {"seconds": 0}},
        {"step_type": "approval", "title": "Manager sign-off", "definition": {"title": "Sign"}},
    ])
    steps = sorted(wf.steps, key=lambda s: s.position)
    _delay, approval = steps

    sess = await debug_service.start_debug_session(session, wf.id, {})
    resp = debug_service.session_response(sess, steps)
    assert resp["pause_steps"] == [
        {"step_id": approval.id, "title": "Manager sign-off", "step_type": "approval"},
    ]

    sess = await debug_service.step_debug_session(session, wf.id, sess.id)
    resp = debug_service.session_response(sess, steps)
    assert resp["last_step"]["pauses_for_human"] is False
    sess = await debug_service.step_debug_session(session, wf.id, sess.id)
    resp = debug_service.session_response(sess, steps)
    assert resp["last_step"]["pauses_for_human"] is True
    assert resp["last_step"]["simulated_output"]["status"] == "pending_human_action"
