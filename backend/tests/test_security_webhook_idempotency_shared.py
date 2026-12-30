"""Security finding: webhook idempotency was process-local.

Before, ``_idempotency_cache`` lived in each backend process, so a duplicate
delivery that reached another worker (or a restarted process) triggered the
workflow again. Now a successful webhook run is recorded in ``webhook_logs``
(workflow_id + idempotency_key + run_id, 15-minute window) on the endpoint's DB
session, and a Postgres transaction advisory lock serializes check-trigger-record
for one (workflow, key) across workers. The in-memory cache stays as a fast path.

The key is scoped to the workflow: the same header value on workflow B still
triggers workflow B.
"""
import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

import app.api.webhooks as wm
from app.core.database import Base
from app.models.schemas import Workflow, WorkflowRun
from app.models.webhook_log import WebhookLog


@pytest.fixture
async def db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as session:
        yield session
    await engine.dispose()


@pytest.fixture(autouse=True)
def _clean_cache():
    saved = wm._idempotency_cache.copy()
    wm._idempotency_cache.clear()
    yield
    wm._idempotency_cache.clear()
    wm._idempotency_cache.update(saved)


class _FakeRun:
    def __init__(self, run_id):
        self.id = run_id


async def _seed_workflows(db):
    db.add_all([
        Workflow(id=1, name="wf-idem-1", is_active=True),
        Workflow(id=2, name="wf-idem-2", is_active=True),
    ])
    await db.commit()


@pytest.mark.asyncio
async def test_replay_after_cache_clear_uses_shared_db_row(db, monkeypatch):
    await _seed_workflows(db)
    monkeypatch.setattr(wm.settings, "webhook_secret", "test-secret")
    monkeypatch.setattr(wm, "_check_rate_limit", lambda key: None)
    monkeypatch.setattr(wm, "_log_incoming", AsyncMock())

    calls = {"n": 0}

    async def fake_trigger(workflow_id, payload, auth_token=None):
        calls["n"] += 1
        return _FakeRun(200 + calls["n"])

    monkeypatch.setattr(wm.scheduler_service, "trigger_webhook", fake_trigger)

    r1 = await wm.webhook_trigger(
        workflow_id=1, payload={}, x_webhook_secret="test-secret",
        x_idempotency_key="shared-key", x_forwarded_for="1.2.3.4", db=db,
    )
    assert r1["run_id"] == 201 and calls["n"] == 1

    # Simulate another worker: the in-process cache is empty, the DB row remains.
    wm._idempotency_cache.clear()
    r2 = await wm.webhook_trigger(
        workflow_id=1, payload={}, x_webhook_secret="test-secret",
        x_idempotency_key="shared-key", x_forwarded_for="1.2.3.4", db=db,
    )
    assert r2["run_id"] == 201
    assert r2["idempotent"] is True
    assert calls["n"] == 1

    rows = (await db.execute(
        select(WebhookLog).where(
            WebhookLog.workflow_id == 1,
            WebhookLog.idempotency_key == "shared-key",
            WebhookLog.status == "success",
        )
    )).scalars().all()
    assert any(row.run_id == 201 for row in rows)


@pytest.mark.asyncio
async def test_same_key_on_another_workflow_still_triggers(db, monkeypatch):
    await _seed_workflows(db)
    monkeypatch.setattr(wm.settings, "webhook_secret", "test-secret")
    monkeypatch.setattr(wm, "_check_rate_limit", lambda key: None)
    monkeypatch.setattr(wm, "_log_incoming", AsyncMock())

    calls = {"n": 0}

    async def fake_trigger(workflow_id, payload, auth_token=None):
        calls["n"] += 1
        return _FakeRun(300 + calls["n"])

    monkeypatch.setattr(wm.scheduler_service, "trigger_webhook", fake_trigger)

    r1 = await wm.webhook_trigger(
        workflow_id=1, payload={}, x_webhook_secret="test-secret",
        x_idempotency_key="same-key", x_forwarded_for="1.2.3.4", db=db,
    )
    wm._idempotency_cache.clear()
    r2 = await wm.webhook_trigger(
        workflow_id=2, payload={}, x_webhook_secret="test-secret",
        x_idempotency_key="same-key", x_forwarded_for="1.2.3.4", db=db,
    )
    assert r1["run_id"] == 301
    assert r2["run_id"] == 302
    assert r2.get("idempotent") in (None, False)
    assert calls["n"] == 2


@pytest.mark.asyncio
async def test_expired_shared_row_is_ignored(db, monkeypatch):
    await _seed_workflows(db)
    monkeypatch.setattr(wm.settings, "webhook_secret", "test-secret")
    monkeypatch.setattr(wm, "_check_rate_limit", lambda key: None)
    monkeypatch.setattr(wm, "_log_incoming", AsyncMock())

    calls = {"n": 0}

    async def fake_trigger(workflow_id, payload, auth_token=None):
        calls["n"] += 1
        return _FakeRun(400 + calls["n"])

    monkeypatch.setattr(wm.scheduler_service, "trigger_webhook", fake_trigger)

    await wm.webhook_trigger(
        workflow_id=1, payload={}, x_webhook_secret="test-secret",
        x_idempotency_key="old-key", x_forwarded_for="1.2.3.4", db=db,
    )
    await db.execute(
        update(WebhookLog)
        .where(WebhookLog.idempotency_key == "old-key")
        .values(created_at=datetime.now(timezone.utc) - timedelta(hours=2))
    )
    await db.commit()
    wm._idempotency_cache.clear()

    r2 = await wm.webhook_trigger(
        workflow_id=1, payload={}, x_webhook_secret="test-secret",
        x_idempotency_key="old-key", x_forwarded_for="1.2.3.4", db=db,
    )
    assert r2["run_id"] == 402
    assert calls["n"] == 2


@pytest.mark.asyncio
async def test_concurrent_deliveries_across_workers_trigger_once(db_engine, monkeypatch):
    """Two sessions (two workers) send the same key at the same time."""
    factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as setup:
        wf = Workflow(name="wf-idem-concurrent", is_active=True)
        setup.add(wf)
        await setup.commit()
        wf_id = wf.id

    monkeypatch.setattr(wm.settings, "webhook_secret", "test-secret")
    monkeypatch.setattr(wm, "_check_rate_limit", lambda key: None)
    monkeypatch.setattr(wm, "_log_incoming", AsyncMock())

    calls = {"n": 0}

    async def fake_trigger(workflow_id, payload, auth_token=None):
        calls["n"] += 1
        await asyncio.sleep(0.2)  # widen the race window
        async with factory() as run_db:
            run = WorkflowRun(workflow_id=workflow_id, status="completed", triggered_by="webhook")
            run_db.add(run)
            await run_db.commit()
            await run_db.refresh(run)
            return _FakeRun(run.id)

    monkeypatch.setattr(wm.scheduler_service, "trigger_webhook", fake_trigger)

    async with factory() as s1, factory() as s2:
        r1, r2 = await asyncio.gather(
            wm.webhook_trigger(
                workflow_id=wf_id, payload={}, x_webhook_secret="test-secret",
                x_idempotency_key="race-key", x_forwarded_for="1.2.3.4", db=s1,
            ),
            wm.webhook_trigger(
                workflow_id=wf_id, payload={}, x_webhook_secret="test-secret",
                x_idempotency_key="race-key", x_forwarded_for="1.2.3.4", db=s2,
            ),
        )
    assert calls["n"] == 1
    assert r1["run_id"] == r2["run_id"]
    assert (r1.get("idempotent") is True) ^ (r2.get("idempotent") is True)
