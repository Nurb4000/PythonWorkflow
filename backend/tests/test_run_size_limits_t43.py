"""T4.3: per-step output and run-context size limits.

A runaway workflow step (or a chain of merges) must not be able to bloat the
database / run context without bound. The engine checks both caps after each
step and rejects oversized trigger inputs before creating rows.
"""
import asyncio
import time

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.models.schemas import StepInstance, Workflow, WorkflowRun
from app.schemas.workflow import WorkflowCreate, WorkflowRunCreate
from app.services import workflow_engine as we_module
from app.services.workflow_engine import PayloadTooLargeError, WorkflowEngine, _payload_size_bytes


@pytest_asyncio.fixture
async def session(db_engine):
    async with async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)() as s:
        yield s


@pytest.fixture
def engine(db_engine, monkeypatch):
    factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(we_module, "async_session_factory", factory)
    return WorkflowEngine()


async def wait_run(session, run_id, timeout=8.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        await asyncio.sleep(0.05)
        run = await session.get(WorkflowRun, run_id)
        if run is not None:
            await session.refresh(run)
            if run.status in ("completed", "failed", "waiting"):
                return run
    raise AssertionError("run did not finish in time")


async def create_workflow(engine, session, steps):
    wf = await engine.create_workflow(session, WorkflowCreate(name="SizeLimit", steps=steps))
    wf = await session.get(Workflow, wf.id)
    await session.refresh(wf, attribute_names=["steps"])
    return wf


def test_payload_size_helper_measures_utf8_json():
    assert _payload_size_bytes({"a": 1}) == len('{"a":1}'.encode())
    # Non-ASCII characters count as their UTF-8 byte length, not code points.
    assert _payload_size_bytes({"a": "é"}) > len('{"a":"é"}')


@pytest.mark.asyncio
async def test_oversized_step_output_fails_run_without_retry(engine, session, monkeypatch):
    monkeypatch.setattr(settings, "max_step_output_bytes", 300)
    monkeypatch.setattr(settings, "max_run_context_bytes", 0)
    wf = await create_workflow(engine, session, [
        {
            "step_type": "custom_code",
            "max_retries": 3,
            "definition": {"code": "output['blob'] = 'x' * 1000"},
        },
    ])
    run = await engine.trigger_workflow(session, wf.id, WorkflowRunCreate(max_retries=3))
    run = await wait_run(session, run.id)
    assert run.status == "failed"
    assert "exceeds the configured limit" in (run.error_message or "")
    inst = (await session.execute(
        select(StepInstance).where(StepInstance.workflow_run_id == run.id)
    )).scalar_one()
    assert inst.status == "failed"
    # Deterministic size violation: retries are skipped.
    assert inst.retry_count == 0


@pytest.mark.asyncio
async def test_oversized_run_input_is_rejected_before_creating_rows(engine, session, monkeypatch):
    monkeypatch.setattr(settings, "max_run_context_bytes", 200)
    wf = await create_workflow(engine, session, [
        {"step_type": "delay", "definition": {"seconds": 0}},
    ])
    before = (await session.execute(
        select(WorkflowRun).where(WorkflowRun.workflow_id == wf.id)
    )).scalars().all()
    with pytest.raises(PayloadTooLargeError, match="Run input"):
        await engine.trigger_workflow(
            session, wf.id, WorkflowRunCreate(input_data={"blob": "x" * 500})
        )
    after = (await session.execute(
        select(WorkflowRun).where(WorkflowRun.workflow_id == wf.id)
    )).scalars().all()
    assert len(after) == len(before)


@pytest.mark.asyncio
async def test_accumulated_run_context_limit_fails_run(engine, session, monkeypatch):
    # Each step output is small, but the merged run context crosses the cap.
    monkeypatch.setattr(settings, "max_step_output_bytes", 0)
    monkeypatch.setattr(settings, "max_run_context_bytes", 400)
    wf = await create_workflow(engine, session, [
        {"step_type": "custom_code", "definition": {"code": "output['a'] = 'x' * 200"}},
        {"step_type": "custom_code", "definition": {"code": "output['b'] = 'y' * 250"}},
    ])
    run = await engine.trigger_workflow(session, wf.id, WorkflowRunCreate())
    run = await wait_run(session, run.id)
    assert run.status == "failed"
    assert "Run context after step" in (run.error_message or "")
    assert "exceeds the configured limit" in (run.error_message or "")


@pytest.mark.asyncio
async def test_limits_disabled_when_zero(engine, session, monkeypatch):
    monkeypatch.setattr(settings, "max_step_output_bytes", 0)
    monkeypatch.setattr(settings, "max_run_context_bytes", 0)
    wf = await create_workflow(engine, session, [
        {"step_type": "custom_code", "definition": {"code": "output['blob'] = 'x' * 5000"}},
    ])
    run = await engine.trigger_workflow(session, wf.id, WorkflowRunCreate())
    run = await wait_run(session, run.id)
    assert run.status == "completed"
