"""Low engine finding: dry-run graph validation gaps.

Before, dry_run_workflow's walker/validator:
- did not detect cycles (a cyclic graph was walked once with only a vague
  "no start step" warning),
- ignored on_failure_target_step_id / on_true / on_false / default routes when
  collecting/validating edges,
- did not validate nested loop inner_step, try_catch try/catch steps, or
  sub_workflow workflow_id.
"""
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.schemas import Workflow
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
    wf = await engine.create_workflow(session, WorkflowCreate(name="DryRunLowWF", steps=steps, config=config or {}))
    wf = await session.get(Workflow, wf.id)
    await session.refresh(wf, attribute_names=["steps"])
    return wf


@pytest.mark.asyncio
async def test_cycle_is_reported(engine, session):
    wf = await _create(engine, session, [
        {"step_type": "delay", "title": "A", "definition": {"seconds": 0}},
        {"step_type": "delay", "title": "B", "definition": {"seconds": 0}},
    ])
    await session.refresh(wf, attribute_names=["steps"])
    a, b = sorted(wf.steps, key=lambda s: s.position)
    a.definition = {"seconds": 0, "next_step_id": b.id}
    b.definition = {"seconds": 0, "next_step_id": a.id}
    wf.config = {"start_step_ids": [a.id]}
    await session.commit()

    rep = await dry_run_workflow(session, wf.id, {})
    assert rep["valid"] is False
    assert any("cycle" in e for e in rep["errors"]), rep["errors"]


@pytest.mark.asyncio
async def test_failure_route_is_validated_and_simulated(engine, session):
    wf = await _create(engine, session, [
        {"step_type": "email", "title": "Main", "definition": {"to": "a@example.com", "subject": "x"}},
        {"step_type": "delay", "title": "Ok", "definition": {"seconds": 0}},
        {"step_type": "delay", "title": "Handler", "definition": {"seconds": 0}},
    ])
    await session.refresh(wf, attribute_names=["steps"])
    main, ok, handler = sorted(wf.steps, key=lambda s: s.position)
    main.definition = {
        "to": "a@example.com", "subject": "x",
        "next_step_id": ok.id,
        "on_failure_target_step_id": 999999,
    }
    wf.config = {"start_step_ids": [main.id]}
    await session.commit()
    rep = await dry_run_workflow(session, wf.id, {})
    assert rep["valid"] is False
    assert any("999999" in e and "does not exist" in e for e in rep["errors"]), rep["errors"]

    main.definition["on_failure_target_step_id"] = handler.id
    await session.commit()
    rep2 = await dry_run_workflow(session, wf.id, {})
    assert rep2["valid"] is True, rep2["errors"]
    visited = [s["step_id"] for s in rep2["steps"]]
    assert ok.id in visited and handler.id in visited


@pytest.mark.asyncio
async def test_condition_on_true_on_false_dangling_targets_are_errors(engine, session):
    wf = await _create(engine, session, [
        {"step_type": "condition", "definition": {"expression": "data['x'] > 1"}},
        {"step_type": "delay", "definition": {"seconds": 0}},
    ])
    await session.refresh(wf, attribute_names=["steps"])
    cond, delay = sorted(wf.steps, key=lambda s: s.position)
    cond.definition = {"expression": "data['x'] > 1", "on_true": 777777, "on_false": delay.id}
    wf.config = {"start_step_ids": [cond.id]}
    await session.commit()
    rep = await dry_run_workflow(session, wf.id, {"x": 5})
    assert rep["valid"] is False
    assert any("777777" in e and "does not exist" in e for e in rep["errors"]), rep["errors"]


@pytest.mark.asyncio
async def test_nested_loop_try_catch_subworkflow_are_validated(engine, session):
    wf = await _create(engine, session, [
        {"step_type": "loop", "title": "L", "definition": {
            "collection": [1],
            "inner_step": {"step_type": "no_such_inner", "definition": {}},
        }},
        {"step_type": "try_catch", "title": "T", "definition": {
            "try_steps": [{"step_type": "custom_code", "definition": {"code": "def bad(:"}}],
            "catch_steps": [],
        }},
        {"step_type": "sub_workflow", "title": "S", "definition": {}},
    ])
    rep = await dry_run_workflow(session, wf.id, {})
    assert rep["valid"] is False
    joined = " | ".join(rep["errors"])
    assert "inner_step" in joined and "unknown step type 'no_such_inner'" in joined
    assert "try_steps[0]" in joined and "Python syntax error" in joined
    assert "sub_workflow requires a numeric workflow_id" in joined


@pytest.mark.asyncio
async def test_valid_nested_structures_pass(engine, session):
    wf = await _create(engine, session, [
        {"step_type": "loop", "definition": {
            "collection": [1, 2],
            "inner_step": {"step_type": "calculation", "definition": {"expression": "data['item'] + 1"}},
        }},
        {"step_type": "try_catch", "definition": {
            "try_steps": [{"step_type": "delay", "definition": {"seconds": 0}}],
            "catch_steps": [{"step_type": "delay", "definition": {"seconds": 0}}],
        }},
        {"step_type": "sub_workflow", "definition": {"workflow_id": 123}},
    ])
    rep = await dry_run_workflow(session, wf.id, {})
    assert rep["valid"] is True, rep["errors"]
