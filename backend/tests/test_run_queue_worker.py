"""Durable run queue / worker model regression tests.

Covers:
  * workers claim pending runs with SKIP LOCKED and mark claimed_by/heartbeat;
  * the background worker loop picks up pending runs and executes them;
  * per-workflow and per-tenant concurrency limits block extra claims;
  * heartbeat_at is refreshed while a run executes;
  * graceful drain waits for active runs and marks timed-out runs failed;
  * queue migration columns and unique alembic revision ids.
"""
import asyncio
import re
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.models.schemas import StepInstance, Workflow, WorkflowRun, WorkflowStep
from app.models.tenancy import Tenant
from app.services import workflow_engine as we_module
from app.services.run_worker import RunWorker
from app.services.workflow_engine import WorkflowEngine


@pytest.fixture
async def session(db_engine):
    async with async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)() as s:
        yield s


@pytest.fixture
def factory(db_engine):
    return async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)


@pytest.fixture
def engine(factory, monkeypatch):
    monkeypatch.setattr(we_module, "async_session_factory", factory)
    return WorkflowEngine()


class _FakeExecutor:
    def __init__(self, delay=0.0):
        self.delay = delay
        self.calls = 0

    async def execute(self, input_data, step_definition, db=None):
        self.calls += 1
        if self.delay:
            await asyncio.sleep(self.delay)
        return {"done": True}


async def _seed_run(
    session,
    status,
    step_statuses=("pending",),
    *,
    step_type="fake_queue",
    workflow=None,
    tenant_id=None,
):
    if workflow is None:
        workflow = Workflow(name=f"queue-{uuid.uuid4().hex[:8]}", tenant_id=tenant_id)
        session.add(workflow)
        await session.flush()
    steps = []
    for i in range(len(step_statuses)):
        st = WorkflowStep(
            workflow_id=workflow.id,
            step_type=step_type,
            definition={},
            position=i,
            title=f"step-{i}",
            is_enabled=True,
        )
        session.add(st)
        await session.flush()
        steps.append(st)
    run = WorkflowRun(
        workflow_id=workflow.id,
        status=status,
        workflow_name=workflow.name,
        tenant_id=tenant_id,
    )
    session.add(run)
    await session.flush()
    for st, stt in zip(steps, step_statuses):
        session.add(
            StepInstance(
                workflow_run_id=run.id,
                step_id=st.id,
                step_title=st.title,
                step_type=st.step_type,
                step_definition={},
                status=stt,
                position=st.position,
                input_data={},
            )
        )
    await session.commit()
    await session.refresh(run)
    return workflow, run


async def test_worker_claims_pending_run_and_sets_owner(session, engine, factory):
    _, run = await _seed_run(session, "pending")
    worker = RunWorker(engine=engine, session_factory=factory, worker_id="worker-claim")
    claimed = await worker.claim_next_run()
    assert claimed == run.id
    await session.refresh(run)
    assert run.claimed_by == "worker-claim"
    assert run.heartbeat_at is not None
    assert run.status == "pending"  # engine moves pending -> running when it starts


async def test_concurrent_workers_claim_distinct_runs(session, engine, factory):
    ids = set()
    for _ in range(3):
        _, run = await _seed_run(session, "pending")
        ids.add(run.id)
    w1 = RunWorker(engine=engine, session_factory=factory, worker_id="w1")
    w2 = RunWorker(engine=engine, session_factory=factory, worker_id="w2")
    claimed = await asyncio.gather(
        w1.claim_next_run(), w1.claim_next_run(), w2.claim_next_run()
    )
    assert all(c is not None for c in claimed)
    assert set(claimed) == ids  # no run claimed twice


async def test_claim_skips_fresh_claim_and_reclaims_stale(session, engine, factory):
    _, run = await _seed_run(session, "pending")
    w1 = RunWorker(engine=engine, session_factory=factory, worker_id="w1")
    w2 = RunWorker(engine=engine, session_factory=factory, worker_id="w2")
    assert await w1.claim_next_run() == run.id
    # A pending run with a fresh claim is left for its claiming worker.
    assert await w2.claim_next_run() is None
    # A stale claim (worker died before starting it) can be reclaimed.
    run.heartbeat_at = datetime.now(UTC) - timedelta(minutes=10)
    await session.commit()
    assert await w2.claim_next_run() == run.id


async def test_worker_loop_picks_up_and_executes_pending_run(session, engine, factory):
    _, run = await _seed_run(session, "pending")
    executor = _FakeExecutor(0.01)
    engine.step_executors["fake_queue"] = executor
    worker = RunWorker(
        engine=engine,
        session_factory=factory,
        poll_seconds=0.05,
        worker_id="worker-loop",
    )
    await worker.start()
    try:
        for _ in range(100):
            await asyncio.sleep(0.05)
            await session.refresh(run)
            if run.status == "completed":
                break
    finally:
        await worker.stop()
    await session.refresh(run)
    assert run.status == "completed"
    assert run.claimed_by == "worker-loop"
    assert executor.calls == 1


async def test_per_workflow_concurrency_limit(session, engine, factory, monkeypatch):
    monkeypatch.setattr(settings, "max_concurrent_runs_per_workflow", 1)
    workflow, running = await _seed_run(session, "running")
    _, pending = await _seed_run(session, "pending", workflow=workflow)
    worker = RunWorker(engine=engine, session_factory=factory, worker_id="limit-wf")
    assert await worker.claim_next_run() is None
    running.status = "completed"
    await session.commit()
    assert await worker.claim_next_run() == pending.id


async def test_per_tenant_concurrency_limit(session, engine, factory, monkeypatch):
    monkeypatch.setattr(settings, "max_concurrent_runs_per_tenant", 1)
    tenant = Tenant(name="Queue Tenant", slug=f"queue-{uuid.uuid4().hex[:8]}")
    session.add(tenant)
    await session.flush()
    await _seed_run(session, "running", tenant_id=tenant.id)
    _, pending = await _seed_run(session, "pending", tenant_id=tenant.id)
    worker = RunWorker(engine=engine, session_factory=factory, worker_id="limit-t")
    assert await worker.claim_next_run() is None
    other_tenant = Tenant(name="Queue Tenant 2", slug=f"queue-{uuid.uuid4().hex[:8]}")
    session.add(other_tenant)
    await session.flush()
    _, other_pending = await _seed_run(session, "pending", tenant_id=other_tenant.id)
    # The full tenant does not block another tenant's run.
    claimed = await worker.claim_next_run()
    assert claimed in (pending.id, other_pending.id)


async def test_heartbeat_refreshes_while_run_executes(session, engine, factory, monkeypatch):
    monkeypatch.setattr(settings, "run_worker_heartbeat_seconds", 0.05)
    _, run = await _seed_run(session, "pending")
    engine.step_executors["fake_queue"] = _FakeExecutor(0.45)
    task = engine._spawn_run(run.id)
    await asyncio.sleep(0.15)
    await session.refresh(run)
    first = run.heartbeat_at
    assert first is not None
    assert run.claimed_by == engine.worker_id
    await asyncio.sleep(0.15)
    await session.refresh(run)
    assert run.heartbeat_at > first
    await task
    await session.refresh(run)
    assert run.status == "completed"


async def test_drain_waits_for_active_run(session, engine):
    _, run = await _seed_run(session, "pending")
    engine.step_executors["fake_queue"] = _FakeExecutor(0.2)
    task = engine._spawn_run(run.id)
    await asyncio.sleep(0.02)
    result = await engine.drain_running_runs(timeout=2.0)
    assert result == {"waited": 1, "cancelled": 0}
    await task
    await session.refresh(run)
    assert run.status == "completed"


async def test_drain_timeout_marks_run_failed(session, engine):
    _, run = await _seed_run(session, "pending")
    engine.step_executors["fake_queue"] = _FakeExecutor(5.0)
    task = engine._spawn_run(run.id)
    await asyncio.sleep(0.05)
    result = await engine.drain_running_runs(timeout=0.1)
    assert result == {"waited": 0, "cancelled": 1}
    await asyncio.gather(task, return_exceptions=True)
    await session.refresh(run)
    assert run.status == "failed"
    assert "shutdown" in (run.error_message or "").lower()
    assert run.completed_at is not None


def test_queue_migration_follows_credentials_and_revisions_are_unique():
    root = Path(__file__).resolve().parents[1]
    versions = root / "alembic" / "versions"
    cred = (versions / "f7a8b9c0d1e2_add_credentials_table.py").read_text()
    queue_mig = (versions / "a8b9c0d1e2f3_add_run_queue_columns.py").read_text()
    assert "revision: str = 'f7a8b9c0d1e2'" in cred
    assert "down_revision: str | None = 'e4f5a6b7c8d9'" in cred
    assert "claimed_by" in queue_mig and "heartbeat_at" in queue_mig
    assert "'f7a8b9c0d1e2'" in queue_mig
    revisions = []
    for path in versions.glob("*.py"):
        match = re.search(
            r"^revision(?::\s*str)?\s*=\s*['\"]([^'\"]+)['\"]",
            path.read_text(),
            re.MULTILINE,
        )
        if match:
            revisions.append(match.group(1))
    assert len(revisions) == len(set(revisions)), "duplicate alembic revision id"
