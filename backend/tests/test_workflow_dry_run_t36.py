"""T3.6: workflow dry-run simulation (no side effects, no run rows)."""
import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.schemas import Workflow, WorkflowRun
from app.schemas.workflow import WorkflowCreate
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


async def _create(engine, session, steps, config=None):
    wf = await engine.create_workflow(session, WorkflowCreate(name="DryRunWF", steps=steps, config=config or {}))
    wf = await session.get(Workflow, wf.id)
    await session.refresh(wf, attribute_names=["steps"])
    return wf


@pytest.mark.asyncio
async def test_linear_dry_run_simulates_without_creating_runs(engine, session):
    wf = await _create(engine, session, [
        {"step_type": "delay", "definition": {"seconds": 5}},
        {"step_type": "custom_code", "definition": {"code": "output['ok'] = True"}},
        {"step_type": "email", "definition": {"to": "x@example.com", "subject": "Hi"}},
    ])
    runs_before = (await session.execute(
        select(func.count()).select_from(WorkflowRun).where(WorkflowRun.workflow_id == wf.id)
    )).scalar()

    rep = await dry_run_workflow(session, wf.id, {"ticket": 1})
    assert rep["valid"] is True
    assert rep["dry_run"] is True
    assert rep["step_count"] == 3
    assert [s["status"] for s in rep["steps"]] == ["simulated", "simulated", "simulated"]
    email_step = rep["steps"][2]
    assert email_step["simulated_output"]["email_sent"] is False
    assert rep["final_context"]["ticket"] == 1
    assert any("Dry run only" in w for w in rep["warnings"])

    runs_after = (await session.execute(
        select(func.count()).select_from(WorkflowRun).where(WorkflowRun.workflow_id == wf.id)
    )).scalar()
    assert runs_after == runs_before


@pytest.mark.asyncio
async def test_unknown_step_type_and_bad_code_are_errors(engine, session):
    wf = await _create(engine, session, [
        {"step_type": "no_such_type", "definition": {}},
        {"step_type": "custom_code", "definition": {"code": "def broken(:"}},
    ])
    rep = await dry_run_workflow(session, wf.id, {})
    assert rep["valid"] is False
    joined = " | ".join(rep["errors"])
    assert "unknown step type" in joined
    assert "Python syntax error" in joined


@pytest.mark.asyncio
async def test_condition_route_is_evaluated_with_sample_input(engine, session):
    wf = await _create(engine, session, [
        {"step_type": "condition", "definition": {}},
        {"step_type": "delay", "title": "Path A", "definition": {"seconds": 0}},
        {"step_type": "delay", "title": "Path B", "definition": {"seconds": 0}},
    ])
    await session.refresh(wf, attribute_names=["steps"])
    cond, step_a, step_b = sorted(wf.steps, key=lambda s: s.position)
    cond.definition = {
        "routes": [{"expression": "data['priority'] == 'high'", "target_step_id": step_a.id}],
        "default_target_step_id": step_b.id,
    }
    wf.config = {"start_step_ids": [cond.id]}
    await session.commit()

    rep = await dry_run_workflow(session, wf.id, {"priority": "high"})
    assert rep["valid"] is True
    cond_rep = next(s for s in rep["steps"] if s["step_id"] == cond.id)
    assert cond_rep["route_taken"] == [step_a.id]
    visited_ids = [s["step_id"] for s in rep["steps"]]
    assert step_a.id in visited_ids
    assert step_b.id not in visited_ids
    assert any("unreachable" in w for w in rep["warnings"])

    rep_low = await dry_run_workflow(session, wf.id, {"priority": "low"})
    cond_low = next(s for s in rep_low["steps"] if s["step_id"] == cond.id)
    assert cond_low["route_taken"] == [step_b.id]


@pytest.mark.asyncio
async def test_bad_condition_expression_and_dangling_target_are_errors(engine, session):
    wf = await _create(engine, session, [
        {"step_type": "condition", "definition": {}},
        {"step_type": "delay", "definition": {"seconds": 0}},
    ])
    await session.refresh(wf, attribute_names=["steps"])
    cond, delay = sorted(wf.steps, key=lambda s: s.position)
    cond.definition = {
        "routes": [{"expression": "data['broken'", "target_step_id": delay.id}],
        "default_target_step_id": 999999,
    }
    wf.config = {"start_step_ids": [cond.id]}
    await session.commit()

    rep = await dry_run_workflow(session, wf.id, {})
    assert rep["valid"] is False
    joined = " | ".join(rep["errors"])
    assert "does not exist" in joined
    assert "Condition" in joined or "SyntaxError" in joined


@pytest.mark.asyncio
async def test_dry_run_missing_workflow_raises(engine, session):
    with pytest.raises(ValueError, match="not found"):
        await dry_run_workflow(session, 999999, {})
