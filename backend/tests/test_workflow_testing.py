"""Workflow debug mode and test case regression tests."""
import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.schemas import Workflow, WorkflowRun
from app.schemas.workflow import WorkflowCreate
from app.services import workflow_debug as debug_service
from app.services import workflow_engine as we_module
from app.services import workflow_test_cases as case_service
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


async def _create(engine, session, steps, config=None):
    wf = await engine.create_workflow(
        session, WorkflowCreate(name="DebugTestWF", steps=steps, config=config or {})
    )
    wf = await session.get(Workflow, wf.id)
    await session.refresh(wf, attribute_names=["steps"])
    return wf


@pytest.mark.asyncio
async def test_debug_steps_one_at_a_time_and_inspects_context(engine, session):
    wf = await _create(
        engine,
        session,
        [
            {"step_type": "delay", "title": "Wait", "definition": {"seconds": 5}},
            {"step_type": "custom_code", "title": "Code", "definition": {"code": "output['ok'] = True"}},
            {"step_type": "email", "title": "Mail", "definition": {"to": "x@example.com"}},
        ],
    )
    runs_before = (await session.execute(
        select(func.count()).select_from(WorkflowRun).where(WorkflowRun.workflow_id == wf.id)
    )).scalar()
    sess = await debug_service.start_debug_session(session, wf.id, {"ticket": 7})
    resp = debug_service.session_response(sess, sorted(wf.steps, key=lambda s: s.position))
    assert resp["status"] == "paused"
    assert resp["completed_steps"] == 0
    assert resp["total_steps"] == 3
    assert resp["context"] == {"ticket": 7}
    assert "Debug mode only" in resp["warnings"][0]

    sess = await debug_service.step_debug_session(session, wf.id, sess.id)
    resp = debug_service.session_response(sess)
    assert resp["completed_steps"] == 1
    assert resp["last_step"]["step_type"] == "delay"
    assert resp["context"]["delayed"] is True
    assert resp["context"]["ticket"] == 7

    sess = await debug_service.step_debug_session(session, wf.id, sess.id, {"pinned": "yes"})
    resp = debug_service.session_response(sess)
    assert resp["completed_steps"] == 2
    assert resp["context"]["pinned"] == "yes"
    assert resp["last_step"]["simulated_output"]["code_executed"] is False

    sess = await debug_service.step_debug_session(session, wf.id, sess.id)
    resp = debug_service.session_response(sess)
    assert resp["status"] == "completed"
    assert resp["completed_steps"] == 3
    assert resp["last_step"]["simulated_output"]["email_sent"] is False
    assert resp["next_step_id"] is None

    runs_after = (await session.execute(
        select(func.count()).select_from(WorkflowRun).where(WorkflowRun.workflow_id == wf.id)
    )).scalar()
    assert runs_after == runs_before


@pytest.mark.asyncio
async def test_debug_start_from_selected_step_and_stop(engine, session):
    wf = await _create(
        engine,
        session,
        [
            {"step_type": "delay", "title": "First", "definition": {"seconds": 0}},
            {"step_type": "delay", "title": "Second", "definition": {"seconds": 0}},
            {"step_type": "delay", "title": "Third", "definition": {"seconds": 0}},
        ],
    )
    _first, second, _third = sorted(wf.steps, key=lambda s: s.position)
    sess = await debug_service.start_debug_session(
        session, wf.id, {}, start_step_id=second.id
    )
    resp = debug_service.session_response(sess)
    assert resp["total_steps"] == 2
    assert resp["next_step_id"] == second.id

    stopped = await debug_service.stop_debug_session(session, wf.id, sess.id)
    assert stopped.status == "stopped"
    with pytest.raises(ValueError, match="not active"):
        await debug_service.step_debug_session(session, wf.id, sess.id)

    with pytest.raises(ValueError, match="not part of this workflow"):
        await debug_service.start_debug_session(session, wf.id, {}, start_step_id=999999)


@pytest.mark.asyncio
async def test_debug_continue_honors_before_and_after_breakpoints(engine, session):
    wf = await _create(
        engine,
        session,
        [
            {"step_type": "delay", "title": "A", "definition": {"seconds": 0}},
            {"step_type": "custom_code", "title": "B", "definition": {"code": "output['b'] = 1"}},
            {"step_type": "delay", "title": "C", "definition": {"seconds": 0}},
        ],
    )
    a, b, c = sorted(wf.steps, key=lambda s: s.position)
    sess = await debug_service.start_debug_session(
        session,
        wf.id,
        {},
        breakpoints_before=[c.id],
        breakpoints_after=[a.id],
    )
    sess = await debug_service.continue_debug_session(session, wf.id, sess.id)
    resp = debug_service.session_response(sess)
    assert [s["step_id"] for s in resp["steps"]] == [a.id]
    assert resp["status"] == "paused"

    sess = await debug_service.continue_debug_session(session, wf.id, sess.id)
    resp = debug_service.session_response(sess)
    assert [s["step_id"] for s in resp["steps"]] == [a.id, b.id]
    assert resp["next_step_id"] == c.id
    assert resp["status"] == "paused"

    sess = await debug_service.continue_debug_session(session, wf.id, sess.id)
    resp = debug_service.session_response(sess)
    assert [s["step_id"] for s in resp["steps"]] == [a.id, b.id, c.id]
    assert resp["status"] == "completed"


@pytest.mark.asyncio
async def test_debug_condition_routes_use_pinned_input(engine, session):
    wf = await _create(
        engine,
        session,
        [
            {"step_type": "condition", "title": "Check", "definition": {}},
            {"step_type": "delay", "title": "High", "definition": {"seconds": 0}},
            {"step_type": "delay", "title": "Low", "definition": {"seconds": 0}},
        ],
    )
    await session.refresh(wf, attribute_names=["steps"])
    cond, high, low = sorted(wf.steps, key=lambda s: s.position)
    cond.definition = {
        "routes": [{"expression": "data['priority'] == 'high'", "target_step_id": high.id}],
        "default_target_step_id": low.id,
    }
    wf.config = {"start_step_ids": [cond.id]}
    await session.commit()
    sess = await debug_service.start_debug_session(session, wf.id, {"priority": "high"})
    sess = await debug_service.continue_debug_session(session, wf.id, sess.id)
    resp = debug_service.session_response(sess)
    ids = [s["step_id"] for s in resp["steps"]]
    assert cond.id in ids and high.id in ids and low.id not in ids


@pytest.mark.asyncio
async def test_test_case_crud_validation_and_run(engine, session):
    wf = await _create(
        engine,
        session,
        [
            {"step_type": "delay", "definition": {"seconds": 0}},
            {"step_type": "email", "definition": {"to": "x@example.com"}},
        ],
    )
    with pytest.raises(ValueError, match="cannot be empty"):
        await case_service.create_test_case(session, wf.id, name="  ")

    passing = await case_service.create_test_case(
        session,
        wf.id,
        name="High priority",
        description="ticket context",
        input_data={"ticket": 7},
        expected_output={"ticket": 7, "delayed": True},
    )
    failing = await case_service.create_test_case(
        session,
        wf.id,
        name="Bad expectation",
        input_data={"ticket": 7},
        expected_output={"ticket": 8},
    )
    listed = await case_service.list_test_cases(session, wf.id)
    assert [c.name for c in listed] == ["High priority", "Bad expectation"]

    result = await case_service.run_test_case_by_id(session, wf.id, passing.id)
    assert result["passed"] is True
    assert result["errors"] == []
    assert result["final_context"]["ticket"] == 7
    await session.refresh(passing)
    assert passing.last_run_passed is True
    assert passing.last_run_at is not None

    result_bad = await case_service.run_test_case_by_id(session, wf.id, failing.id)
    assert result_bad["passed"] is False
    assert result_bad["mismatches"][0]["path"] == "ticket"
    await session.refresh(failing)
    assert failing.last_run_passed is False

    updated = await case_service.update_test_case(
        session,
        wf.id,
        failing.id,
        name="Fixed expectation",
        expected_output={"ticket": 7},
        enabled=False,
    )
    assert updated.name == "Fixed expectation"
    assert updated.enabled is False

    with pytest.raises(ValueError, match="Test case not found"):
        await case_service.get_test_case(session, wf.id, 999999)

    await case_service.delete_test_case(session, wf.id, passing.id)
    assert [c.name for c in await case_service.list_test_cases(session, wf.id)] == ["Fixed expectation"]


@pytest.mark.asyncio
async def test_run_all_test_cases_reports_summary_and_skips_disabled(engine, session):
    wf = await _create(
        engine,
        session,
        [{"step_type": "delay", "definition": {"seconds": 0}}],
    )
    await case_service.create_test_case(
        session, wf.id, name="Pass", input_data={"a": 1}, expected_output={"a": 1}
    )
    await case_service.create_test_case(
        session, wf.id, name="Fail", input_data={"a": 1}, expected_output={"a": 2}
    )
    await case_service.create_test_case(
        session, wf.id, name="Disabled", input_data={}, expected_output={}, enabled=False
    )
    summary = await case_service.run_all_test_cases(session, wf.id)
    assert summary["total"] == 3
    assert summary["run"] == 2
    assert summary["passed"] == 1
    assert summary["failed"] == 1
    assert summary["skipped"] == 1
    by_name = {r["name"]: r for r in summary["results"]}
    assert by_name["Pass"]["passed"] is True
    assert by_name["Fail"]["passed"] is False


@pytest.mark.asyncio
async def test_test_case_fails_when_workflow_is_invalid(engine, session):
    wf = await _create(
        engine,
        session,
        [{"step_type": "no_such_type", "definition": {}}],
    )
    case = await case_service.create_test_case(session, wf.id, name="Invalid WF", input_data={})
    result = await case_service.run_test_case_by_id(session, wf.id, case.id)
    assert result["passed"] is False
    assert any("unknown step type" in e for e in result["errors"])
