"""Run Monitor WebSocket updates: push on run/step change, close on terminal."""
import asyncio

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api import realtime
from app.models.auth import User
from app.models.schemas import StepInstance, Workflow, WorkflowRun
from app.models.tenancy import Tenant
from app.services.auth_service import auth_service


class _FakeWebSocket:
    def __init__(self):
        self.sent = []
        self.closed = None
        self.changed = asyncio.Event()

    async def send_json(self, data):
        self.sent.append(data)
        self.changed.set()

    async def close(self, code=None):
        self.closed = code
        self.changed.set()


async def _seed_run(factory):
    async with factory() as db:
        db.add(Tenant(id=1, name="T", slug="t", is_active=True))
        await db.flush()
        db.add(Workflow(id=1, tenant_id=1, name="WF"))
        await db.flush()
        run = WorkflowRun(workflow_id=1, tenant_id=1, status="running", workflow_name="WF")
        db.add(run)
        await db.flush()
        step = StepInstance(
            workflow_run_id=run.id, tenant_id=1, step_type="delay", status="running"
        )
        db.add(step)
        await db.commit()
        return run.id, step.id


async def _wait_for(predicate, timeout=3.0):
    loops = int(timeout / 0.02)
    for _ in range(loops):
        if predicate():
            return True
        await asyncio.sleep(0.02)
    return predicate()


@pytest.mark.asyncio
async def test_stream_pushes_on_change_and_closes_on_terminal_status(db_engine):
    factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    run_id, step_id = await _seed_run(factory)

    ws = _FakeWebSocket()
    task = asyncio.create_task(
        realtime.stream_run_updates(
            ws, run_id, poll_seconds=0.05, session_factory=factory
        )
    )
    try:
        assert await _wait_for(lambda: len(ws.sent) >= 1)
        assert ws.sent[0]["type"] == "snapshot"
        assert ws.sent[0]["status"] == "running"

        # No change in the DB -> no extra messages.
        await asyncio.sleep(0.2)
        assert len(ws.sent) == 1

        # A step state change pushes one run_update.
        async with factory() as db:
            step = await db.get(StepInstance, step_id)
            step.status = "completed"
            await db.commit()
        assert await _wait_for(lambda: len(ws.sent) >= 2)
        assert ws.sent[1]["type"] == "run_update"
        assert ws.sent[1]["status"] == "running"

        # Terminal run status pushes a final update and closes the socket.
        async with factory() as db:
            run = await db.get(WorkflowRun, run_id)
            run.status = "completed"
            await db.commit()
        await asyncio.wait_for(task, timeout=3)
        assert ws.sent[-1]["status"] == "completed"
        assert ws.closed == 1000
    finally:
        if not task.done():
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task


@pytest.mark.asyncio
async def test_stream_reports_deleted_run(db_engine):
    factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    run_id, _ = await _seed_run(factory)
    async with factory() as db:
        run = await db.get(WorkflowRun, run_id)
        await db.delete(run)
        await db.commit()

    ws = _FakeWebSocket()
    await asyncio.wait_for(
        realtime.stream_run_updates(
            ws, run_id, poll_seconds=0.05, session_factory=factory
        ),
        timeout=3,
    )
    assert ws.sent[-1]["type"] == "run_deleted"
    assert ws.closed == 1000


@pytest.mark.asyncio
async def test_authenticate_ws_token_accepts_valid_and_rejects_bad(db_engine, monkeypatch):
    factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as db:
        db.add(Tenant(id=1, name="T", slug="t", is_active=True))
        await db.flush()
        user = User(
            id=1, username="admin", email="a@test.local", password_hash="x",
            role="admin", tenant_id=1, is_active=True, is_verified=True,
        )
        db.add(user)
        await db.commit()

    monkeypatch.setattr(realtime, "async_session_factory", factory)
    token = auth_service.create_access_token({"sub": "1"})
    authed = await realtime.authenticate_ws_token(token)
    assert authed is not None and authed.id == 1
    assert await realtime.authenticate_ws_token("not-a-token") is None
    assert await realtime.authenticate_ws_token(None) is None
